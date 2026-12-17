"""Native, offline desktop packaging. An installer and its installed tree have distinct identities."""

import hashlib
import os
import platform
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

if __package__:
    from . import desktop_signing
else:
    import desktop_signing


ACCOUNT_METHODS = {"Darwin": "applications", "Linux": "dpkg", "Windows": "per-user-nsis"}


def platform_spec(system=None):
    target = system or platform.system()
    specs = {
        "Darwin": dict(
            bundles="app", bundle_rel="target/release/bundle/macos/Mango.app",
            binary_rel="Contents/MacOS/mango-desktop", runtime_rel="Contents/Resources/runtime",
            python_rel="bin/python3", kind="macos-app", method="app-copy", suffix=".app",
        ),
        "Linux": dict(
            bundles="deb", bundle_rel="target/release/bundle/deb",
            binary_rel="usr/bin/mango-desktop", runtime_rel="usr/lib/Mango/runtime",
            python_rel="bin/python3", kind="linux-deb", method="dpkg-deb", suffix=".deb",
        ),
        "Windows": dict(
            bundles="nsis", bundle_rel="target/release/bundle/nsis",
            binary_rel="mango-desktop.exe", runtime_rel="runtime",
            python_rel="python.exe", kind="windows-nsis", method="nsis", suffix="-setup.exe",
        ),
    }
    if target not in specs:
        raise ValueError(f"Unsupported desktop target platform: {target}")
    return specs[target]


def architecture(machine):
    names = {"x86_64": "amd64", "amd64": "amd64", "arm64": "arm64", "aarch64": "arm64"}
    try:
        return names[machine.lower()]
    except (KeyError, AttributeError):
        raise ValueError(f"Unsupported desktop architecture: {machine}") from None


def installation_record(system, version):
    spec = platform_spec(system)
    return {
        "method": spec["method"], "version": version, "binary": spec["binary_rel"],
        "runtime": spec["runtime_rel"], "cad_verified": True,
    }


def installer_name(system, version, arch):
    if system == "Linux":
        return f"mango-desktop_{version}_{arch}.deb"
    if system == "Windows":
        return f"Mango_{version}_{arch}-setup.exe"
    raise ValueError(f"No standalone installer for {system}")


def _tool(name):
    found = shutil.which(name)
    if not found:
        raise ValueError(f"Missing local packaging tool {name}. No downloads attempted.")
    return found


def is_link(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def artifact(folder, system):
    """Only inspect a fresh build directory. Never guess among stale installers."""
    suffix = platform_spec(system)["suffix"]
    candidates = [p for p in folder.iterdir() if p.name.lower().endswith(suffix)]
    if (len(candidates) != 1 or candidates[0].is_symlink() or not candidates[0].is_file()
            or not candidates[0].stat().st_size):
        raise ValueError(f"Expected exactly one regular, nonempty {suffix} installer in {folder}")
    return candidates[0]


def _debian(stage, desktop, version, arch):
    tree = stage / "Mango"
    control = tree / "DEBIAN/control"
    control.parent.mkdir()
    control.write_text(
        f"Package: mango-desktop\nVersion: {version}\nArchitecture: {arch}\n"
        "Maintainer: keivalya <keivalya@users.noreply.github.com>\nSection: devel\nPriority: optional\n"
        "Depends: libgtk-3-0, libwebkit2gtk-4.1-0, libgcc-s1, libstdc++6, libgl1\n"
        "Description: Mango desktop robot design and review\n",
        encoding="utf-8",
    )
    share = tree / "usr/share"
    icon = share / "icons/hicolor/512x512/apps/mango-desktop.png"
    icon.parent.mkdir(parents=True)
    shutil.copyfile(desktop / "icons/icon.png", icon)
    launcher = share / "applications/mango-desktop.desktop"
    launcher.parent.mkdir()
    launcher.write_text(
        "[Desktop Entry]\nType=Application\nName=Mango\nExec=mango-desktop\n"
        "Icon=mango-desktop\nTerminal=false\nCategories=Development;Engineering;\n",
        encoding="utf-8",
    )
    output = stage / installer_name("Linux", version, arch)
    subprocess.run([_tool("dpkg-deb"), "--root-owner-group", "--build", tree, output],
                   check=True, timeout=900)
    shutil.rmtree(control.parent)


def _nsis(stage, desktop, version, arch, signer):
    # Explicit deletes preserve user files added underneath an installation.
    tree = stage / "Mango"
    lines = []
    for path in sorted(tree.rglob("*"), reverse=True):
        rel = str(path.relative_to(tree)).replace("/", "\\")
        if any(char in rel for char in '"$*?\r\n'):
            raise ValueError(f"Unsupported NSIS payload filename: {rel}")
        lines.append(f'{"RMDir" if path.is_dir() else "Delete"} "$INSTDIR\\{rel}"')
    (stage / "remove.nsh").write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    shutil.copyfile(desktop / "icons/icon.ico", stage / "icon.ico")
    shutil.copyfile(desktop / "installer.nsi", stage / "installer.nsi")
    output = installer_name("Windows", version, arch)
    defines = [f"/DOUTPUT={output}", f"/DVERSION={version}"]
    if signer:
        defines.extend([f"/DCERTIFICATE={signer.identity}", f"/DTIMESTAMP_URL={signer.timestamp}"])
    subprocess.run([_tool("makensis"), "/V2", *defines, "installer.nsi"],
                   cwd=stage, check=True, timeout=900)


def package(desktop, stage, runtime, version, system, *, signer=None):
    """Build a Tauri host from locked, cached crates and package the exact staged runtime."""
    if system != platform.system() or system not in ("Linux", "Windows"):
        raise ValueError("Build native installers on their target operating system")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Expected a numeric desktop release version")
    arch = architecture(platform.machine())
    spec = platform_spec(system)
    _tool("dpkg-deb" if system == "Linux" else "makensis")
    subprocess.run(
        [_tool("cargo"), "build", "--release", "--offline", "--locked", "--target-dir", desktop / "target"],
        env={**os.environ, "CARGO_NET_OFFLINE": "true"}, cwd=desktop, check=True,
    )
    tree = stage / "Mango"
    binary = tree / spec["binary_rel"]
    binary.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(desktop / "target/release" / binary.name, binary)
    resource = tree / spec["runtime_rel"]
    resource.parent.mkdir(parents=True, exist_ok=True)
    runtime.rename(resource)
    if system == "Linux":
        (resource / spec["python_rel"]).chmod(0o755)
        _debian(stage, desktop, version, arch)
    else:
        if signer:
            desktop_signing.sign_windows(binary, signer)
        _nsis(stage, desktop, version, arch, signer)
    return artifact(stage, system), tree


def _nsis_command(executable, root, option):
    # NSIS consumes the remaining command line verbatim, including spaces.
    return subprocess.list2cmdline([str(executable), "/S"]) + f" {option}={root}"


@contextmanager
def installed(artifact_path, system):
    """Use a fresh private prefix, never a global package database or existing app."""
    if system != platform.system():
        raise ValueError("Verify an installer on its native operating system")
    if system == "Darwin":
        yield artifact_path
        return
    spec = platform_spec(system)
    if (not artifact_path.name.lower().endswith(spec["suffix"]) or artifact_path.is_symlink()
            or not artifact_path.is_file()):
        raise ValueError(f"Expected a native {spec['suffix']} installer")
    with tempfile.TemporaryDirectory(prefix="mango-install-") as directory:
        root = Path(directory).resolve() / "Mango"
        if system == "Linux":
            dpkg = _tool("dpkg-deb")
            metadata = subprocess.run([dpkg, "--show", "--showformat=${Package}_${Version}_${Architecture}.deb",
                                       artifact_path], check=True, capture_output=True, text=True, timeout=30)
            if metadata.stdout.strip() != artifact_path.name:
                raise ValueError("Debian package name, version or architecture mismatch")
            subprocess.run([dpkg, "--extract", artifact_path, root], check=True, timeout=600)
        else:
            subprocess.run(_nsis_command(artifact_path, root, "/D"), executable=artifact_path,
                           cwd=root.parent, check=True, timeout=600)
        if not root.is_dir() or is_link(root):
            raise ValueError("The installer did not create a local application directory")
        if system == "Windows":
            uninstall = root / "Uninstall.exe"
            if not uninstall.is_file() or uninstall.is_symlink():
                raise ValueError("Missing NSIS uninstaller")
            original = hashlib.sha256(uninstall.read_bytes()).digest()
        yield root
        if system == "Windows":
            if (is_link(root) or uninstall.is_symlink() or not uninstall.is_file()
                    or hashlib.sha256(uninstall.read_bytes()).digest() != original):
                raise ValueError("NSIS uninstaller changed")
            subprocess.run(_nsis_command(uninstall, root, "_?"), executable=uninstall,
                           cwd=root.parent, check=True, timeout=180)
            # _? runs the uninstaller in place, so Windows can keep the executable locked.
            uninstall.unlink(missing_ok=True)
            if root.exists() and any(root.iterdir()):
                raise ValueError("NSIS uninstall left files in the installation")
