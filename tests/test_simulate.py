"""Replay motion commands. Analytical cases, broken fixtures that must fail and the hinged flag."""

import copy
import json
import math
import sys
import unittest
import xml.etree.ElementTree as ElementTree
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / ".agents/skills/mango/scripts"))

import build123d as cad
import simulate
from plan import validate

MM_PER_COUNT = math.pi * 40 / 360  # Doodle: 40 mm wheels, 360 counts per revolution
TRACK = 92


def doodle():
    return json.loads((ROOT / "examples/doodle/plan.json").read_text(encoding="utf-8"))


def with_commands(*moves, plan=None):
    """Doodle driving the given (left, right) counts, one second each."""
    plan = plan or doodle()
    plan["motion"]["commands"] = [
        {"start_s": i, "duration_s": 1, "counts": {"left_drive": left, "right_drive": right}}
        for i, (left, right) in enumerate(moves)
    ]
    plan["motion"].pop("target")
    return plan


def replay(plan, timestep=simulate.TIMESTEP):
    validate(plan)
    return simulate.Replay(simulate.motion(plan), timestep)


def end_pose(plan):
    r = replay(plan)
    x, y, yaw = r.pose(r.segments[-1], r.end)
    return x, y, math.degrees(r.heading + yaw)


def rows(simulation):
    return {row["id"]: row for row in simulation.rows}


def deck():
    """Doodle's deck as a plain slab: 78 × 84 mm, 20 to 24 mm above the ground."""
    return {"deck": cad.Box(78, 84, 4).moved(cad.Location((0, 0, 22)))}


def add_obstacle(plan, **obstacle):
    plan["format_version"] = 3
    plan["motion"].setdefault("obstacles", []).append({"requirement": "R4", **obstacle})
    return plan


class AnalyticalTests(unittest.TestCase):
    """Compare the replay with closed-form results that do not use the simulator's equations."""

    def assertPose(self, actual, expected):
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a, b, places=9)

    def test_straight_pivot_and_reverse(self):
        n = 143
        self.assertPose(end_pose(with_commands((n, n))), (0, n * MM_PER_COUNT, 90))
        self.assertPose(end_pose(with_commands((-n, -n))), (0, -n * MM_PER_COUNT, 90))
        # In a pivot each wheel rolls an arc of radius track / 2 about the centre, which stays put.
        turn = math.degrees(2 * n * MM_PER_COUNT / TRACK)
        self.assertPose(end_pose(with_commands((-n, n))), (0, 0, 90 + turn))
        self.assertPose(end_pose(with_commands((n, -n))), (0, 0, 90 - turn))

    def test_arc(self):
        left, right = 100, 300
        s1, s2 = left * MM_PER_COUNT, right * MM_PER_COUNT
        radius = TRACK / 2 * (s1 + s2) / (s2 - s1)  # Centre of the turn, on the left of +y
        angle = (s2 - s1) / TRACK
        expected = (-radius + radius * math.cos(angle), radius * math.sin(angle), 90 + math.degrees(angle))
        self.assertPose(end_pose(with_commands((left, right))), expected)

    def test_pause_between_commands(self):
        plan = with_commands((143, 143), (143, 143))
        plan["motion"]["commands"][1]["start_s"] = 3
        r = replay(plan)
        self.assertEqual([s.note for s in r.segments], ["", "pause", ""])
        pause = r.segments[1]
        self.assertEqual(r.pose(pause, 1.5), r.pose(pause, 2.9))
        self.assertAlmostEqual(r.end, 4)

    def test_doodle_square(self):
        side, turn = 143 * MM_PER_COUNT, 2 * 207 * MM_PER_COUNT / TRACK
        corners, heading, point = [(0.0, 0.0)], math.pi / 2, (0.0, 0.0)
        for _ in range(4):
            point = (point[0] + side * math.cos(heading), point[1] + side * math.sin(heading))
            corners.append(point)
            heading += turn
        target = [(0, 0), (0, 50), (-50, 50), (-50, 0), (0, 0)]
        expected = [math.dist(a, b) for a, b in zip(corners, target)]
        result = simulate.simulate(doodle(), {})
        checks = rows(result)
        statuses = {k: v["status"] for k, v in checks.items()}
        self.assertEqual(statuses, {"motion_path": "pass", "motion_corners": "pass"})
        measured = [c["error_mm"] for c in result.metrics["motion_corners"]["corners"]]
        for a, b in zip(measured, expected):
            self.assertAlmostEqual(a, b, delta=simulate.REFINE)
        worst = checks["motion_corners"]["value"]
        self.assertLessEqual(worst, 1)
        self.assertEqual(round(worst, 2), 0.12)  # What the original square.py reported
        self.assertAlmostEqual(result.metrics["motion_corners"]["closure_mm"], expected[-1], places=6)


class ExitFixtureTests(unittest.TestCase):
    """Each broken fixture fails a named check and says when."""

    def test_sixty_millimetre_strokes_miss_the_fifty_millimetre_square(self):
        plan = doodle()
        for command in plan["motion"]["commands"][::2]:
            command["counts"] = {"left_drive": 172, "right_drive": 172}  # 60 mm
        result = simulate.simulate(plan, {})
        checks = rows(result)
        self.assertEqual(checks["motion_path"]["status"], "fail")
        self.assertEqual(checks["motion_corners"]["status"], "fail")
        # The tool passes 51 mm, one tolerance beyond the corner, part way through the first stroke.
        # The crossing is found to within REFINE of travel.
        speed = 172 * MM_PER_COUNT
        found = result.metrics["motion_path"]["failed_at_s"]
        self.assertTrue(0 <= found - 51 / speed <= simulate.REFINE / speed, found)
        self.assertIn(f"leaves the 1 mm corridor at {found:.3f} s", checks["motion_path"]["detail"])
        self.assertIn("misses corner 3 of 5 at (-50, 50) by 10.039 mm", checks["motion_corners"]["detail"])

    def test_reversed_encoder(self):
        plan = doodle()
        plan["motion"]["actuators"][0]["direction"] = 1
        checks = rows(simulate.simulate(plan, {}))
        self.assertEqual(checks["motion_corners"]["status"], "fail")
        self.assertIn("misses corner 2 of 5 at (0, 50)", checks["motion_corners"]["detail"])
        self.assertEqual(checks["motion_path"]["status"], "fail")

    def test_obstacle_in_the_swept_path(self):
        plan = add_obstacle(doodle(), id="block", box={"min": [-10, 70, 0], "max": [10, 80, 30]})
        result = simulate.simulate(plan, deck())
        row = rows(result)["motion_clear_block"]
        self.assertEqual((row["status"], row["requirement"]), ("fail", "R4"))
        # The deck's front edge, 42 mm ahead of the axle, reaches the block after 28 mm.
        expected = 28 / (143 * MM_PER_COUNT)
        self.assertAlmostEqual(result.metrics["motion_clear_block"]["failed_at_s"], expected, delta=0.001)
        self.assertIn(f"deck touches obstacle block at {expected:.3f} s", row["detail"])

    def test_clearance_during_a_pivot(self):
        # The deck's corners sweep a 57.3 mm circle about the first corner of the square.
        reach = math.hypot(39, 42)
        centre = (0, 143 * MM_PER_COUNT)
        for clearance, status in [(2, "pass"), (3, "fail")]:
            with self.subTest(clearance=clearance):
                box = {"min": [60, 40, 0], "max": [70, 60, 30]}
                plan = add_obstacle(doodle(), id="post", clearance=clearance, box=box)
                result = simulate.simulate(plan, deck())
                metrics = result.metrics["motion_clear_post"]
                self.assertEqual(rows(result)["motion_clear_post"]["status"], status)
                self.assertAlmostEqual(metrics["mm"], 60 - reach, delta=0.005)
                self.assertEqual(metrics["part"], "deck")
        # The corner at (39, -42) turns towards +x. The gap first drops below 3 mm at this angle.
        turned = math.degrees(math.atan2(42, 39) - math.acos((60 - 3) / reach))
        rate = math.degrees(2 * 207 * MM_PER_COUNT / TRACK)  # Degrees per second in the pivot
        self.assertAlmostEqual(metrics["failed_at_s"], 1 + turned / rate, delta=0.001)
        self.assertEqual(centre[0], 0)

    def test_an_obstacle_inside_a_part_counts_as_contact(self):
        # The kernel measures between surfaces, so a block wholly inside the deck reads as apart.
        plan = add_obstacle(doodle(), id="chip", box={"min": [-5, 70, 21], "max": [5, 75, 23]})
        result = simulate.simulate(plan, deck())
        self.assertEqual(rows(result)["motion_clear_chip"]["status"], "fail")
        r = result.replay
        solid, box = simulate.obstacle_solid(result.replay.spec["obstacles"]["chip"])
        gap = simulate.Gap(r, "deck", deck()["deck"], solid, box)
        inside = 0.9  # The deck covers y 34.9 to 118.9 mm, around the whole chip
        moved = deck()["deck"].moved(r.place("deck", r.at(inside), inside).location())
        self.assertGreater(moved.distance_to(solid), 0)
        self.assertEqual(gap.exact(r.at(inside), inside), 0)

    def test_half_timestep(self):
        """Pass or fail and failure times agree. Reported extremes agree within the sampling."""
        post = add_obstacle(doodle(), id="post", clearance=3, box={"min": [60, 40, 0], "max": [70, 60, 30]})
        fixtures = {"square": (doodle(), {}), "post": (post, deck())}
        long = doodle()
        for command in long["motion"]["commands"][::2]:
            command["counts"] = {"left_drive": 172, "right_drive": 172}
        fixtures["sixty"] = (long, {})
        for name, (plan, parts) in fixtures.items():
            with self.subTest(name):
                a = simulate.simulate(plan, parts, timestep=0.01)
                b = simulate.simulate(plan, parts, timestep=0.005)
                self.assertEqual([r["status"] for r in a.rows], [r["status"] for r in b.rows])
                for row, other in zip(a.rows, b.rows):
                    one, two = a.metrics[row["id"]]["failed_at_s"], b.metrics[row["id"]]["failed_at_s"]
                    self.assertEqual(one is None, two is None)
                    if one is not None:
                        self.assertAlmostEqual(one, two, delta=0.001)  # 0.01 mm at up to 90 mm/s
                    # Within half the distance moved between samples, at most 0.5 mm per 0.01 s here
                    self.assertAlmostEqual(row["value"], other["value"], delta=0.5)


class FirstFailureTests(unittest.TestCase):
    """Each failing check records its first failing instant: the limit, the value, the parts and the
    exact pose then. That instant can fall between trace samples, and it is never the worst one."""

    def sample_at(self, result, t):
        r = result.replay
        return dict(zip(simulate.columns(r), simulate.row(r, r.at(t), t)))

    def test_a_path_failure_between_samples(self):
        plan = doodle()
        for command in plan["motion"]["commands"][::2]:
            command["counts"] = {"left_drive": 172, "right_drive": 172}  # 60 mm strokes
        result = simulate.simulate(plan, {})
        metrics = result.metrics["motion_path"]
        failure, at = metrics["failure"], metrics["failed_at_s"]
        self.assertEqual(
            {k: failure[k] for k in ("measure", "parts", "limit", "unit")},
            {"measure": "path_error", "parts": ["marker"], "limit": 1, "unit": "mm"},
        )
        steps = at / simulate.TIMESTEP
        self.assertGreater(abs(steps - round(steps)), 0.01, "This failure should fall between samples")
        self.assertEqual(failure["sample"], self.sample_at(result, at))
        self.assertEqual(failure["sample"]["time_s"], at)
        self.assertEqual(failure["sample"]["path_error_mm"], failure["observed"])
        # Just beyond the corridor, within the refinement, and long before the worst deviation
        self.assertTrue(1 < failure["observed"] <= 1 + simulate.REFINE, failure["observed"])
        self.assertLess(at, metrics["worst_s"])
        self.assertLess(failure["observed"], metrics["worst_mm"])
        tool = result.replay.spec["tool"]
        x, y = simulate.tool_at(result.replay, tool, at)
        self.assertEqual((failure["sample"]["tool_x_mm"], failure["sample"]["tool_y_mm"]), (x, y))
        # The pose lies on the straight stroke between the two samples around it.
        before, after = (self.sample_at(result, n * simulate.TIMESTEP) for n in (int(steps), int(steps) + 1))
        self.assertTrue(before["tool_y_mm"] < failure["sample"]["tool_y_mm"] < after["tool_y_mm"])

        corners = result.metrics["motion_corners"]
        self.assertEqual(corners["failure"]["measure"], "corner_error")
        self.assertEqual(corners["failure"]["corner"], 3)
        self.assertEqual(corners["failure"]["observed"], corners["corners"][2]["error_mm"])
        self.assertEqual(corners["failure"]["sample"]["time_s"], corners["failed_at_s"])
        self.assertEqual(result.failure(), (at, "motion_path"))

    def test_a_contact_and_a_clearance(self):
        plan = add_obstacle(doodle(), id="block", box={"min": [-10, 70, 0], "max": [10, 80, 30]})
        result = simulate.simulate(plan, deck())
        metrics = result.metrics["motion_clear_block"]
        failure = metrics["failure"]
        self.assertEqual(
            {k: failure[k] for k in ("measure", "obstacle", "parts", "observed", "limit", "unit")},
            {"measure": "gap", "obstacle": "block", "parts": ["deck"], "observed": 0, "limit": 0, "unit": "mm"},
        )
        self.assertEqual(failure["sample"], self.sample_at(result, metrics["failed_at_s"]))

        post = add_obstacle(doodle(), id="post", clearance=3, box={"min": [60, 40, 0], "max": [70, 60, 30]})
        result = simulate.simulate(post, deck())
        metrics = result.metrics["motion_clear_post"]
        failure = metrics["failure"]
        self.assertEqual((failure["parts"], failure["limit"]), (["deck"], 3))
        # The gap when it first drops under 3 mm, not the closest approach later in the pivot
        self.assertTrue(metrics["mm"] < failure["observed"] < 3, (metrics["mm"], failure["observed"]))
        for key in ("motion_path", "motion_corners"):
            self.assertIsNone(result.metrics[key]["failure"])

    def test_a_joint_limit(self):
        result = simulate.simulate(flag_plan(counts=120, obstacle=False), flag_parts())
        failure = result.metrics["motion_limits"]["failure"]
        self.assertEqual(
            {k: failure[k] for k in ("measure", "joint", "parts", "limit", "unit")},
            {"measure": "joint_angle", "joint": "hinge", "parts": ["flag"], "limit": 95, "unit": "deg"},
        )
        self.assertAlmostEqual(failure["observed"], 95, places=9)
        self.assertAlmostEqual(failure["sample"]["hinge_deg"], 95, places=9)
        self.assertAlmostEqual(failure["sample"]["time_s"], 95 / 120)
        record = simulate.rounded(result.record({}))
        self.assertEqual(record["metrics"]["motion_limits"]["failure"]["sample"]["hinge_deg"], 95)
        json.dumps(record, allow_nan=False)


def flag_plan(counts=90, obstacle=True):
    """A base with a flag on a hinge. The flag swings from upright to flat towards +x."""
    plan = {
        "format_version": 3,
        "name": "Flag",
        "assumptions": [],
        "interfaces": [],
        "parameters": {},
        "requirements": [{"id": "R1", "text": "Wave the flag without hitting the lamp."}],
        "parts": [
            {"id": "base", "name": "Base", "material": "PLA", "process": "FDM"},
            {"id": "flag", "name": "Flag", "material": "PLA", "process": "FDM"},
        ],
        "features": [{"id": "body", "depends_on": [], "operation": "Extrude."}],
        "checks": [
            {"id": "width", "requirement": "R1", "kind": "size", "part": "assembly", "axis": "x", "max": 100},
            {"id": "wave", "requirement": "R1", "kind": "review", "method": "Wave it by hand."},
        ],
        "motion": {
            "frame": {"forward": "+y", "origin": "Centre of the base on the ground"},
            "joints": [
                {
                    "id": "hinge",
                    "type": "revolute",
                    "parent": "base",
                    "child": "flag",
                    "origin": [20, 0, 10],
                    "axis": [0, 1, 0],
                    "limits_deg": [-5, 95],
                }
            ],
            "actuators": [
                {"id": "servo", "part": "base", "joint": "hinge", "counts_per_rev": 360, "direction": 1}
            ],
            "commands": [{"start_s": 0, "duration_s": 1, "counts": {"servo": counts}}],
        },
    }
    if obstacle:  # Clear of the flag upright and flat, in the way half way through the swing
        lamp = {"id": "lamp", "requirement": "R1", "box": {"min": [42, -5, 34], "max": [48, 5, 40]}}
        plan["motion"]["obstacles"] = [lamp]
    return plan


def flag_parts():
    return {
        "base": cad.Box(60, 40, 10).moved(cad.Location((0, 0, 5))),
        "flag": cad.Box(2, 30, 40).moved(cad.Location((20, 0, 30))),
    }


class HingedFlagTests(unittest.TestCase):
    """An obstacle missed by both end poses. Sampling only the ends would pass it."""

    def test_the_ends_are_clear(self):
        result = simulate.simulate(flag_plan(), flag_parts(), timestep=1.0)
        r = result.replay
        solid, box = simulate.obstacle_solid(r.spec["obstacles"]["lamp"])
        gap = simulate.Gap(r, "flag", flag_parts()["flag"], solid, box)
        self.assertEqual([t for t in r.segments[0].times], [0.0, 1.0])  # One sample at each end
        self.assertGreater(gap.exact(r.segments[0], 0.0), 20)
        self.assertGreater(gap.exact(r.segments[0], 1.0), 20)

    def test_the_swing_is_caught_at_any_timestep(self):
        times = []
        for timestep in (1.0, 0.1, 0.01):
            with self.subTest(timestep=timestep):
                result = simulate.simulate(flag_plan(), flag_parts(), timestep=timestep)
                row = rows(result)["motion_clear_lamp"]
                self.assertEqual(row["status"], "fail")
                self.assertIn("flag touches obstacle lamp", row["detail"])
                times.append(result.metrics["motion_clear_lamp"]["failed_at_s"])
        self.assertTrue(0.25 < times[0] < 0.75, times)
        self.assertAlmostEqual(min(times), max(times), delta=0.001)

    def test_limits(self):
        result = simulate.simulate(flag_plan(obstacle=False), flag_parts())
        self.assertEqual(rows(result)["motion_limits"]["status"], "pass")
        self.assertIn("hinge 0.0° to 90.0° (limits -5° to 95°)", rows(result)["motion_limits"]["detail"])
        result = simulate.simulate(flag_plan(counts=120, obstacle=False), flag_parts())
        row = rows(result)["motion_limits"]
        self.assertEqual(row["status"], "fail")
        self.assertAlmostEqual(result.metrics["motion_limits"]["failed_at_s"], 95 / 120)
        self.assertIn("hinge passes its 95° limit at 0.792 s and goes 25.0° beyond it", row["detail"])
        self.assertAlmostEqual(row["value"], -25)


class RecordTests(unittest.TestCase):
    def test_files(self):
        plan = add_obstacle(doodle(), id="post", clearance=3, box={"min": [60, 40, 0], "max": [70, 60, 30]})
        result = simulate.simulate(plan, deck())
        inputs = {"source/plan.json": "a" * 64, "assembly.step": "b" * 64}
        record = simulate.rounded(result.record(inputs))
        self.assertEqual(record["inputs"], inputs)
        source = (ROOT / ".agents/skills/mango/scripts/simulate.py").read_bytes()
        self.assertEqual(record["simulator"]["sha256"], simulate.hashlib.sha256(source).hexdigest())
        self.assertEqual(record["simulator"]["version"], simulate.VERSION)
        self.assertEqual((record["timestep_s"], record["randomized"], record["seed"]), (0.01, False, None))
        self.assertEqual(record["start_pose"], {"x_mm": 0, "y_mm": 0, "heading_deg": 90})
        self.assertEqual(record["samples"], 801)
        self.assertIn("Surface friction, wheel slip and traction", record["unknown"])
        statuses = {"motion_path": "pass", "motion_corners": "pass", "motion_clear_post": "fail"}
        self.assertEqual(record["checks"], statuses)
        json.dumps(record, allow_nan=False)

        lines = simulate.trace(result.replay).splitlines()
        header = ["time_s", "x_mm", "y_mm", "heading_deg", "tool_x_mm", "tool_y_mm", "path_error_mm"]
        self.assertEqual(lines[0].split(","), header + ["left_axle_deg", "right_axle_deg"])
        self.assertEqual(len(lines), 802)
        self.assertEqual(lines[-1].split(",")[0], "8.000000")

        svg = simulate.trajectory(result)
        root = ElementTree.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertIn("motion_clear_post at", svg)  # The first failure is marked
        self.assertNotIn("href", svg)

    def test_nothing_to_replay(self):
        plan = doodle()
        del plan["motion"]["commands"], plan["motion"]["target"]
        self.assertIsNone(simulate.simulate(plan, {}))
        plan = doodle()
        del plan["motion"]
        self.assertIsNone(simulate.simulate(plan, {}))
        # Commands without a target, limits or obstacles are replayed but judge nothing.
        plan = doodle()
        del plan["motion"]["target"]
        self.assertEqual(simulate.simulate(plan, {}).rows, [])

    def test_motion_requirement_stays_open_for_review(self):
        plan = doodle()
        trace = next(c for c in plan["checks"] if c["id"] == "trace")
        self.assertEqual((trace["requirement"], trace["kind"]), ("R4", "review"))
        self.assertTrue(all(row["requirement"] == "R4" for row in simulate.simulate(plan, {}).rows))


class RotationGoalTests(unittest.TestCase):
    def setUp(self):
        self.plan = flag_plan(obstacle=False)
        self.motion = self.plan["motion"]
        self.motion["joints"][0].pop("limits_deg")
        self.target = dict(joint="hinge", requirement="R1", degrees=90, duration_s=1, tolerance_deg=0.001)
        self.motion["rotation"] = self.target

    def simulate(self):
        validate(self.plan)
        return simulate.simulate(self.plan, {}, timestep=2)

    def test_signed_angle_and_speed_are_independent_of_endpoint(self):
        self.assertEqual(rows(self.simulate())["motion_rotation"]["status"], "pass")
        for counts in (-90, 450, 0):
            self.motion["commands"][0]["counts"]["servo"] = counts
            self.assertEqual(rows(self.simulate())["motion_rotation"]["status"], "fail")
        self.motion["commands"] = [{"start_s": 0.5, "duration_s": 0.5, "counts": {"servo": 90}}]
        result = self.simulate()
        self.assertEqual(rows(result)["motion_rotation"]["status"], "fail")
        self.assertEqual(result.metrics["motion_rotation"]["max_error_deg"], 45)
        self.assertAlmostEqual(result.metrics["motion_rotation"]["angle_deg"], 90)

    def test_duration_and_reversed_encoder(self):
        self.motion["commands"].append(dict(start_s=1, duration_s=1, counts={"servo": 0}))
        metrics = self.simulate().metrics["motion_rotation"]
        self.assertEqual(metrics["failure"]["measure"], "rotation_duration")
        self.assertEqual(metrics["failed_at_s"], 1)
        self.motion["commands"].pop()
        self.motion["actuators"][0]["direction"] = -1
        self.assertEqual(rows(self.simulate())["motion_rotation"]["status"], "fail")
        self.target["degrees"] = -90
        self.assertEqual(rows(self.simulate())["motion_rotation"]["status"], "pass")

    def test_repair_can_change_counts_but_not_axis_or_target(self):
        from mango import workflow

        before = workflow.criteria(self.plan)
        self.motion["commands"][0]["counts"]["servo"] = -90
        self.assertEqual(workflow.criteria(self.plan), before)
        self.motion["joints"][0]["axis"] = [0, -1, 0]
        self.assertNotEqual(workflow.criteria(self.plan), before)
        self.motion["joints"][0]["axis"] = [0, 1, 0]
        self.target["degrees"] = -90
        self.assertNotEqual(workflow.criteria(self.plan), before)

    def test_invalid_rotation_never_silently_skips(self):
        for change in (dict(joint="missing"), dict(degrees="$distance"), dict(duration_s=0),
                       dict(degrees=False), dict(tolerance_deg=90), dict(requirement="missing")):
            self.motion["rotation"] = {**self.target, **change}
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "motion.rotation"):
                validate(self.plan)


if __name__ == "__main__":
    unittest.main()
