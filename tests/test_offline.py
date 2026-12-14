"""Review approved files as data, without running archived scripts."""
import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from mango import offline, runner, studio, studio_release
from mango.jobs import Conflict
from test_web_studio import make_run


class OfflineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        project = self.root / "robot"
        model = {"name": "</script><script>bad()</script>", "size": [2, 3, 4],
                 "meshes": [{"id": "deck", "points": [], "faces": [], "color": "#eeeeee"}]}
        marker = studio.MODEL_TAG + json.dumps(model).replace("<", r"\u003c").encode() + b"</script><script>archived()</script>"
        identity = make_run(project, "001", {"assembly.step": b"step", "preview.html": marker,
                                              "BOM.csv": b"id,name,material,process\ndeck,Deck,PLA,Print\n"})
        run = project / "runs/001"
        archive = project / "releases/v001.zip"
        archive.parent.mkdir()
        self.result = runner.Snapshot(project, run, "Robot", candidate=identity, archive=archive)
        self.members = {p.relative_to(run).as_posix(): p.read_bytes() for p in run.rglob("*") if p.is_file()}
        self.members["approval.json"] = json.dumps({
            "candidate": identity, "scope": "Design review only. Manual checks remain open.",
            "approved_at": "2026-12-14T10:00:00+00:00",
        }).encode()
        self.write()

    def write(self):
        with ZipFile(self.result.archive, "w") as archive:
            for name, data in self.members.items():
                archive.writestr(name, data)

    def test_legacy_export_is_inert_and_non_destructive(self):
        dest = self.root / "review.html"
        before = self.result.archive.read_bytes()
        offline.export(self.result.project, dest)
        html = dest.read_bytes()
        self.assertNotIn(b"<script>bad()", html)
        self.assertNotIn(b"archived()", html)
        self.assertNotIn(b"<script src=", html)
        self.assertIn(b'"drawing":null', html)
        self.assertIn(b'"controller":null', html)
        self.assertIn(self.result.candidate.encode(), html)
        with self.assertRaises(FileExistsError):
            offline.export(self.result.project, dest)
        with self.assertRaises(ValueError):
            offline.export(self.result.project, self.result.run / "new.html")
        self.assertEqual(self.result.archive.read_bytes(), before)

    def test_unsafe_or_missing_member_blocks_export(self):
        for path in ("../outside", "/outside", "C:/outside", "source/..\\outside", "aux.txt"):
            self.members[path] = b"unexpected"
            self.write()
            with self.assertRaisesRegex(Conflict, "Unsafe"):
                studio_release.verified_bundle(self.result)
            del self.members[path]
        del self.members["assembly.step"]
        self.write()
        with self.assertRaises(Conflict):
            offline.export(self.result.project, self.root / "invalid.html")
        self.assertFalse((self.root / "invalid.html").exists())
