"""Exercise the real kernel and the review boundary in disposable project copies."""

import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
DOODLE = ROOT / "examples/doodle"
SCRIPTS = ROOT / ".agents/skills/mango/scripts"
sys.path.append(str(SCRIPTS))
spec = importlib.util.spec_from_file_location("skill_runner", SCRIPTS / "mango.py")
mango = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mango)

import build123d as cad
from mango import cli, runner, studio
from plan import motion as motion_spec
from plan import validate
from synthesize import synthesize
from verify import motion_checks, print_parts, verify


def read_plan():
    return mango.load(DOODLE / "plan.json")


class PlanTests(unittest.TestCase):
    def test_bad_plans(self):
        for change in (
            lambda p: p["checks"].pop(),  # Uncovered drawing requirement
            lambda p: p["features"][0].update(depends_on=["plate"]),
            lambda p: p["parts"][0].update(id="../base"),
            lambda p: p["parts"][1].update(id="DECK"),
            lambda p: p["parameters"].update(track=float("nan")),
            lambda p: p["checks"][0].update(min=150),
            lambda p: p["checks"][0].update(part="unknown"),
            lambda p: p["checks"][2].update(b="left_wheel"),
            lambda p: p["checks"][0].update(kind="mass"),
        ):
            plan = read_plan()
            change(plan)
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate(plan)

    def test_motion(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copytree(DOODLE / "extras", root / "extras")
            script = root / "extras/square.py"
            plan = read_plan()
            for side, success in [(50, True), (60, False)]:
                plan["parameters"]["side_length"] = side
                mango.dump(root / "plan.json", plan)
                result = subprocess.run([sys.executable, script], capture_output=True, check=False)
                self.assertEqual(result.returncode == 0, success, result.stderr)


class FlagBenchmarkTests(unittest.TestCase):
    def test_approved_sweep_without_project(self):
        from tools import benchmark

        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        project = work / "flag"
        shutil.copytree(ROOT / "tests/fixtures/hinged-flag", project)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mango.build(project), 0)
            candidate = mango.token(project / "runs/001")
            mango.approve(project, candidate)
        path = work / "flag.zip"
        shutil.move(project / "releases/v001.zip", path)
        shutil.rmtree(project)
        result = benchmark.evaluate(path, candidate, "hinged-flag-v1")
        self.assertEqual(result["status"], "matched", result)
        self.assertEqual(result["manual_checks"], 1)
        arc = result["measured"]["arc"]
        self.assertEqual(arc["samples"], 101)
        self.assertLess(arc["max_tip_error_mm"], 0.000001)
        for value, expected in zip(arc["endpoint_mm"], (60, 0, 12)):
            self.assertAlmostEqual(value, expected)


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.original = Path(work.name) / "doodle"
        shutil.copytree(DOODLE, cls.original, ignore=shutil.ignore_patterns("runs", "releases"))
        with contextlib.redirect_stdout(io.StringIO()):
            if mango.build(cls.original):
                raise AssertionError("Doodle should be ready for review")

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.project = Path(work.name) / "test robot"
        shutil.copytree(self.original, self.project)
        self.run = self.project / "runs/001"
        self.candidate = mango.token(self.run)
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_doodle(self):
        report = mango.load(self.run / "report.json")
        self.assertEqual(report["status"], "review")
        checks = {row["id"]: row for row in report["checks"]}
        self.assertAlmostEqual(checks["width"]["value"], 100)
        self.assertAlmostEqual(checks["depth"]["value"], 84)
        self.assertAlmostEqual(checks["shim_space"]["value"], 0.25)
        self.assertEqual(checks["trace"]["status"], "manual")
        self.assertFalse((self.project / "releases").exists())
        self.assertEqual([p.name for p in (self.run / "print").glob("*.stl")], ["deck.stl"])
        mesh = cad.import_stl(self.run / "print/deck.stl")
        self.assertAlmostEqual(mesh.bounding_box().min.Z, 0, places=5)
        self.assertTrue((self.run / "preview.html").stat().st_size > 0)

    def test_detached_archive_replay(self):
        from mango import archive

        mango.approve(self.project, self.candidate)
        path = self.project.parent / "detached.zip"
        shutil.move(self.project / "releases/v001.zip", path)
        shutil.rmtree(self.project)
        result = archive.inspect(path, self.candidate, replay=True)
        self.assertEqual(result["replay"]["motion"]["status"], "matched")
        self.assertEqual(result["replay"]["controller"]["status"], "unavailable")
        with self.assertRaisesRegex(ValueError, "expected version"):
            archive.inspect(path, "001-000000000000")
        with patch.object(archive, "MAX_MEMBER", 1), self.assertRaisesRegex(ValueError, "limits"):
            archive.inspect(path, self.candidate)
        with zipfile.ZipFile(path) as bundle:
            members = {name: bundle.read(name) for name in bundle.namelist()}

        def write(files):
            with zipfile.ZipFile(path, "w") as bundle:
                for name, data in files.items():
                    bundle.writestr(name, data)

        for name, reason in (("../file", "Unsafe"), ("BOM.CSV", "Duplicate")):
            write({**members, name: b""})
            with self.assertRaisesRegex(ValueError, reason):
                archive.inspect(path, self.candidate)
        write({**members, "BOM.csv": b"changed"})
        with self.assertRaisesRegex(ValueError, "BOM.csv"):
            archive.inspect(path, self.candidate)

        def reseal():
            hashes = {name: mango.digest(data) for name, data in members.items()
                      if name not in ("manifest.json", "approval.json")}
            members["manifest.json"] = json.dumps(hashes).encode()
            version = "001-" + mango.digest(members["manifest.json"])[:12]
            receipt = json.loads(members["approval.json"])
            members["approval.json"] = json.dumps({**receipt, "candidate": version}).encode()
            write(members)
            return version

        from tools import benchmark

        self.assertEqual(benchmark.evaluate(path, reseal())["status"], "matched")
        original_report = members["report.json"]
        report = json.loads(original_report)
        next(row for row in report["checks"] if row["id"] == "width")["value"] = 120
        members["report.json"] = json.dumps(report).encode()
        original_bom = members["BOM.csv"]
        members["BOM.csv"] = b"".join(line for line in original_bom.splitlines(True)
                                      if not line.startswith(b"marker,"))
        version = reseal()
        self.assertEqual(archive.inspect(path, version, replay=True)["replay"]["status"], "matched")
        scored = benchmark.evaluate(path, version)
        self.assertEqual(scored["status"], "blocked")
        self.assertIn("width missing or outside limits", scored["issues"])
        self.assertTrue(any("width report disagrees with STEP" in issue for issue in scored["issues"]))
        self.assertIn("part or BOM entry missing or duplicated: marker", scored["issues"])
        members["report.json"], members["BOM.csv"] = original_report, original_bom

        members["source/model.py"] = b"raise AssertionError('never execute')"
        archive.inspect(path, reseal(), replay=True)
        # Numeric playback still agrees, but the recomputed CSV must match byte for byte.
        members["trace.csv"] = members["trace.csv"].replace(b"0.000000,", b"0.0000000,", 1)
        version = reseal()
        archive.inspect(path, version)
        with self.assertRaisesRegex(ValueError, "Motion replay differs") as error:
            archive.inspect(path, version, replay=True)
        self.assertEqual(error.exception.details["sample"], 0)
        self.assertEqual(error.exception.details["field"], "time_s")
        del members["trace.csv"]
        with self.assertRaisesRegex(ValueError, "Incomplete motion"):
            archive.inspect(path, reseal())

    def test_approve_exactly_once(self):
        with self.assertRaises(ValueError):
            mango.approve(self.project, "001-wrong")
        mango.approve(self.project, self.candidate)
        archive = self.project / "releases/v001.zip"
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(json.loads(z.read("approval.json"))["candidate"], self.candidate)
            for path, expected in json.loads(z.read("manifest.json")).items():
                self.assertEqual(mango.digest(z.read(path)), expected)
        before = archive.read_bytes()
        with self.assertRaisesRegex(FileExistsError, "already approved") as repeat:
            mango.approve(self.project, self.candidate)
        # The message names the published archive, never the private staging directory.
        self.assertNotIn("tmp", str(repeat.exception).replace(str(self.project), ""))
        self.assertEqual(archive.read_bytes(), before)
        self.assertEqual([p.name for p in archive.parent.iterdir()], ["v001.zip"])

    def test_model_failure_reports_its_last_line(self):
        (self.project / "model.py").write_text(
            "def build(params):\n    raise ValueError('deck.steps[2] cut misses the part')\n"
        )
        log = io.StringIO()
        with contextlib.redirect_stderr(log), self.assertRaisesRegex(ValueError, "misses") as error:
            mango.build(self.project)
        expected = "model.py stopped with ValueError: deck.steps[2] cut misses the part"
        self.assertEqual(str(error.exception), expected)
        self.assertEqual(mango.load(self.project / "runs/002/report.json")["error"], expected)
        self.assertIn("Traceback", log.getvalue())  # The full trace stays on the local terminal.
        # The stopped run records what it kept: its report and sources, but no geometry.
        record = mango.load(self.project / "runs/002/attempt.json")
        self.assertEqual((record["format_version"], record["run"], record["status"]), (1, "002", "failed"))
        self.assertTrue({"report.json", "source/model.py", "source/plan.json"} <= set(record["files"]))
        self.assertNotIn("assembly.step", record["files"])
        self.assertNotIn("preview.html", record["files"])

    def test_failed_archive_leaves_no_partial_release(self):
        with (
            patch.object(zipfile.ZipFile, "writestr", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            mango.approve(self.project, self.candidate)
        self.assertEqual(list((self.project / "releases").iterdir()), [])

    def test_interrupted_archive_then_retry(self):
        releases = self.project / "releases"
        with (
            patch.object(zipfile.ZipFile, "writestr", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            mango.approve(self.project, self.candidate)
        self.assertEqual(list(releases.iterdir()), [])
        # A killed process can leave its staging folder. It never counts as a release.
        stale = releases / "tmpkilled"
        stale.mkdir()
        (stale / "v001.zip").write_bytes(b"partial")
        mango.approve(self.project, self.candidate)
        with zipfile.ZipFile(releases / "v001.zip") as z:
            self.assertEqual(json.loads(z.read("approval.json"))["candidate"], self.candidate)
            for path, expected in json.loads(z.read("manifest.json")).items():
                self.assertEqual(mango.digest(z.read(path)), expected)

    def test_runs_appear_only_when_recorded(self):
        runs = self.project / "runs"
        seen = []
        original = mango.run_model

        def watched(source, step):
            seen.append(sorted(p.name for p in runs.iterdir()))
            return original(source, step)

        def killed(source, step):
            raise KeyboardInterrupt  # As a process that is killed: nothing handles it

        with patch.object(mango, "run_model", killed), self.assertRaises(KeyboardInterrupt):
            mango.build(self.project)
        self.assertEqual(sorted(p.name for p in runs.iterdir()), [".staging", "001"])
        self.assertEqual(runner.history(self.project)[0]["run"], "001")
        with patch.object(mango, "run_model", watched):
            self.assertEqual(mango.build(self.project), 0)
        # The killed build's leftovers are cleared, and the next run takes the next number.
        self.assertEqual(seen, [[".staging", "001"]])
        self.assertEqual(sorted(p.name for p in runs.iterdir()), ["001", "002"])
        self.assertTrue(mango.inspect_candidate(self.project).name == "002")

    def test_publish_refuses_a_run_that_changed(self):
        staging = self.project / "runs" / mango.STAGING
        shutil.copytree(self.run, staging / "002")
        (staging / "002/review.md").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed before it was published"):
            mango.publish(staging / "002", self.project / "runs/002")
        self.assertFalse((self.project / "runs/002").exists())
        with self.assertRaisesRegex(ValueError, "already exists"):
            mango.publish(self.run, self.project / "runs/001")

    def test_inputs_changed_during_build_issue_no_candidate(self):
        model = self.project / "model.py"
        model.write_text(
            model.read_text()
            + "\n_build = build\n\n\ndef build(params):\n"
            + "    from pathlib import Path\n"
            + "    guide = Path.cwd().parents[3] / 'guide.md'  # The project, not the staged snapshot\n"
            + "    guide.write_text(guide.read_text() + 'Edited during the build.\\n')\n"
            + "    return _build(params)\n"
        )
        self.assertEqual(mango.build(self.project), 1)
        run = self.project / "runs/002"
        report = mango.load(run / "report.json")
        self.assertEqual(report["status"], "failed")
        self.assertIn("changed during the build", report["error"])
        self.assertTrue(all(c["status"] != "fail" for c in report["checks"]))
        self.assertFalse((run / "manifest.json").exists())
        with self.assertRaises(ValueError):
            mango.inspect_candidate(self.project)

    def test_motion_matches_exported_solids(self):
        report = mango.load(self.run / "report.json")
        ids = [row["id"] for row in report["checks"]]
        motion = {row["id"]: row["status"] for row in report["checks"] if row["id"].startswith("motion_")}
        expected = ["drive_left", "drive_right", "track", "contact_glide", "tool", "ground"]
        expected += ["path", "corners"]  # The replay
        self.assertEqual(motion, {f"motion_{key}": "pass" for key in expected})
        # The replay follows the measured motion rows, together, before the plan's own checks.
        first = ids.index("motion_drive_left")
        self.assertEqual(ids[first : first + len(expected)], [f"motion_{key}" for key in expected])

        # The STEP stays as built. Each plan below declares something the solids contradict.
        assembly = cad.import_step(self.run / "assembly.step")
        parts = {shape.label: shape for shape in assembly.children}

        def failures(change):
            plan = read_plan()
            change(plan)
            validate(plan)
            return {row["id"] for row in motion_checks(plan, parts, assembly) if row["status"] == "fail"}

        def axle_y(value):
            return lambda p: [j["origin"].__setitem__(1, value) for j in p["motion"]["joints"]]

        WHEELS = {"drive_left", "drive_right"}
        for name, change, expected_failures in [
            ("wheel size", lambda p: p["parameters"].update(wheel_diameter=42), WHEELS),
            ("track", lambda p: p["parameters"].update(track=96), WHEELS | {"track"}),
            ("axle forward of the wheels", axle_y(2), WHEELS),
            ("glide", lambda p: p["motion"]["contacts"][0].update(at=[0, -35, 0]), {"contact_glide"}),
            ("tool", lambda p: p["motion"]["tool"].update(at=[3, 0, 0]), {"tool"}),
        ]:
            with self.subTest(name):
                self.assertEqual(failures(change), {f"motion_{key}" for key in expected_failures})

        # A part below the ground plane, and a plan without motion data.
        sunk = {key: shape.translate((0, 0, -1)) if key == "skid" else shape for key, shape in parts.items()}
        rows = motion_checks(read_plan(), sunk, cad.Compound(children=list(sunk.values())))
        self.assertEqual({r["id"] for r in rows if r["status"] == "fail"}, {"motion_ground"})
        plain = read_plan()
        del plain["motion"]
        self.assertEqual(motion_checks(plain, parts, assembly), [])

    def test_newer_plan_is_refused_before_a_run_exists(self):
        plan = read_plan()
        plan["format_version"] = 5
        mango.dump(self.project / "plan.json", plan)
        with self.assertRaisesRegex(ValueError, "format 5, newer"):
            mango.build(self.project)
        self.assertFalse((self.project / "runs/002").exists())

    def test_changed_design_or_output(self):
        for filename in (
            "guide.md",
            "components.json",
            "extras/square.py",
            "runs/001/source/components.json",
            "runs/001/assembly.step",
            "runs/001/source/model.py",
            "runs/001/preview.html",
            "runs/001/simulation.json",
            "runs/001/trace.csv",
            "runs/001/trajectory.svg",
        ):
            with self.subTest(filename=filename):
                path = self.project / filename
                old = path.read_bytes()
                path.write_bytes(old + b" ")
                with self.assertRaises(ValueError):
                    mango.inspect_candidate(self.project)
                path.write_bytes(old)

    def test_replay_records_its_inputs(self):
        record = mango.load(self.run / "simulation.json")
        for name in ("source/plan.json", "assembly.step"):
            self.assertEqual(record["inputs"][name], mango.digest((self.run / name).read_bytes()))
        listed = mango.load(self.run / "manifest.json")
        self.assertTrue({"simulation.json", "trace.csv", "trajectory.svg"} <= set(listed))
        review = (self.run / "review.md").read_text(encoding="utf-8")
        self.assertIn("[Trajectory](trajectory.svg)", review)
        self.assertIn("## Motion simulation", review)
        self.assertIn("Surface friction, wheel slip and traction", review)

    def test_review_and_preview_lead_with_the_shared_summary(self):
        from mango import runner

        # The terminal and Studio derive this later from the same evidence. The build must agree.
        expected = runner.summarize(runner.snapshot(self.project))
        notes = (self.run / "review.md").read_text(encoding="utf-8")
        opening, _, verification = notes.partition("## Verification")
        self.assertIn(f"**Ready for design review.** {expected['headline']}", opening)
        self.assertIn(f"**{expected['finding']['title']}.** ", opening)
        self.assertIn(f"{expected['more']} more open items below.", opening)
        self.assertIn("| Simulated · [simulation.json](simulation.json) |", opening)
        first = verification.strip().splitlines()[0]
        self.assertTrue(first.startswith("- **MANUAL**") and first.endswith(")*"), first)
        preview = (self.run / "preview.html").read_text(encoding="utf-8")
        tag = '<script type="application/json" id="summary">'
        card = json.loads(preview.partition(tag)[2].partition("</script>")[0])
        self.assertEqual(
            (card["revision"], card["state"], card["headline"], card["finding"]["title"], card["more"]),
            ("Run 001", "ready", expected["headline"], expected["finding"]["title"], expected["more"]),
        )
        # Studio still reads the model from the one tag older builds used.
        self.assertEqual(preview.count('<script type="application/json" id="model">'), 1)

    def test_drawing_dimensions_match_reimported_step(self):
        data = json.loads(studio.artifact(self.run, "dimensions", self.candidate))
        self.assertEqual(data["candidate"], self.candidate)
        assembly = cad.import_step(self.run / "assembly.step")
        for measured, expected in zip(data["size"], assembly.bounding_box().size, strict=True):
            self.assertAlmostEqual(measured, expected, places=3)
        for part in assembly.children:
            box = part.bounding_box()
            drawing = data["parts"][part.label]
            for measured, expected in zip(drawing["size"], box.size, strict=True):
                self.assertAlmostEqual(measured, expected, places=5)
            center = box.center() - assembly.bounding_box().center()
            for measured, expected in zip(drawing["center"], center, strict=True):
                self.assertAlmostEqual(measured, expected, places=5)

    def test_preview_records_its_frame(self):
        # Meshes are centred for viewing. origin_mm maps them back to the plan's coordinates.
        preview = (self.run / "preview.html").read_text(encoding="utf-8")
        tag = '<script type="application/json" id="model">'
        model = json.loads(preview.partition(tag)[2].partition("</script>")[0])
        origin = model["origin_mm"]
        meshes = {m["id"]: m["points"] for m in model["meshes"]}

        def bounds(part):
            points = meshes[part]
            return [min(p[k] for p in points) for k in range(3)], [max(p[k] for p in points) for k in range(3)]

        plan = mango.load(self.run / "source/plan.json")
        spec = motion_spec(plan)
        # Each wheel is centred on its axle, and the pen tip sits within the marker.
        for joint in ("left_axle", "right_axle"):
            low, high = bounds(spec["joints"][joint]["child"])
            axle = [a - o for a, o in zip(spec["joints"][joint]["origin"], origin)]
            for k in (1, 2):
                self.assertAlmostEqual((low[k] + high[k]) / 2, axle[k], places=2)
        low, high = bounds(spec["tool"]["part"])
        tip = [a - o for a, o in zip(spec["tool"]["at"], origin)]
        for k in range(3):
            self.assertTrue(low[k] - 0.01 <= tip[k] <= high[k] + 0.01, (k, low, high, tip))

    def test_detect_interference_then_repair(self):
        plan = read_plan()
        plan["parameters"]["track"] = 82
        mango.dump(self.project / "plan.json", plan)
        self.assertEqual(mango.build(self.project), 1)
        failed = mango.load(self.project / "runs/002/report.json")
        failures = {c["id"] for c in failed["checks"] if c["status"] == "fail"}
        self.assertTrue({"interference", "left_clearance", "right_clearance"} <= failures)
        notes = (self.project / "runs/002/review.md").read_text(encoding="utf-8")
        self.assertIn(f"**Repair needed.** {len(failures)} of ", notes)
        self.assertIn("- **FAIL**", notes.partition("## Verification")[2].strip().splitlines()[0])
        # A failed run lists every file it kept in attempt.json, never in a manifest.
        run = self.project / "runs/002"
        self.assertFalse((run / "manifest.json").exists())
        record = mango.load(run / "attempt.json")
        kept = mango.manifest(run, (p for p in mango.files(run) if p.name != "attempt.json"))
        self.assertEqual(record["files"], kept)
        self.assertTrue({"assembly.step", "preview.html", "report.json", "source/plan.json"} <= set(kept))
        newest = runner.history(self.project)[0]
        self.assertEqual((newest["run"], newest["status"], newest["candidate"]), ("002", "failed", None))
        self.assertRegex(newest["attempt"], r"^002-[0-9a-f]{12}$")
        with self.assertRaises(ValueError):
            mango.inspect_candidate(self.project)
        plan["parameters"]["track"] = 92
        mango.dump(self.project / "plan.json", plan)
        self.assertEqual(mango.build(self.project), 0)
        repaired = mango.inspect_candidate(self.project)
        self.assertEqual(repaired.name, "003")
        self.assertEqual(mango.token(self.run), self.candidate)
        with self.assertRaises(ValueError):
            mango.approve(self.project, self.candidate)

    def test_mass_and_size_use_export(self):
        plan = read_plan()
        plan["parameters"]["deck_width"] = 10
        plan["checks"][0]["max"] = 99
        for part in plan["parts"]:
            part["mass_g"] = 1
        plan["parts"][0].pop("mass_g")
        plan["parts"][0]["density_g_cm3"] = 1.2
        plan["checks"].append({"id": "weight", "kind": "mass", "requirement": "R1", "max": 100})
        validate(plan)
        parts, rows = verify(self.run / "assembly.step", plan)
        checks = {r["id"]: r for r in rows}
        self.assertEqual(checks["width"]["status"], "fail")
        self.assertAlmostEqual(checks["weight"]["value"], 8 + parts["deck"].volume * 0.0012)

    def test_only_solids_contribute_to_export_and_instances_keep_labels(self):
        model = """from build123d import Box, Pos, Compound, Rectangle
def build(params):
    body = Box(5,5,5)
    a = Compound([body, Pos(12,0,0) * Rectangle(5,5)])
    return {"a": a, "b": Pos(20,0,0) * body}
"""
        (self.project / "model.py").write_text(model)
        mango.dump(self.project / "plan.json", {"parameters": {}, "parts": [{"id": "a"}, {"id": "b"}]})
        step = self.project / "test.step"
        synthesize(self.project, step)
        parts = {p.label: p for p in cad.import_step(step).children}
        self.assertEqual(set(parts), {"a", "b"})
        self.assertAlmostEqual(parts["a"].bounding_box().size.X, 5)

    def test_reorient_and_check_print_sizes(self):
        plan = read_plan()
        plan["parts"][0]["print_rotation_deg"] = [90, 0, 0]
        parts, rows = verify(self.run / "assembly.step", plan)
        self.assertIn("bed_deck", [r["id"] for r in rows if r["status"] == "fail"])
        deck = dict(print_parts(parts, plan))["deck"].bounding_box()
        self.assertAlmostEqual(deck.min.Z, 0)
        self.assertAlmostEqual(deck.size.Z, 84)
        self.assertAlmostEqual(parts["deck"].bounding_box().size.Z, 17.5)

    def test_reject_symlink_before_execution(self):
        (self.project / "extras/link").symlink_to(self.project / "guide.md")
        with self.assertRaises(ValueError):
            mango.build(self.project)
        self.assertEqual(mango.load(self.project / "runs/002/report.json")["status"], "failed")


class ReplayTests(unittest.TestCase):
    """A design whose commands miss the requested path gets no candidate."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.project = Path(work.name) / "doodle"
        ignore = shutil.ignore_patterns("runs", "releases", "__pycache__")
        shutil.copytree(DOODLE, self.project, ignore=ignore)
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_wrong_commands_block_the_candidate(self):
        plan = read_plan()
        for command in plan["motion"]["commands"][::2]:
            command["counts"] = {"left_drive": 172, "right_drive": 172}  # 60 mm strokes
        mango.dump(self.project / "plan.json", plan)
        self.assertEqual(mango.build(self.project), 1)
        run = self.project / "runs/001"
        report = mango.load(run / "report.json")
        failed = {row["id"]: row["detail"] for row in report["checks"] if row["status"] == "fail"}
        self.assertEqual(set(failed), {"motion_path", "motion_corners"})
        self.assertIn("leaves the 1 mm corridor at 0.850 s", failed["motion_path"])
        self.assertFalse((run / "manifest.json").exists())
        self.assertTrue((run / "trajectory.svg").exists())  # Kept for the repair
        with self.assertRaises(ValueError):
            mango.inspect_candidate(self.project)
        # Plain output names the failing time and margin.
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["--plain", "review", str(self.project)]), 1)
        self.assertIn("fail       motion_corners  ·  The tool misses corner 3 of 5", out.getvalue())
        self.assertIn("motion_path: The tool leaves the 1 mm corridor at 0.850 s", err.getvalue())


if __name__ == "__main__":
    unittest.main()
