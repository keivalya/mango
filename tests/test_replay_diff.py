"""Differences must be specific without relaxing the byte-for-byte comparison."""
import unittest

from mango import replay_diff


class ReplayDiffTests(unittest.TestCase):
    def test_first_controller_value(self):
        with self.assertRaises(replay_diff.Mismatch) as error:
            replay_diff.trace("drive.csv", b"tick,left,right\n0,1,2\n1,3,4\n2,1,2\n",
                              b"tick,left,right\n0,1,2\n1,3,5\n2,2,2\n")
        self.assertEqual(error.exception.details, {
            "file": "drive.csv", "field": "right", "tick": 1, "line": 3, "expected": "4", "actual": "5",
        })

    def test_layout_and_length(self):
        canonical = b"tick,state\n0,idle\n"
        for data, field in ((canonical.replace(b"\n", b"\r\n"), "line ending"),
                            (b"tick,state\n", "row present"), (b"tick,state\n0\n", "state"),
                            (b"tick,mode\n0,idle\n", "column 2"),
                            (b'tick,state\n0,"idle"\n', "CSV formatting")):
            with self.subTest(field=field), self.assertRaises(replay_diff.Mismatch) as error:
                replay_diff.trace("case.csv", data, canonical)
            self.assertEqual(error.exception.details["field"], field)

    def test_report_location(self):
        with self.assertRaises(replay_diff.Mismatch) as error:
            replay_diff.record("report.json", {"cases": [{"error": 1}]}, {"cases": [{"error": 2}]})
        self.assertEqual(error.exception.details["field"], "$.cases[0].error")
