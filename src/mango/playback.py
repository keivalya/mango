"""Read a run's recorded motion for playback. Data checks only: no project code, CAD or replay.

A build saves the replay as simulation.json, which names the plan and STEP it used, and trace.csv,
one row per sample. This module checks both against the run's manifest and plan, then returns the
samples with what a viewer needs to place every part at any time: the drive centre and heading
from the trace, and each part's chain of revolute joints from the saved plan.

Placement uses the simulator's own rule: a part moves with the body, then with each joint between
it and the base. When the plan has a tool, placement must reproduce the recorded tool position at
every sample, or the result offers paths only. Without a tool the trace offers nothing to check it
against, and the result says so.

A failing check marks its first failing instant. Builds since W3.2 also record what failed there:
the parts, the value against its limit and the exact pose as one more trace row, which can fall
between two samples. Older records mark the time only, and a viewer must say its pose is sampled.
"""

import csv
import io
import math

from . import skill_module

FORMAT = 1
SIMULATOR = "Mango kinematic replay"
VERSIONS = (1,)  # simulate.VERSION values whose trace columns this module reads
MAX_TRACE_BYTES = 16 * 1024 * 1024
MAX_SAMPLES = 200_000
DIGITS = 6  # simulate.number() writes six decimals
AGREE_MM = 2e-5  # Reconstruction against the recorded tool. Rounding alone stays below 1e-5.
INPUTS = ("source/plan.json", "assembly.step")
# What each check's first failure measures, in which unit
MEASURES = {
    "path_error": ("motion_path", "mm"),
    "corner_error": ("motion_corners", "mm"),
    "closure": ("motion_corners", "mm"),
    "joint_angle": ("motion_limits", "deg"),
    "rotation_angle": ("motion_rotation", "deg"),
    "rotation_duration": ("motion_rotation", "s"),
    "gap": ("motion_clear_", "mm"),
}


class Unavailable(ValueError):
    """The run's motion record cannot be played. The reason is safe to show."""


def require(condition, reason):
    if not condition:
        raise Unavailable(reason)


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def columns(spec):
    """The trace header simulate.trace() writes for this resolved motion section."""
    names = ["time_s", "x_mm", "y_mm", "heading_deg"]
    if spec["tool"]:
        names += ["tool_x_mm", "tool_y_mm"]
        if spec["target"]:
            names.append("path_error_mm")
    revolute = [key for key, joint in spec["joints"].items() if joint["type"] == "revolute"]
    return names + [f"{key}_deg" for key in revolute]


def chains(spec, parts):
    """For each part, the revolute joints that move it relative to the body, base outwards."""
    joints = spec["joints"]
    parents = {joint["child"]: key for key, joint in joints.items()}
    found = {}
    for part in parts:
        chain, current = [], part
        while current in parents:
            key = parents[current]
            if joints[key]["type"] == "revolute":
                joint = joints[key]
                chain.append({"joint": key, "axis": list(joint["axis"]), "origin": list(joint["origin"])})
            current = joints[key]["parent"]
        if chain:
            found[part] = chain[::-1]
    return found


def read_trace(data, names, samples, *, clock="time_s"):
    """Decode trace.csv into one list per column, refusing anything a build could not have written."""
    require(len(data) <= MAX_TRACE_BYTES, "trace.csv is larger than any supported replay")
    require(0 < samples <= MAX_SAMPLES, "simulation.json records an unsupported number of samples")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Unavailable("trace.csv is not text") from None
    rows = csv.reader(io.StringIO(text, newline=""))
    require(next(rows, None) == names, "trace.csv columns do not match the saved plan")
    values = {name: [] for name in names}
    count = 0
    for row in rows:
        count += 1
        require(count <= samples and len(row) == len(names), "trace.csv rows do not match simulation.json")
        for name, cell in zip(names, row):
            try:
                number = float(cell)
            except ValueError:
                raise Unavailable(f"trace.csv has a non-numeric {name}") from None
            require(math.isfinite(number), f"trace.csv has a non-finite {name}")
            values[name].append(number)
    require(count == samples, "trace.csv rows do not match simulation.json")
    times = values[clock]
    require(times[0] == 0, "trace.csv does not start at 0 s")
    require(all(a < b for a, b in zip(times, times[1:])), "trace.csv times are not in order")
    return values


def turn(axis, angle, origin):
    """The rotation about the line through origin along a unit axis, as (r, t) with x -> r x + t."""
    x, y, z = axis
    c, s = math.cos(angle), math.sin(angle)
    k = 1 - c
    r = (
        c + x * x * k, x * y * k - z * s, x * z * k + y * s,
        y * x * k + z * s, c + y * y * k, y * z * k - x * s,
        z * x * k - y * s, z * y * k + x * s, c + z * z * k,
    )  # fmt: skip
    return r, tuple(o - sum(r[3 * i + j] * origin[j] for j in range(3)) for i, o in enumerate(origin))


def apply(transform, p):
    r, t = transform
    return tuple(sum(r[3 * i + j] * p[j] for j in range(3)) + t[i] for i in range(3))


def place(trace, value, chain, point):
    """Where point on a part is when the channels read value(name), in the zero pose's assembly frame."""
    for link in reversed(chain):  # The joint nearest the part turns it first
        angle = math.radians(value(link["joint"] + "_deg"))
        point = apply(turn(link["axis"], angle, link["origin"]), point)
    yaw = math.radians(value("heading_deg") - trace["heading_deg"][0])
    start = (trace["x_mm"][0], trace["y_mm"][0], 0.0)  # The drive centre at t = 0
    body = turn((0.0, 0.0, 1.0), yaw, start)
    moved = apply(body, point)
    return (
        moved[0] + value("x_mm") - start[0],
        moved[1] + value("y_mm") - start[1],
        moved[2],
    )


def agreement(trace, spec, found, extra=()):
    """The largest distance between the reconstructed and the recorded tool position, in mm, over
    every sample and any extra recorded rows."""
    tool = spec["tool"]
    chain = found.get(tool["part"], [])
    rows = [lambda name, i=i: trace[name][i] for i in range(len(trace["time_s"]))]
    worst = 0.0
    for value in rows + [row.__getitem__ for row in extra]:
        x, y, _ = place(trace, value, chain, tool["at"])
        worst = max(worst, math.hypot(x - value("tool_x_mm"), y - value("tool_y_mm")))
    return worst


def failure(key, data, at, spec, names, parts):
    """One check's recorded first failure, checked as strictly as the trace. None for older records."""
    if data is None:
        return None
    unsupported = f"simulation.json records an unsupported failure for {key}"
    require(isinstance(data, dict), unsupported)
    measure = data.get("measure")
    check, unit = MEASURES.get(measure, (None, None)) if isinstance(measure, str) else (None, None)
    require(check is not None and key.startswith(check) and data.get("unit") == unit, unsupported)
    require(finite(data.get("observed")) and finite(data.get("limit")), unsupported)
    found = data.get("parts")
    require(isinstance(found, list) and found and all(isinstance(p, str) and p in parts for p in found), unsupported)
    subject = {}
    if data["measure"] == "corner_error":
        corner = data.get("corner")
        count = len(spec["target"]["path"]) if spec["target"] else 0
        require(isinstance(corner, int) and not isinstance(corner, bool) and 1 <= corner <= count, unsupported)
        subject["corner"] = corner
    elif measure in ("joint_angle", "rotation_angle", "rotation_duration"):
        joint = data.get("joint")
        require(isinstance(joint, str) and joint in spec["joints"] and f"{joint}_deg" in names, unsupported)
        if measure != "joint_angle":
            require(spec["rotation"] and joint == spec["rotation"]["joint"], unsupported)
        subject["joint"] = joint
    elif data["measure"] == "gap":
        obstacle = data.get("obstacle")
        require(isinstance(obstacle, str) and key == f"motion_clear_{obstacle}", unsupported)
        require(obstacle in spec["obstacles"], unsupported)
        subject["obstacle"] = obstacle
    sample = data.get("sample")
    require(isinstance(sample, dict) and sorted(sample) == sorted(names), unsupported)
    require(all(finite(sample[name]) for name in names), unsupported)
    require(abs(sample["time_s"] - at) <= 10 ** -DIGITS, unsupported)
    return {
        "measure": data["measure"],
        **subject,
        "parts": found,
        "observed": data["observed"],
        "limit": data["limit"],
        "unit": unit,
        "sample": {name: sample[name] for name in names},
    }


def marks(record, spec, names, parts, duration):
    """Labelled instants: target corners when the record has them, and each timed failure. The
    earliest failure, ties broken by check ID as the simulator does, is marked first."""
    metrics = record.get("metrics") or {}
    found = []
    corners = (metrics.get("motion_corners") or {}).get("corners") or []
    for index, corner in enumerate(corners, 1):
        at = corner.get("at_s") if isinstance(corner, dict) else None
        if finite(at):
            label = f"Corner {index}" + ("" if corner.get("reached") else " (missed)")
            found.append({"at_s": at, "label": label, "kind": "corner"})
    failures = []
    for key, data in metrics.items():
        at = data.get("failed_at_s") if isinstance(data, dict) else None
        if finite(at):
            require(0 <= at <= duration + 10**-DIGITS, f"simulation.json records {key} failing outside the replay")
            detail = failure(key, data.get("failure"), at, spec, names, parts)
            failures.append({"at_s": at, "label": f"{key} fails", "kind": "failure", "check": key,
                             "first": False, "failure": detail})
    if failures:
        min(failures, key=lambda m: (m["at_s"], m["check"]))["first"] = True
    return sorted(found + failures, key=lambda m: (m["at_s"], m["kind"] != "failure"))


def obstacles(spec):
    """Each obstacle's shape in the assembly frame, for drawing. The checks judged the exact solids."""
    found = []
    for key, obstacle in spec["obstacles"].items():
        shape = {"id": key, "requirement": obstacle["requirement"], "clearance_mm": obstacle["clearance"]}
        if "box" in obstacle:
            low, high = obstacle["box"]
            shape["box"] = {"min": list(low), "max": list(high)}
        else:
            (x, y), radius, height = obstacle["cylinder"]
            shape["cylinder"] = {"at": [x, y], "radius": radius, "height": height}
        found.append(shape)
    return found


def recorded(record, trace_data, plan, hashes):
    """The playback payload for one run, or Unavailable with a reason a reviewer can act on."""
    supported = isinstance(record, dict) and record.get("format_version") == 1
    require(supported, "simulation.json has an unsupported format")
    simulator = record.get("simulator") or {}
    require(
        simulator.get("name") == SIMULATOR and simulator.get("version") in VERSIONS,
        "simulation.json was written by an unsupported simulator",
    )
    inputs = record.get("inputs") or {}
    for name in INPUTS:
        require(name in hashes and inputs.get(name) == hashes[name], f"simulation.json does not match {name}")
    try:
        spec = skill_module("plan").motion(plan)
    except (ValueError, KeyError, TypeError) as exc:
        raise Unavailable(f"The saved plan's motion section cannot be read: {exc}") from None
    require(spec and spec["commands"], "The saved plan has no motion commands")
    names = columns(spec)
    samples = record.get("samples")
    require(isinstance(samples, int), "simulation.json does not record its sample count")
    trace = read_trace(trace_data, names, samples)
    duration = record.get("duration_s")
    require(
        isinstance(duration, (int, float)) and abs(trace["time_s"][-1] - duration) <= 10 ** -DIGITS,
        "trace.csv does not end at the recorded duration",
    )
    parts = [part["id"] for part in plan["parts"]]
    found = chains(spec, parts)
    moments = marks(record, spec, names, parts, duration)
    exact = [m["failure"]["sample"] for m in moments if m["kind"] == "failure" and m["failure"]]
    placement = {"status": "unchecked", "worst_mm": None}
    if spec["tool"]:
        worst = agreement(trace, spec, found, exact)
        # A mismatch means this module and the simulator disagree. Show paths only, never a guess.
        placement = {"status": "checked" if worst <= AGREE_MM else "mismatch", "worst_mm": round(worst, 9)}
    target = spec["target"]
    return {
        "format_version": FORMAT,
        "available": True,
        "units": {"time": "s", "length": "mm", "angle": "deg"},
        "simulator": {"name": simulator["name"], "version": simulator["version"]},
        "duration_s": duration,
        "timestep_s": record.get("timestep_s"),
        "samples": samples,
        "channels": names,
        "trace": trace,
        "tool": {"part": spec["tool"]["part"], "at": list(spec["tool"]["at"])} if spec["tool"] else None,
        "target": {
            "requirement": target["requirement"],
            "tolerance_mm": target["tolerance"],
            "path": [list(p) for p in target["path"]],
        } if target else None,
        "chains": found,
        "obstacles": obstacles(spec),
        "placement": placement,
        "marks": moments,
        "assumptions": list(record.get("assumptions") or []),
    }
