"""Offline installation evidence. Native OS adapters use simulated registries on other hosts."""

import copy
import hashlib
import json
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_desktop_release import make_account, make_bundle, make_displays, make_native, make_report
from test_desktop_signing import POLICY, WHEEL, signed_reports
from tools import build_desktop as build, desktop_account as account, desktop_installers as installers
from tools import desktop_qualification as audit, desktop_registration as registry, desktop_release as release


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def debian_package(self, *, executable="mango-desktop"):
        stage = self.root / "staging"
        tree = stage / "Mango"
        app = tree / "usr/lib/Mango/runtime/bin/python3"
        app.parent.mkdir(parents=True)
        app.write_bytes(b"python")
        binary = tree / registry.DEB_FILES[0]
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"host")
        source = self.root / "icons"
        source.mkdir()
        (source / "icon.png").write_bytes(b"image")
        with patch.object(installers, "_tool", return_value="dpkg-deb"), patch("subprocess.run"):
            installers._debian(stage, self.root, "0.3.0", "amd64")
        launcher = tree / registry.DEB_FILES[1]
        launcher.write_text(launcher.read_text().replace("Exec=mango-desktop", f"Exec={executable}"))
        manifest = {"version": "0.3.0", "platform": {"machine": "x86_64"}, "bundle": build.bundle_inventory(tree)}
        self.enterContext(patch("shutil.which", return_value=str(tree / registry.DEB_FILES[0])))
        self.status = self.enterContext(patch.object(registry, "_deb_status", return_value="install ok installed\t0.3.0\tamd64"))
        self.enterContext(patch.object(registry, "_dpkg", return_value="\n".join(
            "/" + name for name in manifest["bundle"]["file_hashes"])))
        return registry.Installation("Linux", tree), manifest

    def test_dpkg_owns_the_exact_files_version_and_architecture(self):
        install, manifest = self.debian_package()
        (install.root / "usr/bin/unrelated").write_bytes(b"another package")
        install.check(manifest)
        with self.assertRaisesRegex(ValueError, "remains"):
            install.absent()
        for status in (None, "install ok installed\t0.3.0\tarm64", "install ok unpacked\t0.3.0\tamd64"):
            with patch.object(registry, "_deb_status", return_value=status), self.assertRaisesRegex(ValueError, "dpkg"):
                install.check(manifest)
        with patch.object(registry, "_dpkg", return_value="/usr/bin/mango-desktop"), self.assertRaisesRegex(ValueError, "own"):
            install.check(manifest)
        (install.root / "usr/lib/Mango/unknown").touch()
        with self.assertRaisesRegex(ValueError, "unexpected files"):
            install.check(manifest)
        self.status.return_value = None
        with self.assertRaisesRegex(ValueError, "leftover"):
            install.absent()

    def test_launcher_must_open_the_packaged_binary(self):
        install, manifest = self.debian_package(executable="another-app")
        with self.assertRaisesRegex(ValueError, "launcher"):
            install.check(manifest)

    def test_query_errors_are_never_treated_as_an_empty_machine(self):
        with patch("subprocess.run") as query:
            query.return_value = subprocess.CompletedProcess([], 1, "", "no packages found matching mango-desktop")
            self.assertIsNone(registry._deb_status())
            self.assertEqual(query.call_args.args[0][0], "/usr/bin/dpkg-query")
            self.assertNotIn("DPKG_ROOT", query.call_args.kwargs["env"])
            query.return_value = subprocess.CompletedProcess([], 1, "", "database unavailable")
            with self.assertRaises(subprocess.CalledProcessError):
                registry._deb_status()

    def test_windows_registration_shortcut_and_cleanup_are_independent(self):
        root = self.root / "Local Programs/Mango"
        link = self.root / "Mango.lnk"
        install = registry.Installation("Windows", root, link)
        binary = root / "mango-desktop.exe"
        entry = {"DisplayName": "Mango", "DisplayVersion": "0.3.0", "DisplayIcon": str(binary),
                 "InstallLocation": str(root), "UninstallString": f'"{root / "Uninstall.exe"}"'}
        with (patch.object(registry, "_windows_entry", return_value=None) as current,
              patch.object(registry, "_shortcut_target", return_value=binary) as target):
            install.absent()
            root.mkdir(parents=True)
            binary.touch()
            (root / "Uninstall.exe").touch()
            link.touch()
            manifest = {"format_version": build.MANIFEST_FORMAT, "version": "0.3.0",
                        "bundle": build.bundle_inventory(root)}
            current.return_value = entry
            install.check(manifest)
            current.return_value = {**entry, "UninstallString": '"unrelated.exe"'}
            with self.assertRaisesRegex(ValueError, "Installed Apps"):
                install.check(manifest)
            current.return_value = entry
            target.return_value = self.root / "Elsewhere.exe"
            with self.assertRaisesRegex(ValueError, "shortcut"):
                install.check(manifest)
            shutil.rmtree(root)
            with self.assertRaisesRegex(ValueError, "registered"):
                install.absent()
            current.return_value = None
            with self.assertRaisesRegex(ValueError, "leftover"):
                install.absent()
            link.unlink()
            install.absent()

    def test_private_nsis_install_does_not_register_or_remove_the_real_application(self):
        script = (build.ROOT / "desktop/installer.nsi").read_text()
        self.assertIn(registry.WINDOWS_KEY, script)
        self.assertLess(script.index("IfSilent done"), script.index("WriteRegStr"))
        uninstall = script.split('Section "Uninstall"')[1]
        self.assertLess(uninstall.index('StrCmp $0 "$INSTDIR" 0 files'), uninstall.index("DeleteRegKey"))
        self.assertNotIn("RMDir /r", script)

    def test_a_profile_override_or_prior_state_cannot_be_a_clean_login(self):
        if not hasattr(registry.os, "geteuid"):
            self.skipTest("POSIX login check")
        with (patch("os.geteuid", return_value=1234), patch("os.getuid", return_value=1234),
              patch("pwd.getpwuid") as pwd, patch.object(Path, "home", return_value=self.root),
              patch.object(registry.Installation, "absent") as absent):
            pwd.return_value.pw_dir = str(self.root / "different")
            with self.assertRaisesRegex(ValueError, "override"):
                registry.clean_account("Darwin")
            pwd.return_value.pw_dir = str(self.root)
            with patch.dict("os.environ", {"XDG_CONFIG_HOME": str(self.root / "redirected")}):
                with self.assertRaisesRegex(ValueError, "override"):
                    registry.clean_account("Linux")
            (self.root / ".mango").mkdir()
            with self.assertRaisesRegex(ValueError, "fresh"):
                registry.clean_account("Darwin")
            absent.assert_not_called()


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("platform.system", return_value="Darwin"))
        self.enterContext(patch("platform.machine", return_value="arm64"))
        info = {"CFBundleIdentifier": registry.APP_ID, "CFBundleExecutable": "mango-desktop",
                "CFBundleShortVersionString": "0.3.0"}
        self.app, manifest = make_bundle(self.root, extra={"Contents/Info.plist": plistlib.dumps(info).decode()})
        self.app.with_name("Mango.app.release.json").write_text(json.dumps(manifest))
        self.workspace = self.root / "lifecycle"
        self.work = self.root / "private"
        self.work.mkdir()
        self.report = make_report("Darwin", manifest["wheel"]["sha256"])
        self.report.update(audit.build_identity(manifest))
        fixture = release.fixture_project(self.workspace)
        self.outputs = {"v001.zip": b"archive", "v001.html": b"viewer", "assembly.step": b"step"}
        for path, content in ((fixture / "releases/v001.zip", b"archive"), (fixture / "runs/001/manifest.json", b"run")):
            path.parent.mkdir(parents=True)
            path.write_bytes(content)
        digest = hashlib.sha256(b"run").hexdigest()
        self.parity = self.report["project_parity"]
        self.parity.update(candidate="001-" + digest[:12], manifest_sha256=digest)
        for name, field in audit.EXPORTS.items():
            self.parity[field] = hashlib.sha256(self.outputs[name]).hexdigest()
        (self.workspace / "desktop-release-report.json").write_text(json.dumps(self.report))
        install = registry.Installation("Darwin", self.root / "Applications/Mango.app")
        self.enterContext(patch.object(registry, "clean_account", return_value=install))
        self.enterContext(patch.object(build, "check_installation"))
        self.enterContext(patch.object(account.native, "approved_files",
                                      return_value=(self.parity["candidate"], make_native(self.report)["verified_exports"])))
        self.destination = install.root
        self.enterContext(patch("builtins.input", side_effect=self.operate))
        self.fault = None

    def operate(self, message):
        if "after installation" in message:
            shutil.copytree(self.app, self.destination)
        elif "Quit Mango" in message:
            for name, data in self.outputs.items():
                (self.work / "Exports" / name).write_bytes(data)
        elif "after removal" in message:
            if self.fault != "leftover":
                shutil.rmtree(self.destination)
            if self.fault == "mutation":
                (self.work / "Mángo Robot/plan.json").touch()
        else:
            self.fail(message)

    def test_guided_flow_binds_the_lifecycle_and_hides_private_paths(self):
        result = account.verify(self.app, self.workspace, self.work)
        self.assertEqual(list(audit._account("Darwin", self.report, result)), [])
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertFalse(self.destination.exists())

    def test_changed_launcher_export_is_rejected(self):
        self.outputs["v001.zip"] = b"wrong"
        with self.assertRaisesRegex(release.ReleaseError, "differs"):
            account.verify(self.app, self.workspace, self.work)

    def test_wrong_architecture_and_corrupt_artifacts_stop_before_install(self):
        with patch("platform.machine", return_value="x86_64"), self.assertRaisesRegex(ValueError, "architecture"):
            account.verify(self.app, self.workspace, self.work)
        (self.app / "Contents/Info.plist").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "differs"):
            account.verify(self.app, self.workspace, self.work)
        self.assertFalse(self.destination.exists())

    def test_uninstall_must_preserve_the_project(self):
        self.fault = "mutation"
        with self.assertRaisesRegex(ValueError, "removal"):
            account.verify(self.app, self.workspace, self.work)

    def test_stale_app_after_removal_is_rejected(self):
        self.fault = "leftover"
        with self.assertRaisesRegex(ValueError, "leftover"):
            account.verify(self.app, self.workspace, self.work)


class DistributionTests(unittest.TestCase):
    def test_development_rehearsals_and_unpaired_reports_cannot_qualify_distribution(self):
        reports = signed_reports()
        clean = list(map(make_account, reports))

        def qualify(accounts):
            return audit.qualify_desktop(reports, policy=POLICY, first_release=True, wheel_sha256=WHEEL,
                                         mac_displays=make_displays(reports[0]),
                                         native_reports=list(map(make_native, reports)), account_reports=accounts)

        self.assertTrue(qualify(clean)["distribution_ready"])
        for rows in ([], clean[:2], clean + clean[:1], [*clean[:2], None]):
            self.assertFalse(qualify(rows)["distribution_ready"])
        for key, value in (("scope", "private-prefix"), ("registration", "dpkg-deb"), ("version", "0.2.0"),
                           ("machine", "amd64"), ("steps", []), ("verified_exports", {}), ("lifecycle_sha256", "1" * 64),
                           ("after_removal_sha256", "6" * 64), ("format_version", True), ("outcome", "failed")):
            with self.subTest(key=key):
                changed = copy.deepcopy(clean)
                changed[1][key] = value
                result = qualify(changed)
                self.assertFalse(result["distribution_ready"])
                self.assertEqual(result["clean_accounts"]["Linux"], "failed")
