"""Prove the distribution smoke test rejects broken, incomplete or private packages."""

import csv
import importlib.util
import io
import tarfile
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("smoke", ROOT / "tools/smoke.py")
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)

PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
NAME = f"mango_robotics-{PYPROJECT['project']['version']}"
DIST_INFO = f"{NAME}.dist-info"
SKIPPED = {"runs", "releases", "__pycache__", ".DS_Store"}


def checkout_files(folder):
    for path in sorted((ROOT / folder).rglob("*")):
        relative = path.relative_to(ROOT / folder)
        if path.is_file() and not SKIPPED & set(relative.parts) and path.suffix != ".pyc":
            yield relative.as_posix(), path.read_bytes()


def wheel_members():
    """Apply pyproject's wheel source mapping to the checkout, as the build backend does."""
    sources = PYPROJECT["tool"]["hatch"]
    mapping = sources["build"]["targets"]["wheel"]["sources"]
    return {f"{dst}/{name}": data for src, dst in mapping.items() for name, data in checkout_files(src)}


def sdist_members():
    config = PYPROJECT["tool"]["hatch"]
    members = {"PKG-INFO": b"Metadata-Version: 2.4\nName: mango-robotics\n"}
    for entry in config["build"]["targets"]["sdist"]["only-include"]:
        if (ROOT / entry).is_file():
            members[entry] = (ROOT / entry).read_bytes()
        else:
            members |= {f"{entry}/{name}": data for name, data in checkout_files(entry)}
    return members


class SmokeInspectionTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def wheel(self, members, tamper=None):
        """Write a wheel with a correct RECORD, then optionally change bytes after hashing."""
        path = self.folder / f"{NAME}-py3-none-any.whl"
        rows = [[name, smoke.record_hash(data), len(data)] for name, data in members.items()]
        record = io.StringIO()
        csv.writer(record).writerows([*rows, [f"{DIST_INFO}/RECORD", "", ""]])
        with zipfile.ZipFile(path, "w") as out:
            for name, data in members.items():
                out.writestr(name, tamper(name, data) if tamper else data)
            out.writestr(f"{DIST_INFO}/RECORD", record.getvalue())
        return smoke.inspect_wheel(path)

    def sdist(self, members, link=None):
        path = self.folder / f"{NAME}.tar.gz"
        with tarfile.open(path, "w:gz") as out:
            for name, data in members.items():
                info = tarfile.TarInfo(f"{NAME}/{name}")
                info.size = len(data)
                out.addfile(info, io.BytesIO(data))
            if link:
                info = tarfile.TarInfo(f"{NAME}/{link}")
                info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
                out.addfile(info)
        return smoke.inspect_sdist(path)

    def test_checkout_mapping_is_complete_and_clean(self):
        self.assertEqual(self.wheel(wheel_members()), [])
        self.assertEqual(self.sdist(sdist_members()), [])

    def test_broken_packaged_resources_are_detected(self):
        members = wheel_members()
        for change, expected in [
            (lambda m: m.pop("mango/studio.tcss"), "missing mango/studio.tcss"),
            (lambda m: m.pop("mango/doodle/extras/square.py"), "missing mango/doodle/extras/square.py"),
            (
                lambda m: m.update({"mango/skill/scripts/verify.py": b"\n"}),
                "empty mango/skill/scripts/verify.py",
            ),
            (lambda m: m.update({"mango/skill/scripts/preview.html": b"<html>"}), "__MODEL__"),
            (lambda m: m.update({"mango/doodle/plan.json": b"{not json"}), "mango/doodle/plan.json"),
            (lambda m: m.update({"mango/contract.md": b"## Plan\n"}), "lacks the plan format example"),
        ]:
            broken = dict(members)
            change(broken)
            with self.subTest(expected=expected):
                problems = self.wheel(broken)
                self.assertTrue(any(expected in p for p in problems), problems)

    def test_private_and_cached_files_are_rejected(self):
        for name in (
            "mango/doodle/runs/001/report.json",
            "mango/doodle/releases/v001.zip",
            "mango/robots/desk-timer/intent.txt",
            "mango/doodle/.mango.json",
            "mango/__pycache__/cli.cpython-312.pyc",
            "mango/.env",
            "mango/skill/credentials.json",
            "mango/.DS_Store",
        ):
            with self.subTest(name=name):
                problems = self.wheel({**wheel_members(), name: b"private"})
                self.assertIn(f"forbidden file {name}", problems)

    def test_changed_bytes_fail_the_record(self):
        def tamper(name, data):
            return data + b"\n# injected" if name == "mango/runner.py" else data

        self.assertIn("mango/runner.py does not match its RECORD hash", self.wheel(wheel_members(), tamper))

    def test_sdist_must_rebuild_the_wheel(self):
        members = sdist_members()
        members.pop("examples/doodle/plan.json")
        self.assertIn("missing examples/doodle/plan.json", self.sdist(members))
        problems = self.sdist({**sdist_members(), "robots/desk-timer/intent.txt": b"x"}, link="extras")
        self.assertIn("forbidden file robots/desk-timer/intent.txt", problems)
        self.assertIn(f"link {NAME}/extras", problems)

    def test_stl_bounds(self):
        ascii_stl = (
            b"solid t\nfacet normal 0 0 1\nouter loop\n"
            b"vertex 0 0 0\nvertex 2 0 0\nvertex 0 3 1.5\nendloop\nendfacet\nendsolid t\n"
        )
        self.assertEqual(smoke.stl_bounds(ascii_stl), ([0, 0, 0], [2, 3, 1.5]))
        import struct

        binary = b"solid looks ascii".ljust(80) + struct.pack("<I", 1)
        binary += struct.pack("<12fH", 0, 0, 1, -1, 0, 0, 4, 0, 0, 0, 5, 2, 0)
        self.assertEqual(smoke.stl_bounds(binary), ([-1, 0, 0], [4, 5, 2]))


if __name__ == "__main__":
    unittest.main()
