"""Exercise the isolated desktop child over its actual pipes and loopback socket."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from mango import workflow
from mango.desktop import project_root
from test_web_studio import make_run
from test_workflow import BRIEF


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = self.root / "Mángo project"
        self.candidate = make_run(self.project, "001")

    def start(self, selection, *, home=None):
        child = subprocess.Popen(
            [sys.executable, "-IB", "-m", "mango.desktop"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=self.root,
            env=None if home is None else {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "PATH": os.defpath},
        )
        self.addCleanup(self.cleanup_child, child)
        child.stdin.write(json.dumps(selection, default=str).encode() + b"\n")
        child.stdin.flush()
        return child

    @staticmethod
    def cleanup_child(child):
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)
        for pipe in (child.stdin, child.stdout, child.stderr):
            pipe.close()

    @staticmethod
    def request(url, route, *, method="GET", headers=None):
        connection = HTTPConnection(url.hostname, url.port, timeout=3)
        try:
            connection.request(method, url.path + route, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.read(), response.headers
        finally:
            connection.close()

    def test_offline_file_open_uses_fresh_read_only_session_until_parent_eof(self):
        previous = None
        for selection in (self.project, self.project / "plan.json"):
            child = self.start(selection)
            url = urlsplit(child.stdout.readline().decode().strip())
            self.assertEqual((url.scheme, url.hostname), ("http", "127.0.0.1"))
            self.assertRegex(url.path, r"^/[A-Za-z0-9_-]{32}/$")
            if previous:
                self.assertNotEqual(url.path, previous.path)
                self.assertEqual(self.request(url._replace(path=previous.path), "runs")[0], 404)
            status, data, headers = self.request(url, "latest/summary")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(data)["candidate"], self.candidate)
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
            self.assertEqual(self.request(url, "jobs/session")[0], 404)
            self.assertEqual(self.request(url, "jobs", method="POST",
                                          headers={"Origin": f"http://{url.netloc}"})[0], 404)
            for bad in ({"Origin": "https://example.org"}, {"Host": "example.org"}):
                self.assertEqual(self.request(url, "runs", headers=bad)[0], 404)
            self.assertEqual(self.request(url._replace(path="/"), "runs")[0], 404)
            child.stdin.close()
            self.assertEqual(child.wait(timeout=5), 0)
            with self.assertRaises(OSError):
                self.request(url, "runs")
            self.assertEqual(child.stdout.read(), b"")
            self.assertEqual(child.stderr.read(), b"")
            previous = url

    def test_invalid_selections_never_echo_private_paths_or_start_a_service(self):
        for selection in (self.root, self.project / "model.py", self.root / "absent"):
            child = self.start(selection)
            self.assertEqual(child.wait(timeout=5), 1)
            self.assertEqual(child.stdout.read(), b"unavailable\n")
            self.assertEqual(child.stderr.read(), b"")
        for invalid in ("", ".", "plan.json", None, ["not a path"]):
            with self.assertRaises(ValueError):
                project_root(invalid)

    def test_project_marker_is_accepted_without_executing_project_files(self):
        marker = self.project / ".mango.json"
        marker.write_text("{}")
        self.assertEqual(project_root(str(marker)), self.project.resolve())
        (self.root / "mango.py").write_text("raise RuntimeError('unsafe import')")
        child = self.start(marker)
        child.stdin.close()
        self.assertEqual(child.wait(timeout=5), 0)
        self.assertTrue(child.stdout.read().startswith(b"http://127.0.0.1:"))
        self.assertEqual(child.stderr.read(), b"")

    def test_edit_is_explicit_and_service_loss_preserves_the_cli_checkpoint(self):
        project = workflow.demo(self.root / "paused")
        marker = project / ".mango.json"
        saved = marker.read_bytes()
        selection = {"mode": "edit", "project": str(marker)}
        for invalid in ({**selection, "mode": True}, {**selection, "extra": "path"}):
            child = self.start(invalid)
            self.assertEqual(child.stdout.readline(), b"unavailable\n")
        with workflow.locks.hold(project):
            self.assertEqual(self.start(selection).stdout.readline(), b"busy\n")
        child = self.start(selection)
        url = urlsplit(child.stdout.readline().decode().strip())
        status, raw, _ = self.request(url, "jobs/session")
        self.assertEqual(status, 200)
        first = json.loads(raw)
        child.kill()
        child.wait(timeout=5)
        with self.assertRaises(OSError):
            self.request(url, "jobs/session")
        replacement = self.start(selection)
        reopened = urlsplit(replacement.stdout.readline().decode().strip())
        data = json.loads(self.request(reopened, "jobs/session")[1])
        self.assertNotEqual(first["token"], data["token"])
        self.assertEqual(first["job"], data["job"])
        self.assertEqual(json.loads(self.request(reopened, "jobs/" + data["job"])[1])["state"], "interrupted")
        replacement.stdin.close()
        self.assertEqual(replacement.wait(timeout=5), 0)
        self.assertEqual(marker.read_bytes(), saved)
        self.assertFalse((project / "runs").exists())

    def test_moved_editor_copies_only_the_confirmed_draft_after_project_validation(self):
        home = self.root.resolve()
        with patch.object(workflow.providers, "installed", return_value=["codex"]):
            project = workflow.begin(BRIEF, "codex", destination=home / "Desk")
        uploads = home / ".mango/desktop/drafts"

        def draft_path(folder):
            return uploads / hashlib.sha256(os.fsencode(folder)).hexdigest()[:32] / "request.txt"

        original = draft_path(project)
        original.parent.mkdir(parents=True)
        draft = "Keep the wheels.\nNarrow it to 75 mm.  "
        original.write_bytes(draft.encode())
        moved = project.rename(home / "Éclair & Rover")
        saved = (moved / ".mango.json").read_bytes()
        target = draft_path(moved)
        token = {"slot": original.parent.name, "digest": hashlib.sha256(draft.encode()).hexdigest()}
        request = {"mode": "edit", "project": str(moved), "copy_draft": token}

        def refused(selection, response=b"draft\n"):
            child = self.start(selection, home=home)
            self.assertEqual(child.wait(timeout=6), 1)
            self.assertEqual(child.stdout.read(), response)
            self.assertEqual(child.stderr.read(), b"")

        with workflow.locks.hold(moved):
            refused(request, b"busy\n")
        with workflow.locks.hold(original.parent):
            refused(request)
        refused({**request, "copy_draft": {**token, "slot": "../../untrusted"}})
        refused({**request, "copy_draft": {**token, "digest": "0" * 64}})
        self.assertFalse(target.exists())

        child = self.start(request, home=home)
        url = urlsplit(child.stdout.readline().decode().strip())
        status, raw, _ = self.request(url, "jobs/session")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["draft"], draft)
        self.assertNotIn(token["digest"], raw.decode())
        child.stdin.close()
        self.assertEqual(child.wait(timeout=5), 0)
        target.write_bytes(b"Another window saved this")
        refused(request)
        self.assertEqual(target.read_bytes(), b"Another window saved this")
        self.assertEqual(original.read_bytes(), draft.encode())
        self.assertEqual((moved / ".mango.json").read_bytes(), saved)
        self.assertFalse((moved / "runs").exists())
        self.assertFalse(project.exists())

    @unittest.skipUnless(os.name == "posix", "Fixture CLI uses a POSIX shebang")
    def test_edit_child_discovers_changed_path_and_never_leaks_env_sentinels(self):
        from mango import providers

        fake_home = self.root / "home"
        fake_home.mkdir()
        fake_bin = self.root / "bin"
        fake_bin.mkdir()
        system_dirs = (Path("/opt/homebrew/bin"), Path("/usr/local/bin"))
        chosen = next(
            (name for name in providers.PROVIDERS if not any((folder / name).exists() for folder in system_dirs)),
            None,
        )
        if chosen is None:
            self.skipTest("All provider CLIs are installed in default macOS locations")
        cli_path = fake_bin / chosen
        cli_path.write_text(f"#!{sys.executable}\nprint('ok')\n", encoding="utf-8")
        cli_path.chmod(0o700)
        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = str(fake_bin)
            project = workflow.begin(BRIEF, chosen, destination=self.root / "ChangedPath")
        finally:
            os.environ["PATH"] = old_path
        cli_path.unlink()

        sentinel = "SENTINEL_DESKTOP_CHILD_ENV_999"
        env = {
            **os.environ,
            "HOME": str(fake_home),
            "PATH": str(fake_bin),
            "OPENAI_API_KEY": sentinel,
            "ANTHROPIC_API_KEY": sentinel,
            "GEMINI_API_KEY": sentinel,
        }
        child = subprocess.Popen(
            [sys.executable, "-IB", "-m", "mango.desktop"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=self.root, env=env,
        )
        self.addCleanup(self.cleanup_child, child)
        child.stdin.write(json.dumps({"mode": "edit", "project": str(project)}).encode() + b"\n")
        child.stdin.flush()
        first_line = child.stdout.readline().decode().strip()
        self.assertNotIn(sentinel, first_line)
        url = urlsplit(first_line)

        status, raw, _ = self.request(url, "jobs/session")
        self.assertEqual(status, 200)
        self.assertNotIn(sentinel.encode(), raw)
        before = json.loads(raw)
        self.assertEqual(before["account"]["provider"], chosen)
        self.assertFalse(before["account"]["available"])
        self.assertEqual(before["account"]["state"], "missing")

        # Installing the CLI onto PATH is picked up live by the same running service.
        cli_path.write_text(f"#!{sys.executable}\nprint('ok')\n", encoding="utf-8")
        cli_path.chmod(0o700)
        status, raw, _ = self.request(url, "jobs/session")
        self.assertEqual(status, 200)
        after = json.loads(raw)
        self.assertTrue(after["account"]["available"])
        self.assertEqual(after["account"]["state"], "installed")

        child.stdin.close()
        self.assertEqual(child.wait(timeout=5), 0)
        self.assertEqual(child.stdout.read(), b"")
        self.assertEqual(child.stderr.read(), b"")

    def test_create_mode_reserves_nothing_on_open_and_rejects_existing_or_nested_targets(self):
        dest = self.root / "Brand New Robot"
        # Existing project or folder is refused cleanly with "exists" and zero changes.
        child = self.start({"mode": "create", "project": str(self.project)})
        self.assertEqual(child.wait(timeout=5), 1)
        self.assertEqual(child.stdout.read(), b"exists\n")
        self.assertEqual(child.stderr.read(), b"")
        # Nesting inside an existing project's runs folder is refused with "unsupported".
        child = self.start({"mode": "create", "project": str(self.project / "runs" / "nested")})
        self.assertEqual(child.wait(timeout=5), 1)
        self.assertEqual(child.stdout.read(), b"unsupported\n")
        self.assertEqual(child.stderr.read(), b"")
        # Opening a fresh destination starts blank design Studio without creating the folder.
        child = self.start({"mode": "create", "project": str(dest)})
        url = urlsplit(child.stdout.readline().decode().strip())
        self.assertFalse(dest.exists())
        status, html, _ = self.request(url, "")
        self.assertEqual(status, 200)
        self.assertIn(b'data-workspace="design"', html)
        status, raw, _ = self.request(url, "jobs/session")
        self.assertEqual(status, 200)
        session = json.loads(raw)
        self.assertIsNone(session["job"])
        self.assertFalse(session["example"])
        self.assertEqual(session["turns"], [])
        self.assertEqual(json.loads(self.request(url, "runs")[1]), [])
        child.stdin.close()
        self.assertEqual(child.wait(timeout=5), 0)
        self.assertFalse(dest.exists())
        self.assertEqual(child.stdout.read(), b"")
        self.assertEqual(child.stderr.read(), b"")
