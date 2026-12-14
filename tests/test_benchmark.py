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
