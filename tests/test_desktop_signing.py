"""Distribution checks use disposable local keys and simulated platform trust services."""

import argparse
import base64
import copy
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_desktop_release import make_account, make_displays, make_native, make_report
from tools import build_desktop as build, desktop_release as release, desktop_signing as sign
from tools import desktop_trust as trust, smoke

PUBLIC = base64.b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + b"x" * 32).decode()
POLICY = {"Darwin": "AB1234CDEF", "Linux": "ssh-ed25519 " + PUBLIC, "Windows": "A" * 40}
WHEEL = "a" * 64
MAC = {
    "bundle_id": "com.keivalya.mango", "authority": "Developer ID Application: Example (AB1234CDEF)",
    "hardened_runtime": True, "timestamped": True, "gatekeeper": "accepted", "notarized": True, "stapled": True,
}


def signed_reports():
    reports = []
    for system in release.SYSTEMS:
        report = make_report(system, WHEEL)
        report["update_probe"] = "sealed-copy"
        report["source_revision"] = {"commit": "a" * 40, "dirty": False}
        details = {
            "Darwin": MAC, "Linux": {"detached_sha256": "d" * 64, "authority": "Mango release key"},
            "Windows": {"authority": "Windows certificate store", "host_verified": True,
                        "uninstaller_verified": True, "timestamped": True},
        }
        report["signing"] = {
            "status": "signed", "identity": trust.publisher(system, POLICY), "method": trust.METHODS[system],
            "artifact_sha256": ("1" if system == "Darwin" else "2") * 64, **details[system],
        }
        reports.append(report)
    return reports


def result(stdout="", stderr="", code=0):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr=stderr)


class DesktopSigningTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="Mango signing "))).resolve()
        self.trust = self.root / "publishers.json"
        self.trust.write_text(json.dumps(POLICY), encoding="utf-8")

    def test_offline_rejects_online_work_before_any_tool_or_credential_access(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--offline", action="store_true")
        sign.add_options(parser)
        with patch("subprocess.run") as run:
            for system in ("Darwin", "Windows"):
                with self.assertRaisesRegex(ValueError, "Offline"):
                    trust.verify_artifact(self.root, system, WHEEL, POLICY, offline=True)
                for mode in ([], ["--offline", "--allow-online"]):
                    args = parser.parse_args(["--sign-with", str(self.trust), *mode])
                    with self.assertRaisesRegex(ValueError, "online"):
                        sign.options(args, system)
            local = sign.options(parser.parse_args(["--offline", "--ad-hoc"]), "Darwin")
            self.assertEqual(local.identity, "-")
            self.assertFalse(local.policy)
            run.assert_not_called()

    def test_ad_hoc_signing_visits_native_files_before_sealing_app(self):
        runtime = self.root / "Contents/Resources/runtime"
        runtime.mkdir(parents=True)
        plugin = runtime / "plugin.so"
        plugin.write_bytes(b"\xcf\xfa\xed\xfe" + b"example")
        source = runtime / "app.py"
        source.write_text("print(0)")
        with patch.object(trust, "run_tool") as run, patch.object(trust, "mac_signature", return_value={
            "status": "ad-hoc", "bundle_id": trust.APP_ID,
        }):
            sign.sign_mac(self.root, sign.Signer({}, "-"))
        calls = [call.args for call in run.call_args_list]
        self.assertEqual([row[-1] for row in calls], [plugin, plugin, self.root])
        self.assertIn("--timestamp=none", calls[0])
        self.assertIn("--verify", calls[1])
        self.assertTrue(all(row[0] == "codesign" and source not in row for row in calls))

    def test_distribution_options_select_only_explicit_certificate_and_profile(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--offline", action="store_true")
        sign.add_options(parser)
        args = ["--sign-with", str(self.trust), "--allow-online"]
        apple = sign.options(parser.parse_args([*args, "--apple-identity", "C" * 40,
                                                "--notary-profile", "mango-notary"]), "Darwin")
        self.assertEqual(apple.profile, "mango-notary")
        self.assertEqual(apple.identity, "C" * 40)
        for bad in ("http://example.invalid", "https://example.invalid/ & extra"):
            with self.assertRaises(ValueError):
                sign.options(parser.parse_args([*args, "--windows-timestamp", bad]), "Windows")
        url = "https://example.invalid/timestamp"
        windows = sign.options(parser.parse_args([*args, "--windows-timestamp", url]), "Windows")
        with patch.object(trust, "run_tool") as call:
            sign.sign_windows(self.root / "Mango.exe", windows)
            self.assertEqual(call.call_args.args, ("signtool", "sign", "/sha1", POLICY["Windows"],
                                                   "/fd", "SHA256", "/tr", url, "/td", "SHA256",
                                                   self.root / "Mango.exe"))

    def test_tool_failure_keeps_credentials_and_raw_diagnostics_private(self):
        for failure in (result(stderr="private diagnostic", code=1), subprocess.TimeoutExpired("private", 1)):
            with (patch("shutil.which", return_value="tool"), patch("subprocess.run", side_effect=[failure]),
                  self.assertRaises(ValueError) as caught):
                trust.run_tool("xcrun", "--keychain-profile", "private-profile")
            self.assertNotIn("private", str(caught.exception))

    def test_developer_identity_gatekeeper_and_stapling_are_independent(self):
        details = "\n".join([
            "Identifier=com.keivalya.mango", "TeamIdentifier=AB1234CDEF", "Timestamp=16 Dec 2026",
            "CodeDirectory v=20500 flags=0x10000(runtime)", "Authority=" + MAC["authority"],
        ])
        for source, valid in (("source=Notarized Developer ID", True), ("source=Not Notarized Developer ID", False)):
            commands = [result(), result(stderr=details), result(stderr=source), result()]
            with patch("shutil.which", side_effect=lambda name: name), patch("subprocess.run", side_effect=commands) as run:
                if valid:
                    proof = trust.verify_artifact(self.root, "Darwin", WHEEL, POLICY, offline=False)
                    self.assertTrue(proof["stapled"])
                    self.assertIn("validate", run.call_args.args[0])
                else:
                    with self.assertRaisesRegex(ValueError, "Gatekeeper"):
                        trust.verify_artifact(self.root, "Darwin", WHEEL, POLICY, offline=False)
                    self.assertEqual(run.call_count, 3)
        with patch("shutil.which", side_effect=lambda name: name), patch("subprocess.run", side_effect=[
            result(), result(stderr=details), result(stderr="source=Notarized Developer ID"), result(code=1)
        ]):
            with self.assertRaisesRegex(ValueError, "xcrun"):
                trust.verify_artifact(self.root, "Darwin", WHEEL, POLICY, offline=False)

    def test_notary_response_must_be_accepted_before_stapling(self):
        for response in ("bad JSON", "{}", '{"status":"Invalid","id":"rejected"}', '{"status":"In Progress"}'):
            with patch.object(trust, "run_tool", side_effect=[result(), result(response)]) as run:
                with self.assertRaises(ValueError):
                    sign.notarize(self.root, "private-profile")
                self.assertEqual(run.call_count, 2)
        with patch.object(trust, "run_tool", side_effect=[
            result(), result('{"status":"Accepted","id":"abc"}'), result(),
        ]) as run:
            sign.notarize(self.root, "private-profile")
            self.assertIn("--wait", run.call_args_list[1].args)
            self.assertEqual(run.call_args.args, ("xcrun", "stapler", "staple", self.root))

    def test_bad_windows_certificate_blocks_installer_before_it_runs(self):
        setup = self.root / "Mango_0.3.0_amd64-setup.exe"
        setup.write_bytes(b"fixture")
        manifest = {
            "format_version": 1, "version": "0.3.0", "product": "Mango",
            "platform": {"system": "Windows", "machine": "AMD64"},
            "bundle": {"kind": "windows-nsis", "name": "Mango"}, "installer": build.installer_record(setup),
        }
        with (patch("platform.system", return_value="Windows"), patch("platform.machine", return_value="AMD64"),
              patch.object(build.installers, "installed") as install,
              patch.object(trust, "run_tool", side_effect=[result(), result("B" * 40)]) as run):
            with self.assertRaisesRegex(ValueError, "certificate"):
                with release.verified_installation(setup, manifest, policy=POLICY, offline=False):
                    self.fail("Unexpected install")
            self.assertIn("/tw", run.call_args_list[0].args)
            self.assertEqual(run.call_args_list[0].args[-1], setup.resolve())
            install.assert_not_called()
        with patch.object(trust, "verify_authenticode") as verify:
            proof = {"identity": POLICY["Windows"]}
            trust.verify_installed_windows(self.root, proof)
            self.assertEqual([c.args[0].name for c in verify.call_args_list], ["mango-desktop.exe", "Uninstall.exe"])

    @unittest.skipUnless(shutil.which("ssh-keygen") and os.name == "posix", "needs OpenSSH signing support")
    def test_real_detached_signature_with_throwaway_keys_and_changed_bytes(self):
        package = self.root / "release.deb"
        package.write_bytes(b"local test payload")
        with patch.dict(os.environ, {"SSH_AUTH_SOCK": "", "SSH_ASKPASS_REQUIRE": "never"}):
            def generate(label):
                key = self.root / label
                trust.run_tool("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "fixture", "-f", key)
                return key, {"Linux": " ".join(key.with_suffix(".pub").read_text().split()[:2])}

            key, policy = generate("local")
            _, other = generate("other")
            sign.sign_linux(package, sign.Signer(policy, trust.publisher("Linux", policy), key=key))
            proof = trust.verify_artifact(package, "Linux", smoke.sha256(package), policy, offline=True)
            self.assertEqual(proof["detached_sha256"], smoke.sha256(trust.signature_path(package)))
            self.assertNotIn(str(key), json.dumps(proof))
            with self.assertRaises(ValueError):
                trust.verify_artifact(package, "Linux", smoke.sha256(package), other, offline=True)
            package.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                trust.verify_artifact(package, "Linux", smoke.sha256(package), policy, offline=True)
            trust.signature_path(package).unlink()
            with self.assertRaisesRegex(ValueError, "Missing"):
                trust.verify_artifact(package, "Linux", smoke.sha256(package), policy, offline=True)

    def test_signed_qualification_requires_pins_same_source_and_current_evidence(self):
        reports = signed_reports()

        def audit(rows, **kwargs):
            options = dict(require_signed=True, wheel_sha256=WHEEL, policy=POLICY, first_release=True,
                           mac_displays=make_displays(rows[0]),
                           native_reports=list(map(make_native, rows)), account_reports=list(map(make_account, rows)))
            return release.qualify_desktop(rows, **{**options, **kwargs})

        ready = audit(reports)
        self.assertEqual(ready["blockers"], [])
        self.assertTrue(ready["distribution_ready"])
        self.assertFalse(audit(reports, account_reports=[])["distribution_ready"])
        self.assertFalse(audit(reports, first_release=False)["distribution_ready"])
        self.assertEqual(set(ready["upgrades"].values()), {"first-release"})
        for update in ({"policy": None}, {"wheel_sha256": None}, {"policy": {**POLICY, "Windows": "B" * 40}}):
            self.assertFalse(audit(reports, **update)["distribution_ready"])
        developer = audit(reports, policy=None, require_signed=False)
        self.assertEqual(developer["status"], "ready")
        self.assertFalse(developer["distribution_ready"])
        for index, field, value in (
            (0, "stapled", False), (0, "timestamped", 1), (0, "gatekeeper", "skipped"),
            (0, "hardened_runtime", False), (0, "bundle_id", "other"), (0, "authority", "Developer ID"),
            (1, "detached_sha256", ""), (1, "artifact_sha256", "1" * 64),
            (2, "host_verified", False), (2, "uninstaller_verified", False), (2, "method", "other"),
        ):
            with self.subTest(field=field):
                changed = copy.deepcopy(reports)
                changed[index]["signing"][field] = value
                self.assertFalse(audit(changed)["distribution_ready"])
        native = copy.deepcopy(list(map(make_native, reports)))
        del native[0]["signing"]
        self.assertFalse(audit(reports, native_reports=native)["distribution_ready"])
        for change in ({"commit": "b" * 40}, {"dirty": True}):
            different = copy.deepcopy(reports)
            different[1]["source_revision"].update(change)
            self.assertFalse(audit(different)["distribution_ready"])
        reports[0]["update_probe"] = "marked-copy"
        self.assertFalse(audit(reports)["distribution_ready"])
