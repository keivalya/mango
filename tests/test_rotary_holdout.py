"""Exercise the frozen scoring rules without requiring a native language model."""
import json
import math
import unittest
from pathlib import Path

from tools import local_holdout, rotary_check, trials

CASE = Path(__file__).resolve().parents[1] / "benchmarks/holdouts/turntable-v1.json"


class RotaryTests(unittest.TestCase):
    def setUp(self):
        self.case = json.loads(CASE.read_bytes())
        self.oracle = self.case["oracle"]

    def test_digest_and_budget(self):
        self.assertEqual(trials.case_digest(self.case), CASE.with_suffix(".sha256").read_text().strip())
        trials.protocol(self.case, "on_device", 3, 120)
        for provider, count, seconds in [("codex", 3, 120), ("on_device", 1, 120), ("on_device", 3, 121)]:
            with self.assertRaises(ValueError):
                trials.protocol(self.case, provider, count, seconds)

    def test_first_off_arc_sample(self):
        rows = []
        for i in range(201):
            phase = math.radians(0.6 * i)
            rows.append(dict(time_s=i / 100, spin_deg=i * 0.6, tool_x_mm=36 * math.cos(phase),
                             tool_y_mm=36 * math.sin(phase)))
        self.assertEqual(rotary_check.trace_metrics(rows, self.oracle)["samples"], 201)
        with self.assertRaisesRegex(ValueError, "expected 201"):
            rotary_check.trace_metrics(rows[:-1], self.oracle)
        rows[90]["tool_x_mm"] += 0.02
        with self.assertRaisesRegex(ValueError, "sample 90"):
            rotary_check.trace_metrics(rows, self.oracle)
        rows[2]["spin_deg"] *= -1
        with self.assertRaisesRegex(ValueError, "sample 2"):
            rotary_check.trace_metrics(rows, self.oracle)

    def test_adapter_preserves_wrong_dimensions_and_command(self):
        proposal = dict(driver="stator", rotor="rim", guide="test", degrees=-45, seconds=3,
                        bodies=[dict(id=k, profile="cylinder", width=d, depth=d, height=h,
                                     material="metal", process="buy")
                                for k, d, h in [("stator", 11, 14), ("rim", 44, 2)]])
        design = local_holdout.compile_stack(proposal, self.case)
        self.assertEqual(design["geometry"]["rim"]["steps"][0]["at"], [0, 0, 15])
        motion = design["plan"]["motion"]
        self.assertEqual(motion["tool"]["at"], [22, 0, 16])
        self.assertEqual(motion["commands"][0]["counts"]["drive"], -45)

    def test_interventions_cannot_clear_missed_or_unrepaired_faults(self):
        import tempfile
        from unittest.mock import patch
        from tools import qualify

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            case = dict(self.case, role="fault_injection", faults=rotary_check.FAULTS,
                        source_sha256=trials.case_digest(self.case))
            (folder / "case.json").write_text(json.dumps(case), encoding="utf-8")
            runs = [dict(type="trial", trial=i, repairs=n, status=status)
                    for i, n, status in [(1, 2, "review"), (2, 2, "exhausted"), (3, 0, "review")]]
            (folder / "trials.jsonl").write_text("".join(json.dumps(r) + "\n" for r in runs), encoding="utf-8")
            audit = dict(false_passes=[{"trial": 3}], unverified=[], blockers=["false pass"])
            with patch.object(qualify, "audit_trials", return_value=audit):
                report = qualify.interventions(self.case, folder)
                self.assertEqual(report["verified_recovery"], {"success": 1, "total": 3})
                self.assertIn("not every injected fault triggered repair", report["blockers"])
            with self.assertRaisesRegex(ValueError, "differs"):
                qualify.interventions(dict(self.case, brief="Other brief"), folder)


class TargetedRepairTests(unittest.TestCase):
    def setUp(self):
        self.case, self.rotation = local_holdout.load_inputs(CASE)
        self.proposal = dict(driver="motor", rotor="platter", guide="fixture", degrees=120, seconds=2,
                             bodies=[dict(id=key, profile=shape, width=x, depth=y, height=z,
                                          material="metal", process="machine")
                                     for key, shape, x, y, z in (("base", "box", 96, 82, 8),
                                                                ("motor", "cylinder", 32, 32, 27),
                                                                ("platter", "cylinder", 72, 72, 6))])

    def test_part_height_takes_priority_over_assembly_height(self):
        from tools import stack_repair

        failed = [dict(id="rim_height", status="fail", value=41), dict(id="motor_z", status="fail", value=27)]
        edit = stack_repair.correction(self.proposal, self.case["checks"], failed, self.rotation)
        self.assertEqual((edit["part"], edit["field"], edit["measured"]), ("motor", "height", 27))
        self.assertEqual((edit["minimum"], edit["maximum"]), (23.99, 24.01))
        corrected = stack_repair.apply(self.proposal, edit, 24)
        geometry = local_holdout.compile_stack(corrected, self.case, rotation=self.rotation)["geometry"]
        self.assertEqual(geometry["platter"]["steps"][0]["at"], [0, 0, 35])
        self.assertEqual(self.proposal["bodies"][1]["height"], 27)
        self.assertEqual(corrected["bodies"][2], self.proposal["bodies"][2])
        # Even an unsuccessful proposal must be measured honestly at the next build.
        self.assertEqual(stack_repair.apply(self.proposal, edit, 26)["bodies"][1]["height"], 26)

    def test_motion_correction_only_updates_the_requested_field(self):
        from tools import stack_repair

        for field, wrong in (("degrees", -120), ("seconds", 3)):
            proposal = {**self.proposal, field: wrong}
            edit = stack_repair.correction(proposal, self.case["checks"],
                                           [dict(id="motion_rotation", status="fail")], self.rotation)
            self.assertEqual(edit["field"], field)
            self.assertEqual(stack_repair.apply(proposal, edit, self.proposal[field]), self.proposal)
