"""Offline packaging tests. Simulated tools here never count as native release evidence."""

import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tools import build_desktop as build, desktop_installers as installers, desktop_release as release
from tools import desktop_signing, desktop_trust


class DesktopInstallerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="Mango packages "))).resolve()

    def test_discovery_requires_exactly_one_nonempty_installer(self):
        for system, suffix in (("Linux", ".deb"), ("Windows", "-setup.exe")):
            folder = self.root / system
            folder.mkdir()
            (folder / "other.exe").write_bytes(b"not a setup")
            path = folder / ("Mango" + suffix)
            for operation in (lambda: None, path.touch):
                operation()
                with self.assertRaisesRegex(ValueError, "exactly one"):
                    installers.artifact(folder, system)
            path.write_bytes(b"package")
            self.assertEqual(installers.artifact(folder, system), path)
            (folder / ("stale" + suffix)).write_bytes(b"old")
            with self.assertRaisesRegex(ValueError, "exactly one"):
                installers.artifact(folder, system)

    def test_missing_local_tool_or_wrong_host_stops_before_cargo(self):
        with patch("platform.system", return_value="Linux"), patch("shutil.which", return_value=None), \
                patch("subprocess.run") as execute:
            for system, reason in (("Linux", "dpkg-deb"), ("Windows", "target operating system")):
                with self.assertRaisesRegex(ValueError, reason):
                    installers.package(self.root, self.root, self.root, "0.3.0", system)
            execute.assert_not_called()

    def test_missing_host_python_or_wrong_version_fails_before_runtime_probe(self):
        for system in release.SYSTEMS:
            spec = build.platform_spec(system)
            root = self.root / system
            binary = root / spec["binary_rel"]
            python = root / spec["runtime_rel"] / spec["python_rel"]
            with patch("subprocess.run") as execute, patch.object(build, "check_runtime") as runtime:
                for path in (binary, python):
                    with self.assertRaisesRegex(ValueError, "Missing local executable"):
                        build.check_installation(root, system, "0.3.0")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
                execute.assert_not_called()
                execute.return_value.stdout = "mango-desktop 0.3.1"
                with self.assertRaisesRegex(ValueError, "version mismatch"):
                    build.check_installation(root, system, "0.3.0")
                runtime.assert_not_called()
                execute.return_value.stdout = "mango-desktop 0.3.0\n"
                build.check_installation(root, system, "0.3.0")
                runtime.assert_called_once_with(root / spec["runtime_rel"], system=system, load_cad=True,
                                                expected_version="0.3.0")

    def test_debian_package_and_private_extraction(self):
        self._round_trip("Linux")

    def test_nsis_per_user_install_and_uninstall(self):
        self._round_trip("Windows")

    def test_windows_signs_before_packaging_then_rechecks_both_installs(self):
        pin = "A" * 40
        signer = desktop_signing.Signer({"Windows": pin}, pin, timestamp="https://example.invalid")

        def sign(path, _signer):
            path.write_bytes(path.read_bytes() + b" signed")

        def verify(path, expected):
            self.assertEqual(expected, pin)
            self.assertTrue(path.read_bytes().endswith(b" signed"))

        with (patch.object(desktop_signing, "sign_windows", side_effect=sign),
              patch.object(desktop_trust, "verify_authenticode", side_effect=verify) as check):
            self._round_trip("Windows", signer=signer)
            names = [call.args[0].name for call in check.call_args_list]
            setup = "Mango_0.3.0_amd64-setup.exe"
            self.assertEqual(names, [setup, "mango-desktop.exe", "Uninstall.exe"] * 2 + [setup])

    def _round_trip(self, system, signer=None):
        desktop = self.root / "desktop"
        spec = build.platform_spec(system)
        stage = desktop / "target/stage"
        payload = stage / "Mango"
        runtime = stage / "runtime"
        wheel = self.root / "mango_robotics-0.3.0-py3-none-any.whl"
        package = "Lib/site-packages" if system == "Windows" else "lib/python3.12/site-packages"
        files = {
            desktop / "target/release" / Path(spec["binary_rel"]).name: b"host",
            desktop / "icons/icon.ico": b"icon", desktop / "icons/icon.png": b"icon",
            desktop / "installer.nsi": b"script",
            runtime / spec["python_rel"]: b"interpreter",
            runtime / package / "mango/__init__.py": b"application",
        }
        for path, data in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        with zipfile.ZipFile(wheel, "w") as archive:
            archive.writestr("mango/__init__.py", b"application")

        installations = []
        uninstalled = []

        def run(command, **kwargs):
            self.assertTrue(kwargs["check"])
            if isinstance(command, str):
                self.assertEqual(system, "Windows")
                root = Path(kwargs["cwd"]) / "Mango"
                if command.endswith(f" /S /D={root}"):
                    shutil.copytree(payload, root)
                    (root / "Uninstall.exe").write_bytes(b"remove signed" if signer else b"remove")
                    installations.append(root)
                else:
                    self.assertTrue(command.endswith(f" /S _?={root}"))
                    self.assertEqual(kwargs["executable"], root / "Uninstall.exe")
                    uninstalled.append(root)
                    shutil.rmtree(root)
            elif command[0] == "cargo":
                self.assertIn("--offline", command)
                self.assertIn("--locked", command)
                self.assertEqual(kwargs["env"]["CARGO_NET_OFFLINE"], "true")
            elif command[0] == "makensis":
                self.assertIn("/DOUTPUT=Mango_0.3.0_amd64-setup.exe", command)
                if signer:
                    self.assertIn("/DCERTIFICATE=" + signer.identity, command)
                    self.assertIn("/DTIMESTAMP_URL=" + signer.timestamp, command)
                    self.assertEqual((payload / spec["binary_rel"]).read_bytes(), b"host signed")
                script = (stage / "remove.nsh").read_text(encoding="utf-8-sig")
                self.assertIn(r'Delete "$INSTDIR\runtime\python.exe"', script)
                self.assertNotIn("RMDir /r", script)
                (stage / "Mango_0.3.0_amd64-setup.exe").write_bytes(b"NSIS")
            elif command[0] == "dpkg-deb" and "--build" in command:
                self.assertIn("--root-owner-group", command)
                self.assertIn("Architecture: amd64", (payload / "DEBIAN/control").read_text())
                self.assertTrue((payload / "usr/lib/Mango/runtime/bin/python3").is_file())
                self.assertTrue((payload / "usr/share/applications/mango-desktop.desktop").is_file())
                self.assertEqual(command[-1].name, "mango-desktop_0.3.0_amd64.deb")
                command[-1].write_bytes(b"deb")
            elif command[0] == "dpkg-deb" and command[1] == "--show":
                return subprocess.CompletedProcess(command, 0, stdout="mango-desktop_0.3.0_amd64.deb")
            elif command[0] == "dpkg-deb" and command[1] == "--extract":
                shutil.copytree(payload, command[-1])
                installations.append(command[-1])
            else:
                self.assertEqual(command[1:], ["--version"])
                return subprocess.CompletedProcess(command, 0, stdout="mango-desktop 0.3.0\n")

        with (patch("platform.system", return_value=system), patch("platform.machine", return_value="x86_64"),
              patch.object(build, "DESKTOP", desktop), patch.object(build, "source_revision", return_value={}),
              patch.object(installers, "_tool", side_effect=lambda name: name),
              patch.object(build, "check_runtime") as probe, patch("subprocess.run", side_effect=run)):
            artifact, manifest = build._native_build(stage, runtime, wheel, None, "0.3.0", system, signer=signer)
            options = {"policy": signer.policy, "offline": False} if signer else {}
            self.assertEqual(manifest["installer"], build.installer_record(artifact))
            self.assertNotEqual(manifest["installer"]["sha256"], manifest["bundle"]["manifest_sha256"])
            if signer:
                with self.assertRaisesRegex(release.ReleaseError, "independent"):
                    with release.verified_installation(artifact, manifest):
                        self.fail("trusted the installer's own publisher claim")
            with release.verified_installation(artifact, manifest, **options) as (actual, evidence):
                self.assertEqual(evidence["status"], "signed" if signer else "unsigned")
                self.assertEqual(evidence, manifest["signing"])
                self.assertEqual(actual, installations[-1])
                self.assertTrue((actual / spec["binary_rel"]).is_file())
            self.assertEqual(probe.call_count, 2)
            self.assertEqual(len(installations), 2)
            self.assertTrue(all(not path.exists() for path in installations))
            self.assertEqual(uninstalled, installations if system == "Windows" else [])

            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr("mango/__init__.py", b"other code")
            with self.assertRaisesRegex(ValueError, "release wheel"):
                build.check_wheel_payload(wheel, manifest["bundle"]["file_hashes"], system)
            (payload / spec["binary_rel"]).write_bytes(b"tampered")
            with self.assertRaisesRegex(release.ReleaseError, "changed files"):
                with release.verified_installation(artifact, manifest, **options):
                    self.fail("changed payload accepted")
            self.assertEqual(probe.call_count, 2)
            artifact.write_bytes(b"tampered")
            with self.assertRaisesRegex(release.ReleaseError, "SHA-256"):
                with release.verified_installation(artifact, manifest, **options):
                    self.fail("changed installer accepted")
            self.assertEqual(len(installations), 3)
            self.assertEqual(len(uninstalled), 2 if system == "Windows" else 0)

    def test_nsis_rejects_modified_uninstaller_and_residual_files(self):
        installer = self.root / "Mango-setup.exe"
        installer.write_bytes(b"fixture")

        def fake(command, *, cwd, **kwargs):
            root = Path(cwd) / "Mango"
            if " /D=" in command:
                root.mkdir()
                (root / "Uninstall.exe").write_bytes(b"original")

        with patch("platform.system", return_value="Windows"), patch("subprocess.run", side_effect=fake) as execute:
            with self.assertRaisesRegex(ValueError, "uninstaller changed"):
                with installers.installed(installer, "Windows") as root:
                    (root / "Uninstall.exe").write_bytes(b"changed")
            self.assertEqual(execute.call_count, 1)
            with self.assertRaisesRegex(ValueError, "left files"):
                with installers.installed(installer, "Windows") as root:
                    (root / "leftover").touch()
