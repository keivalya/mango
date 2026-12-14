#!/usr/bin/env python3
"""Install Mango's distributions outside the checkout and exercise the offline demo.

    python tools/smoke.py                 Build the sdist and wheel from this checkout, then test them
    python tools/smoke.py --dist DIR      Test an existing wheel and sdist instead
    python tools/smoke.py --archive ZIP ID motion   Replay a supplied approval instead of building Doodle
    python tools/smoke.py --quick         Skip the failure, recovery and approval pass

Needs Python 3.11+ and uv. The wheel is installed with uv.lock as constraints unless --unlocked
is given. Mango commands run in an empty directory, with an empty home and a PATH that holds no
provider CLI. Outputs, logs and smoke-report.json stay in --workdir for inspection.
"""

import argparse
import base64
import csv
import hashlib
import io
import json
import locale
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# What an installed Mango needs at run time. Kept independent of pyproject.toml on purpose:
# a packaging change that drops a resource must fail here rather than redefine "complete".
WHEEL_REQUIRED = (
    "mango/__init__.py",
    "mango/archive.py",
    "mango/replay_diff.py",
    "mango/archive_replay.py",
    "mango/bom.py",
    "mango/cli.py",
    "mango/control.py",
    "mango/control_replay.py",
    "mango/dimensions.py",
    "mango/doodle_interfaces.json",
    "mango/drive.py",
    "mango/drive.json",
    "mango/firmware.py",
    "mango/firmware_build.py",
    "mango/firmware_templates/CMakeLists.txt.in",
    "mango/firmware_templates/Makefile.in",
    "mango/firmware_templates/harness.c",
    "mango/firmware_templates/mango_controller.c",
    "mango/firmware_templates/mango_controller.h",
    "mango/firmware_templates/pico_main.c",
    "mango/firmware_templates/targets.json",
    "mango/interfaces.py",
    "mango/proposal.py",
    "mango/contract.md",
    "mango/geometry.md",
    "mango/geometry.py",
    "mango/offline.py",
    "mango/plant.py",
    "mango/playback.py",
    "mango/providers.py",
    "mango/reference_drive.py",
    "mango/runner.py",
    "mango/studio.tcss",
    "mango/studio.py",
    "mango/web/dimensions.js",
    "mango/web/index.html",
    "mango/web/offline.html",
    "mango/web/offline.js",
    "mango/web/motion.js",
    "mango/web/studio.js",
    "mango/web/viewport.js",
    "mango/web/studio.css",
    "mango/ui.py",
    "mango/virtual_controller.py",
    "mango/workflow.py",
    "mango/skill/SKILL.md",
    "mango/skill/references/project.md",
    "mango/skill/scripts/balance.py",
    "mango/skill/scripts/components.py",
    "mango/skill/scripts/costing.py",
    "mango/skill/scripts/decision.py",
    "mango/skill/scripts/prices.json",
    "mango/skill/scripts/electronics.py",
    "mango/skill/scripts/energy.py",
    "mango/skill/scripts/lock.py",
    "mango/skill/scripts/mango.py",
    "mango/skill/scripts/plan.py",
    "mango/skill/scripts/power.py",
    "mango/skill/scripts/preview.html",
    "mango/skill/scripts/preview.py",
    "mango/skill/scripts/raster.js",
    "mango/skill/scripts/simulate.py",
    "mango/skill/scripts/synthesize.py",
    "mango/skill/scripts/verify.py",
    "mango/doodle/intent.txt",
    "mango/doodle/plan.json",
    "mango/doodle/model.py",
    "mango/doodle/guide.md",
    "mango/doodle/components.json",
    "mango/doodle/extras/square.py",
)
# Wheel prefix -> checkout folder. Order matters: the package root comes last.
SOURCES = {
    "mango/skill/": ".agents/skills/mango/",
    "mango/doodle/": "examples/doodle/",
    "mango/": "src/mango/",
}


def _json_with(data, key):
    try:
        value = json.loads(data)
    except ValueError:
        return False
    return isinstance(value, dict) and key in value


CONTENT = {
    "mango/skill/scripts/preview.html": (
        "the __MODEL__ and __SUMMARY__ placeholders",
        lambda b: b"__MODEL__" in b and b"__SUMMARY__" in b,
    ),
    "mango/contract.md": (
        "the plan format example",
        lambda b: b'"build_volume_mm"' in b and b'"format_version"' in b,
    ),
    "mango/geometry.md": ("a JSON geometry example", lambda b: b"```json" in b),
    "mango/doodle/plan.json": ("a JSON plan with parts", lambda b: _json_with(b, "parts")),
    "mango/doodle/components.json": ("JSON component records", lambda b: _json_with(b, "components")),
}

# Private projects, approvals, caches, environments and credentials never ship.
FORBIDDEN = re.compile(
    r"(^|/)(runs|releases|robots|__pycache__|\.venv|venv|\.git|\.ruff_cache|\.pytest_cache"
    r"|\.mypy_cache|node_modules)(/|$)"
    r"|\.py[co]$|(^|/)\.DS_Store$|(^|/)\.mango\.json$|(^|/)\.env(\.[^/]*)?$"
    r"|(^|/)(credentials|secrets?)(\.[^/]*)?$|\.(pem|key|p12|pfx|keystore)$"
    r"|(^|/)(id_rsa|id_ed25519|\.netrc|\.npmrc|\.pypirc|auth\.json|oauth_creds\.json)$",
    re.IGNORECASE,
)


def source_path(member):
    for prefix, folder in SOURCES.items():
        if member.startswith(prefix):
            return folder + member.removeprefix(prefix)
    raise ValueError(f"{member} has no source folder")


def record_hash(data):
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def forbidden(names):
    return [f"forbidden file {name}" for name in names if FORBIDDEN.search(name)]


def inspect_wheel(path):
    """Return the problems found in a wheel. An empty list means it is complete and clean."""
    with zipfile.ZipFile(path) as wheel:
        names = [n for n in wheel.namelist() if not n.endswith("/")]
        problems = forbidden(names)
        for name in WHEEL_REQUIRED:
            if name not in names:
                problems.append(f"missing {name}")
            elif not wheel.read(name).strip():
                problems.append(f"empty {name}")
        for name, (what, valid) in CONTENT.items():
            if name in names and not valid(wheel.read(name)):
                problems.append(f"{name} lacks {what}")
        records = [n for n in names if re.fullmatch(r"[^/]+\.dist-info/RECORD", n)]
        if len(records) != 1:
            return problems + ["expected one dist-info/RECORD"]
        rows = {row[0]: row[1] for row in csv.reader(io.StringIO(wheel.read(records[0]).decode()))}
        for name in names:
            if name == records[0]:
                continue
            if name not in rows:
                problems.append(f"{name} is not listed in RECORD")
            elif rows[name] != record_hash(wheel.read(name)):
                problems.append(f"{name} does not match its RECORD hash")
    return problems


def inspect_sdist(path):
    """Return the problems found in a source archive that must rebuild the same wheel."""
    with tarfile.open(path) as archive:
        members = archive.getmembers()
    roots = {m.name.split("/", 1)[0] for m in members}
    if len(roots) != 1:
        return ["expected one top-level folder"]
    root = roots.pop() + "/"
    names = [m.name.removeprefix(root) for m in members if m.isfile()]
    problems = forbidden(names)
    problems += [f"link {m.name}" for m in members if m.issym() or m.islnk()]
    problems += [f"unexpected entry {m.name}" for m in members if not (m.isfile() or m.isdir())]
    required = {source_path(n) for n in WHEEL_REQUIRED} | {"pyproject.toml", "README.md", "PKG-INFO"}
    problems += [f"missing {name}" for name in sorted(required - set(names))]
    if not any(re.fullmatch(r"tests/test_\w+\.py", n) for n in names):
        problems.append("missing tests/")
    return problems


def stl_bounds(data):
    """Axis-aligned bounds of a binary or ASCII STL, without third-party packages."""
    count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else -1
    if len(data) == 84 + 50 * count:
        points = []
        for i in range(count):
            values = struct.unpack_from("<12f", data, 84 + 50 * i)
            points += [values[3:6], values[6:9], values[9:12]]
    else:
        found = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
        points = [tuple(map(float, p)) for p in found]
    if not points:
        raise ValueError("STL has no triangles")
    return [min(p[i] for p in points) for i in range(3)], [max(p[i] for p in points) for i in range(3)]


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Failure(Exception):
    pass


def expect(condition, message):
    if not condition:
        raise Failure(message)


class Smoke:
    def __init__(self, root, python, quick, unlocked):
        self.root, self.python, self.quick, self.unlocked = root, python, quick, unlocked
        self.logs = root / "logs"
        self.home = root / "home"
        self.work = root / "work"
        for folder in (self.logs, self.home, self.work):
            folder.mkdir(parents=True)
        self.project = self.work / "robots" / "doodle"
        self.steps, self.facts = [], {}
        self.count = 0
        self.uv = shutil.which("uv")

    # ---- process helpers -------------------------------------------------------------------

    def command(self, name, args, *, cwd, env=None, success=True, timeout=900, encoding="utf-8", exit_code=None):
        self.count += 1
        log = self.logs / f"{self.count:02d}-{name}.log"
        started = time.monotonic()
        try:
            done = subprocess.run(
                [str(a) for a in args],
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise Failure(f"{name} exceeded {timeout} s") from None
        output = done.stdout.decode(encoding, errors="replace")
        seconds = round(time.monotonic() - started, 1)
        header = f"$ {' '.join(map(str, args))}\n# cwd {cwd}\n# exit {done.returncode} in {seconds} s\n\n"
        log.write_text(header + output, encoding="utf-8")
        matched = (done.returncode == 0) == success if exit_code is None else done.returncode == exit_code
        if not matched:
            wanted = str(exit_code) if exit_code is not None else ("success" if success else "a nonzero exit")
            tail = "\n".join(output.strip().splitlines()[-12:])
            raise Failure(f"{name} exited {done.returncode}, expected {wanted}. See {log}\n{tail}")
        return output

    def sandbox(self):
        """No provider CLI on PATH, no provider credentials and no sign-in state in HOME."""
        keep = {"LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "WINDIR"}
        keep |= {"COMSPEC", "PATHEXT"}
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        folders = [str(self.bin)]
        if os.name == "nt":
            system = os.environ.get("SYSTEMROOT", r"C:\Windows").lower()
            listed = os.environ.get("PATH", "").split(os.pathsep)
            folders += [p for p in listed if p.lower().startswith(system)]
        else:
            folders += ["/usr/bin", "/bin"]
        env.update(PATH=os.pathsep.join(folders), HOME=str(self.home), USERPROFILE=str(self.home))
        env["NO_COLOR"] = "1"
        return env

    def mango(self, name, *args, success=True):
        args = [self.exe, "--plain", *args]
        # Without PYTHONIOENCODING, Mango writes to a pipe in the system encoding, as for any user.
        console = locale.getencoding() if os.name == "nt" else "utf-8"
        return self.command(name, args, cwd=self.work, env=self.sandbox(), success=success, encoding=console)

    def step(self, name, action):
        started = time.monotonic()
        try:
            detail = action() or ""
        except Failure as exc:
            row = {"step": name, "ok": False, "seconds": self.elapsed(started), "detail": str(exc)}
            self.steps.append(row)
            raise
        self.steps.append({"step": name, "ok": True, "seconds": self.elapsed(started), "detail": detail})
        print(f"  pass  {name}" + (f"  ·  {detail}" if detail else ""), flush=True)

    @staticmethod
    def elapsed(started):
        return round(time.monotonic() - started, 1)

    # ---- steps -------------------------------------------------------------------------------

    def run(self, dist, archives=()):
        expect(self.uv, "Install uv and put it on PATH")
        self.facts["host"] = {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "runner_python": platform.python_version(),
            "uv": self.command("uv-version", [self.uv, "--version"], cwd=self.root).strip(),
        }
        self.step("distributions", lambda: self.distributions(dist))
        self.step("inspect wheel", lambda: self.inspect(inspect_wheel, self.wheel))
        self.step("inspect sdist", lambda: self.inspect(inspect_sdist, self.sdist))
        self.step("install outside checkout", self.install)
        self.step("no provider reachable", self.providers)
        self.step("packaged resources", self.resources)
        if archives:
            for path, candidate, profile in archives:
                self.step(f"replay {candidate}", lambda: self.detached(Path(path), candidate, profile))
            return
        self.step("offline demo", self.demo)
        self.step("demo artifacts", self.artifacts)
        self.step("status and review", self.review)
        self.step("replayed square", self.square)
        if not self.quick:
            self.step("failed build is kept", self.failed_build)
            self.step("rebuild gives a new candidate", self.rebuild)
            self.step("approval and archive", self.approve)
            self.step("detached replay", self.detached)

    def distributions(self, dist):
        if dist is None:
            dist = self.root / "dist"
            self.command("uv-build", [self.uv, "build", "--out-dir", dist, REPO], cwd=REPO)
        dist = Path(dist).resolve()
        wheels, sdists = sorted(dist.glob("*.whl")), sorted(dist.glob("*.tar.gz"))
        expect(len(wheels) == 1 and len(sdists) == 1, f"Expected one wheel and one sdist in {dist}")
        self.wheel, self.sdist = wheels[0], sdists[0]
        self.facts["wheel"] = {"name": self.wheel.name, "sha256": sha256(self.wheel)}
        self.facts["sdist"] = {"name": self.sdist.name, "sha256": sha256(self.sdist)}
        return f"{self.wheel.name}, {self.sdist.name}"

    def inspect(self, check, path):
        problems = check(path)
        expect(not problems, f"{path.name}: " + "; ".join(problems))
        return "complete, no private or cached files"

    def install(self):
        venv = self.root / "venv"
        self.command("uv-venv", [self.uv, "venv", "--python", self.python, venv], cwd=self.root)
        scripts = venv / ("Scripts" if os.name == "nt" else "bin")
        self.bin, self.py = scripts, scripts / ("python.exe" if os.name == "nt" else "python")
        self.exe = scripts / ("mango.exe" if os.name == "nt" else "mango")
        install = [self.uv, "pip", "install", "--python", self.py, self.wheel]
        lock = REPO / "uv.lock"
        locked = not self.unlocked and lock.is_file()
        if locked:
            constraints = self.root / "constraints.txt"
            self.command(
                "uv-export",
                [self.uv, "export", "--frozen", "--no-hashes", "--no-emit-project", "--no-dev",
                 "--format", "requirements-txt", "--output-file", constraints],
                cwd=REPO,
            )
            install += ["--constraint", constraints]
        self.command("uv-install", install, cwd=self.root)
        expect(self.exe.is_file(), f"No mango command in {scripts}")
        freeze = self.command("uv-freeze", [self.uv, "pip", "freeze", "--python", self.py], cwd=self.root)
        self.facts["packages"] = sorted(line for line in freeze.splitlines() if "==" in line)
        probe = [self.py, "-c", "import platform; print(platform.python_version())"]
        version = self.command("python-version", probe, cwd=self.work, env=self.sandbox())
        self.facts["python"] = version.strip()
        self.facts["dependencies"] = "uv.lock constraints" if locked else "resolved at install time"
        count = len(self.facts["packages"])
        return f"Python {version.strip()}, {count} packages, {self.facts['dependencies']}"

    def providers(self):
        version = self.mango("version", "--version").strip()
        expect(re.fullmatch(r"mango \S+", version), f"Unexpected version output {version!r}")
        expect(version.split()[1] in self.wheel.name, f"{version} does not match {self.wheel.name}")
        self.facts["mango"] = version
        listing = self.mango("providers", "providers")
        for name in ("Codex", "Claude Code", "Gemini CLI"):
            expect(re.search(rf"{name}\s+missing", listing), f"{name} is reachable from the smoke test")
        return version

    def resources(self):
        probe = (
            "import json\n"
            "import mango\n"
            "from mango import workflow\n"
            "from mango.ui import Studio\n"
            "package = mango.PACKAGE.resolve()\n"
            "inside = lambda p: p.resolve().is_relative_to(package)\n"
            "text = workflow.instructions('smoke brief', {}, '')\n"
            "print(json.dumps({'package': str(package),"
            " 'skill': inside(mango.SKILL), 'doodle': inside(mango.DOODLE),"
            " 'stylesheet': (package / Studio.CSS_PATH).is_file(),"
            " 'plan_contract': '\"build_volume_mm\"' in text,"
            " 'geometry_contract': '\"corner_radius\"' in text}))\n"
        )
        output = self.command("resources", [self.py, "-c", probe], cwd=self.work, env=self.sandbox())
        found = json.loads(output)
        package = Path(found.pop("package"))
        expect(package.is_relative_to(self.root.resolve() / "venv"), f"Imported Mango from {package}")
        expect(all(found.values()), f"Packaged resources unavailable: {found}")
        return "skill, Doodle, stylesheet and provider contract load from the wheel"

    def demo(self):
        started = time.monotonic()
        output = self.mango("demo", "demo")
        self.facts["demo_seconds"] = self.elapsed(started)
        found = re.findall(r"Candidate\s+(\d{3}-[0-9a-f]{12})", output)
        expect(found, "The demo printed no candidate ID")
        self.first = found[-1]
        return f"{self.first} in {self.facts['demo_seconds']} s"

    def artifacts(self):
        run = self.project / "runs" / "001"
        present = {p.relative_to(run).as_posix() for p in run.rglob("*") if p.is_file()}
        required = {
            "assembly.step", "preview.html", "BOM.csv", "review.md", "report.json", "manifest.json",
            "print/deck.stl", "source/intent.txt", "source/plan.json", "source/model.py",
            "source/guide.md", "source/extras/square.py", "simulation.json", "trace.csv", "trajectory.svg",
            "source/components.json", "costs.csv", "costs.json",
        }
        expect(required <= present, f"Run 001 lacks {sorted(required - present)}")
        prints = sorted(p for p in present if p.startswith("print/"))
        expect(prints == ["print/deck.stl"], f"Unexpected print files {prints}")

        report = json.loads((run / "report.json").read_text(encoding="utf-8"))
        expect(report.get("status") == "review", f"Report status {report.get('status')}")
        counts = Counter(c["status"] for c in report["checks"])
        wanted = {"pass": 19, "manual": 9}
        expect(counts == Counter(wanted), f"Check counts {dict(counts)}, expected {wanted}")
        rows = {c["id"]: c for c in report["checks"]}
        expect(rows["topology"]["detail"] == "9 valid solids", rows["topology"]["detail"])
        targets = {"width": 100, "depth": 84, "left_clearance": 3, "right_clearance": 3, "shim_space": 0.25}
        for key, target in targets.items():
            value = rows[key]["value"]
            expect(abs(value - target) <= 1e-4, f"{key} measured {value}, expected {target}")
        expect("78 × 84 × 17.5 mm" in rows["bed_deck"]["detail"], rows["bed_deck"]["detail"])
        motion = sorted(key for key in rows if key.startswith("motion_"))
        wheels = ["motion_contact_glide", "motion_corners", "motion_drive_left", "motion_drive_right"]
        rest = ["motion_ground", "motion_path", "motion_tool", "motion_track"]
        expect(motion == [*wheels, *rest], f"Motion checks {motion}")
        expect("92.000 mm apart" in rows["motion_track"]["detail"], rows["motion_track"]["detail"])
        parts = sorted(key for key in rows if key.startswith("component_"))
        records = ["battery_pack", "controller", "deck", "drive_motor", "drive_wheel", "glide", "marker"]
        expect(parts == [f"component_{key}" for key in records], f"Component checks {parts}")
        opened = sorted(key for key in parts if rows[key]["status"] == "manual")
        expect(opened == [key for key in parts if key != "component_deck"], f"Open records {opened}")
        coverage = rows["components"]["detail"]
        expect(coverage.endswith("0 of 6 purchased verified. Every plan part has a record."), coverage)

        listing = (run / "manifest.json").read_bytes()
        manifest = json.loads(listing)
        listed = set(manifest) == present - {"manifest.json"}
        expect(listed, "manifest.json does not list exactly the run files")
        changed = [name for name, digest in manifest.items() if sha256(run / name) != digest]
        expect(not changed, f"Files differ from manifest.json: {changed}")
        expected_id = f"001-{hashlib.sha256(listing).hexdigest()[:12]}"
        expect(self.first == expected_id, f"Printed {self.first}, manifest gives {expected_id}")
        expect(not (self.project / "releases").exists(), "A release exists before approval")

        low, high = stl_bounds((run / "print/deck.stl").read_bytes())
        size = [b - a for a, b in zip(low, high)]
        expect(abs(low[2]) <= 1e-3, f"deck.stl starts at Z = {low[2]}")
        expect(all(abs(s - t) <= 1e-3 for s, t in zip(size, (78, 84, 17.5))), f"deck.stl measures {size}")

        preview = (run / "preview.html").read_text(encoding="utf-8")
        expect(not re.search(r"https?://", preview), "preview.html references the network")
        model = re.search(r'"size":\[([^\]]*)\]', preview)
        expect(model, "preview.html has no model data")
        bounds = [float(v) for v in model.group(1).split(",")]
        expect(all(abs(s - t) <= 1e-3 for s, t in zip(bounds, (100, 84, 92))), f"Assembly bounds {bounds}")
        plan = json.loads((run / "source/plan.json").read_text(encoding="utf-8"))
        absent = [p["id"] for p in plan["parts"] if f'"id":"{p["id"]}"' not in preview]
        expect(not absent, f"preview.html lacks parts {absent}")
        self.facts["assembly_mm"] = bounds
        self.facts["measurements"] = {key: rows[key]["value"] for key in targets}
        return (
            "19 pass (8 motion), 9 manual (6 open records), 100 × 84 × 92 mm, "
            "deck.stl 78 × 84 × 17.5 mm, no release"
        )

    def review(self):
        status = self.mango("status", "status", "doodle")
        expect(f"Candidate  {self.first}" in status, "status does not report the candidate")
        review = self.mango("review", "review", "doodle")
        expect(f"Doodle  ·  review  ·  {self.first}" in review, "review does not report the candidate")
        return "both report " + self.first

    def square(self):
        run = self.project / "runs" / "001"
        record = json.loads((run / "simulation.json").read_text(encoding="utf-8"))
        inputs = {name: sha256(run / name) for name in ("source/plan.json", "assembly.step")}
        expect(record["inputs"] == inputs, f"simulation.json inputs {record['inputs']}")
        expect(record["timestep_s"] == 0.01 and record["samples"] == 801, "Unexpected sampling")
        corners = record["metrics"]["motion_corners"]
        worst = max(c["error_mm"] for c in corners["corners"])
        expect(round(worst, 2) == 0.12, f"Worst corner {worst} mm, expected about 0.12 mm")
        expect(corners["closure_mm"] < 0.005, f"Closure {corners['closure_mm']} mm")
        trace = (run / "trace.csv").read_text(encoding="utf-8").splitlines()
        expect(len(trace) == 802 and trace[-1].startswith("8.000000,"), "trace.csv is not 8 s at 0.01 s")
        svg = (run / "trajectory.svg").read_text(encoding="utf-8")
        expect(svg.startswith("<svg") and "href" not in svg, "trajectory.svg is not a standalone drawing")
        # The controller in extras/ sends exactly the commands the plan replays.
        script = self.project / "extras" / "square.py"
        output = self.command("square", [self.py, script], cwd=self.work, env=self.sandbox())
        expect("plan.json sends these 8 commands" in output, output[-300:])
        return f"worst corner {worst:.2f} mm, closure {corners['closure_mm']:.2f} mm, commands match"

    def failed_build(self):
        path = self.project / "plan.json"
        self.saved_plan = path.read_bytes()
        plan = json.loads(self.saved_plan)
        plan["parameters"]["track"] = 82
        path.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        self.mango("build-track-82", "build", "doodle", success=False)
        run = self.project / "runs" / "002"
        self.failed_report = (run / "report.json").read_bytes()
        report = json.loads(self.failed_report)
        failures = {c["id"] for c in report.get("checks", []) if c["status"] == "fail"}
        wanted = {"interference", "left_clearance", "right_clearance"}
        failed = report.get("status") == "failed" and wanted <= failures
        expect(failed, f"Run 002 failures {sorted(failures)}")
        expect(not (run / "manifest.json").exists(), "A failed run issued a manifest")
        path.write_bytes(self.saved_plan)
        return "track 82 mm fails " + ", ".join(sorted(failures))

    def rebuild(self):
        output = self.mango("rebuild", "build", "doodle")
        found = re.findall(r"Candidate\s+(\d{3}-[0-9a-f]{12})", output)
        expect(found and found[-1].startswith("003-"), "The rebuild printed no run 003 candidate")
        self.second = found[-1]
        expect(self.second != self.first, "The rebuild reused the first candidate ID")
        report = self.project / "runs" / "002" / "report.json"
        expect(report.read_bytes() == self.failed_report, "The failed run changed")
        self.facts["candidates"] = [self.first, self.second]
        return self.second

    def detached(self, source=None, candidate=None, profile="motion"):
        if source is None:
            source, candidate = self.project / "releases/v003.zip", self.second
        expect(source.is_file(), f"Missing archive {source}")
        records = self.facts.setdefault("detached", [])
        folder = self.root / f"Empty workspace {len(records)}"
        folder.mkdir()
        path = self.root / f"Approved design {len(records)}.zip"
        shutil.copyfile(source, path)
        for action in ("verify", "replay"):
            code = 2 if action == "replay" and profile == "none" else 0
            output = self.command("detached-" + action, [self.exe, "--plain", action, path, candidate],
                                  cwd=folder, env=self.sandbox(), exit_code=code)
            try:
                result = json.loads(output)
            except ValueError as exc:
                raise Failure(f"Invalid {action} JSON: {exc}") from exc
            expect(result["candidate"] == candidate and result["integrity"] == "verified", "Wrong approval")
            expect(not list(folder.iterdir()), "Detached check wrote workspace files")
        replay = result["replay"]
        for study, required in (("motion", profile != "none"), ("controller", profile == "power")):
            status = "matched" if required else "unavailable"
            expect(replay[study]["status"] == status, f"Expected {study} to be {status}")
        if profile == "power":
            expect(replay["controller"]["traces"] == 18, "Expected 18 Power traces")
        records.append({"candidate": candidate, "profile": profile, "sha256": sha256(path), **replay})
        return f"{candidate} · {profile} · {replay['status']}"

    def approve(self):
        releases = self.project / "releases"
        stale = self.mango("approve-old-id", "approve", "doodle", self.first, success=False)
        expect("exact candidate ID" in stale, "The old ID was not rejected clearly")
        expect(not list(releases.glob("*.zip")), "Rejected approval wrote an archive")

        self.mango("approve", "approve", "doodle", self.second)
        archive = releases / "v003.zip"
        expect(archive.is_file(), "No releases/v003.zip after approval")
        with zipfile.ZipFile(archive) as zipped:
            listing = zipped.read("manifest.json")
            manifest = json.loads(listing)
            names = set(zipped.namelist())
            complete = names == set(manifest) | {"manifest.json", "approval.json"}
            expect(complete, "Archive contents differ from manifest")
            bad = [n for n, d in manifest.items() if hashlib.sha256(zipped.read(n)).hexdigest() != d]
            expect(not bad, f"Archived files differ from manifest: {bad}")
            receipt = json.loads(zipped.read("approval.json"))
        expect(receipt.get("candidate") == self.second, f"Receipt names {receipt.get('candidate')}")
        archived_id = f"003-{hashlib.sha256(listing).hexdigest()[:12]}"
        expect(archived_id == self.second, "Archive manifest gives a different ID")
        digest = sha256(archive)

        repeat = self.mango("approve-again", "approve", "doodle", self.second, success=False)
        expect("already approved" in repeat, "A repeated approval was not explained")
        expect(sha256(archive) == digest, "A repeated approval changed the archive")
        expect(sorted(p.name for p in releases.iterdir()) == ["v003.zip"], "Approval left extra files")
        status = self.mango("status-approved", "status", "doodle")
        expect("Approved" in status, "status does not show the approval")
        self.facts["archive"] = {"name": archive.name, "sha256": digest, "files": len(manifest)}
        return f"old ID refused, v003.zip verified ({len(manifest)} files), second approval refused"


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--dist", type=Path, help="folder with one wheel and one sdist (default: build them)")
    parser.add_argument("--python", default="3.12", help="interpreter for the isolated environment")
    parser.add_argument("--workdir", type=Path, help="new or empty folder for outputs (default: temporary)")
    parser.add_argument("--quick", action="store_true", help="skip failure, recovery and approval")
    parser.add_argument(
        "--unlocked", action="store_true", help="resolve dependencies instead of using uv.lock"
    )
    parser.add_argument("--archive", nargs=3, action="append", default=[], metavar=("ZIP", "ID", "PROFILE"),
                        help="repeat for each approved archive (motion, power or none), skipping CAD builds")
    args = parser.parse_args(argv)
    if any(profile not in ("motion", "power", "none") for _, _, profile in args.archive):
        parser.error("Archive profile must be motion, power or none")
    for stream in (sys.stdout, sys.stderr):  # CI logs are read as UTF-8 whatever the system uses
        if callable(getattr(stream, "reconfigure", None)):
            stream.reconfigure(encoding="utf-8", errors="replace")
    root = (args.workdir or Path(tempfile.mkdtemp(prefix="mango-smoke-"))).resolve()
    if root.exists() and any(root.iterdir()):
        parser.error(f"{root} is not empty. Use a fresh folder each time.")
    if root == REPO or REPO in root.parents:
        parser.error("Choose a --workdir outside the checkout.")
    root.mkdir(parents=True, exist_ok=True)
    print(f"Mango smoke test in {root}", flush=True)

    smoke = Smoke(root, args.python, args.quick, args.unlocked)
    started = time.monotonic()
    try:
        smoke.run(args.dist, args.archive)
        outcome = "pass"
    except Failure as exc:
        outcome = "fail"
        print(f"  FAIL  {exc}", file=sys.stderr, flush=True)
    report = {
        "outcome": outcome,
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
        "seconds": round(time.monotonic() - started, 1),
        "mode": "archives" if args.archive else ("quick" if args.quick else "full"),
        **smoke.facts,
        "steps": smoke.steps,
    }
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    (root / "smoke-report.json").write_text(text, encoding="utf-8")
    print(f"{outcome.upper()}  ·  {len(smoke.steps)} steps  ·  {root / 'smoke-report.json'}", flush=True)
    return 0 if outcome == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
