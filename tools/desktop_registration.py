"""Read-only checks for the system installation. Never install or remove a user's app."""

import configparser
import os
import plistlib
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from tools import build_desktop as build, desktop_installers as installers, desktop_release as release, smoke

APP_ID = "com.keivalya.mango"
DEB_FILES = ("usr/bin/mango-desktop", "usr/share/applications/mango-desktop.desktop",
             "usr/share/icons/hicolor/512x512/apps/mango-desktop.png")
DEB_LIB = "usr/lib/Mango"
WINDOWS_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}"


def _exists(path):
    return path.exists() or installers.is_link(path)


def _dpkg(*args, absent_ok=False):
    # Do not accept an alternate database, root or package path from the environment.
    result = subprocess.run(["/usr/bin/dpkg-query", *args, "mango-desktop"], capture_output=True,
                            env={"LC_ALL": "C.UTF-8", "PATH": "/usr/bin:/bin"}, timeout=30, encoding="utf-8")
    if absent_ok and result.returncode == 1 and not result.stdout and "no packages found" in result.stderr.lower():
        return None
    result.check_returncode()
    return result.stdout.strip()


def _deb_status():
    return _dpkg("-W", "--showformat=${Status}\t${Version}\t${Architecture}", absent_ok=True)


def _debian(root, manifest):
    version = manifest["version"]
    arch = installers.architecture(manifest["platform"]["machine"])
    if _deb_status() != f"install ok installed\t{version}\t{arch}":
        raise ValueError("dpkg did not register the expected Mango version and architecture")
    # /usr contains unrelated applications. Only traverse Mango's private library.
    library = root / DEB_LIB
    if not library.is_dir() or library.resolve() != library:
        raise ValueError("Expected a local Mango runtime directory")
    inventory = build.bundle_inventory(library)
    hashes = {f"{DEB_LIB}/{name}": value for name, value in inventory["file_hashes"].items()}
    size = inventory["payload_bytes"]
    for name in DEB_FILES:
        path = root / name
        if not path.is_file() or path.resolve() != path:
            raise ValueError(f"Missing or linked package file {name}")
        hashes[name] = smoke.sha256(path)
        size += path.stat().st_size
    actual = build.inventory_record(hashes, size, inventory["forbidden"])
    problems = release.inventory_problems(actual, manifest["bundle"])
    if problems:
        raise ValueError("Installed Debian files differ from the build. " + ", ".join(problems))
    owned = set(_dpkg("-L").splitlines())
    if not {"/" + name for name in hashes}.issubset(owned):
        raise ValueError("dpkg does not own every installed Mango file")
    launcher = configparser.ConfigParser(interpolation=None)
    launcher.read(root / DEB_FILES[1], encoding="utf-8")
    expected = {"Type": "Application", "Name": "Mango", "Exec": "mango-desktop", "Icon": "mango-desktop",
                "Terminal": "false"}
    if any(launcher.get("Desktop Entry", key, fallback=None) != value for key, value in expected.items()):
        raise ValueError("Incorrect Mango desktop launcher")
    if shutil.which("mango-desktop") != str(root / DEB_FILES[0]):
        raise ValueError("Another executable shadows the installed desktop launcher")


def _windows_folder(number):
    import ctypes
    folder = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, number, None, 0, folder) != 0:
        raise ValueError("Could not resolve the Windows account folder")
    return Path(folder.value)


def _windows_entry():
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except FileNotFoundError:
        return None
    with key:
        return {name: winreg.QueryValueEx(key, name)[0] for name in
                ("DisplayName", "DisplayVersion", "InstallLocation", "DisplayIcon", "UninstallString")}


def _shortcut_target(shortcut):
    if not shortcut.is_file() or installers.is_link(shortcut):
        raise ValueError("Missing Start menu shortcut")
    shell = _windows_folder(0x25) / "WindowsPowerShell/v1.0/powershell.exe"
    script = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
              "$link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:MANGO_CHECK_LINK); "
              "if ($link.Arguments) { exit 1 }; $link.TargetPath")
    result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
                            env={**os.environ, "MANGO_CHECK_LINK": str(shortcut)}, capture_output=True,
                            encoding="utf-8-sig", check=True, timeout=20)
    return Path(result.stdout.strip())


def _windows(root, shortcut, version):
    binary = root / "mango-desktop.exe"
    expected = {"DisplayName": "Mango", "DisplayVersion": version, "InstallLocation": str(root),
                "DisplayIcon": str(binary), "UninstallString": f'"{root / "Uninstall.exe"}"'}
    if _windows_entry() != expected:
        raise ValueError("Incorrect per-user Installed Apps registration")
    if _shortcut_target(shortcut) != binary:
        raise ValueError("Start menu shortcut points to another installation")


def _mac(root, version):
    with (root / "Contents/Info.plist").open("rb") as stream:
        data = plistlib.load(stream)
    expected = {"CFBundleIdentifier": APP_ID, "CFBundleExecutable": "mango-desktop",
                "CFBundleShortVersionString": version}
    if any(data.get(key) != value for key, value in expected.items()):
        raise ValueError("Installed app metadata does not match this release")


@dataclass(frozen=True)
class Installation:
    system: str
    root: Path
    shortcut: Path | None = None

    def absent(self):
        if self.system == "Linux":
            if _deb_status() is not None:
                raise ValueError("Mango remains in the dpkg database")
            paths = [self.root / name for name in (*DEB_FILES, DEB_LIB)]
        else:
            paths = [self.root]
            if self.system == "Windows":
                if _windows_entry() is not None:
                    raise ValueError("Mango remains registered in Installed Apps")
                paths.append(self.shortcut)
        if any(_exists(path) for path in paths):
            raise ValueError("Found an existing installation or leftover Mango launcher")

    def check(self, manifest):
        if self.system == "Linux":
            _debian(self.root, manifest)
            return
        problems = release.verify_bundle(self.root, manifest)
        if problems:
            raise ValueError("Installed application differs from the build. " + ", ".join(problems))
        if self.system == "Windows":
            _windows(self.root, self.shortcut, manifest["version"])
        else:
            _mac(self.root, manifest["version"])


def clean_account(system):
    """Require a native, non-elevated login with no existing Mango profile."""
    locations = {}
    if system == "Windows":
        import ctypes
        if ctypes.windll.shell32.IsUserAnAdmin():
            raise ValueError("Run the verification terminal without elevation")
        home, local, roaming = map(_windows_folder, (0x28, 0x1C, 0x1A))
        locations = {"LOCALAPPDATA": local, "APPDATA": roaming}
        state = [local / APP_ID, roaming / APP_ID]
        installed = Installation(system, local / "Programs/Mango", _windows_folder(0x02) / "Mango.lnk")
    else:
        import pwd
        if os.geteuid() == 0 or os.geteuid() != os.getuid():
            raise ValueError("Run the verification terminal as the disposable user")
        home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        if system == "Darwin":
            state = [home / "Library" / folder / APP_ID for folder in ("Application Support", "Caches", "WebKit")]
            state.extend([home / "Library/Preferences" / f"{APP_ID}.plist", home / "Applications/Mango.app"])
            installed = Installation(system, Path("/Applications/Mango.app"))
        elif system == "Linux":
            locations = {"XDG_CONFIG_HOME": home / ".config", "XDG_CACHE_HOME": home / ".cache",
                         "XDG_DATA_HOME": home / ".local/share"}
            state = [home / folder / APP_ID for folder in (".config", ".cache", ".local/share")]
            state.append(home / ".local/share/applications/mango-desktop.desktop")
            installed = Installation(system, Path("/"))
        else:
            raise ValueError("Unsupported desktop host")
    if not home.is_dir() or Path.home().resolve() != home.resolve():
        raise ValueError("Use the actual OS account home without an override")
    for key, folder in locations.items():
        if os.environ.get(key) and Path(os.environ[key]).resolve() != folder.resolve():
            raise ValueError(f"Use a disposable account without a {key} override")
    if any(_exists(path) for path in [home / ".mango", *state]):
        raise ValueError("Use a fresh disposable account without Mango settings or projects")
    installed.absent()
    return installed
