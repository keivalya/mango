"""Exercise terminal and Studio handoffs with local replies and real CAD builds."""

import asyncio
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from mango import desktop_jobs, evidence, providers, reference_drive, runner, verification, workflow
from mango import project_store as store
from test_control import fake_project
from test_inspection_cart import BRIEF as CART_BRIEF, reply
from test_plant import BALANCE
from test_studio_jobs import api
from test_verification_history import seal
from test_workflow import BRIEF, response


class DesktopJobsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("mango.desktop_jobs.Path.home", return_value=self.root))
        self.installed = self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        self.generate = self.enterContext(patch.object(workflow.providers, "generate", return_value=response()))
        self.project = workflow.begin(BRIEF, "codex", destination=self.root / "Robot")

    def resume(self):
        return asyncio.run(workflow.resume(self.project, emit=lambda _: None))

    def test_cli_saved_build_resumes_once_with_identical_manifest_and_archive(self):
        self.project = workflow.begin(CART_BRIEF, "codex", destination=self.root / "Cart")
        self.generate.return_value = json.dumps(reply())
        with patch.object(runner, "run", side_effect=asyncio.CancelledError), self.assertRaises(asyncio.CancelledError):
            self.resume()
        saved = store.session(self.project)
        self.assertEqual(saved["phase"], "build")
        self.installed.return_value = []
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            session = call("jobs/session")[1]
            self.assertEqual(store.session(self.project), saved)
            self.assertEqual(session["turns"], [CART_BRIEF])
            paused = session["job"]
            self.assertEqual(call("jobs/" + paused)[1]["state"], "interrupted")
            route = f"jobs/{paused}/resume"
            status, accepted = call(route, {"request": "once"})
            self.assertEqual(status, 202)
            self.assertEqual(call(route, {"request": "once"}), (status, accepted))
            call(f"jobs/{accepted['job']}/events")
            self.assertEqual(call(route, {"request": "twice"})[0], 409)
            shown = call("latest/summary")[1]
            candidate = shown["candidate"]
            body = {"candidate": candidate}
            self.assertEqual(call("jobs/approve", body), (200, body))
            status, bundle = call("jobs/bundle", body)
            self.assertEqual(status, 200)
            manifest = json.loads(call("001/manifest.json")[1])
        local = self.resume()
        self.assertEqual((local.candidate, local.run.name), (candidate, "001"))
        self.assertEqual(local.archive.read_bytes(), bundle)
        self.assertEqual(store.read_object(local.run / "manifest.json"), manifest)
        self.assertEqual(shown["checks"], local.checks)
        self.generate.assert_awaited_once()

    def test_controller_fingerprint_and_evidence_survive_editor_reopen(self):
        project, _ = fake_project(self.root / "power", reference_drive.inputs("5133", True),
                                  run_files={"balance.json": json.dumps(BALANCE)})
        run = project / "runs/001"
        (run / "manifest.json").unlink()
        index = verification.stage(run)
        manifest = seal(run)
        store.write_session(project, {"kind": "demo", "phase": "done"})
        original = runner.snapshot(project)
        self.assertTrue(original.candidate)
        with desktop_jobs.editing(project) as editor, api(project, editor) as call:
            shown = call("latest/summary")[1]
            self.assertEqual(shown["verification"], evidence.summary(index))
            self.assertEqual(shown["candidate"], original.candidate)
        self.assertEqual(runner.snapshot(project).candidate, original.candidate)
        self.assertEqual(runner.verify_evidence(run, manifest), index)

    def test_cli_exit_after_publication_does_not_duplicate_the_run(self):
        with (
            patch.object(workflow, "finish_run", side_effect=asyncio.CancelledError),
            self.assertRaises(asyncio.CancelledError),
        ):
            self.resume()
        saved = store.session(self.project)
        self.assertEqual(saved["phase"], "build")
        original = runner.snapshot(self.project)
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            route = f"jobs/{saved['attempt']}/resume"
            self.assertEqual(call("jobs/session")[1]["job"], saved["attempt"])
            with patch.object(runner, "run", side_effect=AssertionError("Unexpected rebuild")) as build:
                job = call(route, {"request": "finish"})[1]["job"]
                call(f"jobs/{job}/events")
                self.assertEqual(call("jobs/" + job)[1]["state"], "completed")
                build.assert_not_called()
        self.assertEqual(store.session(self.project)["replies"]["1"]["run"], "001")
        self.assertEqual(self.resume().candidate, original.candidate)
        self.generate.assert_awaited_once()

    def test_stop_reopen_and_resume_an_older_terminal_request(self):
        state = store.session(self.project)
        for field in ("inputs", "turns", "replies"):
            state.pop(field)
        store.write_session(self.project, state)
        started = threading.Event()

        async def delay(*args, **kwargs):
            started.set()
            await asyncio.Future()

        self.generate.side_effect = delay
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            saved = call("jobs/session")[1]["job"]
            job = call(f"jobs/{saved}/resume", {"request": "begin"})[1]["job"]
            self.assertTrue(started.wait(3))
            self.assertEqual(call(f"jobs/{job}/stop", {"request": "stop"})[0], 202)
            call(f"jobs/{job}/events")
            self.assertEqual(call("jobs/" + job)[1]["state"], "interrupted")
        self.assertEqual(store.session(self.project)["attempts_left"], workflow.ATTEMPTS)
        self.generate.side_effect = None
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            self.assertEqual(call("jobs/session")[1]["job"], job)
            self.assertEqual(self.generate.await_count, 1)
            retry = call(f"jobs/{job}/resume", {"request": "retry"})[1]["job"]
            call(f"jobs/{retry}/events")
            self.assertEqual(call("jobs/session")[1]["replies"]["1"]["run"], "001")
        self.assertEqual(self.generate.await_count, 2)
        self.assertEqual(self.resume().status, "review")

    def test_two_editors_one_writer_and_cli_completion(self):
        first = self.resume()
        started = threading.Event()
        cancelled = threading.Event()

        async def delay(*args, **kwargs):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        self.generate.side_effect = delay
        change = {"request": "edit", "prompt": "Narrow it", "base": first.candidate}
        with desktop_jobs.editing(self.project) as other, api(self.project, other) as second:
            with (
                desktop_jobs.editing(self.project) as editor,
                api(self.project, editor) as call,
                api(self.project) as review,
            ):
                self.assertEqual(call("jobs", change, **{"X-Mango-Token": other.token})[0], 403)
                self.assertEqual(review("jobs", change, **{"X-Mango-Token": editor.token})[0], 404)
                self.assertEqual(call("jobs/example", {})[0], 409)
                self.assertEqual(call("jobs", {**change, "path": "/other"})[0], 400)
                self.installed.return_value = []
                self.assertEqual(call("jobs", change), (409, {"reason": "provider"}))
                self.installed.return_value = ["codex"]
                status, job = call("jobs", change)
                self.assertEqual(status, 202)
                self.assertTrue(started.wait(3))
                self.assertEqual(second("jobs", change)[0], 409)
                with self.assertRaises(store.locks.Busy):
                    self.resume()
            self.assertTrue(cancelled.is_set())
            self.assertEqual(store.session(self.project)["attempt"], job["job"])
            with self.assertRaisesRegex(ValueError, "unfinished"):
                workflow.begin("Replace pending change", "codex", revise=self.project)
            self.assertEqual(second("jobs/session")[1]["job"], job["job"])
            self.generate.side_effect = None
            self.generate.return_value = response(60)
            latest = self.resume()
            self.assertEqual(latest.run.name, "002")
            self.assertEqual(store.read_object(latest.run / "report.json")["attempt"], job["job"])
            self.assertEqual(second("jobs", change)[0], 409)
            data = second("jobs/session")[1]
            self.assertEqual(data["turns"], [BRIEF, change["prompt"]])
            self.assertEqual(data["replies"]["2"]["run"], latest.run.name)
            self.assertEqual(second("jobs/" + data["job"])[1]["state"], "completed")
            workflow.begin("Add a hole", "codex", revise=self.project)
            self.assertEqual(second("jobs/session")[1]["turns"], [BRIEF, change["prompt"], "Add a hole"])

    def test_draft_survives_reopen_and_is_private_to_this_project(self):
        text = "Keep the same height"
        original = store.session(self.project)
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            self.assertEqual(call("jobs/draft", {"previous": "", "text": text})[0], 202)
            self.assertEqual(call("jobs/draft", {"previous": "", "text": "stale"})[0], 409)
            self.assertEqual(call("jobs/draft", {"previous": text, "text": "a" * 3001})[0], 400)
            self.assertFalse(editor.draft.is_relative_to(self.project))
        other = workflow.begin(BRIEF, "codex", destination=self.root / "Other")
        with desktop_jobs.editing(other) as editor, api(other, editor) as call:
            self.assertEqual(call("jobs/session")[1]["draft"], "")
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            self.assertEqual(call("jobs/session")[1]["draft"], text)
            self.assertEqual(call("jobs/draft", {"previous": text, "text": ""})[0], 202)
            self.assertFalse(editor.draft.exists())
        self.assertEqual(store.session(self.project), original)
        self.generate.assert_not_awaited()

    def test_changed_legacy_checkpoint_cannot_be_resumed_or_run_custom_code(self):
        original = store.session(self.project)
        for name in ("inputs", "turns", "replies"):
            original.pop(name)
        store.write_session(self.project, original)
        with desktop_jobs.editing(self.project) as editor, api(self.project, editor) as call:
            session = call("jobs/session")[1]
            self.assertEqual(session["turns"], [BRIEF])
            (self.project / "guide.md").write_text("A local edit")
            self.assertEqual(call(f"jobs/{session['job']}/resume", {"request": "retry"})[0], 409)
        (self.project / "model.py").write_text("raise AssertionError")
        original["compiler"] = {"sha256": store.compiler_digest(self.project / "model.py")}
        store.write_session(self.project, original)
        with self.assertRaises(desktop_jobs.Unsupported), desktop_jobs.editing(self.project):
            self.fail("Accepted a custom compiler")
        self.generate.assert_not_awaited()


@unittest.skipUnless(os.name == "posix", "Fixture provider commands use a POSIX shebang")
class DesktopAccountRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.enterContext(patch("mango.desktop_jobs.Path.home", return_value=self.home))
        self.enterContext(patch.dict(os.environ, {"PATH": str(self.bin), "HOME": str(self.home)}))

    def install_fixture(self, name, body):
        path = self.bin / name
        path.write_text(f"#!{sys.executable}\nimport json, os, sys\n" + body, encoding="utf-8")
        path.chmod(0o700)
        return path

    def test_check_and_cancel_before_create_preserve_draft_and_never_reserve_destination(self):
        project = self.root / "Pocket rover"
        draft = "A rover with a pen.\nKeep it under 90 mm.  "
        signed_in = self.home / "signed-in"
        calls = self.root / "checks"
        executable = self.install_fixture("codex", f"""
assert sys.argv[1:] == ["login", "status"]
with open({str(calls)!r}, "a") as log:
    log.write("check\\n")
print("PRIVATE_PROFILE")
print("PRIVATE_TOKEN", file=sys.stderr)
sys.exit(0 if os.path.exists({str(signed_in)!r}) else 1)
""")
        self.install_fixture("claude", "sys.exit(0)")
        target = {"provider": "codex", "job": None}
        check = "jobs/provider/check"
        login = "jobs/provider/login"
        with desktop_jobs.creating(project) as editor, api(project, editor) as call:
            self.assertTrue(call("jobs/session")[1]["account"]["can_check"])
            self.assertEqual(call("jobs/draft", {"previous": "", "text": draft})[0], 202)
            with patch.object(providers, "_open_terminal", return_value=True) as launch:
                for route in (check, login):
                    self.assertEqual(call(route, target, **{"X-Mango-Token": "wrong"})[0], 403)
                    self.assertEqual(call(route, {**target, "args": ["exec"]})[0], 400)
                    self.assertEqual(call(route, {**target, "provider": "claude"})[0], 409)
                    self.assertEqual(call(route, {**target, "job": "stale"})[0], 409)
                self.assertEqual(call(check, {})[0], 400)
                self.assertFalse(calls.exists())
                launch.assert_not_called()
                self.assertEqual(call(check, target), (200, {"state": "signed_out"}))
                self.assertTrue(call(login, target)[1]["launched"])
                launch.assert_called_once_with([str(executable), "login"])
                self.assertEqual(call(check, target), (200, {"state": "signed_out"}))
            self.assertEqual(call("jobs/session")[1]["draft"], draft)
            self.assertFalse(project.exists())

        signed_in.touch()
        with desktop_jobs.creating(project) as editor, api(project, editor) as call:
            reopened = call("jobs/session")[1]
            self.assertEqual(reopened["draft"], draft)
            self.assertEqual(calls.read_text().splitlines(), ["check", "check"])
            self.assertEqual(call(check, target), (200, {"state": "signed_in"}))
            self.assertEqual(call("jobs/session")[1], reopened)
            self.assertFalse(project.exists())
            # Removing the displayed provider must not send the draft to the next CLI.
            executable.unlink()
            self.assertEqual(call("jobs", {"request": "create", "prompt": draft}), (409, {"reason": "provider"}))
            self.assertEqual(call("jobs/session")[1]["draft"], draft)
            self.assertFalse(project.exists())

    def test_missing_installed_signed_out_and_expired_provider_recovery(self):
        # Start a project with an explicit model while codex is installed, then remove codex.
        mode_file = self.root / "provider-mode.txt"
        received_model = self.root / "received-model.txt"
        self.install_fixture(
            "codex",
            f"""
mode = open({str(mode_file)!r}).read().strip()
args = sys.argv[1:]
if "--model" in args:
    open({str(received_model)!r}, "w").write(args[args.index("--model") + 1])
if mode == "signed_out":
    print("Error: not logged in · Bearer SENTINEL_AUTH_OUT", file=sys.stderr)
    sys.exit(1)
if mode == "expired":
    print("Session expired · refresh_token=SENTINEL_EXPIRED", file=sys.stderr)
    sys.exit(1)
print({response()!r})
""",
        )
        project = workflow.begin(BRIEF, "codex", model="explicit-model", destination=self.root / "Recovery")
        (self.bin / "codex").unlink()
        # Another provider on PATH must never replace the project's own provider.
        self.install_fixture("claude", "print('wrong provider')")

        with desktop_jobs.editing(project) as editor, api(project, editor) as call:
            session = call("jobs/session")[1]
            self.assertIsNone(session["provider"])
            self.assertEqual(session["account"]["provider"], "codex")
            self.assertEqual(session["account"]["model"], "explicit-model")
            self.assertFalse(session["account"]["available"])
            self.assertEqual(session["account"]["state"], "missing")
            self.assertTrue(session["account"]["needs_provider"])
            paused = session["job"]
            # Missing provider blocks resume on design phase and blocks login launch.
            self.assertEqual(call(f"jobs/{paused}/resume", {"request": "missing-resume"}), (409, {"reason": "provider"}))
            self.assertEqual(call("jobs/provider/login", {}), (409, {"reason": "provider"}))

            # Installing codex makes availability flip immediately without claiming sign-in.
            self.install_fixture(
                "codex",
                f"""
mode = open({str(mode_file)!r}).read().strip()
args = sys.argv[1:]
if "--model" in args:
    open({str(received_model)!r}, "w").write(args[args.index("--model") + 1])
if mode == "signed_out":
    print("Error: not logged in · Bearer SENTINEL_AUTH_OUT", file=sys.stderr)
    sys.exit(1)
if mode == "expired":
    print("Session expired · refresh_token=SENTINEL_EXPIRED", file=sys.stderr)
    sys.exit(1)
print({response()!r})
""",
            )
            mode_file.write_text("signed_out", encoding="utf-8")
            installed = call("jobs/session")[1]
            self.assertEqual(installed["provider"], "codex")
            self.assertTrue(installed["account"]["available"])
            self.assertEqual(installed["account"]["state"], "installed")

            # Signed-out failure pauses cleanly without consuming attempts or saving account state.
            status, attempt1 = call(f"jobs/{paused}/resume", {"request": "try-1"})
            self.assertEqual(status, 202)
            call(f"jobs/{attempt1['job']}/events")
            after_out = call("jobs/session")[1]
            self.assertEqual(after_out["account"]["state"], "signed_out")
            self.assertEqual(after_out["pendingPrompt"], BRIEF)
            check = {"provider": "codex", "job": after_out["job"]}
            self.assertEqual(call("jobs/provider/check", check), (200, {"state": "signed_out"}))
            self.assertEqual(store.session(project)["attempts_left"], workflow.ATTEMPTS)
            self.assertNotIn("signed_out", (project / store.STATE).read_text(encoding="utf-8"))

            # Login endpoint validates body/token and launches only the project's provider.
            self.assertEqual(call("jobs/provider/login", {"provider": "claude"})[0], 400)
            self.assertEqual(call("jobs/provider/login", {}, **{"X-Mango-Token": "wrong"})[0], 403)
            with patch.object(providers, "_open_terminal", return_value=True) as launcher:
                status, launched = call("jobs/provider/login", {})
            self.assertEqual(status, 200)
            self.assertEqual(launched, {"provider": "codex", "label": "Codex", "login": "codex login", "launched": True})
            launcher.assert_called_once_with([str((self.bin / "codex").resolve()), "login"])

            # Canceling login and retrying still reports signed_out and preserves full attempts.
            status, attempt2 = call(f"jobs/{attempt1['job']}/resume", {"request": "try-2"})
            self.assertEqual(status, 202)
            call(f"jobs/{attempt2['job']}/events")
            self.assertEqual(call("jobs/session")[1]["account"]["state"], "signed_out")
            self.assertEqual(store.session(project)["attempts_left"], workflow.ATTEMPTS)

            # Expired session is distinguished separately from signed_out.
            mode_file.write_text("expired", encoding="utf-8")
            status, attempt3 = call(f"jobs/{attempt2['job']}/resume", {"request": "try-3"})
            self.assertEqual(status, 202)
            call(f"jobs/{attempt3['job']}/events")
            self.assertEqual(call("jobs/session")[1]["account"]["state"], "expired")
            self.assertEqual(store.session(project)["attempts_left"], workflow.ATTEMPTS)

        # Restart after expired session: no account state in .mango.json and no auto-call on reopen.
        self.assertNotIn("expired", (project / store.STATE).read_text(encoding="utf-8"))
        mode_file.write_text("ok", encoding="utf-8")
        with desktop_jobs.editing(project) as editor, api(project, editor) as call:
            reopened = call("jobs/session")[1]
            self.assertEqual(reopened["account"]["state"], "installed")
            self.assertEqual(reopened["account"]["model"], "explicit-model")
            self.assertEqual(reopened["pendingPrompt"], BRIEF)
            self.assertEqual(call("jobs/provider/check", check)[0], 409)
            target = {"provider": "codex", "job": reopened["job"]}
            self.assertEqual(call("jobs/provider/check", target), (200, {"state": "signed_in"}))
            self.assertFalse((project / "runs").exists())
            status, done = call(f"jobs/{reopened['job']}/resume", {"request": "finish"})
            self.assertEqual(status, 202)
            call(f"jobs/{done['job']}/events")
            self.assertEqual(call("jobs/" + done["job"])[1]["state"], "completed")
            self.assertNotIn("pendingPrompt", call("jobs/session")[1])
            self.assertEqual(received_model.read_text(encoding="utf-8"), "explicit-model")
            self.assertEqual(call("latest/summary")[1]["candidate"][:4], "001-")
            with api(project) as review:
                self.assertEqual(review("jobs/provider/login", {}, **{"X-Mango-Token": editor.token})[0], 404)
                self.assertEqual(review("jobs/provider/check", target, **{"X-Mango-Token": editor.token})[0], 404)

    def test_draft_survives_missing_provider_login_cancellation_and_restart(self):
        self.install_fixture("codex", f"print({response(75)!r})")
        project = workflow.begin(BRIEF, "codex", destination=self.root / "DraftFlow")
        asyncio.run(workflow.resume(project, emit=lambda _: None))
        draft = "Make the base plate 68 mm wide and keep the height"
        (self.bin / "codex").unlink()

        with desktop_jobs.editing(project) as editor, api(project, editor) as call:
            base = call("latest/summary")[1]["candidate"]
            self.assertEqual(call("jobs/draft", {"previous": "", "text": draft})[0], 202)
            # Blocked submit while missing leaves the draft untouched.
            self.assertEqual(
                call("jobs", {"request": "missing", "prompt": draft, "base": base}),
                (409, {"reason": "provider"}),
            )
            self.assertEqual(call("jobs/session")[1]["draft"], draft)
            # Install codex and launch login (then simulate cancel without submitting).
            self.install_fixture("codex", f"print({response(68)!r})")
            with patch.object(providers, "_open_terminal", return_value=False):
                status, launched = call("jobs/provider/login", {})
            self.assertEqual(status, 200)
            self.assertFalse(launched["launched"])
            self.assertEqual(call("jobs/session")[1]["draft"], draft)

        # Restart desktop editor: draft survives cleanly and then completes the revision.
        with desktop_jobs.editing(project) as editor, api(project, editor) as call:
            session = call("jobs/session")[1]
            self.assertEqual(session["draft"], draft)
            base = call("latest/summary")[1]["candidate"]
            status, job = call("jobs", {"request": "apply", "prompt": draft, "base": base})
            self.assertEqual(status, 202)
            call(f"jobs/{job['job']}/events")
            self.assertEqual(call("jobs/" + job["job"])[1]["state"], "completed")
            self.assertEqual(call("latest/summary")[1]["candidate"][:4], "002-")

    def test_fake_sentinel_secrets_never_leak_into_logs_session_project_or_exports(self):
        sentinels = [
            "SENTINEL_OPENAI_KEY_A1B2C3",
            "SENTINEL_ANTHROPIC_KEY_D4E5F6",
            "SENTINEL_GEMINI_KEY_G7H8I9",
            "SENTINEL_STDERR_BEARER_J0K1L2",
            "SENTINEL_STDOUT_COOKIE_M3N4O5",
            "SENTINEL_CRED_FILE_P6Q7R8",
        ]
        # Plant fake credential stores under HOME and fake API keys in env.
        for rel in (".codex/auth.json", ".claude/.credentials.json", ".gemini/oauth_creds.json"):
            target = self.home / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"token": sentinels[5]}), encoding="utf-8")
        self.enterContext(patch.dict(os.environ, {
            "OPENAI_API_KEY": sentinels[0],
            "ANTHROPIC_API_KEY": sentinels[1],
            "GEMINI_API_KEY": sentinels[2],
            "CODEX_API_KEY": sentinels[0],
            "CLAUDE_CODE_OAUTH_TOKEN": sentinels[1],
        }))

        mode_file = self.root / "secret-mode.txt"
        self.install_fixture(
            "codex",
            f"""
mode = open({str(mode_file)!r}).read().strip()
if mode == "signed_out":
    print("stdout leak {sentinels[4]}")
    print("not logged in {sentinels[3]}", file=sys.stderr)
    sys.exit(1)
if mode == "expired":
    print("token expired {sentinels[3]} {sentinels[4]}", file=sys.stderr)
    sys.exit(1)
print("stderr secret {sentinels[3]}", file=sys.stderr)
print({response()!r})
""",
        )
        project = workflow.begin(BRIEF, "codex", destination=self.root / "Secrets")
        observed = []

        with desktop_jobs.editing(project) as editor, api(project, editor) as call:
            paused = call("jobs/session")[1]["job"]
            for mode, req in (("signed_out", "s1"), ("expired", "s2"), ("ok", "s3")):
                mode_file.write_text(mode, encoding="utf-8")
                status, started = call(f"jobs/{paused}/resume", {"request": req})
                self.assertEqual(status, 202)
                paused = started["job"]
                observed.append(call(f"jobs/{paused}/events")[1])
                observed.append(json.dumps(call(f"jobs/{paused}")[1]).encode())
                observed.append(json.dumps(call("jobs/session")[1]).encode())
                if mode != "ok":
                    with patch.object(providers, "_open_terminal", return_value=True):
                        observed.append(json.dumps(call("jobs/provider/login", {})[1]).encode())
            summary = call("latest/summary")[1]
            observed.append(json.dumps(summary).encode())
            candidate = summary["candidate"]
            self.assertEqual(call("jobs/approve", {"candidate": candidate}), (200, {"candidate": candidate}))
            status, bundle = call("jobs/bundle", {"candidate": candidate})
            self.assertEqual(status, 200)
            status, offline = call("jobs/offline", {"candidate": candidate})
            self.assertEqual(status, 200)
            observed.append(offline)

        # Inspect every HTTP payload, every project file, every ZIP member and draft storage.
        for blob in observed:
            for secret in sentinels:
                self.assertNotIn(secret.encode(), blob)
        for path in project.rglob("*"):
            if path.is_file():
                data = path.read_bytes()
                for secret in sentinels:
                    self.assertNotIn(secret.encode(), data, path)
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            for member in archive.namelist():
                data = archive.read(member)
                for secret in sentinels:
                    self.assertNotIn(secret.encode(), data, member)
        drafts = self.home / ".mango/desktop/drafts"
        if drafts.exists():
            for path in drafts.rglob("*"):
                if path.is_file():
                    data = path.read_bytes()
                    for secret in sentinels:
                        self.assertNotIn(secret.encode(), data, path)


class DesktopCreateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.enterContext(patch("mango.desktop_jobs.Path.home", return_value=self.home))
        self.installed = self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        self.generate = self.enterContext(patch.object(workflow.providers, "generate", return_value=response(75)))

    def test_cancellation_and_missing_provider_leave_destination_unwritten(self):
        dest = self.root / "CancelledRobot"
        self.installed.return_value = []
        with desktop_jobs.creating(dest) as creator, api(dest, creator) as call:
            session = call("jobs/session")[1]
            self.assertIsNone(session["job"])
            self.assertFalse(session["example"])
            self.assertFalse(session["account"]["available"])
            # Saving a draft and attempting submit while missing never creates dest.
            self.assertEqual(call("jobs/draft", {"previous": "", "text": BRIEF})[0], 202)
            self.assertEqual(call("jobs", {"request": "blocked", "prompt": BRIEF}), (409, {"reason": "provider"}))
            self.assertEqual(call("jobs/example", {})[0], 409)
            self.assertFalse(dest.exists())
        self.assertFalse(dest.exists())
        self.generate.assert_not_awaited()

    def test_create_project_reopens_identically_in_cli_and_supports_revision_and_export(self):
        dest = self.root / "DesktopCreated"
        self.generate.side_effect = [response(75), response(68)]
        with desktop_jobs.creating(dest) as creator, api(dest, creator) as call:
            created_events = []
            creator.on_created = lambda: created_events.append(True)
            self.assertFalse(dest.exists())
            status, created = call("jobs", {"request": "create-1", "prompt": BRIEF})
            self.assertEqual(status, 202)
            self.assertTrue(dest.is_dir())
            # Idempotent retry returns the same job without failing with "exists".
            self.assertEqual(call("jobs", {"request": "create-1", "prompt": BRIEF}), (202, created))
            call(f"jobs/{created['job']}/events")
            self.assertEqual(call("jobs/" + created["job"])[1]["state"], "completed")
            first = call("latest/summary")[1]
            self.assertEqual(first["candidate"][:4], "001-")
            # Follow-up revision, approval and verified ZIP export work in the same session.
            status, revised = call("jobs", {"request": "rev-1", "base": first["candidate"], "prompt": "Make it 68 mm"})
            self.assertEqual(status, 202)
            self.assertEqual(created_events, [True])
            call(f"jobs/{revised['job']}/events")
            second = call("latest/summary")[1]
            candidate = second["candidate"]
            self.assertEqual(candidate[:4], "002-")
            self.assertEqual(call("jobs/approve", {"candidate": candidate}), (200, {"candidate": candidate}))
            status, bundle = call("jobs/bundle", {"candidate": candidate})
            self.assertEqual(status, 200)
            manifest = json.loads(call("002/manifest.json")[1])

        # Reopen the desktop-created project in the CLI and verify identical evidence.
        cli_snap = runner.snapshot(dest)
        self.assertEqual((cli_snap.status, cli_snap.candidate, cli_snap.run.name), ("approved", candidate, "002"))
        self.assertEqual(cli_snap.archive.read_bytes(), bundle)
        self.assertEqual(store.read_object(cli_snap.run / "manifest.json"), manifest)
        self.assertEqual(cli_snap.checks, second["checks"])
        self.assertEqual(store.session(dest)["turns"], [BRIEF, "Make it 68 mm"])
        self.assertEqual(self.generate.await_count, 2)

    def test_two_windows_cannot_claim_the_same_destination_folder(self):
        dest = self.root / "ContestedFolder"
        barrier = threading.Barrier(2)
        results = {}

        with (
            desktop_jobs.creating(dest) as first,
            api(dest, first) as call_one,
            desktop_jobs.creating(dest) as second,
            api(dest, second) as call_two,
        ):
            self.assertFalse(dest.exists())
            owners = []
            first.on_created = lambda: owners.append("win1")
            second.on_created = lambda: owners.append("win2")

            def submit(label, call, prompt):
                barrier.wait(timeout=5)
                results[label] = call("jobs", {"request": label, "prompt": prompt})

            t1 = threading.Thread(target=submit, args=("win1", call_one, BRIEF))
            t2 = threading.Thread(target=submit, args=("win2", call_two, BRIEF + " variant"))
            t1.start()
            t2.start()
            t1.join(timeout=30)
            t2.join(timeout=30)

            statuses = sorted([results["win1"][0], results["win2"][0]])
            self.assertEqual(statuses, [202, 409])
            self.assertEqual(owners, ["win1" if results["win1"][0] == 202 else "win2"])
            winner_call, loser_call = (call_one, call_two) if results["win1"][0] == 202 else (call_two, call_one)
            winner_job = (results["win1"][1] if results["win1"][0] == 202 else results["win2"][1])["job"]
            loser_body = results["win2"][1] if results["win1"][0] == 202 else results["win1"][1]
            self.assertEqual(loser_body, {"reason": "exists"})

            # Loser window never adopts the winner's project and cannot submit into it.
            loser_session = loser_call("jobs/session")[1]
            self.assertIsNone(loser_session["job"])
            self.assertEqual(loser_session["turns"], [])
            self.assertEqual(
                loser_call("jobs", {"request": "retry-loser", "prompt": BRIEF}),
                (409, {"reason": "exists"}),
            )

            winner_call(f"jobs/{winner_job}/events")
            self.assertEqual(winner_call("jobs/" + winner_job)[1]["state"], "completed")
            self.assertEqual(runner.snapshot(dest).run.name, "001")
            self.generate.assert_awaited_once()

    def test_deep_unicode_project_path_creates_approves_and_matches_cli(self):
        nested = self.root / "Mángo Rélease" / ("nested-folder-" + "a" * 40) / ("project-space-" + "b" * 40)
        nested.mkdir(parents=True)
        dest = nested / "Róbot Prøtotype 01"
        with desktop_jobs.creating(dest) as creator, api(dest, creator) as call:
            status, created = call("jobs", {"request": "deep-1", "prompt": BRIEF})
            self.assertEqual(status, 202)
            call(f"jobs/{created['job']}/events")
            candidate = call("latest/summary")[1]["candidate"]
            self.assertEqual(call("jobs/approve", {"candidate": candidate}), (200, {"candidate": candidate}))
            status, bundle = call("jobs/bundle", {"candidate": candidate})
            self.assertEqual(status, 200)
        snap = runner.snapshot(dest)
        self.assertEqual((snap.status, snap.candidate), ("approved", candidate))
        self.assertEqual(snap.archive.read_bytes(), bundle)
