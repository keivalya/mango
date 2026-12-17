"""Native export evidence must belong to the exact local release under test."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import desktop_native as native, desktop_release as release, smoke


class NativeExportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_isolation_precedes_launch(self):
        fixtures = self.root / "bin"
        fixtures.mkdir()
        with patch.dict(os.environ, {"MANGO_PROVIDER": "other", "OPENAI_API_KEY": "private"}):
            env = release.fixture_environment(self.root, fixtures, Path(sys.executable), interactive=True)
            self.assertEqual(env["MANGO_PROVIDER"], "offline")
            self.assertNotIn("OPENAI_API_KEY", env)
            env = release.fixture_environment(self.root, fixtures, Path(sys.executable))
            self.assertEqual(env["MANGO_PROVIDER"], "codex")
        for wrong in (None, str(self.root / "another" / "codex")):
            with patch.object(release.shutil, "which", return_value=wrong):
                with self.assertRaisesRegex(release.ReleaseError, "isolate"):
                    release.fixture_environment(self.root, fixtures, Path(sys.executable))

    def test_copy_is_bound_to_the_release_and_approval(self):
        project = release.fixture_project(self.root)
        archive = project / "releases/v001.zip"
        run = project / "runs/001/manifest.json"
        for path in (archive, run):
            path.parent.mkdir(parents=True)
            path.write_bytes(path.name.encode())
        build = {"bundle": {"manifest_sha256": "a" * 64}, "wheel": {"sha256": "b" * 64}}
        parity = {
            "matched": True, "candidate": "001-0123456789ab",
            "archive_sha256": smoke.sha256(archive), "manifest_sha256": smoke.sha256(run),
        }
        report = {**build, "format_version": release.REPORT_FORMAT, "outcome": "pass", "project_parity": parity}
        (self.root / "desktop-release-report.json").write_text(json.dumps(report), encoding="utf-8")
        copied = self.root / "Robot"
        self.assertEqual(native.copy_fixture(self.root, build, copied), parity["candidate"])
        for change in ({"wheel": {"sha256": "x"}}, {"bundle": {"manifest_sha256": "y"}},
                       {"version": "0.2.0"}, {"platform": {"machine": "other"}}, {"installer": {"sha256": "z"}}):
            with self.assertRaisesRegex(release.ReleaseError, "exact build"):
                native.copy_fixture(self.root, {**build, **change}, self.root / "wrong")
        archive.write_bytes(b"changed")
        with self.assertRaisesRegex(release.ReleaseError, "fixture changed"):
            native.copy_fixture(self.root, build, self.root / "changed")

    def test_rejects_partial_wrong_or_extra_files(self):
        target = self.root / "v001.zip"
        target.write_bytes(b"approved")
        expected = {target.name: smoke.sha256(target)}
        native.check_exports(self.root, expected)
        partial = self.root / ".mango-export-partial"
        partial.mkdir()
        with self.assertRaisesRegex(release.ReleaseError, "unfinished"):
            native.check_exports(self.root, expected)
        partial.rmdir()
        target.write_bytes(b"previous")
        with self.assertRaisesRegex(release.ReleaseError, "differs"):
            native.check_exports(self.root, expected)
        target.unlink()
        with self.assertRaisesRegex(release.ReleaseError, "Missing"):
            native.check_exports(self.root, expected)
