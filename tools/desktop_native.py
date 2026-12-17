"""Exercise native pickers in a packaged Mango window, then audit the saved files.

    python tools/desktop_native.py APP_OR_INSTALLER RELEASE_WORKDIR

The operator uses the real native dialogs. Only independently checked results
are recorded in the report. This check never submits a prompt. It reuses an
approved local fixture from the matching desktop release verification.
"""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import build_desktop, desktop_release as release, desktop_trust as trust, smoke


def check_exports(folder, expected):
    """Reject incomplete saves, leftover partials and unexpected replacements."""
    actual = {path.name: path for path in folder.iterdir()}
    for name, digest in expected.items():
        path = actual.pop(name, None)
        if path is None or path.is_symlink() or not path.is_file():
            raise release.ReleaseError(f"Missing regular export {name}")
        if smoke.sha256(path) != digest:
            raise release.ReleaseError(f"Export differs from approved run: {name}")
    if actual:
        raise release.ReleaseError("Unexpected files or unfinished transfers in the export folder")


@contextmanager
def edit_service(bundle, project, env, system):
    """Open a fresh packaged service and stop it even if an assertion fails."""
    child, url = release._spawn_desktop_service(
        bundle, {"mode": "edit", "project": str(project)}, env, system=system
    )
    try:
        def request(route, *, expected=200, **kwargs):
            status, data = release._http_call(url, route, **kwargs)
            if status != expected:
                raise release.ReleaseError(f"Could not verify {route} (HTTP {status})")
            return data
        yield request
    finally:
        release._stop_service(child)


def read_approved_files(request, project, token):
    summary = request("latest/summary")
    candidate = summary["candidate"]
    if not isinstance(candidate, str) or not candidate.startswith("001-") or summary["decision"]["state"] != "approved":
        raise release.ReleaseError("Expected an approved first run")
    files = {"assembly.step": request("001/assembly.step")}
    for name, operation in (("v001.zip", "bundle"), ("v001.html", "offline")):
        files[name] = request(f"jobs/{operation}", body={"candidate": candidate}, token=token)
    if any(not content for content in files.values()):
        raise release.ReleaseError("Empty source artifact")
    if any((project / name).exists() for name in files):
        raise release.ReleaseError("An export was written into the project")
    return candidate, {name: hashlib.sha256(content).hexdigest() for name, content in files.items()}


def approved_files(bundle, project, env, system):
    """Reopen in a new service. Reverify approval before comparing the three files."""
    with edit_service(bundle, project, env, system) as request:
        return read_approved_files(request, project, request("jobs/session")["token"])


def project_digest(project):
    hashes = build_desktop.bundle_inventory(project)["file_hashes"]
    # Opening a project refreshes the process id. Keep the lock's presence in the inventory.
    if ".mango/lock" in hashes:
        hashes[".mango/lock"] = "pid"
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def copy_fixture(lifecycle, manifest, project):
    report = json.loads((lifecycle / "desktop-release-report.json").read_text(encoding="utf-8"))
    if (report["format_version"] != release.REPORT_FORMAT
            or report["outcome"] != "pass" or report["project_parity"]["matched"] is not True
            or report.get("installer") != manifest.get("installer")
            or report.get("version") != manifest.get("version")
            or any(report.get("host", {}).get(key) != manifest.get("platform", {}).get(key)
                   for key in ("system", "machine"))
            or report["bundle"]["manifest_sha256"] != manifest["bundle"]["manifest_sha256"]
            or report["wheel"]["sha256"] != manifest["wheel"]["sha256"]):
        raise release.ReleaseError("Use the successful release check for this exact build")
    source = release.fixture_project(lifecycle)
    linked = build_desktop.installers.is_link
    if linked(source) or any(linked(path) for path in source.rglob("*")):
        raise release.ReleaseError("Expected a local fixture without links")
    shutil.copytree(source, project)
    parity = report["project_parity"]
    if (smoke.sha256(project / "releases/v001.zip") != parity["archive_sha256"]
            or smoke.sha256(project / "runs/001/manifest.json") != parity["manifest_sha256"]):
        raise release.ReleaseError("The release fixture changed")
    return parity["candidate"]


def run(bundle, lifecycle, work, *, policy=None, offline=True):
    manifest = json.loads(bundle.with_name(bundle.name + ".release.json").read_text(encoding="utf-8"))
    with release.verified_installation(bundle, manifest, policy=policy, offline=offline) as (installed, evidence):
        report = _run_window(installed, manifest, lifecycle, work)
        report["signing"] = evidence
        return report


def _run_window(bundle, manifest, lifecycle, work):
    system = platform.system()
    spec = build_desktop.platform_spec(system)
    binary = bundle / spec["binary_rel"]

    home, bin_dir, exports = (work / name for name in ("home", "bin", "exports"))
    for folder in (home, bin_dir, exports):
        folder.mkdir(mode=0o700)
    project = work / "Robot"
    expected = copy_fixture(lifecycle, manifest, project)
    (exports / "v001.zip").write_bytes(b"Replace this disposable file")
    python = build_desktop.runtime_python(bundle / spec["runtime_rel"], system=system)
    env = release.fixture_environment(home, bin_dir, python, interactive=True)
    if system == "Linux":
        for key in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XAUTHORITY"):
            if key in os.environ:
                env[key] = os.environ[key]

    candidate, digests = approved_files(bundle, project, env, system)
    if candidate != expected:
        raise release.ReleaseError("The approved candidate changed")
    print(f"""Native desktop check
1. Cancel New design once, then choose {work / 'new-robot'}
2. Check for Set up in the empty composer. Do not submit a prompt.
3. Cancel Edit Project once, then use it to open {project}
4. In Files, cancel a ZIP save and try saving into the project.
5. Save the ZIP, offline review and STEP in {exports}
   Keep the suggested filenames and replace the disposable ZIP. Quit Mango.""", flush=True)
    subprocess.run([str(binary)], cwd=work, env=env, check=True)
    if (work / "new-robot").exists():
        raise release.ReleaseError("The empty composer reserved a project folder")
    check_exports(exports, digests)
    if approved_files(bundle, project, env, system) != (candidate, digests):
        raise release.ReleaseError("The approved run changed during export")
    if release.verify_bundle(bundle, manifest):
        raise release.ReleaseError("Bundle changed during the native check")
    return {
        "format_version": 1,
        "system": system,
        "machine": platform.machine(),
        "version": manifest["version"],
        "bundle_sha256": manifest["bundle"]["manifest_sha256"],
        "installer_sha256": (manifest.get("installer") or {}).get("sha256"),
        "wheel_sha256": manifest["wheel"]["sha256"],
        "candidate": candidate,
        "verified_exports": digests,
        "source": "approved release fixture",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("lifecycle", type=Path)
    parser.add_argument("--trust", type=Path, help="require the operator's trusted publisher policy")
    parser.add_argument("--offline", action="store_true", help="disable online trust assessment")
    args = parser.parse_args()
    work = Path(tempfile.mkdtemp(prefix="mango-native-")).resolve()
    try:
        report = run(args.bundle.absolute(), args.lifecycle.resolve(strict=True), work,
                     policy=trust.load_policy(args.trust), offline=args.offline or not args.trust)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, release.ReleaseError) as exc:
        parser.exit(1, f"Native check failed. {exc}\nWorkspace: {work}\n")
    path = work / "native-exports.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {report['candidate']} and all three exports. Report saved at {path}")


if __name__ == "__main__":
    main()
