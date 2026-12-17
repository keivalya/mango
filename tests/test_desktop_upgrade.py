"""Two-version desktop continuity, including rejection of stale release evidence."""

import copy
import hashlib
import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from test_desktop_release import make_account, make_bundle, make_displays, make_native, make_report
from test_desktop_signing import POLICY, WHEEL, signed_reports
from tools import desktop_installers, desktop_qualification as audit, desktop_release as release
from tools import desktop_upgrade as upgrade, smoke


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("platform.system", return_value="Darwin"))
        self.enterContext(patch("platform.machine", return_value="arm64"))
        self.previous, self.old = make_bundle(self.root / "old", version="0.3.9")
        self.target, self.new = make_bundle(self.root / "new", version="0.3.10")
        for app, manifest in ((self.previous, self.old), (self.target, self.new)):
            app.with_name("Mango.app.release.json").write_text(json.dumps(manifest))
        self.workspace = self.root / "lifecycle"
        self.project = release.fixture_project(self.workspace)
        for name in ("runs/001/manifest.json", "releases/v001.zip", "runs/001/assembly.step", ".mango/lock"):
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)
        report = make_report("Darwin", self.old["wheel"]["sha256"])
        report.update(audit.build_identity(self.old))
        report["installation"] = desktop_installers.installation_record("Darwin", self.old["version"])
        self.parity = report["project_parity"]
        self.parity.update(manifest_sha256=digest("runs/001/manifest.json"), archive_sha256=digest("releases/v001.zip"),
                           step_sha256=digest("runs/001/assembly.step"))
        self.parity["candidate"] = "001-" + self.parity["manifest_sha256"][:12]
        (self.workspace / "desktop-release-report.json").write_text(json.dumps(report))
        self.health = self.enterContext(patch.object(release, "check_installed_copy"))
        self.enterContext(patch.object(release.build_desktop, "check_installation"))
        self.enterContext(patch.object(release.trust, "inspect_signing", return_value=self.old["signing"]))
        self.enterContext(patch.object(upgrade.native, "edit_service", self.service))
        self.visits = []
        self.fault = None

    @contextmanager
    def service(self, app, project, env, system):
        self.assertEqual(env["MANGO_PROVIDER"], "offline")
        self.assertNotEqual(project, self.project)
        self.visits.append((app / "Contents/MacOS/mango-desktop").read_text().strip())
        draft = Path(env["HOME"]) / ".mango/desktop/drafts/key/request.txt"
        (project / ".mango/lock").write_text(f"pid {len(self.visits)}")
        if len(self.visits) == 4:
            if self.fault == "draft":
                draft.unlink()
            if self.fault == "design":
                (project / "plan.json").write_text("{}")
            if self.fault == "archive":
                (project / "releases/v001.zip").write_bytes(b"changed")

        def request(route, **kwargs):
            if route == "jobs/session":
                return {"draft": draft.read_text(encoding="utf-8") if draft.exists() else "", "token": "private-token"}
            if route == "latest/summary":
                return {"candidate": self.parity["candidate"], "decision": {"state": "approved"}}
            if route == "jobs/draft":
                self.assertEqual(kwargs["expected"], 202)
                self.assertEqual(kwargs["body"]["previous"], draft.read_text(encoding="utf-8") if draft.exists() else "")
                draft.parent.mkdir(parents=True, exist_ok=True)
                draft.write_bytes(kwargs["body"]["text"].encode())
                return {}
            if route == "jobs/bundle":
                return (project / "releases/v001.zip").read_bytes()
            if route == "jobs/offline":
                return b"<html>Viewer</html>"
            if route == "001/assembly.step":
                return (project / "runs/001/assembly.step").read_bytes()
            self.fail(route)
        yield request
        if self.fault == "transient" and len(self.visits) == 5:
            draft.unlink()

    def verify(self):
        return upgrade.verify(self.previous, self.target, self.workspace)

    def test_actual_swaps_keep_both_drafts_and_original_files(self):
        original = smoke.sha256(self.project / ".mango/lock")
        report = self.verify()
        self.assertEqual(self.visits, ["binary-0.3.9", "binary-0.3.9", "binary-0.3.10", "binary-0.3.9", "binary-0.3.10"])
        self.assertEqual(original, smoke.sha256(self.project / ".mango/lock"))
        for private in (str(self.root), "private-token", "Keep the base"):
            self.assertNotIn(private, json.dumps(report))
        self.assertTrue(report["uninstall_preserved_data"])
        self.assertEqual([s["draft_sha256"] for s in report["steps"]],
                         [digest(upgrade.INITIAL)] * 2 + [digest(upgrade.EDITED)] * 3)

    def test_rollback_detects_lost_draft_project_mutation_and_changed_export(self):
        for fault, message in (("draft", "draft"), ("design", "Project files"), ("archive", "archive")):
            with self.subTest(fault=fault), self.assertRaisesRegex(release.ReleaseError, message):
                self.fault = fault
                self.visits.clear()
                self.verify()

    def test_unexpected_health_error_cannot_pass_as_injected_failure(self):
        self.health.side_effect = [None, release.ReleaseError("real startup problem")]
        with self.assertRaisesRegex(release.ReleaseError, "deliberate startup failure"):
            self.verify()
        self.assertEqual(len(self.visits), 1)

    def test_exit_must_persist_draft_and_failure_writes_no_report(self):
        self.fault = "transient"
        path = self.root / "report.json"
        with self.assertRaises(SystemExit) as error, patch("sys.stderr"):
            upgrade.main([str(self.previous), str(self.target), str(self.workspace), "--report", str(path), "--offline"])
        self.assertEqual(error.exception.code, 1)
        self.assertEqual(len(self.visits), 5)
        self.assertFalse(path.exists())

    def test_reject_incomplete_prior_lifecycle_before_opening(self):
        path = self.workspace / "desktop-release-report.json"
        report = json.loads(path.read_text())
        report["steps"].pop()
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(release.ReleaseError, "complete passing lifecycle"):
            self.verify()
        self.assertEqual(self.visits, [])

    def test_rejects_equal_older_invalid_and_tampered_builds_before_opening(self):
        for first, second in ((self.target, self.target), (self.target, self.previous)):
            with self.assertRaisesRegex(release.ReleaseError, "strictly newer"):
                upgrade.verify(first, second, self.workspace)
        for version in ("0.3", "0.03.11", "0.3.x", None):
            self.assertTrue(list(audit.upgrade_pair_problems("Darwin", "arm64", self.old, {**self.new, "version": version})))
        (self.target / "Contents/Info.plist").write_text("corrupt")
        with self.assertRaisesRegex(release.ReleaseError, "changed files"):
            self.verify()
        self.assertEqual(self.visits, [])


PREVIOUS_WHEEL = "9" * 64


def signed_upgrade(report):
    system = report["host"]["system"]
    target = audit.build_identity(report)
    old = copy.deepcopy(target)
    old.update(version="0.2.0", wheel={"name": "mango_robotics-0.2.0-py3-none-any.whl", "sha256": PREVIOUS_WHEEL},
               update_probe="sealed-copy", source_revision={"commit": "e" * 40, "dirty": False})
    old["bundle"]["manifest_sha256"] = "3" * 64
    if system != "Darwin":
        old["installer"].update(name=desktop_installers.installer_name(system, "0.2.0", "arm64"), sha256="4" * 64)
    old["signing"]["artifact_sha256"] = ("3" if system == "Darwin" else "4") * 64
    steps = ("baseline", "automatic_rollback", "upgrade", "manual_rollback", "reupgrade")
    return {
        "system": system, "machine": "arm64", "format_version": 1, "outcome": "pass",
        "previous": old, "target": target, "project_parity": report["project_parity"],
        "uninstall_preserved_data": True,
        "steps": [{"step": name, "version": "0.2.0" if index in (0, 1, 3) else "0.3.0",
                   "draft_sha256": digest(upgrade.INITIAL if index < 2 else upgrade.EDITED),
                   "project_sha256": "c" * 64} for index, name in enumerate(steps)],
    }


class UpgradeQualificationTests(unittest.TestCase):
    def setUp(self):
        self.reports = signed_reports()
        self.upgrades = list(map(signed_upgrade, self.reports))

    def qualify(self, **overrides):
        options = dict(policy=POLICY, wheel_sha256=WHEEL, native_reports=list(map(make_native, self.reports)),
                       account_reports=list(map(make_account, self.reports)),
                       mac_displays=make_displays(self.reports[0]),
                       upgrade_reports=self.upgrades, previous_wheel_sha256=PREVIOUS_WHEEL)
        return release.qualify_desktop(self.reports, **{**options, **overrides})

    def test_each_platform_requires_a_matching_version_pair(self):
        result = self.qualify()
        self.assertTrue(result["distribution_ready"], result["blockers"])
        self.assertEqual(set(result["upgrades"].values()), {"passed"})
        for options in ({"upgrade_reports": self.upgrades[1:]}, {"upgrade_reports": self.upgrades * 2},
                        {"previous_wheel_sha256": WHEEL}, {"first_release": True}, {"previous_wheel_sha256": None}):
            self.assertFalse(self.qualify(**options)["distribution_ready"])

    def test_rejects_incomplete_stale_and_inconsistent_evidence(self):
        for path, value in (
            (("machine",), "amd64"), (("uninstall_preserved_data",), 1), (("steps",), []),
            (("steps", 1, "step"), "upgrade"), (("steps", 2, "draft_sha256"), digest(upgrade.INITIAL)),
            (("steps", 3, "version"), "0.3.0"), (("steps", 4, "project_sha256"), "f" * 64),
            (("target", "bundle", "manifest_sha256"), "c" * 64), (("target", "signing"), None),
            (("previous", "installer", "sha256"), "2" * 64), (("previous", "signing", "identity"), "other"),
            (("previous", "source_revision", "commit"), "d" * 40), (("project_parity", "candidate"), "001-other"),
            (("previous",), []), (("target",), None), (("steps", 0), False),
        ):
            with self.subTest(path=path):
                reports = copy.deepcopy(self.upgrades)
                obj = reports[1]
                for key in path[:-1]:
                    obj = obj[key]
                obj[path[-1]] = value
                result = self.qualify(upgrade_reports=reports)
                self.assertFalse(result["distribution_ready"])
                self.assertEqual(result["upgrades"]["Linux"], "failed")
