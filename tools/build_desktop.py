"""Build a per-platform desktop Mango bundle with an isolated, offline CAD runtime."""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
MANIFEST_FORMAT = 1

if __package__:
    from . import desktop_installers as installers, desktop_signing, desktop_trust as trust, smoke
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import desktop_installers as installers
    import desktop_signing
    import desktop_trust as trust
    import smoke

BUNDLE_FORBIDDEN = re.compile(
    r"(^|/)(__pycache__|\.DS_Store|\.git|\.env(\.[^/]*)?)(/|$)"
    r"|\.py[co]$"
    r"|(^|/)(auth\.json|oauth_creds\.json|\.netrc|\.pypirc)$",
    re.IGNORECASE,
)


platform_spec = installers.platform_spec


def check_versions(root: Path = ROOT) -> str:
    """Require pyproject.toml, desktop/Cargo.toml and desktop/tauri.conf.json to agree."""
    py_ver = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    cargo_ver = tomllib.loads((root / "desktop/Cargo.toml").read_text(encoding="utf-8"))["package"]["version"]
    tauri_ver = json.loads((root / "desktop/tauri.conf.json").read_text(encoding="utf-8"))["version"]
    if len({py_ver, cargo_ver, tauri_ver}) != 1:
        raise ValueError(
            f"Version mismatch: pyproject.toml={py_ver}, Cargo.toml={cargo_ver}, tauri.conf.json={tauri_ver}"
        )
    return py_ver


def source_revision(root: Path = ROOT) -> dict:
    """Capture git revision and dirty state when building inside a checkout."""
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True, timeout=5
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain", "--untracked-files=normal"],
                cwd=root, capture_output=True, text=True, check=True, timeout=5,
            ).stdout.strip()
        )
        return {"commit": commit, "dirty": dirty}
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None}


def runtime_python(runtime: Path, *, system: str | None = None) -> Path:
    return runtime / platform_spec(system)["python_rel"]


def clean_bytecode(folder: Path) -> None:
    """Remove Python bytecode caches so bundled runtimes stay deterministic and clean."""
    for cache in list(folder.rglob("__pycache__")):
        if cache.is_dir() and not cache.is_symlink():
            shutil.rmtree(cache)
    for compiled in list(folder.rglob("*.pyc")) + list(folder.rglob("*.pyo")):
        if not compiled.is_symlink():
            compiled.unlink(missing_ok=True)


def stage_runtime(runtime: Path, wheel: Path, *, system: str | None = None) -> None:
    problems = smoke.inspect_wheel(wheel)
    if problems:
        raise ValueError(f"Release wheel failed inspection: {'; '.join(problems)}")
    target = system or platform.system()
    base = Path(sys.base_prefix)
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    if version != "python3.12":
        raise ValueError("Run with a uv-managed standalone Python 3.12.")
    if target != "Windows" and not (base / "BUILD").is_file():
        raise ValueError("Run with a uv-managed standalone Python 3.12.")

    ignore = shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc", "*.pyo")
    if target == "Windows":
        runtime.mkdir(parents=True)
        for name in ("python.exe", "python312.dll", "python3.dll"):
            src = base / name
            if src.is_file():
                shutil.copy2(src, runtime / name)
        for dll in base.glob("vcruntime*.dll"):
            shutil.copy2(dll, runtime / dll.name)
        for folder in ("Lib", "DLLs"):
            if (base / folder).is_dir():
                shutil.copytree(base / folder, runtime / folder, ignore=ignore)
        packages = runtime / "Lib" / "site-packages"
        packages.mkdir(parents=True, exist_ok=True)
    else:
        (runtime / "bin").mkdir(parents=True)
        shutil.copy2(base / "bin" / version, runtime / "bin/python3")
        stdlib = runtime / "lib" / version
        shutil.copytree(base / "lib" / version, stdlib, ignore=ignore)
        if target == "Darwin":
            shutil.copy2(base / "lib" / f"lib{version}.dylib", runtime / "lib")
        else:
            for shared in (base / "lib").glob(f"lib{version}.so*"):
                shutil.copy2(shared, runtime / "lib" / shared.name)
        packages = stdlib / "site-packages"

    requirements = runtime.parent / "requirements.txt"
    subprocess.run(
        ["uv", "export", "--offline", "--frozen", "--no-dev", "--no-emit-project", "--output-file", requirements],
        cwd=ROOT, stdout=subprocess.DEVNULL, check=True,
    )
    subprocess.run(
        ["uv", "pip", "install", "--offline", "--python", sys.executable, "--target", packages,
         "--link-mode", "copy", "--require-hashes", "-r", requirements],
        cwd=ROOT, check=True,
    )
    subprocess.run(
        ["uv", "pip", "install", "--offline", "--python", sys.executable, "--target", packages,
         "--link-mode", "copy", "--no-deps", wheel],
        cwd=ROOT, check=True,
    )
    # No shell entry points, bytecode caches or build-machine paths in the app resources.
    shutil.rmtree(packages / "bin", ignore_errors=True)
    shutil.rmtree(packages / "Scripts", ignore_errors=True)
    for origin in packages.glob("*.dist-info/direct_url.json"):
        origin.unlink()
    clean_bytecode(runtime)
    check_runtime(runtime, load_cad=False, system=target)


def check_runtime(runtime: Path, *, load_cad: bool = True, system: str | None = None,
                  expected_version: str | None = None) -> None:
    exe = runtime_python(runtime, system=system)
    subprocess.run(
        [exe, "-IB", "-c",
         "from mango import desktop, desktop_jobs, dimensions, motor_playback, providers; "
         "import sys; from pathlib import Path; from importlib.util import find_spec; "
         "from importlib.metadata import version; "
         "assert not sys.argv[1] or version('mango-robotics') == sys.argv[1], 'Private Mango version mismatch'; "
         "assert Path(sys.prefix).resolve() == Path.cwd().resolve(); "
         "assert all(Path(find_spec(m).origin).is_relative_to(sys.prefix) "
         "for m in ('mango', 'build123d', 'PIL')); "
         + ("import build123d, PIL.Image" if load_cad else ""), expected_version or ""],
        check=True, cwd=runtime, timeout=420,
    )


def check_installation(root: Path, system: str, version: str, *, load_cad: bool = True) -> None:
    """Probe the exact installed host and its private runtime before accepting a package."""
    spec = platform_spec(system)
    binary = root / spec["binary_rel"]
    runtime = root / spec["runtime_rel"]
    for path in (binary, runtime_python(runtime, system=system)):
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Missing local executable {path.relative_to(root)}")
    result = subprocess.run([str(binary.resolve()), "--version"], capture_output=True, text=True,
                            check=True, timeout=15, cwd=root)
    if result.stdout.strip() != f"mango-desktop {version}":
        raise ValueError(f"Installed desktop version mismatch, expected {version}")
    check_runtime(runtime.resolve(), load_cad=load_cad, system=system, expected_version=version)


def check_wheel_payload(wheel: Path, hashes: dict, system: str) -> None:
    """Bind the installed application code and Studio assets to the supplied wheel."""
    packages = "Lib/site-packages" if system == "Windows" else "lib/python3.12/site-packages"
    prefix = f"{platform_spec(system)['runtime_rel']}/{packages}/"
    actual = {name[len(prefix):]: value for name, value in hashes.items() if name.startswith(prefix + "mango/")}
    with zipfile.ZipFile(wheel) as archive:
        expected = {name: hashlib.sha256(archive.read(name)).hexdigest() for name in archive.namelist()
                    if name.startswith("mango/") and not name.endswith("/")}
    if not expected or expected != actual:
        raise ValueError("Installed Mango files differ from the release wheel")


def bundle_inventory(bundle: Path) -> dict:
    """Hash every regular file in a bundle directory or installer archive deterministically."""
    bundle = Path(bundle)
    if installers.is_link(bundle) or not bundle.exists():
        raise ValueError(f"Missing bundle at {bundle}")
    if bundle.is_file():
        digest = smoke.sha256(bundle)
        hashes = {bundle.name: digest}
        canonical = json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return {
            "files": 1,
            "payload_bytes": bundle.stat().st_size,
            "manifest_sha256": hashlib.sha256(canonical).hexdigest(),
            "file_hashes": hashes,
            "forbidden": [],
        }

    hashes = {}
    payload_bytes = 0
    forbidden = []
    for root, dirs, files in os.walk(bundle, followlinks=False):
        dirs.sort()
        files.sort()
        root_path = Path(root)
        for name in dirs + files:
            if installers.is_link(root_path / name):
                raise ValueError(f"Unexpected link in installed payload: {name}")
        for name in files:
            path = root_path / name
            if not path.is_file():
                raise ValueError(f"Unexpected special file in installed payload: {name}")
            rel = path.relative_to(bundle).as_posix()
            if BUNDLE_FORBIDDEN.search(rel):
                forbidden.append(rel)
            payload_bytes += path.stat().st_size
            hashes[rel] = smoke.sha256(path)
    canonical = json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "files": len(hashes),
        "payload_bytes": payload_bytes,
        "manifest_sha256": hashlib.sha256(canonical).hexdigest(),
        "file_hashes": hashes,
        "forbidden": sorted(forbidden),
    }


inspect_signing = trust.inspect_signing


def release_manifest(
    bundle: Path,
    *,
    wheel: Path,
    sdist: Path | None = None,
    version: str | None = None,
    system: str | None = None,
    cad_verified: bool = True,
    installer: Path | None = None,
    offline: bool = False,
) -> dict:
    """Create a verifiable manifest for a built desktop bundle."""
    target = system or platform.system()
    spec = platform_spec(target)
    inventory = bundle_inventory(bundle)
    if inventory["forbidden"]:
        raise ValueError(f"Bundle contains forbidden files: {', '.join(inventory['forbidden'][:10])}")
    return {
        "format_version": MANIFEST_FORMAT,
        "product": "Mango",
        "version": version or check_versions(),
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source_revision": source_revision(),
        "platform": {
            "system": target,
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
        },
        "wheel": {"name": wheel.name, "sha256": smoke.sha256(wheel)},
        "sdist": {"name": sdist.name, "sha256": smoke.sha256(sdist)} if sdist else None,
        "bundle": {
            "name": bundle.name,
            "kind": spec["kind"],
            "payload_bytes": inventory["payload_bytes"],
            "files": inventory["files"],
            "manifest_sha256": inventory["manifest_sha256"],
            "file_hashes": inventory["file_hashes"],
        },
        "installer": installer_record(installer) if installer else None,
        "signing": inspect_signing(installer or bundle, system=target, offline=offline),
        "runtime": {
            "python": platform.python_version(),
            "isolated": True,
            "cad_verified": cad_verified,
        },
        "browser_fallback": "mango studio",
    }


def installer_record(path):
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise ValueError("Expected a nonempty installer file")
    return {"name": path.name, "bytes": path.stat().st_size, "sha256": smoke.sha256(path)}


def _native_build(stage, runtime, wheel, sdist, version, system, *, signer=None):
    """Install from the produced file, compare to staging and probe before publishing it."""
    installer, source = installers.package(DESKTOP, stage, runtime, version, system, signer=signer)
    if signer:
        if system == "Linux":
            desktop_signing.sign_linux(installer, signer)
        else:
            desktop_signing.sign_windows(installer, signer)
        evidence = trust.verify_artifact(installer, system, smoke.sha256(installer), signer.policy,
                                           offline=system == "Linux")
    with installers.installed(installer, system) as installed:
        manifest = release_manifest(installed, wheel=wheel, sdist=sdist, version=version,
                                    system=system, installer=installer)
        actual = manifest["bundle"]["file_hashes"].copy()
        if system == "Windows" and not actual.pop("Uninstall.exe", None):
            raise ValueError("Missing NSIS uninstaller")
        if actual != bundle_inventory(source)["file_hashes"]:
            raise ValueError("Installed files differ from the staged application")
        if signer:
            if system == "Windows":
                trust.verify_installed_windows(installed, evidence)
            if manifest["installer"]["sha256"] != evidence["artifact_sha256"]:
                raise ValueError("Installer changed after signing")
            manifest["signing"] = evidence
        check_wheel_payload(wheel, actual, system)
        check_installation(installed, system, version)
    output = DESKTOP / platform_spec(system)["bundle_rel"] / installer.name
    output.parent.mkdir(exist_ok=True, parents=True)
    installer.replace(output)
    if system == "Linux" and signer:
        trust.signature_path(installer).replace(trust.signature_path(output))
    return output, manifest


def _mac_manifest(bundle, wheel, sdist, version, signer, offline):
    if signer:
        before = bundle_inventory(bundle)
        if before["forbidden"]:
            raise ValueError("Refusing to sign a bundle containing forbidden files")
        check_wheel_payload(wheel, before["file_hashes"], "Darwin")
        signature = desktop_signing.sign_mac(bundle, signer)
    check_installation(bundle, "Darwin", version)
    if signer and signer.policy:
        desktop_signing.notarize(bundle, signer.profile)
    # Sealing native libraries and stapling can change the files being released.
    manifest = release_manifest(bundle, wheel=wheel, sdist=sdist, version=version,
                                system="Darwin", offline=offline or signer is not None)
    check_wheel_payload(wheel, manifest["bundle"]["file_hashes"], "Darwin")
    if signer:
        digest = manifest["bundle"]["manifest_sha256"]
        if signer.policy:
            signature = trust.verify_artifact(bundle, "Darwin", digest, signer.policy, offline=offline)
        manifest["signing"] = {**signature, "artifact_sha256": digest}
    return manifest


def build(
    cli: list,
    *,
    wheel: Path | None = None,
    sdist: Path | None = None,
    bundles: str | None = None,
    out_manifest: Path | None = None,
    offline: bool = False,
    signer: desktop_signing.Signer | None = None,
) -> tuple[Path, dict]:
    version = check_versions()
    target_system = platform.system()
    spec = platform_spec(target_system)
    if offline and signer and signer.policy and target_system != "Linux":
        raise ValueError("Offline mode cannot request timestamping or notarization")
    if bundles and bundles != spec["bundles"]:
        raise ValueError(f"Expected {spec['bundles']} on {target_system}")
    target = DESKTOP / "target"
    target.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="stage-", dir=target) as folder:
        stage = Path(folder)
        if wheel is None:
            subprocess.run(["uv", "build", "--offline", "--out-dir", stage], cwd=ROOT, check=True)
            wheel, = stage.glob("*.whl")
            sdist, = stage.glob("*.tar.gz")
        else:
            wheel = wheel.resolve(strict=True)
            if sdist is not None:
                sdist = sdist.resolve(strict=True)
        if sdist is not None and (problems := smoke.inspect_sdist(sdist)):
            raise ValueError(f"Source archive failed inspection: {'; '.join(problems)}")
        if wheel.name != f"mango_robotics-{version}-py3-none-any.whl":
            raise ValueError(f"Expected the Mango {version} wheel")
        runtime = stage / "runtime"
        stage_runtime(runtime, wheel, system=target_system)
        if target_system == "Darwin":
            resources = {runtime.relative_to(DESKTOP).as_posix() + "/": "runtime/"}
            config = json.dumps({"bundle": {"resources": resources}})
            subprocess.run(
                [*cli, "build", "--no-sign", "--bundles", "app", "--config", config, "--", "--locked", "--offline"],
                cwd=DESKTOP, check=True, env={**os.environ, "CARGO_NET_OFFLINE": "true"},
            )
            bundle = DESKTOP / spec["bundle_rel"]
            manifest = _mac_manifest(bundle, wheel, sdist, version, signer, offline)
        else:
            bundle, manifest = _native_build(stage, runtime, wheel, sdist, version, target_system, signer=signer)
    manifest_path = out_manifest or bundle.with_name(bundle.name + ".release.json")
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return bundle, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tauri", type=Path, help="local Tauri 2 CLI executable (default cargo tauri)")
    parser.add_argument("--wheel", type=Path, help="existing release wheel to bundle instead of building one")
    parser.add_argument("--sdist", type=Path, help="matching source archive for the release manifest")
    parser.add_argument("--bundles", help="require the native bundle format (app, deb or nsis)")
    parser.add_argument("--offline", action="store_true", help="disable notarization, timestamping and online trust checks")
    parser.add_argument("--out-manifest", type=Path, help="where to write the desktop release manifest JSON")
    desktop_signing.add_options(parser)
    args = parser.parse_args()
    try:
        signer = desktop_signing.options(args, platform.system())
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    bundle, manifest = build(
        [args.tauri.absolute()] if args.tauri else ["cargo", "tauri"],
        wheel=args.wheel,
        sdist=args.sdist,
        bundles=args.bundles,
        out_manifest=args.out_manifest,
        offline=args.offline,
        signer=signer,
    )
    print(f"{bundle}")
    print(f"version={manifest['version']} payload={manifest['bundle']['payload_bytes'] / (1024 * 1024):.2f} MiB "
          f"signing={manifest['signing']['status']} manifest={manifest['bundle']['manifest_sha256'][:12]}")


if __name__ == "__main__":
    main()
