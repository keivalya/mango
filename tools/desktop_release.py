#!/usr/bin/env python3
"""Verify per-platform desktop install, upgrade, failed-update rollback, uninstall and CLI parity.

    python tools/desktop_release.py verify BUNDLE MANIFEST WHEEL [--workdir DIR] [--report FILE]
    python tools/desktop_release.py qualify REPORT ... --native EXPORTS ... [--wheel WHEEL] [--require-signed]

Exercises the packaged desktop runtime in an isolated clean account directory with a local fixture
provider. Records OS version, architecture, signing status, bundle and wheel digests, and marks
untested platforms explicitly. Never touches the user's real HOME or existing projects.
"""

import argparse
import hashlib
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if __package__:
    from . import build_desktop, desktop_trust as trust, smoke
    from .desktop_qualification import REPORT_FORMAT, REQUIRED_STEPS, SYSTEMS, qualify_desktop
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import build_desktop
    import desktop_trust as trust
    import smoke
    from desktop_qualification import REPORT_FORMAT, REQUIRED_STEPS, SYSTEMS, qualify_desktop

RECEIPT = ".mango-install.json"

# Valid minimal fixture design used to exercise real local CAD without a provider account.
FIXTURE_BRIEF = "Make a robot base no more than 80 mm wide."
FIXTURE_REPLY = json.dumps({
    "plan": {
        "name": "Platform",
        "assumptions": ["Clean-account release verification fixture."],
        "interfaces": [],
        "requirements": [{"id": "R1", "text": "Keep the base no more than 80 mm wide."}],
        "parameters": {"width": 75},
        "parts": [
            {
                "id": "base",
                "name": "Base plate",
                "material": "PLA",
                "process": "FDM",
                "print_rotation_deg": [0, 0, 0],
            }
        ],
        "features": [{"id": "plate", "operation": "Extrude base", "depends_on": []}],
        "checks": [
            {"id": "base_width", "requirement": "R1", "kind": "size", "part": "base", "axis": "x", "max": 80}
        ],
    },
    "geometry": {"base": {"steps": [{"shape": "box", "size": ["$width", 55, 3]}]}},
    "guide": "# Platform\n\nClean-account desktop release verification fixture.\n",
})


class ReleaseError(RuntimeError):
    """A desktop install, update or rollback step failed."""


class UpdateRejected(ReleaseError):
    """An update bundle failed integrity checks before modifying the active install."""


def _write_json(path: Path, data: dict) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".mango-rel-")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(text.encode("utf-8"))
        temp.replace(path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _copy_bundle(source: Path, dest: Path) -> None:
    if source.is_dir():
        shutil.copytree(source, dest, symlinks=True)
    else:
        shutil.copy2(source, dest)


def _remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path)


def verify_bundle(bundle: Path, manifest: dict) -> list[str]:
    """Verify every file inside a desktop bundle against its release manifest."""
    if not isinstance(manifest, dict) or manifest.get("format_version") != build_desktop.MANIFEST_FORMAT:
        return ["unsupported desktop release manifest format"]
    expected = manifest.get("bundle")
    if not isinstance(expected, dict) or not isinstance(expected.get("file_hashes"), dict):
        return ["missing bundle file hashes in manifest"]
    try:
        actual = build_desktop.bundle_inventory(bundle)
    except (OSError, ValueError) as exc:
        return [str(exc)]
    return inventory_problems(actual, expected)


def inventory_problems(actual, expected):
    problems = []
    if actual["forbidden"]:
        problems.append(f"forbidden files in bundle: {', '.join(actual['forbidden'][:5])}")
    recorded = expected["file_hashes"]
    seen = actual["file_hashes"]
    missing = sorted(set(recorded) - set(seen))
    extra = sorted(set(seen) - set(recorded))
    changed = sorted(k for k in recorded.keys() & seen.keys() if recorded[k] != seen[k])
    if missing:
        problems.append(f"missing files: {', '.join(missing[:5])}")
    if extra:
        problems.append(f"unexpected files: {', '.join(extra[:5])}")
    if changed:
        problems.append(f"changed files: {', '.join(changed[:5])}")
    if actual["manifest_sha256"] != expected.get("manifest_sha256"):
        problems.append("bundle manifest digest mismatch")
    if any(actual[key] != expected.get(key) for key in ("files", "payload_bytes")):
        problems.append("bundle file count or size mismatch")
    return problems


@contextmanager
def verified_installation(artifact: Path, manifest: dict, *, policy=None, offline=True):
    """Check a trusted local release manifest before running its installer or app."""
    system = platform.system()
    spec = build_desktop.platform_spec(system)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("version"), str):
        raise ReleaseError("Invalid Mango release manifest")
    host = manifest.get("platform")
    payload = manifest.get("bundle")
    name = "Mango.app" if system == "Darwin" else "Mango"
    if (manifest.get("format_version") != build_desktop.MANIFEST_FORMAT or manifest.get("product") != "Mango"
            or not isinstance(payload, dict) or payload.get("name") != name or payload.get("kind") != spec["kind"]
            or not isinstance(host, dict) or host.get("system") != system or host.get("machine") != platform.machine()):
        raise ReleaseError("Expected a Mango release for this operating system and architecture")
    if build_desktop.installers.is_link(artifact):
        raise ReleaseError("Expected a local release artifact without links")
    artifact = artifact.resolve(strict=True)
    if system == "Darwin":
        if artifact.name != name or not artifact.is_dir() or manifest.get("installer") is not None:
            raise ReleaseError("Expected a macOS application bundle")
        digest = payload.get("manifest_sha256")
    else:
        arch = build_desktop.installers.architecture(host["machine"])
        expected = build_desktop.installers.installer_name(system, manifest["version"], arch)
        if artifact.name != expected or build_desktop.installer_record(artifact) != manifest.get("installer"):
            raise ReleaseError("Installer name, size or SHA-256 differs from the release manifest")
        digest = manifest["installer"]["sha256"]
    claimed = manifest.get("signing") or {}
    if not isinstance(claimed, dict):
        raise ReleaseError("Invalid signature metadata")
    if policy is not None:
        evidence = trust.verify_artifact(artifact, system, digest, policy, offline=offline)
    elif claimed.get("status") == "signed" and claimed.get("artifact_sha256"):
        raise ReleaseError("A distribution build needs an independent --trust policy")
    elif system == "Darwin" and claimed.get("method") == "ad-hoc":
        evidence = trust.mac_signature(artifact)
        if evidence["status"] != "ad-hoc":
            raise ReleaseError("Ad-hoc app seal did not verify")
        evidence["artifact_sha256"] = digest
    else:
        evidence = trust.inspect_signing(artifact, system=system, offline=offline)
    with build_desktop.installers.installed(artifact, system) as root:
        problems = verify_bundle(root, manifest)
        if problems:
            raise ReleaseError("Installed payload does not match the release manifest: " + "; ".join(problems))
        if policy is not None:
            if system == "Windows":
                trust.verify_installed_windows(root, evidence)
            if evidence != claimed:
                raise ReleaseError("Fresh signature evidence differs from the signed release manifest")
        build_desktop.check_installation(root, system, manifest["version"])
        yield root, evidence


def _summary(manifest: dict) -> dict:
    return {
        "version": manifest["version"],
        "bundle_name": manifest["bundle"]["name"],
        "manifest_sha256": manifest["bundle"]["manifest_sha256"],
        "wheel_sha256": manifest["wheel"]["sha256"],
        "signing": manifest.get("signing"),
    }


def install_bundle(source: Path, manifest: dict, install_dir: Path, *, check_installed=None) -> dict:
    """Install a verified desktop bundle into install_dir via staging and atomic rename."""
    problems = verify_bundle(source, manifest)
    if problems:
        raise ReleaseError("Cannot install unverified bundle: " + "; ".join(problems))
    if install_dir.is_symlink():
        raise ReleaseError("Refusing to install into a symlinked directory")
    install_dir.mkdir(parents=True, exist_ok=True)
    name = manifest["bundle"]["name"]
    target = install_dir / name
    if target.exists() or target.is_symlink():
        raise ReleaseError(f"{target} already exists; use upgrade_bundle instead")
    stage = install_dir / f".stage-{uuid4().hex[:12]}-{name}"
    try:
        _copy_bundle(source, stage)
        staged_problems = verify_bundle(stage, manifest)
        if staged_problems:
            raise ReleaseError("Staged bundle failed verification: " + "; ".join(staged_problems))
        if check_installed:
            check_installed(stage)
        stage.rename(target)
    except BaseException:
        _remove_path(stage)
        raise
    receipt = {
        "format_version": REPORT_FORMAT,
        "installed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "active": _summary(manifest),
        "active_manifest": manifest,
        "previous": None,
        "previous_manifest": None,
        "failed_updates": [],
    }
    _write_json(install_dir / RECEIPT, receipt)
    return {"status": "installed", "path": str(target), "active": receipt["active"]}


def upgrade_bundle(install_dir: Path, next_source: Path, next_manifest: dict, *, check_installed=None) -> dict:
    """Upgrade an installed desktop bundle with pre-swap verification and automatic rollback."""
    receipt_path = install_dir / RECEIPT
    if receipt_path.is_symlink() or not receipt_path.is_file():
        raise ReleaseError("No existing Mango desktop installation found")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    active_info = receipt["active"]
    active_manifest = receipt["active_manifest"]
    current_name = active_info["bundle_name"]
    next_name = next_manifest["bundle"]["name"]
    if next_name != current_name:
        raise UpdateRejected(f"Bundle name changed from {current_name} to {next_name}")
    target = install_dir / current_name
    if not target.exists():
        raise ReleaseError("Active bundle missing before upgrade")

    # Never touch the active install if the candidate update fails verification.
    problems = verify_bundle(next_source, next_manifest)
    if problems:
        raise UpdateRejected("Update rejected before swap: " + "; ".join(problems))

    tag = uuid4().hex[:12]
    stage = install_dir / f".stage-{tag}"
    backup_name = f".previous-{tag}-{current_name}"
    backup = install_dir / backup_name
    failed_copy = install_dir / f".failed-{tag}"
    try:
        _copy_bundle(next_source, stage)
        staged_problems = verify_bundle(stage, next_manifest)
        if staged_problems:
            raise UpdateRejected("Staged update failed verification: " + "; ".join(staged_problems))
    except BaseException:
        _remove_path(stage)
        raise

    # Atomic swap with automatic rollback if post-swap verification or startup probe fails.
    target.rename(backup)
    try:
        stage.rename(target)
        post_problems = verify_bundle(target, next_manifest)
        if post_problems:
            raise ReleaseError("Post-swap verification failed: " + "; ".join(post_problems))
        if check_installed:
            check_installed(target)
    except Exception as exc:
        if target.exists():
            target.rename(failed_copy)
        backup.rename(target)
        _remove_path(failed_copy)
        _remove_path(stage)
        restored_problems = verify_bundle(target, active_manifest)
        if restored_problems:
            raise ReleaseError("Rollback verification failed: " + "; ".join(restored_problems)) from exc
        receipt.setdefault("failed_updates", []).append({
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "candidate_manifest_sha256": next_manifest["bundle"]["manifest_sha256"],
            "reason": str(exc),
            "rolled_back": True,
        })
        _write_json(receipt_path, receipt)
        return {
            "status": "rolled_back",
            "reason": str(exc),
            "active": receipt["active"],
        }

    # Discard any older backup only after the new release passes verification.
    old_previous = receipt.get("previous")
    if isinstance(old_previous, dict) and old_previous.get("backup"):
        _remove_path(install_dir / old_previous["backup"])
    receipt["previous"] = {**active_info, "backup": backup_name}
    receipt["previous_manifest"] = active_manifest
    receipt["active"] = _summary(next_manifest)
    receipt["active_manifest"] = next_manifest
    receipt["upgraded_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    _write_json(receipt_path, receipt)
    return {"status": "upgraded", "active": receipt["active"], "previous": receipt["previous"]}


def rollback_bundle(install_dir: Path, *, check_installed=None) -> dict:
    """Explicitly roll back to the preserved previous verified release."""
    receipt_path = install_dir / RECEIPT
    if receipt_path.is_symlink() or not receipt_path.is_file():
        raise ReleaseError("No existing Mango desktop installation found")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    previous = receipt.get("previous")
    previous_manifest = receipt.get("previous_manifest")
    if not previous or not previous_manifest:
        raise ReleaseError("No preserved previous release available for rollback")
    backup = install_dir / previous["backup"]
    problems = verify_bundle(backup, previous_manifest)
    if problems:
        raise ReleaseError("Backup bundle failed verification: " + "; ".join(problems))
    target = install_dir / receipt["active"]["bundle_name"]
    superseded = install_dir / f".superseded-{uuid4().hex[:12]}"
    if target.exists():
        target.rename(superseded)
    try:
        backup.rename(target)
        restored_problems = verify_bundle(target, previous_manifest)
        if restored_problems:
            raise ReleaseError("Restored bundle failed verification: " + "; ".join(restored_problems))
        if check_installed:
            check_installed(target)
    except BaseException:
        if target.exists() and not backup.exists():
            target.rename(backup)
        if superseded.exists() and not target.exists():
            superseded.rename(target)
        raise
    _remove_path(superseded)
    receipt["active"] = _summary(previous_manifest)
    receipt["active_manifest"] = previous_manifest
    receipt["previous"] = None
    receipt["previous_manifest"] = None
    receipt["rolled_back_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    _write_json(receipt_path, receipt)
    return {"status": "rolled_back", "active": receipt["active"]}


def uninstall_bundle(install_dir: Path) -> dict:
    """Remove only the installed bundle, backups and receipt inside install_dir."""
    receipt_path = install_dir / RECEIPT
    if receipt_path.is_symlink() or not receipt_path.is_file():
        raise ReleaseError("No installed desktop receipt found")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    removed = []
    active_name = receipt["active"]["bundle_name"]
    for name in [active_name, (receipt.get("previous") or {}).get("backup"), RECEIPT]:
        if not name:
            continue
        path = install_dir / name
        if path.exists() or path.is_symlink():
            _remove_path(path)
            removed.append(name)
    return {"status": "uninstalled", "removed": removed}


def _http_call(url, route, *, body=None, token=None):
    conn = HTTPConnection(url.hostname, url.port, timeout=180)
    try:
        headers = {"Origin": f"http://{url.netloc}"}
        if token:
            headers["X-Mango-Token"] = token
        payload = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body).encode("utf-8")
        conn.request("GET" if body is None else "POST", url.path + route, payload, headers)
        res = conn.getresponse()
        data = res.read()
        if res.getheader("Content-Type") == "application/json":
            return res.status, json.loads(data)
        return res.status, data
    finally:
        conn.close()


def _clean_env(home: Path, bin_dir: Path) -> dict:
    keep = {"LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    folders = [str(bin_dir)]
    if os.name == "nt":
        system = os.environ.get("SYSTEMROOT", r"C:\Windows").lower()
        folders += [p for p in os.environ.get("PATH", "").split(os.pathsep) if p.lower().startswith(system)]
    else:
        folders += ["/usr/bin", "/bin"]
    env.update(
        PATH=os.pathsep.join(folders),
        HOME=str(home),
        USERPROFILE=str(home),
        APPDATA=str(home / "AppData/Roaming"),
        LOCALAPPDATA=str(home / "AppData/Local"),
        PYTHONUTF8="1",
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_DATA_HOME=str(home / ".local/share"),
        NO_COLOR="1",
    )
    return env


def _spawn_desktop_service(bundle: Path, selection, env: dict, *, system: str):
    spec = build_desktop.platform_spec(system)
    runtime = bundle / spec["runtime_rel"]
    exe = build_desktop.runtime_python(runtime, system=system)
    child = subprocess.Popen(
        [str(exe), "-IB", "-m", "mango.desktop"],
        cwd=runtime,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    child.stdin.write(json.dumps(selection).encode("utf-8") + b"\n")
    child.stdin.flush()
    line = child.stdout.readline().decode("utf-8", errors="replace").strip()
    if not line.startswith("http://127.0.0.1:"):
        stderr = child.stderr.read().decode("utf-8", errors="replace")
        child.kill()
        child.wait(timeout=5)
        raise ReleaseError(f"Packaged desktop service failed to start: {line!r} {stderr[:200]}")
    return child, urlsplit(line)


def _stop_service(child) -> None:
    with suppress(OSError):
        child.stdin.close()
    try:
        code = child.wait(timeout=10)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=5)
        raise ReleaseError("Packaged desktop service did not exit cleanly on EOF") from None
    stderr = child.stderr.read()
    for pipe in (child.stdin, child.stdout, child.stderr):
        with suppress(OSError):
            pipe.close()
    if code != 0 or stderr:
        raise ReleaseError(f"Packaged desktop service exited {code} with stderr {stderr[:200]!r}")


def _make_upgrade_bundle(source: Path, manifest: dict, dest: Path, *, system: str, marker_text: str) -> tuple[Path, dict]:
    """Create a disposable verified v2 bundle copy with a distinct file digest for upgrade testing."""
    _copy_bundle(source, dest)
    spec = build_desktop.platform_spec(system)
    marker = dest / spec["runtime_rel"] / "mango-release-probe.txt"
    marker.write_text(marker_text, encoding="utf-8")
    inv = build_desktop.bundle_inventory(dest)
    updated = json.loads(json.dumps(manifest))
    updated["bundle"].update(
        payload_bytes=inv["payload_bytes"],
        files=inv["files"],
        manifest_sha256=inv["manifest_sha256"],
        file_hashes=inv["file_hashes"],
    )
    return dest, updated


def _install_fixture_cli(bin_dir: Path, python_exe: Path) -> Path:
    cli = bin_dir / ("codex.cmd" if os.name == "nt" else "codex")
    script = bin_dir / "codex_fixture.py"
    script.write_text(f"import sys\nprint({FIXTURE_REPLY!r})\n", encoding="utf-8")
    if os.name == "nt":
        cli.write_text(f'@"{python_exe}" -IB "%~dp0codex_fixture.py"\n', encoding="utf-8")
    else:
        cli.write_text(
            f"#!/bin/sh\nexec {shlex.quote(str(python_exe))} -IB {shlex.quote(str(script))} \"$@\"\n",
            encoding="utf-8",
        )
        cli.chmod(0o700)
    return cli


def fixture_environment(home: Path, bin_dir: Path, python_exe: Path, *, interactive=False) -> dict:
    """Pin release requests to the local fixture. Blank GUI tests need no provider."""
    cli = _install_fixture_cli(bin_dir, python_exe)
    env = _clean_env(home, bin_dir)
    resolved = shutil.which(cli.stem, path=env["PATH"])
    if not resolved or Path(resolved) != cli:
        raise ReleaseError("Could not isolate the local fixture")
    env["MANGO_PROVIDER"] = "offline" if interactive else cli.stem
    return env


def fixture_project(workdir: Path) -> Path:
    return workdir / "Projects" / "Mángo Clean Account Release" / "Deep Folder" / "Desktop Robot"


def verify_release(bundle: Path, manifest_path: Path, wheel: Path, workdir: Path, *, offline=False, policy=None) -> dict:
    """Execute the full clean-account M6.3 desktop lifecycle and return a structured report."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    wheel = wheel.resolve(strict=True)
    if wheel.name != manifest["wheel"]["name"] or smoke.sha256(wheel) != manifest["wheel"]["sha256"]:
        raise ReleaseError("Supplied wheel SHA-256 differs from desktop release manifest")
    build_desktop.check_wheel_payload(wheel, manifest["bundle"]["file_hashes"], platform.system())
    if workdir.exists() and any(workdir.iterdir()):
        raise ReleaseError("Choose an empty release workspace")
    with verified_installation(bundle, manifest, policy=policy, offline=offline) as (installed, evidence):
        report = _verify_payload(installed, manifest, wheel, workdir, evidence)
    report["installer"] = manifest.get("installer")
    report["installation"] = build_desktop.installers.installation_record(platform.system(), manifest["version"])
    return report


def check_installed_copy(app_path: Path, system: str, version: str, evidence: dict) -> None:
    """Recheck the copy at the swap destination before accepting it."""
    if system == "Darwin" and evidence["status"] in ("signed", "ad-hoc"):
        signature = trust.mac_signature(app_path)
        if signature["status"] != evidence["status"]:
            raise ReleaseError("Mac app seal changed during installation")
        if evidence.get("stapled"):
            trust.check_developer_id(signature, evidence["identity"])
            trust.run_tool("xcrun", "stapler", "validate", app_path)
    build_desktop.check_installation(app_path, system, version, load_cad=False)


def _verify_payload(bundle: Path, manifest: dict, wheel: Path, workdir: Path, evidence: dict) -> dict:
    system = platform.system()
    spec = build_desktop.platform_spec(system)
    sealed = evidence["status"] in ("signed", "ad-hoc")

    workdir.mkdir(parents=True, exist_ok=True)
    home = workdir / "clean-home"
    apps = workdir / "Applications"
    project = fixture_project(workdir)
    bin_dir = workdir / "fixture-bin"
    staging = workdir / "release-staging"
    for folder in (home, apps, project.parent, bin_dir, staging):
        folder.mkdir(parents=True, exist_ok=True)

    installed = apps / manifest["bundle"]["name"]
    py_exe = build_desktop.runtime_python(installed / spec["runtime_rel"], system=system)
    env = fixture_environment(home, bin_dir, py_exe)
    steps = []
    facts = {
        "candidate": None,
        "manifest_sha256": None,
        "archive_sha256": None,
    }

    def record(name, action):
        started = time.monotonic()
        try:
            detail = action() or ""
        except Exception as exc:
            steps.append({"step": name, "ok": False, "seconds": round(time.monotonic() - started, 2), "detail": str(exc)})
            raise
        steps.append({"step": name, "ok": True, "seconds": round(time.monotonic() - started, 2), "detail": detail})
        print(f"  pass  {name}" + (f"  ·  {detail}" if detail else ""), flush=True)

    def health_check(app_path: Path) -> None:
        check_installed_copy(app_path, system, manifest["version"], evidence)

    def update_source(label):
        # Adding a test marker invalidates a sealed app. Exercise the same swap and
        # rollback machinery with intact copies and prove which directory is active.
        if sealed:
            return bundle, manifest
        return _make_upgrade_bundle(bundle, manifest, staging / f"{label}-{bundle.name}",
                                    system=system, marker_text=f"m6.3-probe-{label}\n")

    def check_project_via_bundle(app_path: Path) -> tuple[str, str]:
        child, url = _spawn_desktop_service(app_path, str(project), env, system=system)
        try:
            status, summary = _http_call(url, "latest/summary")
            if status != 200:
                raise ReleaseError(f"Review summary returned {status}")
            status, raw_manifest = _http_call(url, "001/manifest.json")
            if status != 200:
                raise ReleaseError(f"Manifest read returned {status}")
            return summary["candidate"], hashlib.sha256(raw_manifest).hexdigest()
        finally:
            _stop_service(child)

    outcome = "pass"
    error_text = ""
    v2_bundle = v2_manifest = None
    try:
        def step_install():
            install_bundle(bundle, manifest, apps, check_installed=health_check)
            return f"installed {installed.name}, signing={evidence['status']}"

        record("clean_install", step_install)
        first_install = installed.stat()

        def step_create_and_approve():
            child, url = _spawn_desktop_service(installed, {"mode": "create", "project": str(project)}, env, system=system)
            try:
                if project.exists():
                    raise ReleaseError("Destination folder was created before submission")
                status, session = _http_call(url, "jobs/session")
                if (status != 200 or session["job"] is not None or not session["account"]["available"]
                        or session["account"]["provider"] != env["MANGO_PROVIDER"]):
                    raise ReleaseError("Could not confirm the isolated local fixture")
                token = session["token"]
                status, created = _http_call(url, "jobs", body={"request": "m63-create", "prompt": FIXTURE_BRIEF}, token=token)
                if status != 202:
                    raise ReleaseError(f"Create job rejected with {status}")
                _http_call(url, f"jobs/{created['job']}/events")
                status, job = _http_call(url, f"jobs/{created['job']}")
                if status != 200 or job["state"] != "completed":
                    raise ReleaseError(f"Create job did not complete: {job}")
                status, summary = _http_call(url, "latest/summary")
                candidate = summary["candidate"]
                status, approved = _http_call(url, "jobs/approve", body={"candidate": candidate}, token=token)
                if status != 200 or approved != {"candidate": candidate}:
                    raise ReleaseError(f"Approval failed: {status} {approved}")
                status, archive_bytes = _http_call(url, "jobs/bundle", body={"candidate": candidate}, token=token)
                if status != 200:
                    raise ReleaseError(f"ZIP export failed: {status}")
                status, offline_html = _http_call(url, "jobs/offline", body={"candidate": candidate}, token=token)
                if status != 200 or candidate.encode() not in offline_html:
                    raise ReleaseError("Offline review HTML export failed")
                status, step_bytes = _http_call(url, "001/assembly.step")
                if status != 200 or not step_bytes:
                    raise ReleaseError("STEP export failed")
                status, manifest_bytes = _http_call(url, "001/manifest.json")
                if status != 200:
                    raise ReleaseError("Manifest download failed")
                facts["candidate"] = candidate
                facts["manifest_sha256"] = hashlib.sha256(manifest_bytes).hexdigest()
                facts["archive_sha256"] = hashlib.sha256(archive_bytes).hexdigest()
                facts["step_sha256"] = hashlib.sha256(step_bytes).hexdigest()
                facts["offline_sha256"] = hashlib.sha256(offline_html).hexdigest()
            finally:
                _stop_service(child)
            # Packaged app must remain completely clean (zero __pycache__/.pyc written).
            problems = verify_bundle(installed, manifest)
            if problems:
                raise ReleaseError("App bundle mutated during execution: " + "; ".join(problems))
            return f"{facts['candidate']} · archive {facts['archive_sha256'][:12]}"

        record("create_and_approve", step_create_and_approve)

        def step_upgrade():
            nonlocal v2_bundle, v2_manifest
            v2_bundle, v2_manifest = update_source("v2")
            res = upgrade_bundle(apps, v2_bundle, v2_manifest, check_installed=health_check)
            if res["status"] != "upgraded" or os.path.samestat(first_install, installed.stat()):
                raise ReleaseError("Upgrade did not activate a new installation")
            cand, mhash = check_project_via_bundle(installed)
            if (cand, mhash) != (facts["candidate"], facts["manifest_sha256"]):
                raise ReleaseError("Project evidence changed after upgrade")
            if smoke.sha256(project / "releases/v001.zip") != facts["archive_sha256"]:
                raise ReleaseError("Approved archive changed after upgrade")
            label = "sealed copy" if sealed else "v2"
            return f"{label} active ({v2_manifest['bundle']['manifest_sha256'][:12]}), project preserved"

        record("upgrade", step_upgrade)
        second_install = installed.stat()

        def step_failed_tampered():
            tampered = staging / f"tampered-{bundle.name}"
            _copy_bundle(v2_bundle, tampered)
            marker = tampered / spec["runtime_rel"] / "mango-release-probe.txt"
            marker.write_text("tampered-bytes\n", encoding="utf-8")
            try:
                upgrade_bundle(apps, tampered, v2_manifest, check_installed=health_check)
            except UpdateRejected:
                pass
            else:
                raise ReleaseError("Tampered update was not rejected")
            if not os.path.samestat(second_install, installed.stat()) or verify_bundle(installed, v2_manifest):
                raise ReleaseError("Active install changed after rejected tampered update")
            return "tampered update refused before swap; v2 untouched"

        record("failed_update_tampered", step_failed_tampered)

        def step_failed_health_rollback():
            v3_bundle, v3_manifest = update_source("v3")

            def failing_probe(_path: Path) -> None:
                raise RuntimeError("Simulated post-swap startup failure")

            res = upgrade_bundle(apps, v3_bundle, v3_manifest, check_installed=failing_probe)
            if res["status"] != "rolled_back" or res["active"]["manifest_sha256"] != v2_manifest["bundle"]["manifest_sha256"]:
                raise ReleaseError(f"Failed update did not roll back cleanly: {res}")
            if not os.path.samestat(second_install, installed.stat()) or verify_bundle(installed, v2_manifest):
                raise ReleaseError("Active install failed v2 verification after auto-rollback")
            health_check(installed)
            cand, mhash = check_project_via_bundle(installed)
            if (cand, mhash) != (facts["candidate"], facts["manifest_sha256"]):
                raise ReleaseError("Project changed during failed update rollback")
            return "post-swap failure auto-rolled back to v2 cleanly"

        record("failed_update_health_rollback", step_failed_health_rollback)

        def step_rollback():
            res = rollback_bundle(apps, check_installed=health_check)
            if (res["status"] != "rolled_back" or not os.path.samestat(first_install, installed.stat())
                    or res["active"]["manifest_sha256"] != manifest["bundle"]["manifest_sha256"]):
                raise ReleaseError(f"Explicit rollback did not restore v1: {res}")
            cand, mhash = check_project_via_bundle(installed)
            if (cand, mhash) != (facts["candidate"], facts["manifest_sha256"]):
                raise ReleaseError("Project evidence changed after rollback to v1")
            if smoke.sha256(project / "releases/v001.zip") != facts["archive_sha256"]:
                raise ReleaseError("Approved archive changed after rollback")
            return f"restored v1 ({manifest['bundle']['manifest_sha256'][:12]}), project verified"

        record("rollback", step_rollback)

        def step_uninstall():
            res = uninstall_bundle(apps)
            if installed.exists() or (apps / RECEIPT).exists():
                raise ReleaseError("Uninstall left app bundle or receipt behind")
            if not (project / "releases/v001.zip").is_file():
                raise ReleaseError("Uninstall removed project archive")
            if smoke.sha256(project / "releases/v001.zip") != facts["archive_sha256"]:
                raise ReleaseError("Uninstall modified project archive")
            return f"removed {', '.join(res['removed'])}; project untouched"

        record("uninstall", step_uninstall)

        cli_venv = workdir / "cli-venv"
        cli_scripts = cli_venv / ("Scripts" if os.name == "nt" else "bin")
        cli_py = cli_scripts / ("python.exe" if os.name == "nt" else "python")
        cli_mango = cli_scripts / ("mango.exe" if os.name == "nt" else "mango")

        def step_cli_parity():
            uv = shutil.which("uv")
            if not uv:
                raise ReleaseError("uv is required to install the isolated CLI wheel")
            subprocess.run([uv, "venv", "--offline", "--python", "3.12", str(cli_venv)], cwd=workdir, check=True, stdout=subprocess.DEVNULL)
            constraints = workdir / "cli-constraints.txt"
            subprocess.run(
                [uv, "export", "--offline", "--frozen", "--no-hashes", "--no-emit-project", "--no-dev",
                 "--format", "requirements-txt", "--output-file", str(constraints)],
                cwd=ROOT, check=True, stdout=subprocess.DEVNULL,
            )
            subprocess.run(
                [uv, "pip", "install", "--offline", "--python", str(cli_py), "--constraint", str(constraints), str(wheel)],
                cwd=workdir, check=True, stdout=subprocess.DEVNULL,
            )
            cli_env = _clean_env(home, cli_scripts)
            review_out = subprocess.run(
                [str(cli_mango), "--plain", "review", str(project)],
                cwd=workdir, env=cli_env, capture_output=True, text=True, check=True,
            ).stdout
            if facts["candidate"] not in review_out or "approved" not in review_out.lower():
                raise ReleaseError(f"CLI review disagreed with desktop project: {review_out}")
            status_out = subprocess.run(
                [str(cli_mango), "--plain", "status", str(project)],
                cwd=workdir, env=cli_env, capture_output=True, text=True, check=True,
            ).stdout
            if facts["candidate"] not in status_out:
                raise ReleaseError(f"CLI status disagreed with desktop project: {status_out}")
            verify_out = subprocess.run(
                [str(cli_mango), "--plain", "verify", str(project / "releases/v001.zip"), facts["candidate"]],
                cwd=workdir, env=cli_env, capture_output=True, text=True, check=True,
            ).stdout
            verified = json.loads(verify_out)
            if verified.get("candidate") != facts["candidate"] or verified.get("integrity") != "verified":
                raise ReleaseError(f"CLI verify rejected desktop archive: {verified}")
            cli_manifest_sha = smoke.sha256(project / "runs/001/manifest.json")
            cli_archive_sha = smoke.sha256(project / "releases/v001.zip")
            if cli_manifest_sha != facts["manifest_sha256"] or cli_archive_sha != facts["archive_sha256"]:
                raise ReleaseError("CLI manifest/archive hashes differ from desktop hashes")
            return f"CLI verified {facts['candidate']} and archive {cli_archive_sha[:12]}"

        record("cli_reopen_parity", step_cli_parity)

        def step_browser_fallback():
            probe = (
                "import json, threading\n"
                "from http.client import HTTPConnection\n"
                "from pathlib import Path\n"
                "from urllib.parse import urlsplit\n"
                "from mango import studio\n"
                f"srv, raw = studio.server(Path({str(project)!r}))\n"
                "t = threading.Thread(target=srv.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)\n"
                "t.start()\n"
                "try:\n"
                "    u = urlsplit(raw)\n"
                "    c = HTTPConnection(u.hostname, u.port, timeout=10)\n"
                "    c.request('GET', u.path + 'latest/summary')\n"
                "    r = c.getresponse()\n"
                "    data = json.loads(r.read())\n"
                "    print(json.dumps({'status': r.status, 'candidate': data['candidate']}))\n"
                "    c.close()\n"
                "finally:\n"
                "    srv.shutdown(); srv.server_close(); t.join()\n"
            )
            out = subprocess.run(
                [str(cli_py), "-I", "-c", probe],
                cwd=workdir, env=_clean_env(home, cli_scripts), capture_output=True, text=True, check=True,
            ).stdout
            result = json.loads(out)
            if result["status"] != 200 or result["candidate"] != facts["candidate"]:
                raise ReleaseError(f"Browser Studio fallback failed: {result}")
            return f"browser Studio served {result['candidate']} after desktop uninstall"

        record("browser_fallback", step_browser_fallback)
    except Exception as exc:
        outcome = "fail"
        error_text = str(exc)

    matrix = {name: ("passed" if outcome == "pass" else "failed") if name == system else "untested" for name in SYSTEMS}
    return {
        "format_version": REPORT_FORMAT,
        "outcome": outcome,
        "error": error_text or None,
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
        "version": manifest["version"],
        "source_revision": manifest.get("source_revision"),
        "host": {
            "system": system,
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "wheel": manifest["wheel"],
        "bundle": {
            "name": manifest["bundle"]["name"],
            "kind": manifest["bundle"]["kind"],
            "payload_bytes": manifest["bundle"]["payload_bytes"],
            "files": manifest["bundle"]["files"],
            "manifest_sha256": manifest["bundle"]["manifest_sha256"],
        },
        "signing": evidence,
        "update_probe": "sealed-copy" if sealed else "marked-copy",
        "project_parity": {
            "candidate": facts["candidate"],
            "manifest_sha256": facts["manifest_sha256"],
            "archive_sha256": facts["archive_sha256"],
            "step_sha256": facts.get("step_sha256"),
            "offline_sha256": facts.get("offline_sha256"),
            "matched": outcome == "pass",
        },
        "browser_fallback": "mango studio",
        "platform_matrix": matrix,
        "steps": steps,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("verify", help="run clean-account install, upgrade, rollback, uninstall and CLI parity")
    run.add_argument("bundle", type=Path)
    run.add_argument("manifest", type=Path)
    run.add_argument("wheel", type=Path)
    run.add_argument("--workdir", type=Path)
    run.add_argument("--offline", action="store_true", help="disable online trust assessment")
    run.add_argument("--trust", type=Path, help="require fresh signature checks against a public publisher policy")
    run.add_argument("--report", type=Path)

    check = sub.add_parser("qualify", help="audit one or more platform desktop release reports")
    check.add_argument("reports", type=Path, nargs="+")
    check.add_argument("--native", type=Path, action="append", default=[], help="native exports report, once per OS")
    check.add_argument("--account", type=Path, action="append", default=[], help="clean-account report, once per OS")
    check.add_argument("--mac-displays", type=Path, help="matching native macOS display round trip")
    check.add_argument("--wheel", type=Path)
    check.add_argument("--upgrade", type=Path, action="append", default=[], help="cross-version report, once per OS")
    check.add_argument("--previous-wheel", type=Path, help="original wheel for the previously shipped desktop")
    check.add_argument("--first-release", action="store_true", help="declare there is no prior desktop release")
    check.add_argument("--require-signed", action="store_true")
    check.add_argument("--trust", type=Path, help="public publisher policy for signed qualification")

    args = parser.parse_args(argv)
    if args.command == "verify":
        root = (args.workdir or Path(tempfile.mkdtemp(prefix="mango-desktop-release-"))).resolve()
        if root == ROOT or ROOT in root.parents:
            parser.error("Choose a --workdir outside the checkout.")
        try:
            report = verify_release(args.bundle, args.manifest, args.wheel, root, offline=args.offline,
                                    policy=trust.load_policy(args.trust))
        except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError, zipfile.BadZipFile, ReleaseError) as exc:
            parser.exit(1, f"Release verification failed. {exc}\n")
        out = args.report or (root / "desktop-release-report.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{report['outcome'].upper()}  ·  {len(report['steps'])} steps  ·  {out}")
        return 0 if report["outcome"] == "pass" else 1

    try:
        policy = trust.load_policy(args.trust)
        wheel_hash = smoke.sha256(args.wheel) if args.wheel else None
        loaded = [json.loads(p.read_text(encoding="utf-8")) for p in args.reports]
        native = [json.loads(p.read_text(encoding="utf-8")) for p in args.native]
        accounts = [json.loads(p.read_text(encoding="utf-8")) for p in args.account]
        displays = json.loads(args.mac_displays.read_text(encoding="utf-8")) if args.mac_displays else None
        upgrades = [json.loads(p.read_text(encoding="utf-8")) for p in args.upgrade]
        previous_hash = smoke.sha256(args.previous_wheel) if args.previous_wheel else None
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Could not read qualification evidence. {exc}\n")
    result = qualify_desktop(loaded, native_reports=native, account_reports=accounts, wheel_sha256=wheel_hash,
                             upgrade_reports=upgrades, previous_wheel_sha256=previous_hash,
                             first_release=args.first_release,
                             require_signed=args.require_signed, policy=policy, mac_displays=displays)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
