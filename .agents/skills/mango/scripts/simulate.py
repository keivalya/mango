"""Replay a plan's motion commands on the modeled robot before anything is built.

The replay is kinematic and ideal. Drive wheels roll without slipping and each command turns its
actuators at constant speed, so within a command every part follows a closed-form motion and the
timestep only sets how often the trace is sampled. Each check bounds how far any point can move
between two instants it evaluated, and splits the interval until that bound settles pass or fail to
within REFINE. A coarse timestep therefore cannot hide a collision, a path error or a passed limit.
"""

import csv
import hashlib
import io
import json
import math
from pathlib import Path

if __package__ == "mango":
    from . import skill_module

    _plan = skill_module("plan")
    cross, dot, motion = _plan.cross, _plan.dot, _plan.motion
else:
    from plan import cross, dot, motion

FORMAT = 1
NAME = "Mango kinematic replay"
VERSION = 1  # Raise whenever the same inputs could give different results
TIMESTEP = 0.01  # s between trace samples
REFINE = 0.01  # mm. Checks split time until the motion between evaluated instants is this small.
EXACT = 1e-6
UP = (0.0, 0.0, 1.0)
ASSUMPTIONS = (
    "Parts and joints are rigid, with no backlash or compliance.",
    "Drive wheels roll without slipping on flat, level ground at Z = 0.",
    "Each command turns its actuators at constant speed, starting and stopping instantly.",
    "Ground contacts slide freely and carry no load.",
)
UNKNOWN = (
    "Motor torque, current and load",
    "Acceleration, mass, inertia and tipping",
    "Surface friction, wheel slip and traction",
    "Encoder error and controller timing",
    "Contact between the robot's own parts while joints move",
)


class Rigid:
    """The rigid motion x -> R x + t, with R a row-major 3 × 3 rotation."""

    __slots__ = ("r", "t")

    def __init__(self, r=(1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0), t=(0.0, 0.0, 0.0)):
        self.r, self.t = r, t

    def __call__(self, p):
        r, t = self.r, self.t
        return (
            r[0] * p[0] + r[1] * p[1] + r[2] * p[2] + t[0],
            r[3] * p[0] + r[4] * p[1] + r[5] * p[2] + t[1],
            r[6] * p[0] + r[7] * p[1] + r[8] * p[2] + t[2],
        )

    def __matmul__(self, other):
        """Apply other first, then self."""
        a, b = self.r, other.r
        r = tuple(sum(a[3 * i + k] * b[3 * k + j] for k in range(3)) for i in range(3) for j in range(3))
        return Rigid(r, self(other.t))

    @classmethod
    def turn(cls, axis, angle, origin=(0.0, 0.0, 0.0)):
        """Rotate by angle in radians about the line through origin along the unit axis."""
        x, y, z = axis
        c, s = math.cos(angle), math.sin(angle)
        k = 1 - c
        r = (
            c + x * x * k, x * y * k - z * s, x * z * k + y * s,
            y * x * k + z * s, c + y * y * k, y * z * k - x * s,
            z * x * k - y * s, z * y * k + x * s, c + z * z * k,
        )  # fmt: skip
        moved = cls(r)(origin)
        return cls(r, tuple(o - m for o, m in zip(origin, moved)))

    def location(self):
        import build123d as cad

        r = self.r
        return cad.Location(cad.Plane(origin=self.t, x_dir=(r[0], r[3], r[6]), z_dir=(r[2], r[5], r[8])))


def sinc(x):
    return 1 - x * x / 6 if abs(x) < 1e-4 else math.sin(x) / x


def line_distance(point, origin, axis):
    """Distance from point to the line through origin along the unit axis."""
    side = cross(tuple(p - o for p, o in zip(point, origin)), axis)
    return math.sqrt(dot(side, side))


def segment_distance(p, a, b):
    ab = (b[0] - a[0], b[1] - a[1])
    length = ab[0] ** 2 + ab[1] ** 2
    s = 0.0
    if length:
        s = max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / length))
    return math.dist(p, (a[0] + s * ab[0], a[1] + s * ab[1]))


def path_distance(p, path):
    return min(segment_distance(p, a, b) for a, b in zip(path, path[1:]))


def box_distance(p, low, high):
    return math.sqrt(sum(max(lo - v, 0.0, v - hi) ** 2 for v, lo, hi in zip(p, low, high)))


class Segment:
    """A stretch of time with constant joint rates: one command, or a pause between commands."""

    def __init__(self, start, end, rates, speed, turn, angles, pose, note):
        self.start, self.end, self.rates, self.note = start, end, rates, note
        self.speed, self.turn = speed, turn  # mm/s along the heading, rad/s about +Z
        self.angles, self.pose = angles, pose  # Joint angles and (x, y, yaw) at the start
        self.times = []


class Replay:
    """The resolved motion section replayed in time. Positions in mm, angles in radians."""

    def __init__(self, spec, timestep=TIMESTEP):
        if not timestep > 0:
            raise ValueError("The timestep must be positive")
        self.spec, self.timestep = spec, timestep
        joints = spec["joints"]
        self.revolute = [key for key, joint in joints.items() if joint["type"] == "revolute"]
        self.parents = {joint["child"]: key for key, joint in joints.items()}
        forward = spec["forward"]
        self.heading = math.atan2(forward[1], forward[0])
        drive, self.roll = spec["drive"], {}
        self.centre = (0.0, 0.0, 0.0)
        if drive:
            left, right = joints[drive["left"]]["origin"], joints[drive["right"]]["origin"]
            self.centre = ((left[0] + right[0]) / 2, (left[1] + right[1]) / 2, 0.0)
            for side in ("left", "right"):
                # A wheel turning positively about its axis carries the robot along axis × up.
                axis = joints[drive[side]]["axis"]
                self.roll[drive[side]] = drive["wheel_diameter"] / 2 * dot(cross(axis, UP), forward)

        self.segments = []
        t = 0.0
        angles = dict.fromkeys(self.revolute, 0.0)
        pose = (self.centre[0], self.centre[1], 0.0)
        for command in spec["commands"]:
            start = t if command["start"] <= t + EXACT else command["start"]
            if start > t:
                angles, pose = self._add(t, start, {}, angles, pose, "pause")
            rates = {}
            for key, count in command["counts"].items():
                actuator = spec["actuators"][key]
                turns = actuator["direction"] * count / actuator["counts_per_rev"]
                rates[actuator["joint"]] = 2 * math.pi * turns / command["duration"]
            angles, pose = self._add(start, start + command["duration"], rates, angles, pose, command["note"])
            t = start + command["duration"]
        self.end = t

    def describe(self):
        count = len(self.spec["commands"])
        plural = "" if count == 1 else "s"
        return f"{count} command{plural} over {self.end:g} s, sampled every {self.timestep:g} s"

    def _add(self, start, end, rates, angles, pose, note):
        speed = turn = 0.0
        drive = self.spec["drive"]
        if drive:
            left = self.roll[drive["left"]] * rates.get(drive["left"], 0.0)
            right = self.roll[drive["right"]] * rates.get(drive["right"], 0.0)
            speed, turn = (left + right) / 2, (right - left) / drive["track"]
        segment = Segment(start, end, rates, speed, turn, angles, pose, note)
        steps = max(1, math.ceil((end - start) / self.timestep - 1e-9))
        segment.times = [start + (end - start) * i / steps for i in range(steps)] + [end]
        self.segments.append(segment)
        return self.angles(segment, end), self.pose(segment, end)

    def at(self, t):
        return next((s for s in self.segments if t <= s.end), self.segments[-1])

    def angles(self, segment, t):
        dt = t - segment.start
        return {key: a + segment.rates.get(key, 0.0) * dt for key, a in segment.angles.items()}

    def pose(self, segment, t):
        """(x, y, yaw) of the drive centre. Constant speed and turn rate trace an exact arc."""
        x, y, yaw = segment.pose
        dt = t - segment.start
        half = segment.turn * dt / 2
        chord = segment.speed * dt * sinc(half)
        direction = self.heading + yaw + half
        return x + chord * math.cos(direction), y + chord * math.sin(direction), yaw + 2 * half

    def chain(self, part):
        """Revolute joints that move part, from the base outwards."""
        joints, found = self.spec["joints"], []
        while part in self.parents:
            key = self.parents[part]
            if joints[key]["type"] == "revolute":
                found.append(key)
            part = joints[key]["parent"]
        return found[::-1]

    def place(self, part, segment, t):
        """Where the zero-pose geometry of part is at time t."""
        x, y, yaw = self.pose(segment, t)
        r = Rigid.turn(UP, yaw).r
        turned = Rigid(r)(self.centre)
        transform = Rigid(r, (x - turned[0], y - turned[1], 0.0))
        angles = self.angles(segment, t)
        for key in self.chain(part):
            joint = self.spec["joints"][key]
            transform = transform @ Rigid.turn(joint["axis"], angles[key], joint["origin"])
        return transform

    def reach(self, part, centre, radius):
        """Bound the distance from points within radius of centre on part to each moving axis."""
        joints, reach, extra = self.spec["joints"], {}, 0.0
        for key in reversed(self.chain(part)):
            # Joints further out swing the point by at most twice their own reach.
            reach[key] = line_distance(centre, joints[key]["origin"], joints[key]["axis"]) + radius + extra
            extra += 2 * reach[key]
        return math.dist(centre[:2], self.centre[:2]) + radius + extra, reach

    def speed(self, segment, reach):
        """The fastest any of those points can move during segment, in mm/s."""
        body, joints = reach
        spin = sum(abs(segment.rates.get(key, 0.0)) * r for key, r in joints.items())
        return abs(segment.speed) + abs(segment.turn) * body + spin

    def scan(self, value, speed, wanted, start=0.0):
        """Yield (t, value) in time order from start, at every sample and between two evaluated
        instants wherever wanted(a, fa, fb, move) says that up to `move` mm of motion after a may hide
        something."""
        last = None
        for segment in self.segments:
            if segment.end < start:
                continue
            low = max(start, segment.start)
            times = [low] + [t for t in segment.times if t > low]
            rate = speed(segment)
            if last is not None and last[0] == low:
                a, fa = last
            else:
                a, fa = low, value(segment, low)
                yield a, fa
            for b in times[1:]:
                fb = value(segment, b)
                yield from self._refine(segment, value, rate, wanted, a, fa, b, fb)
                a, fa = b, fb
            last = (a, fa)

    def _refine(self, segment, value, rate, wanted, a, fa, b, fb):
        move = rate * (b - a)
        if move > REFINE and wanted(a, fa, fb, move):
            m = (a + b) / 2
            fm = value(segment, m)
            yield from self._refine(segment, value, rate, wanted, a, fa, m, fm)
            yield from self._refine(segment, value, rate, wanted, m, fm, b, fb)
        else:
            yield b, fb


# ---- Checks ------------------------------------------------------------------------------------


def coords(p):
    return "(" + ", ".join(f"{v:.3f}".replace("-0.000", "0.000") for v in p) + ")"


def point_text(p):
    return "(" + ", ".join(f"{v:g}" for v in p) + ")"


def check_path(replay, tool, target):
    """The tool stays within tolerance of the target path the whole time."""
    tol, path = target["tolerance"], target["path"]
    reach = replay.reach(tool["part"], tool["at"], 0.0)
    worst, when, first, observed = -1.0, 0.0, None, None

    def value(segment, t):
        return path_distance(replay.place(tool["part"], segment, t)(tool["at"])[:2], path)

    def wanted(a, fa, fb, move):  # Could the deviation pass the tolerance between the two instants?
        return first is None and (fa + fb + move) / 2 > tol

    for t, v in replay.scan(value, lambda s: replay.speed(s, reach), wanted):
        if v > worst:
            worst, when = v, t
        if first is None and v > tol:
            first, observed = t, v
    metrics = {"worst_mm": worst, "worst_s": when, "tolerance_mm": tol, "failed_at_s": first, "failure": None}
    if first is not None:
        metrics["failure"] = failure(replay, first, [tool["part"]], observed, tol, "mm", "path_error")
    where = tool_at(replay, tool, when)
    if first is None:
        detail = (
            f"The tool stays within {worst:.3f} mm of the target path (tolerance {tol:g} mm). "
            f"Largest deviation at {when:.3f} s."
        )
    else:
        detail = (
            f"The tool leaves the {tol:g} mm corridor at {first:.3f} s, at "
            f"{coords(tool_at(replay, tool, first))}. Largest deviation {worst:.3f} mm at {when:.3f} s, "
            f"at {coords(where)}, {worst - tol:.3f} mm outside."
        )
    return first is None, worst, detail, metrics


def failure(replay, t, parts, observed, limit, unit, measure, **subject):
    """The first failing instant of one check: what it measured against which limit, the parts it
    concerns and the exact pose then, as one trace row. It can fall between two trace samples."""
    return {
        "measure": measure,
        **subject,
        "parts": parts,
        "observed": observed,
        "limit": limit,
        "unit": unit,
        "sample": dict(zip(columns(replay), row(replay, replay.at(t), t))),
    }


def tool_at(replay, tool, t):
    return replay.place(tool["part"], replay.at(t), t)(tool["at"])[:2]


def check_corners(replay, tool, target):
    """The tool passes each point of the target path in order, and ends at the last one."""
    tol, path = target["tolerance"], target["path"]
    reach = replay.reach(tool["part"], tool["at"], 0.0)
    corners, start = [], 0.0
    for corner in path:
        best, when, entered = math.inf, start, False

        def value(segment, t, corner=corner):
            return math.dist(replay.place(tool["part"], segment, t)(tool["at"])[:2], corner)

        def wanted(a, fa, fb, move):  # Could the tool come closer, or reach the corner, in between?
            low = (fa + fb - move) / 2
            return low < min(best, fa, fb) - REFINE or (not entered and low <= tol)

        for t, v in replay.scan(value, lambda s: replay.speed(s, reach), wanted, start):
            if v < best:
                best, when = v, t
            if v <= tol:
                entered = True
            elif entered:
                break  # The first visit ends. A later pass does not count for this corner.
        corners.append({"point": list(corner), "error_mm": best, "at_s": when, "reached": entered})
        start = when
    end = tool_at(replay, tool, replay.end)
    closure = math.dist(end, path[-1])
    missed = next((i for i, c in enumerate(corners) if not c["reached"]), None)
    worst = max(corners, key=lambda c: c["error_mm"])
    errors = ", ".join(f"{c['error_mm']:.3f}" for c in corners)
    summary = f"Corner errors {errors} mm in order. Closure {closure:.3f} mm at {coords(end)}."
    if missed is not None:
        c = corners[missed]
        detail = (
            f"The tool misses corner {missed + 1} of {len(corners)} at {point_text(c['point'])} by "
            f"{c['error_mm']:.3f} mm, closest at {c['at_s']:.3f} s (tolerance {tol:g} mm). {summary}"
        )
    elif closure > tol:
        detail = (
            f"The tool ends {closure:.3f} mm from the last point {point_text(path[-1])}, "
            f"{closure - tol:.3f} mm beyond the {tol:g} mm tolerance. {summary}"
        )
    else:
        detail = f"Every corner within {worst['error_mm']:.3f} mm (tolerance {tol:g} mm). {summary}"
    passed = missed is None and closure <= tol
    failed = None if passed else corners[missed]["at_s"] if missed is not None else replay.end
    metrics = {
        "corners": corners,
        "closure_mm": closure,
        "end": list(end),
        "tolerance_mm": tol,
        "failed_at_s": failed,
        "failure": None,
    }
    if missed is not None:
        c = corners[missed]
        metrics["failure"] = failure(
            replay, c["at_s"], [tool["part"]], c["error_mm"], tol, "mm", "corner_error", corner=missed + 1
        )
    elif not passed:
        metrics["failure"] = failure(replay, replay.end, [tool["part"]], closure, tol, "mm", "closure")
    return passed, max(worst["error_mm"], closure), detail, metrics


def check_rotation(replay):
    """Unwrapped joint displacement from zero, at constant speed over the whole replay."""
    target = replay.spec["rotation"]
    joint = target["joint"]
    angle, duration = target["degrees"], target["duration_s"]
    parts = [replay.spec["joints"][joint]["child"]]
    first = None
    worst = 0.0
    # Both curves are piecewise linear. Include all command boundaries and any
    # requested finish inside a longer segment, even with coarse trace sampling.
    for segment in replay.segments:
        times = segment.times
        if segment.start < duration < segment.end:
            times = sorted([*times, duration])
        for t in times:
            observed = math.degrees(segment.angles[joint] + segment.rates.get(joint, 0) * (t - segment.start))
            expected = angle * min(t / duration, 1)
            error = abs(observed - expected)
            worst = max(worst, error)
            if first is None and error > target["tolerance_deg"] + 1e-10:
                first = (t, observed, expected, "deg", "rotation_angle")
    final = math.degrees(replay.angles(replay.segments[-1], replay.end)[joint])
    if abs(replay.end - duration) > EXACT and (first is None or min(duration, replay.end) <= first[0]):
        first = (min(duration, replay.end), replay.end, duration, "s", "rotation_duration")
    metrics = {"joint": joint, "angle_deg": final, "duration_s": replay.end, "max_error_deg": worst,
               "failed_at_s": None, "failure": None}
    detail = (f"{joint} turned {final:g}° in {replay.end:g} s. "
              f"Requested {angle:g}° in {duration:g} s at constant speed.")
    if first:
        at, actual, wanted, unit, measure = first
        metrics["failed_at_s"] = at
        metrics["failure"] = failure(replay, at, parts, actual, wanted, unit, measure, joint=joint)
        detail += f" At {at:g} s, expected {wanted:g} {unit}, got {actual:g} {unit}."
    return first is None, final, detail, metrics


def check_limits(replay):
    """Joint angles stay within their limits. Angles change linearly, so the extremes are exact."""
    joints = replay.spec["joints"]
    limited = [key for key in replay.revolute if joints[key]["limits"]]
    results, failures = {}, []
    for key in limited:
        low, high = joints[key]["limits"]
        seen, first = [0.0, 0.0], None
        for segment in replay.segments:
            a = math.degrees(segment.angles[key])
            b = math.degrees(replay.angles(segment, segment.end)[key])
            seen = [min(seen[0], a, b), max(seen[1], a, b)]
            for bound in (low, high):
                outside = b < bound if bound == low else b > bound
                if first is None and outside:
                    at = segment.start + (segment.end - segment.start) * (bound - a) / (b - a)
                    first = (max(at, segment.start), bound)
        results[key] = {"limits_deg": [low, high], "range_deg": seen, "first_outside": first}
        if first:
            failures.append((first[0], key))
    margins = [min(r["range_deg"][0] - r["limits_deg"][0], r["limits_deg"][1] - r["range_deg"][1])
               for r in results.values()]  # fmt: skip
    parts = []
    for key in limited:
        low, high = joints[key]["limits"]
        seen = results[key]["range_deg"]
        parts.append(f"{key} {seen[0]:.1f}° to {seen[1]:.1f}° (limits {low:g}° to {high:g}°)")
    if failures:
        when, key = min(failures)
        bound = results[key]["first_outside"][1]
        seen = results[key]["range_deg"]
        beyond = max(results[key]["limits_deg"][0] - seen[0], seen[1] - results[key]["limits_deg"][1])
        detail = (
            f"{key} passes its {bound:g}° limit at {when:.3f} s and goes {beyond:.1f}° beyond it. "
            + ". ".join(parts)
            + "."
        )
    else:
        detail = "Joints stay within their limits: " + ", ".join(parts) + "."
    metrics = {"joints": results, "failed_at_s": min(failures)[0] if failures else None, "failure": None}
    if failures:
        when, key = min(failures)
        angle = math.degrees(replay.angles(replay.at(when), when)[key])  # On the limit it just reached
        bound = results[key]["first_outside"][1]
        child = [joints[key]["child"]]
        metrics["failure"] = failure(replay, when, child, angle, bound, "deg", "joint_angle", joint=key)
    return not failures, min(margins), detail, metrics


def obstacle_solid(obstacle):
    import build123d as cad

    if "box" in obstacle:
        low, high = obstacle["box"]
        size = [b - a for a, b in zip(low, high)]
        centre = [(a + b) / 2 for a, b in zip(low, high)]
        return cad.Box(*size).moved(cad.Location(tuple(centre))), (low, high)
    (x, y), radius, height = obstacle["cylinder"]
    solid = cad.Cylinder(radius, height).moved(cad.Location((x, y, height / 2)))
    return solid, ((x - radius, y - radius, 0.0), (x + radius, y + radius, height))


def boundary_point(shape):
    return tuple(shape.edges()[0] @ 0)


class Gap:
    """The distance from one moving part to one obstacle, measured exactly only when it matters."""

    def __init__(self, replay, name, shape, solid, box):
        self.replay, self.name, self.shape, self.solid, self.box = replay, name, shape, solid, box
        bounds = shape.bounding_box()
        self.centre, self.radius = tuple(bounds.center()), bounds.diagonal / 2
        reach = replay.reach(name, self.centre, self.radius)
        self.speeds = {id(s): replay.speed(s, reach) for s in replay.segments}
        # The most any point of the part can have moved since t = 0, at the start of each segment
        self.travel, total = {}, 0.0
        for segment in replay.segments:
            self.travel[id(segment)] = total
            total += self.speeds[id(segment)] * (segment.end - segment.start)
        self.known = None  # Travel and gap at the last exact measurement
        self.first = None  # When the gap first fell below the clearance
        self.first_mm = None  # The gap then, measured exactly
        self.measured = 0

    def speed(self, segment):
        return self.speeds[id(segment)]

    def moved(self, segment, t):
        return self.travel[id(segment)] + self.speed(segment) * (t - segment.start)

    def bound(self, segment, t):
        """A lower bound on the gap that costs almost nothing."""
        # A sphere around the part cannot be nearer the obstacle than the obstacle's box.
        low = box_distance(self.replay.place(self.name, segment, t)(self.centre), *self.box) - self.radius
        if self.known:  # The gap shrinks no faster than the part moves.
            travel, gap = self.known
            low = max(low, gap - abs(self.moved(segment, t) - travel))
        return low

    def exact(self, segment, t):
        self.measured += 1
        moved = self.shape.moved(self.replay.place(self.name, segment, t).location())
        gap = moved.distance_to(self.solid)
        # The kernel measures between surfaces. One solid can sit wholly inside the other.
        if gap > EXACT and (
            self.solid.is_inside(boundary_point(moved)) or moved.is_inside(boundary_point(self.solid))
        ):
            gap = 0.0
        gap = 0.0 if gap <= EXACT else gap
        self.known = (self.moved(segment, t), gap)
        return gap


def check_clearance(replay, parts, key, obstacle):
    """No part comes closer to the obstacle than its clearance, judged on the exact solids."""
    solid, box = obstacle_solid(obstacle)
    need = max(obstacle["clearance"], EXACT)
    gaps = [Gap(replay, name, shape, solid, box) for name, shape in parts.items()]
    # Scan the parts that may come nearest first. They settle the result soonest.
    times = trace_times(replay)
    gaps.sort(key=lambda g: min(g.bound(s, t) for t, s in times))
    best = {"mm": math.inf, "at_s": 0.0, "part": None}
    earliest = math.inf  # The first contact found so far, by any part
    for gap in gaps:

        def settled(t):  # Contact is known before t, so nothing later can change the result
            return best["mm"] <= 0 and t >= earliest

        def value(segment, t, gap=gap):
            low = gap.bound(segment, t)
            first = gap.first is None and t < earliest and low < need
            if settled(t) or (low >= best["mm"] and not first):
                return low
            return gap.exact(segment, t)

        def wanted(a, fa, fb, move, gap=gap):  # Could an earlier contact hide between the two?
            return gap.first is None and a < earliest and (fa + fb - move) / 2 < need

        for t, v in replay.scan(value, gap.speed, wanted):
            if v < best["mm"]:
                best.update(mm=v, at_s=t, part=gap.name)
            if gap.first is None and v < need and t < earliest:
                gap.first = earliest = t
                gap.first_mm = v
            if settled(t):
                break
    contacts = [(g.first, g.name, g.first_mm) for g in gaps if g.first is not None]
    clearance = obstacle["clearance"]
    metrics = {**best, "clearance_mm": clearance, "first_contact": None, "failed_at_s": None, "failure": None}
    closest = f"{best['mm']:.3f} mm, by {best['part']} at {best['at_s']:.3f} s"
    if contacts:
        when, name, gap_mm = min(contacts)
        metrics["first_contact"] = {"at_s": when, "part": name}
        metrics["failed_at_s"] = when
        metrics["failure"] = failure(replay, when, [name], gap_mm, clearance, "mm", "gap", obstacle=key)
        if clearance:
            detail = (
                f"{name} comes within {clearance:g} mm of obstacle {key} at {when:.3f} s. Closest "
                f"approach {closest}, {clearance - best['mm']:.3f} mm short."
            )
        else:
            detail = f"{name} touches obstacle {key} at {when:.3f} s. No contact is allowed."
        passed = False
    else:
        rule = f"clearance {clearance:g} mm" if clearance else "no contact allowed"
        detail = f"Closest approach to obstacle {key} {closest} ({rule})."
        passed = True
    return passed, best["mm"], detail, metrics


# ---- Run ---------------------------------------------------------------------------------------


class Simulation:
    def __init__(self, plan, replay, rows, metrics, footprint):
        self.plan, self.replay, self.rows = plan, replay, rows
        self.metrics, self.footprint = metrics, footprint

    def pose(self, t):
        x, y, yaw = self.replay.pose(self.replay.at(t), t)
        return {"x_mm": x, "y_mm": y, "heading_deg": math.degrees(self.replay.heading + yaw)}

    def failure(self):
        """The earliest failing check with a time, for the trajectory view."""
        found = [(self.metrics[row["id"]]["failed_at_s"], row["id"]) for row in self.rows]
        return min(((t, key) for t, key in found if t is not None), default=None)

    def record(self, inputs):
        spec = self.replay.spec
        source = Path(__file__).read_bytes().replace(b"\r\n", b"\n")
        return {
            "format_version": FORMAT,
            "simulator": {"name": NAME, "version": VERSION, "sha256": hashlib.sha256(source).hexdigest()},
            "inputs": inputs,
            "timestep_s": self.replay.timestep,
            "refine_mm": REFINE,
            "randomized": False,
            "seed": None,
            "commands": len(spec["commands"]),
            "duration_s": self.replay.end,
            "samples": len(trace_times(self.replay)),
            "start_pose": self.pose(0.0),
            "end_pose": self.pose(self.replay.end),
            "assumptions": list(ASSUMPTIONS),
            "unknown": list(UNKNOWN),
            "checks": {row["id"]: row["status"] for row in self.rows},
            "metrics": self.metrics,
        }

    def write(self, run, inputs):
        """Save simulation.json, trace.csv and trajectory.svg in the run folder."""
        record = json.dumps(rounded(self.record(inputs)), ensure_ascii=False, indent=2, allow_nan=False)
        (run / "simulation.json").write_text(record + "\n", encoding="utf-8")
        (run / "trace.csv").write_text(trace(self.replay), encoding="utf-8", newline="")
        (run / "trajectory.svg").write_text(trajectory(self), encoding="utf-8")

    def summary(self):
        """Markdown lines for review.md."""
        start, end = self.pose(0.0), self.pose(self.replay.end)
        return [
            f"{NAME} {VERSION}: {self.replay.describe()}. Checks refine between samples until any "
            f"remaining motion is under {REFINE:g} mm, so the timestep cannot hide a failure.",
            "",
            f"- Start: drive centre {coords((start['x_mm'], start['y_mm']))} mm, heading "
            f"{start['heading_deg']:.1f}°",
            f"- End: drive centre {coords((end['x_mm'], end['y_mm']))} mm, heading "
            f"{end['heading_deg']:.1f}°",
            "- [Trajectory](trajectory.svg) · [Trace](trace.csv) · [Record](simulation.json)",
            "",
            "Assumed:",
            "",
            *(f"- {item}" for item in ASSUMPTIONS),
            "",
            "Not simulated, so unknown until tested on hardware:",
            "",
            *(f"- {item}" for item in UNKNOWN),
        ]


def rounded(value):
    if isinstance(value, float):
        value = round(value, 6)
        return 0.0 if value == 0 else value
    if isinstance(value, dict):
        return {k: rounded(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [rounded(v) for v in value]
    return value


def simulate(plan, parts, timestep=TIMESTEP):
    """Replay plan's motion commands. Return a Simulation, or None when there is nothing to replay."""
    spec = motion(plan)
    if not spec or not spec["commands"]:
        return None
    replay = Replay(spec, timestep)
    rows, metrics = [], {}

    def add(key, result, requirement=None):
        passed, value, detail, data = result
        row = {"id": f"motion_{key}", "status": "pass" if passed else "fail"}
        if requirement:
            row["requirement"] = requirement
        row.update(value=value, unit="deg" if key in ("limits", "rotation") else "mm", detail=detail)
        rows.append(row)
        metrics[row["id"]] = data

    target, tool = spec["target"], spec["tool"]
    if target:
        add("path", check_path(replay, tool, target), target["requirement"])
        add("corners", check_corners(replay, tool, target), target["requirement"])
    if spec["rotation"]:
        add("rotation", check_rotation(replay), spec["rotation"]["requirement"])
    if any(spec["joints"][key]["limits"] for key in replay.revolute):
        add("limits", check_limits(replay))
    for key, obstacle in spec["obstacles"].items():
        add(f"clear_{key}", check_clearance(replay, parts, key, obstacle), obstacle["requirement"])
    boxes = [shape.bounding_box() for shape in parts.values()]
    footprint = None
    if boxes:
        footprint = (
            (min(b.min.X for b in boxes), min(b.min.Y for b in boxes)),
            (max(b.max.X for b in boxes), max(b.max.Y for b in boxes)),
        )
    return Simulation(plan, replay, rows, metrics, footprint)


# ---- Files -------------------------------------------------------------------------------------


def trace_times(replay):
    times = []
    for segment in replay.segments:
        for t in segment.times:
            if not times or t > times[-1][0]:
                times.append((t, segment))
    return times


def number(value):
    text = f"{value:.6f}"
    return "0.000000" if text == "-0.000000" else text


def columns(replay):
    """The trace header: time, drive centre and heading, then the tool and each revolute joint."""
    tool, target = replay.spec["tool"], replay.spec["target"]
    names = ["time_s", "x_mm", "y_mm", "heading_deg"]
    if tool:
        names += ["tool_x_mm", "tool_y_mm"]
        if target:
            names.append("path_error_mm")
    return names + [f"{key}_deg" for key in replay.revolute]


def row(replay, segment, t):
    """The values of every trace column at t, which lies in segment."""
    tool, target = replay.spec["tool"], replay.spec["target"]
    x, y, yaw = replay.pose(segment, t)
    values = [t, x, y, math.degrees(replay.heading + yaw)]
    if tool:
        point = replay.place(tool["part"], segment, t)(tool["at"])[:2]
        values += list(point)
        if target:
            values.append(path_distance(point, target["path"]))
    angles = replay.angles(segment, t)
    return values + [math.degrees(angles[key]) for key in replay.revolute]


def trace(replay):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns(replay))
    for t, segment in trace_times(replay):
        writer.writerow([number(v) for v in row(replay, segment, t)])
    return out.getvalue()


def trajectory(simulation):
    """A top view in millimetres: target, tool path, footprint at start and end, obstacles."""
    replay = simulation.replay
    spec = replay.spec
    tool, target = spec["tool"], spec["target"]
    if tool:
        track = [replay.place(tool["part"], s, t)(tool["at"])[:2] for t, s in trace_times(replay)]
    else:
        track = [replay.pose(s, t)[:2] for t, s in trace_times(replay)]
    corners = []
    if simulation.footprint:
        (x0, y0), (x1, y1) = simulation.footprint
        corners = [(x0, y0, 0.0), (x1, y0, 0.0), (x1, y1, 0.0), (x0, y1, 0.0)]

    def outline(t):
        x, y, yaw = replay.pose(replay.at(t), t)
        r = Rigid.turn(UP, yaw).r
        turned = Rigid(r)(replay.centre)
        return [Rigid(r, (x - turned[0], y - turned[1], 0.0))(c)[:2] for c in corners]

    start, end = outline(0.0), outline(replay.end)
    points = track + start + end + list(target["path"] if target else [])
    for obstacle in spec["obstacles"].values():
        if "box" in obstacle:
            points += [obstacle["box"][0][:2], obstacle["box"][1][:2]]
        else:
            (cx, cy), radius, _ = obstacle["cylinder"]
            points += [(cx - radius, cy - radius), (cx + radius, cy + radius)]
    low = [min(p[i] for p in points) - 12 for i in (0, 1)]
    high = [max(p[i] for p in points) + 12 for i in (0, 1)]
    top = -high[1] - 14  # Room for the title. SVG y points down, so the plan's y is negated.
    width, height = high[0] - low[0], high[1] - low[1] + 14
    line, text = max(width, height) / 400, max(width, height) / 40

    def xy(p):
        return f"{p[0]:.3f},{-p[1]:.3f}"

    def shape(tag, pts, color, fill="none", dash="", weight=1):
        style = f'fill="{fill}" stroke="{color}" stroke-width="{weight * line:.3f}"'
        if fill != "none":
            style += ' fill-opacity="0.25"'
        if dash:
            style += f' stroke-dasharray="{dash}"'
        return f'<{tag} points="{" ".join(map(xy, pts))}" {style}/>'

    def circle(p, radius, color, fill):
        return (
            f'<circle cx="{p[0]:.3f}" cy="{-p[1]:.3f}" r="{radius:.3f}" fill="{fill}" '
            f'stroke="{color}" stroke-width="{line:.3f}"/>'
        )

    def label(x, y, words, scale=1.0, color="#283232"):
        size = text * scale
        return f'<text x="{x:.3f}" y="{y:.3f}" font-size="{size:.3f}" fill="{color}">{escape(words)}</text>'

    frame = f'x="{low[0]:.3f}" y="{top:.3f}" width="{width:.3f}" height="{height:.3f}"'
    body = [f'<rect {frame} fill="#fbf7ef"/>']
    for obstacle in spec["obstacles"].values():
        if "box" in obstacle:
            (a, b, _), (c, d, _) = obstacle["box"]
            body.append(shape("polygon", [(a, b), (c, b), (c, d), (a, d)], "#c45a39", "#c45a39"))
        else:
            centre, radius, _ = obstacle["cylinder"]
            body.append(circle(centre, radius, "#c45a39", "#c45a39").replace("/>", ' fill-opacity="0.25"/>'))
    if corners:
        body.append(shape("polygon", start, "#a8b7bf", dash=f"{3 * line:.3f}"))
        body.append(shape("polygon", end, "#659e91"))
    body.append(shape("polyline", track, "#e08a00", weight=3))
    if target:  # On top of the tool path, so both stay visible where they agree
        body.append(shape("polyline", target["path"], "#283232", dash=f"{4 * line:.3f} {3 * line:.3f}"))
        body.extend(circle(p, 2 * line, "#283232", "#283232") for p in target["path"])
    failure = simulation.failure()
    if failure:
        when, check = failure
        p = tool_at(replay, tool, when) if tool else replay.pose(replay.at(when), when)[:2]
        body.append(circle(p, 6 * line, "#c43c39", "none"))
        body.append(label(p[0] + 8 * line, -p[1], f"{check} at {when:.3f} s", color="#c43c39"))
    title = f"{simulation.plan['name']} · {len(spec['commands'])} commands · {replay.end:g} s"
    legend = "Target dashed, tool path in orange. Footprint at the start in grey, at the end in green."
    body.append(label(low[0] + 4, top + 6, title))
    body.append(label(low[0] + 4, top + 11, legend, 0.7, "#5c6a6a"))
    bar = f'd="M{low[0] + 4:.3f},{-low[1] - 4:.3f} h10"'
    body.append(f'<path {bar} stroke="#283232" stroke-width="{line:.3f}"/>')
    body.append(label(low[0] + 16, -low[1] - 3, "10 mm", 0.7))
    view = f"{low[0]:.3f} {top:.3f} {width:.3f} {height:.3f}"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}" width="720" '
        'font-family="system-ui, sans-serif">\n' + "\n".join(body) + "\n</svg>\n"
    )


def escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
