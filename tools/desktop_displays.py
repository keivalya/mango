"""Check the same Studio window across macOS displays using a verified app's runtime."""

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import desktop_account as account, desktop_native as native, desktop_qualification as audit
from tools import desktop_registration as registration, desktop_release as release, smoke

ROOT = Path(__file__).resolve().parents[1]
SCREENS = """
import AppKit
let session = CGSessionCopyCurrentDictionary() as? [String: Any]
let locked = session == nil || (session?["CGSSessionScreenIsLocked"] as? Bool ?? false)
let info: [String: Any] = ["locked": locked, "scales": NSScreen.screens.map { $0.backingScaleFactor }]
FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: info))
"""


def preflight():
    """Only report readiness and backing scales. Do not record account or display identifiers."""
    output = subprocess.run(["/usr/bin/swift", "-e", SCREENS], capture_output=True, check=True, timeout=30)
    info = json.loads(output.stdout)
    info["mixed_ready"] = not info["locked"] and len(set(info["scales"])) >= 2
    try:
        registration.clean_account("Darwin")
        info["account"] = "clean"
    except ValueError as exc:
        info["account"] = str(exc)
    return info


def _host(app, project, work, env, rehearse):
    # The smoke host has instrumentation that is compiled out of distribution builds.
    subprocess.run(["cargo", "build", "--offline", "--locked", "--features", "smoke",
                    "--manifest-path", "desktop/Cargo.toml", "--target-dir", "desktop/target"],
                   cwd=ROOT, check=True, timeout=900)
    host = work / "Display Check.app/Contents/MacOS/mango-desktop"
    host.parent.mkdir(parents=True)
    shutil.copy2(ROOT / "desktop/target/debug/mango-desktop", host)
    (host.parent.parent / "Resources").symlink_to(app / "Contents/Resources", target_is_directory=True)
    result = subprocess.run([host, "--resize" if rehearse else "--displays", project], cwd=work,
                            env=env, capture_output=True, text=True, timeout=90)
    prefix = "Display samples "
    rows = [line[len(prefix):] for line in result.stdout.splitlines() if line.startswith(prefix)]
    if result.returncode or len(rows) != 1:
        raise ValueError("Native display check failed. Check the displays and keep Studio visible.")
    return json.loads(rows[0])


def _emulate(app, project, env):
    node = shutil.which("node")
    if not node:
        raise ValueError("Rehearsal requires local Node.js and Playwright Chromium")
    child, url = release._spawn_desktop_service(app, str(project), env, system="Darwin")
    try:
        # The session URL travels over stdin and never enters reports or error messages.
        settings = dict(url=url.geturl(), width=1024, height=640, scale=2, displays=True)
        result = subprocess.run([node, ROOT / "tools/desktop/chromium.cjs"], input=json.dumps(settings),
                                capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise ValueError("Emulated scale check failed. Check local Chromium and the Dimensions drawing.")
        return json.loads(result.stdout)
    finally:
        release._stop_service(child)


def verify(app, lifecycle, work, *, rehearse=False):
    if not rehearse and not preflight()["mixed_ready"]:
        raise ValueError("Use an unlocked Mac with two different display scales in extended mode")
    manifest, report = account._inputs(app, lifecycle, "Darwin")
    project = work / "Robot"
    candidate = native.copy_fixture(lifecycle, manifest, project)
    original = native.project_digest(project)
    home = work / "home"
    home.mkdir()
    env = release._clean_env(home, home)
    env.update(CFFIXED_USER_HOME=str(home), MANGO_PROVIDER="offline")
    samples = _host(app, project, work, env, rehearse)
    result = {
        "format_version": audit.REPORT_FORMAT, "system": "Darwin", "machine": platform.machine(),
        "scope": "rehearsal" if rehearse else "mixed-displays", "version": manifest["version"],
        "lifecycle_sha256": audit.lifecycle_digest(report), "candidate": candidate,
        "bundle_sha256": manifest["bundle"]["manifest_sha256"], "host": "tauri-smoke",
        "probe_sha256": smoke.sha256(ROOT / "tools/desktop/display.js"), "native": samples,
    }
    if rehearse:
        if samples and samples[0].get("hidden") is True:
            scale = samples[0]["native_scale"]
            expected = [{"native_scale": scale, "hidden": True, "physical": [w * scale, h * scale]}
                        for w, h in [(1024, 640), (800, 560), (1024, 640)]]
            if samples != expected:
                raise ValueError("Hidden native window did not return to the initial size")
            result["native_render"] = "unverified"
        else:
            audit.check_display_samples(samples, candidate, "resize")
            result["native_render"] = "resize"
        result["emulated"] = _emulate(app, project, env)
        audit.check_display_samples(result["emulated"], candidate, "emulated")
    else:
        audit.check_display_samples(samples, candidate, "mixed")
    if original != native.project_digest(project) or release.verify_bundle(app, manifest):
        raise ValueError("Display check changed the project or app")
    return {**result, "outcome": "pass"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", required=True)
    parser.add_argument("app", nargs="?", type=Path)
    parser.add_argument("lifecycle", nargs="?", type=Path)
    parser.add_argument("--report", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preflight", action="store_true", help="check login and displays without launching Mango")
    mode.add_argument("--rehearse", action="store_true", help="resize one native window and emulate 2x, 1x, 2x separately")
    args = parser.parse_args(argv)
    if platform.system() != "Darwin":
        parser.error("Run the display check on macOS")
    try:
        if args.preflight:
            print(json.dumps(preflight(), indent=2))
            return
        if not args.app or not args.lifecycle or not args.report:
            parser.error("Supply Mango.app, the lifecycle workspace and --report")
        if (args.report.exists() or args.report.is_symlink() or not args.report.parent.is_dir()
                or any(args.report.resolve().is_relative_to(path.resolve()) for path in (args.app, args.lifecycle))):
            parser.error("Choose a new report file outside the build and lifecycle workspace")
        with tempfile.TemporaryDirectory(prefix="mango-displays-") as folder:
            result = verify(args.app.absolute(), args.lifecycle.resolve(strict=True), Path(folder).resolve(),
                            rehearse=args.rehearse)
        with args.report.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2)
            stream.write("\n")
        print(f"PASS  ·  {result['scope']}  ·  {args.report}")
    except (OSError, KeyError, TypeError, ValueError, release.ReleaseError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Display verification failed. {exc}\n")


if __name__ == "__main__":
    main()
