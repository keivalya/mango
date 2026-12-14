"""Exercise the recorder with local replies only, including failures before CAD."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mango import providers
from tools import qualify, trials
from test_workflow import response


class TrialTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "batch"
        self.case = json.loads((Path(__file__).parent / "fixtures/platform-trial.json").read_bytes())
        self.enterContext(patch.object(providers, "installed", return_value=["codex"]))
        self.generate = self.enterContext(patch.object(providers, "generate"))

    def records(self):
        return [json.loads(line) for line in (self.folder / "trials.jsonl").read_bytes().splitlines()]

    async def test_real_build_repair_and_prebuild_failure(self):
        self.generate.side_effect = [response(), response(90), response(90, limit=100), response(),
                                     "SECRET", "SECRET", "SECRET", providers.ProviderTimeout("SECRET")]
        summary = await trials.run(self.case, self.folder, "codex", 4, 180)
        self.assertEqual(summary["first_pass"], {"success": 1, "total": 4})
        self.assertEqual(summary["after_repairs"], {"success": 2, "total": 4})
        self.assertEqual(summary["repair_recovery"], {"success": 1, "total": 2})
        self.assertEqual(summary["unresolved"], {"R1": 2})
        self.assertEqual(summary["frozen_requirements_met"], {"success": 2, "total": 4})
        audit = qualify.holdout(self.case, self.folder / "trials.jsonl")
        self.assertEqual(audit["false_passes"], [])
        self.assertEqual(audit["unverified"], [])
        self.assertIn("development fixture cannot serve as the holdout", audit["blockers"])
        self.assertEqual(summary["calls"], 8)
        self.assertEqual(summary["repairs"], 4)
        self.assertGreater(summary["build_ms"], 0)
        self.assertEqual(summary["outcomes"], {"review": 2, "exhausted": 1, "timeout": 1})
        rows = self.records()
        self.assertNotIn("SECRET", str(rows))
        repair = [r for r in rows if r.get("trial") == 2 and r["type"] == "attempt"]
        self.assertEqual([r["status"] for r in repair], ["build_failed", "invalid_plan", "review"])
        self.assertEqual([r["unresolved"] for r in repair], [["R1"], ["R1"], []])
        self.assertEqual(repair[-1]["missing_bom"], 0)
        self.assertEqual(trials.summarize(rows[:-1])["incomplete_attempts"], 1)
        with self.assertRaisesRegex(ValueError, "same trial"):
            trials.summarize(rows[:2] + [dict(rows[1], attempt=2)])
        with self.assertRaises(ValueError):
            trials.summarize(rows[:1] + rows[2:])

    async def test_cancel_is_recorded_and_propagated(self):
        self.generate.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await trials.run(self.case, self.folder, "codex", 2, 60)
        result = trials.summarize(self.records())
        self.assertEqual(result["outcomes"], {"cancelled": 1})
        self.assertEqual(result["remaining"], 1)

    async def test_deadline_and_unsupported(self):
        async def block(*args, **kwargs):
            await asyncio.Event().wait()

        self.generate.side_effect = block
        self.case["requirements"]["R2"] = "Unsupported"
        self.case["unsupported"] = ["R2"]
        result = await trials.run(self.case, self.folder, "codex", 1, 0.05)
        self.assertEqual(result["unsupported"], {"R2": 1})
        self.assertEqual(result["unresolved"], {"R1": 1})
        self.assertEqual(result["outcomes"], {"timeout": 1})
        self.assertEqual(result["repair_recovery"]["total"], 0)

    async def test_no_provider_never_counts_as_a_call(self):
        with patch.object(providers, "installed", return_value=[]):
            summary = await trials.run(self.case, self.folder, "codex", 1, 60)
        self.generate.assert_not_called()
        self.assertEqual(summary["calls"], 0)
        self.assertEqual(summary["outcomes"], {"error": 1})
        self.assertEqual(summary["unknown_bom"], 1)
        self.assertEqual(summary["unresolved"], {"R1": 1})
        with self.assertRaises(FileExistsError):
            await trials.run(self.case, self.folder, "codex", 1, 60)

    async def test_relaxed_limit_is_a_false_pass_even_when_ledger_is_optimistic(self):
        self.generate.return_value = response(90, limit=100)
        await trials.run(self.case, self.folder, "codex", 1, 180)
        ledger = self.folder / "trials.jsonl"
        rows = self.records()
        rows[1]["unresolved"] = []
        ledger.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        audit = qualify.holdout(self.case, ledger)
        self.assertEqual(audit["summary"]["first_pass"]["success"], 1)
        issues = audit["false_passes"][0]["issues"]
        self.assertIn("ledger disagrees with saved evidence", issues)
        self.assertTrue(any("outside frozen limits" in issue for issue in issues))
        rows[1].pop("candidate")
        ledger.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        incomplete = qualify.holdout(self.case, ledger)
        self.assertEqual(incomplete["false_passes"], [])
        self.assertEqual(incomplete["unverified"][0]["reason"], "missing or changed candidate")
        with self.assertRaisesRegex(ValueError, "frozen case"):
            qualify.holdout({**self.case, "role": "holdout"}, ledger)
