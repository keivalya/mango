"""Verify a desktop install, launcher exports and removal under a disposable OS login.

Run disconnected with loopback enabled. The operator controls system installation and
removal. Use --rehearse for an automated private test that cannot qualify a release.
"""

import argparse
import configparser
import json
import platform
import plistlib
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import build_desktop as build, desktop_native as native, desktop_qualification as audit
from tools import desktop_registration as registration, desktop_release as release

INSTALL = {
    "Darwin": "Copy the verified app to /Applications.",
    "Linux": "Install the verified .deb with dpkg on the disposable machine.",
    "Windows": "Run the installer interactively and keep the default folder.",
}
REMOVE = {
    "Darwin": "Move the test app out of /Applications.",
    "Linux": "Purge the test mango-desktop package with dpkg.",
    "Windows": "Remove Mango through Installed Apps.",
}


def _inputs(artifact, lifecycle, system):
    if build.installers.is_link(artifact):
        raise ValueError("Use the original local artifact")
    manifest = json.loads(artifact.with_name(artifact.name + ".release.json").read_text(encoding="utf-8"))
    report = json.loads((lifecycle / "desktop-release-report.json").read_text(encoding="utf-8"))
    if (not isinstance(manifest, dict) or manifest.get("product") != "Mango"
            or manifest.get("format_version") != build.MANIFEST_FORMAT
            or not isinstance(report, dict) or not isinstance(report.get("host"), dict)):
        raise ValueError("Expected a Mango build and its lifecycle report")
    for host in (manifest.get("platform"), report["host"]):
        if not isinstance(host, dict) or host.get("system") != system or host.get("machine") != platform.machine():
            raise ValueError("Run on the same native operating system and architecture as the build")
    if (list(audit.lifecycle_problems(system, report))
            or report.get("installation") != build.installers.installation_record(system, report.get("version"))
            or not isinstance(manifest.get("bundle"), dict)
            or not isinstance(manifest["bundle"].get("file_hashes"), dict)):
        raise ValueError("Use a complete, passing lifecycle workspace")
    # An offline inspection of an unsigned build may differ from the fresh lifecycle check.
    signing = report.get("signing")
    if not isinstance(signing, dict) or not isinstance(manifest.get("signing"), dict):
        raise ValueError("Expected desktop signing metadata")
    signed = "signed" in (signing.get("status"), manifest["signing"].get("status"))
    if (audit.build_identity({**manifest, "signing": signing}) != audit.build_identity(report)
            or (signed and manifest["signing"] != signing)):
        raise ValueError("Lifecycle workspace belongs to a different desktop build")
    if system == "Darwin":
        if artifact.name != "Mango.app" or release.verify_bundle(artifact, manifest):
            raise ValueError("Mac application differs from the verified build")
    elif build.installer_record(artifact) != report["installer"]:
        raise ValueError("Installer differs from the verified build")
    return manifest, report


@contextmanager
def _installed(artifact, manifest, work, rehearse):
    system = manifest["platform"]["system"]
    if rehearse:
        # Keep even the rehearsal app separate from the build and the active user installation.
        with release.verified_installation(artifact, manifest, offline=True) as (source, _):
            apps = work / "Applications"
            release.install_bundle(source, manifest, apps)
            root = apps / manifest["bundle"]["name"]
            if system == "Darwin":
                registration.Installation(system, root).check(manifest)
            yield root
            if release.verify_bundle(root, manifest):
                raise ValueError("Private installation changed during rehearsal")
            release.uninstall_bundle(apps)
            if any(apps.iterdir()):
                raise ValueError("Private installation left files behind")
        return

    installed = registration.clean_account(system)
    input(f"{INSTALL[system]}\n{artifact}\nPress Enter after installation. ")
    installed.check(manifest)
    yield installed.root
    installed.check(manifest)
    input(f"{REMOVE[system]}\nPress Enter after removal. ")
    installed.absent()


def _check_service(root, system, work, project, parity):
    home, tools = work / "home", work / "bin"
    home.mkdir()
    tools.mkdir()
    runtime = root / build.platform_spec(system)["runtime_rel"]
    env = release.fixture_environment(home, tools, build.runtime_python(runtime, system=system), interactive=True)
    candidate, files = native.approved_files(root, project, env, system)
    expected = {name: parity.get(field) for name, field in audit.EXPORTS.items()}
    if candidate != parity["candidate"] or files != expected:
        raise ValueError("Installed service did not reproduce the approved exports")
    return files


def verify(artifact, lifecycle, work, *, rehearse=False):
    system = platform.system()
    manifest, report = _inputs(artifact, lifecycle, system)
    project, exports = work / "Mángo Robot", work / "Exports"
    exports.mkdir()
    source = release.fixture_project(lifecycle)
    original = native.project_digest(source)
    candidate = native.copy_fixture(lifecycle, manifest, project)
    if native.project_digest(project) != original:
        raise ValueError("Disposable project differs from the original")
    with _installed(artifact, manifest, work, rehearse) as root:
        build.check_installation(root, system, manifest["version"])
        files = _check_service(root, system, work, project, report["project_parity"])
        if not rehearse:
            input(f"""Open Mango from its installed launcher. Choose Edit Project and open
{project}
Save ZIP, offline review and STEP with their suggested names in
{exports}
Quit Mango and press Enter. """)
            native.check_exports(exports, files)
        if native.project_digest(project) != original:
            raise ValueError("Installed app changed the approved project")
    after = native.project_digest(project)
    if after != original or native.project_digest(source) != original:
        raise ValueError("Project changed during removal")
    if not rehearse:
        native.check_exports(exports, files)
    return {
        "format_version": audit.REPORT_FORMAT, "outcome": "pass", "system": system, "machine": platform.machine(),
        "scope": "private-prefix" if rehearse else "os-account",
        "registration": None if rehearse else build.installers.ACCOUNT_METHODS[system],
        "steps": (["private_install", "service_exports", "private_removal"] if rehearse
                  else ["absent", "installed", "launcher_exports", "removed"]),
        "version": manifest["version"], "lifecycle_sha256": audit.lifecycle_digest(report),
        "bundle_sha256": manifest["bundle"]["manifest_sha256"], "candidate": candidate,
        "verified_exports": files, "project_sha256": original, "after_removal_sha256": after,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("lifecycle", type=Path, help="matching verify workspace with its approved project")
    parser.add_argument("--offline", action="store_true", required=True, help="confirm the host is disconnected")
    parser.add_argument("--rehearse", action="store_true", help="automated private rehearsal, no OS registration")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.report.exists() or args.report.is_symlink() or not args.report.parent.is_dir():
            parser.error("Choose a new report file in an existing directory")
        for source in (args.artifact, args.lifecycle):
            if args.report.resolve().is_relative_to(source.resolve()):
                parser.error("Store the report outside the build and lifecycle workspace")
        with tempfile.TemporaryDirectory(prefix="mango-account-") as folder:
            report = verify(args.artifact.absolute(), args.lifecycle.resolve(strict=True), Path(folder).resolve(),
                            rehearse=args.rehearse)
        with args.report.open("x", encoding="utf-8") as out:
            json.dump(report, out, indent=2)
            out.write("\n")
    except (OSError, EOFError, subprocess.SubprocessError, TypeError, KeyError, ValueError,
            configparser.Error, plistlib.InvalidFileException, release.ReleaseError) as exc:
        parser.exit(1, f"Installation check failed. {exc}\n")
    print(f"PASS  ·  {report['scope']}  ·  {args.report}")


if __name__ == "__main__":
    main()
