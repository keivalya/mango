"""The reference path is independent of the candidate's own error column."""
import unittest

from tools import benchmark


class SquareTests(unittest.TestCase):
    def test_ordered_path(self):
        trace = [{"tool_x_mm": x, "tool_y_mm": y, "path_error_mm": 0}
                 for x, y in ([(0, n) for n in range(50)] + [(-n, 50) for n in range(50)]
                              + [(-50, 50 - n) for n in range(50)] + [(n - 50, 0) for n in range(51)])]
        self.assertIsNone(benchmark.square_error(trace))
        self.assertIn("incomplete", benchmark.square_error(trace[:-5]))
        self.assertIn("gap", benchmark.square_error(trace[::50]))
        self.assertIn("outside", benchmark.square_error(reversed(trace)))
        trace[25]["tool_x_mm"] = -5
        self.assertIn("sample 25", benchmark.square_error(trace))


class HingeTests(unittest.TestCase):
    def test_first_bad_sample(self):
        geometry = benchmark.geometry
        rows = [
            dict(time_s=0, hinge_deg=0, tool_x_mm=20, tool_y_mm=0),
            dict(time_s=0.01, hinge_deg=0.9, tool_x_mm=20.628293, tool_y_mm=0),
        ]
        joint = {"origin": [20, 0, 12], "axis": [0, 1, 0]}
        for change in ({"axis": [0, -1, 0]}, {"origin": [21, 0, 12]}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "sample 1 .*tip differs"):
                geometry.arc({**joint, **change}, geometry.TIP, rows)
        with self.assertRaisesRegex(ValueError, "sample 2: incomplete"):
            geometry.arc(joint, geometry.TIP, rows)
        rows[1]["hinge_deg"] = 96
        with self.assertRaisesRegex(ValueError, "sample 1 .*outside limits"):
            geometry.arc(joint, geometry.TIP, rows)
