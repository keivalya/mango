"""Drawing measurements are version-specific and independent of the triangle mesh."""
import json
import tempfile
import unittest
from pathlib import Path

from mango import dimensions, studio
from test_web_studio import make_run


class DimensionTests(unittest.TestCase):
    def setUp(self):
        self.model = {"size": [100, 20, 10], "origin_mm": [12, 33, -1],
                      "meshes": [{"id": "deck"}, {"id": "wheel"}],
                      "part_bounds_mm": {"deck": [[-50, -10, -5], [40, 10, 5]],
                                         "wheel": [[40, -7, -5], [50, 7, 5]]}}

    def test_offset_and_legacy(self):
        record = dimensions.drawing(self.model, "001")
        self.assertEqual(record["parts"]["wheel"], {"size": [10, 14, 10], "center": [45, 0, 0]})
        del self.model["part_bounds_mm"]
        self.assertEqual(dimensions.drawing(self.model, "001")["parts"], {})
        del self.model["origin_mm"]
        with self.assertRaises(ValueError):
            dimensions.drawing(self.model, "001")

    def test_inconsistent_bounds(self):
        for size in ([99, 20, 10], [100, 20, float("nan")], [100, -20, 10]):
            with self.assertRaises(ValueError):
                dimensions.drawing({**self.model, "size": size}, "001")
        del self.model["part_bounds_mm"]["wheel"]
        with self.assertRaises(ValueError):
            dimensions.drawing(self.model, "001")

    def test_only_the_recorded_assembly_and_preview_can_supply_dimensions(self):
        project = Path(self.enterContext(tempfile.TemporaryDirectory()))
        preview = studio.MODEL_TAG + json.dumps(self.model).encode() + b"</script>"
        candidate = make_run(project, "001", {"assembly.step": b"shape", "preview.html": preview})
        run = project / "runs/001"
        self.assertEqual(json.loads(studio.artifact(run, "dimensions", candidate))["candidate"], candidate)
        with self.assertRaises(ValueError):
            studio.artifact(run, "dimensions", "002-unrelated")
        for name in ("assembly.step", "preview.html"):
            path = run / name
            original = path.read_bytes()
            path.write_bytes(b"changed")
            if name == "assembly.step":
                model = json.loads(studio.artifact(run, "model", candidate))
                self.assertNotIn("part_bounds_mm", model)
                self.assertEqual(len(model["meshes"]), 2)
            with self.assertRaises(ValueError):
                studio.artifact(run, "dimensions", candidate)
            path.unlink()
            with self.assertRaises(ValueError):
                studio.artifact(run, "dimensions", candidate)
            path.write_bytes(original)
