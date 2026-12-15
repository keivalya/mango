import hashlib
import json
import math
import sys
import tempfile
import threading
import unittest
import zipfile
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from mango import playback, studio

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / ".agents/skills/mango/scripts"))  # Appended, so the mango package still wins

import simulate  # noqa: E402

PLAN = {"requirements": [{"id": "R1", "text": "Stay under 120 mm."}], "checks": []}
BALANCE = {
    "status": "estimate",
    "margin_mm": 3.45,
    "margin_lower_mm": -18.3,
    "parts": [{"id": "deck", "mass_g": 35, "source": "estimated"}],
}
CHECKS = [
    {"id": "width", "requirement": "R1", "status": "pass", "value": 113, "unit": "mm", "detail": "113 mm (max 119.9)"},
    {"id": "static_balance", "status": "manual", "detail": "Estimated support margin 3.45 mm."},
]


def make_run(project, number, extra=None):
    """A recorded run whose source snapshot matches the project, as a build leaves it."""
    run = project / "runs" / number
    (run / "source").mkdir(parents=True)
    sources = {"intent.txt": b"brief", "plan.json": json.dumps(PLAN).encode(), "model.py": b"x", "guide.md": b"g"}
    for name, data in sources.items():
        (project / name).write_bytes(data)
    payloads = {
        "report.json": json.dumps({"format_version": 1, "status": "review", "checks": CHECKS}).encode(),
        "preview.html": studio.MODEL_TAG + b'{"meshes":[]}</script>',
        **{"source/" + k: v for k, v in sources.items()},
        **(extra or {}),
    }
    for name, data in payloads.items():
        (run / name).write_bytes(data)
    hashes = {k: hashlib.sha256(v).hexdigest() for k, v in payloads.items()}
    (run / "manifest.json").write_text(json.dumps(hashes))
    return number + "-" + hashlib.sha256((run / "manifest.json").read_bytes()).hexdigest()[:12]


@contextmanager
def session(project):
    httpd, url = studio.server(project)
    prefix = urlsplit(url).path

    def get(path, headers=None):
        conn = HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
        try:
            conn.request("GET", prefix + path, headers=headers or {})
            res = conn.getresponse()
            return res.status, res.read()
        finally:
            conn.close()

    with httpd:
        worker = threading.Thread(target=httpd.serve_forever, args=(0.01,))
        worker.start()
        try:
            yield get
        finally:
            httpd.shutdown()
            worker.join()


class StudioTests(unittest.TestCase):
    def test_summary_carries_same_history_and_retains_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            first = make_run(project, "001")
            with session(project) as get:
                self.assertEqual(json.loads(get("latest/summary")[1])["candidate"], first)
                second = make_run(project, "002")
                earlier = json.loads(get("001/summary")[1])
                self.assertEqual(earlier["candidate"], first)
                self.assertEqual(earlier["decision"]["state"], "previous")
                self.assertEqual(earlier["history"], json.loads(get("runs")[1]))
                self.assertEqual(earlier["history"][0]["candidate"], second)
                self.assertEqual(json.loads(get("latest/summary")[1])["candidate"], second)

    def test_invalid_receipt_does_not_break_history(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            make_run(project, "001")
            (project / "releases").mkdir()
            with zipfile.ZipFile(project / "releases/v001.zip", "w") as archive:
                archive.writestr("approval.json", "[]")
            with session(project) as get:
                summary = json.loads(get("latest/summary")[1])
                self.assertFalse(summary["history"][0]["approved"])
                self.assertFalse(summary["decision"]["approval"]["allowed"])

    def test_loopback_allowlist_and_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            run = project / "runs/001"
            (run / "source").mkdir(parents=True)
            payloads = {
                "report.json": b'{"status":"review","checks":[]}',
                "preview.html": studio.MODEL_TAG + b'{"meshes":[]}</script><script>bad()</script>',
                "source/intent.txt": b"test brief",
                "source/model.py": b"private",
            }
            for name, data in payloads.items():
                (run / name).write_bytes(data)
            hashes = {k: hashlib.sha256(v).hexdigest() for k, v in payloads.items()}
            (run / "manifest.json").write_text(json.dumps(hashes))
            httpd, url = studio.server(project)
            prefix = urlsplit(url).path

            def get(path, headers=None):
                conn = HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
                try:
                    conn.request("GET", path, headers=headers or {})
                    res = conn.getresponse()
                    return res.status, res.read()
                finally:
                    conn.close()

            with httpd:
                worker = threading.Thread(target=httpd.serve_forever, args=(0.01,))
                worker.start()
                try:
                    self.assertEqual(get(prefix + "001/model"), (200, b'{"meshes":[]}'))
                    self.assertEqual(json.loads(get(prefix + "001/summary")[1])["intent"], "test brief")
                    self.assertEqual(get("/runs")[0], 404)
                    for path in (
                        "001/source/model.py",
                        "001/preview.html",
                        "001/../report.json",
                        "002/model",
                    ):
                        self.assertEqual(get(prefix + path)[0], 404)
                    for field in ("Host", "Origin"):
                        self.assertEqual(get(prefix + "runs", {field: "example.org"})[0], 404)
                    (run / "source/intent.txt").write_text("changed")
                    self.assertEqual(get(prefix + "001/summary")[0], 404)
                    (run / "preview.html").unlink()
                    (run / "preview.html").symlink_to(run / "source/model.py")
                    self.assertEqual(get(prefix + "001/model")[0], 404)
                finally:
                    httpd.shutdown()
                    worker.join()

    def test_each_run_gets_the_shared_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            make_run(project, "001")
            make_run(project, "002", {"balance.json": json.dumps(BALANCE).encode()})
            with session(project) as get:
                runs = json.loads(get("runs")[1])
                self.assertEqual([(r["id"], r["current"], r["approved"]) for r in runs],
                                 [("002", True, False), ("001", False, False)])
                latest = json.loads(get("002/summary")[1])
                self.assertEqual(latest["requirements"], PLAN["requirements"])
                found = latest["decision"]
                self.assertEqual(found["state"], "ready")
                self.assertEqual(found["finding"]["title"], "Balance needs review")
                self.assertEqual([a["label"] for a in found["actions"]], ["Review balance", "Inspect", "Export draft"])
                # Approval stays in the terminal even when the run could be approved there.
                self.assertTrue(found["approval"]["allowed"])
                earlier = json.loads(get("001/summary")[1])["decision"]
                self.assertEqual(earlier["state"], "previous")
                self.assertEqual(earlier["actions"][0], {"id": "latest", "label": "Return to latest"})
                # A changed study is named. The rest of the run stays readable.
                (project / "runs/002/balance.json").write_text("{}")
                changed = json.loads(get("002/summary")[1])
                self.assertEqual(changed["decision"]["state"], "missing")
                self.assertIn("balance.json", changed["decision"]["headline"])
                self.assertNotIn("balance", changed)

    def test_freshness_and_new_runs_are_checked_while_open(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            make_run(project, "001")
            with session(project) as get:
                self.assertEqual(json.loads(get("001/summary")[1])["decision"]["state"], "ready")
                # An edit made while Studio is open shows on the next read, not after a restart.
                (project / "plan.json").write_text("{}")
                self.assertEqual(json.loads(get("001/summary")[1])["decision"]["state"], "stale")
                self.assertFalse(json.loads(get("runs")[1])[0]["current"])
                # A rebuild is listed first, and the earlier run points to it.
                make_run(project, "002")
                self.assertEqual([(r["id"], r["current"]) for r in json.loads(get("runs")[1])],
                                 [("002", True), ("001", False)])
                earlier = json.loads(get("001/summary")[1])["decision"]
                self.assertEqual((earlier["state"], earlier["actions"][0]["id"]), ("previous", "latest"))
                # A newer build that failed is never offered, and the newest reviewable run says so.
                (project / "runs/003").mkdir()
                (project / "runs/003/report.json").write_text(
                    json.dumps({"format_version": 1, "status": "failed", "checks": []})
                )
                self.assertEqual([r["id"] for r in json.loads(get("runs")[1])], ["002", "001"])
                self.assertEqual(get("003/summary")[0], 404)
                found = json.loads(get("002/summary")[1])["decision"]
                self.assertEqual(found["state"], "previous")
                self.assertIn("did not reach review", found["headline"])

    def test_an_approved_run_and_an_edited_design(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            candidate = make_run(project, "001")
            (project / "releases").mkdir()
            with zipfile.ZipFile(project / "releases/v001.zip", "w") as archive:
                archive.writestr("approval.json", json.dumps({"candidate": candidate}))
            with session(project) as get:
                self.assertTrue(json.loads(get("runs")[1])[0]["approved"])
                found = json.loads(get("001/summary")[1])["decision"]
                self.assertEqual((found["state"], found["revision"]), ("approved", "Run 001 · approved"))
                self.assertEqual(found["actions"][-1]["label"], "Export files")
            (project / "plan.json").write_text("{}")
            with session(project) as get:
                found = json.loads(get("001/summary")[1])["decision"]
                self.assertEqual(found["state"], "stale")
                self.assertFalse(found["approval"]["allowed"])


def sha(data):
    return hashlib.sha256(data).hexdigest()


def doodle():
    return json.loads((ROOT / "examples/doodle/plan.json").read_text(encoding="utf-8"))


def recorded(plan, step=b"assembly"):
    """The files a build saves for a replay, written by the simulator itself."""
    result = simulate.simulate(plan, {})
    source = json.dumps(plan).encode()
    inputs = {"source/plan.json": sha(source), "assembly.step": sha(step)}
    record = simulate.rounded(result.record(inputs))
    return {
        "source/plan.json": source,
        "assembly.step": step,
        "simulation.json": json.dumps(record).encode(),
        "trace.csv": simulate.trace(result.replay).encode(),
    }


def offset_doodle():
    """Doodle with its drive centre and pen moved off the origin and a different starting heading."""
    plan = doodle()
    motion = plan["motion"]
    motion["frame"]["forward"] = "-x"
    joints = {joint["id"]: joint for joint in motion["joints"]}
    joints["left_axle"]["origin"], joints["left_axle"]["axis"] = [10, -31, 20], [0, 1, 0]
    joints["right_axle"]["origin"], joints["right_axle"]["axis"] = [10, 61, 20], [0, 1, 0]
    motion["tool"]["at"] = [-7, 18, 0]
    return plan


def flag():
    """A hinged flag on a fixed base: one revolute joint, no drive and no tool."""
    return {
        "format_version": 3,
        "name": "Flag",
        "assumptions": [],
        "interfaces": [],
        "parameters": {},
        "requirements": [{"id": "R1", "text": "Wave the flag."}],
        "parts": [
            {"id": "base", "name": "Base", "material": "PLA", "process": "FDM"},
            {"id": "flag", "name": "Flag", "material": "PLA", "process": "FDM"},
        ],
        "features": [{"id": "body", "depends_on": [], "operation": "Extrude."}],
        "checks": [{"id": "wave", "requirement": "R1", "kind": "review", "method": "Wave it by hand."}],
        "motion": {
            "frame": {"forward": "+y", "origin": "Centre of the base on the ground"},
            "joints": [{"id": "hinge", "type": "revolute", "parent": "base", "child": "flag",
                        "origin": [20, 0, 10], "axis": [0, 1, 0], "limits_deg": [-5, 95]}],
            "actuators": [{"id": "servo", "part": "base", "joint": "hinge", "counts_per_rev": 360, "direction": 1}],
            "commands": [{"start_s": 0, "duration_s": 1, "counts": {"servo": 90}}],
        },
    }


def cell(lines, row, column, value):
    """Replace one value in a trace given as lines, header first."""
    cells = lines[row].split(",")
    cells[column] = value
    return lines[:row] + [",".join(cells)] + lines[row + 1 :]


class MotionTests(unittest.TestCase):
    """RUN/motion serves a recorded replay as data, checked against the run before any playback."""

    def serve(self, files):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        project = Path(folder.name)
        make_run(project, "001", files)
        context = session(project)
        get = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return project, get

    def motion(self, files):
        project, get = self.serve(files)
        status, body = get("001/motion")
        self.assertEqual(status, 200)
        return json.loads(body)

    def test_doodle_replay_matches_its_trace(self):
        files = recorded(doodle())
        project, get = self.serve(files)
        before = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
        self.assertTrue(json.loads(get("001/summary")[1])["motion"])
        found = json.loads(get("001/motion")[1])
        self.assertTrue(found["available"])
        self.assertEqual(found["units"], {"time": "s", "length": "mm", "angle": "deg"})
        self.assertEqual((found["samples"], found["duration_s"], found["timestep_s"]), (801, 8, 0.01))
        self.assertEqual(found["channels"][4:6], ["tool_x_mm", "tool_y_mm"])
        self.assertTrue(all(len(found["trace"][name]) == 801 for name in found["channels"]))
        # The pen reaches each corner of the square in order, and placement reproduces the trace.
        corners = [m for m in found["marks"] if m["kind"] == "corner"]
        self.assertEqual([m["label"] for m in corners], [f"Corner {i}" for i in range(1, 6)])
        self.assertEqual(found["placement"]["status"], "checked")
        self.assertLessEqual(found["placement"]["worst_mm"], playback.AGREE_MM)
        self.assertEqual(sorted(found["chains"]), ["left_wheel", "right_wheel"])
        self.assertEqual(found["tool"], {"part": "marker", "at": [0, 0, 0]})
        self.assertEqual(found["target"]["path"][0], found["target"]["path"][-1])
        trace = found["trace"]
        final = corners[-1]["at_s"]
        index = min(range(801), key=lambda i: abs(trace["time_s"][i] - final))
        end = found["target"]["path"][-1]
        self.assertLess(math.dist((trace["tool_x_mm"][index], trace["tool_y_mm"][index]), end), 1)
        # Reading evidence never writes to the project.
        self.assertEqual(before, {p: p.read_bytes() for p in project.rglob("*") if p.is_file()})

    def test_placement_with_an_offset_drive_and_tool_and_another_heading(self):
        found = self.motion(recorded(offset_doodle()))
        self.assertTrue(found["available"])
        self.assertEqual(found["trace"]["heading_deg"][0], 180)
        self.assertEqual((found["trace"]["x_mm"][0], found["trace"]["y_mm"][0]), (10, 15))
        self.assertEqual(found["placement"]["status"], "checked")
        self.assertLessEqual(found["placement"]["worst_mm"], playback.AGREE_MM)
        # This pen misses the square, so the first failure is marked as well as the corners.
        self.assertIn("failure", {m["kind"] for m in found["marks"]})
        times = [m["at_s"] for m in found["marks"]]
        self.assertEqual(times, sorted(times))

    def test_a_joint_without_a_tool_is_placed_but_unchecked(self):
        found = self.motion(recorded(flag()))
        self.assertTrue(found["available"])
        self.assertEqual(found["chains"], {"flag": [{"joint": "hinge", "axis": [0, 1, 0], "origin": [20, 0, 10]}]})
        self.assertEqual(found["channels"], ["time_s", "x_mm", "y_mm", "heading_deg", "hinge_deg"])
        self.assertEqual(found["placement"], {"status": "unchecked", "worst_mm": None})
        self.assertEqual((found["tool"], found["target"]), (None, None))
        self.assertAlmostEqual(found["trace"]["hinge_deg"][-1], 90)

    def test_a_tool_at_the_end_of_two_joints(self):
        # A pennant hinged on the flag about another axis carries the tool. Both joints turn at once.
        plan = flag()
        plan["parts"].append({"id": "pennant", "name": "Pennant", "material": "PLA", "process": "FDM"})
        motion = plan["motion"]
        motion["joints"].append({"id": "twist", "type": "revolute", "parent": "flag", "child": "pennant",
                                 "origin": [20, 0, 40], "axis": [0, 0, 1]})
        motion["actuators"].append({"id": "spin", "part": "flag", "joint": "twist", "counts_per_rev": 360,
                                    "direction": -1})
        motion["commands"][0]["counts"]["spin"] = 120
        motion["tool"] = {"part": "pennant", "at": [35, 6, 52]}
        found = self.motion(recorded(plan))
        self.assertEqual([link["joint"] for link in found["chains"]["pennant"]], ["hinge", "twist"])
        self.assertEqual(found["placement"]["status"], "checked")
        self.assertLessEqual(found["placement"]["worst_mm"], playback.AGREE_MM)
        start = (found["trace"]["tool_x_mm"][0], found["trace"]["tool_y_mm"][0])
        end = (found["trace"]["tool_x_mm"][-1], found["trace"]["tool_y_mm"][-1])
        self.assertGreater(math.dist(start, end), 10)  # The tool really moved

    def test_a_disagreeing_tool_column_offers_paths_only(self):
        files = recorded(doodle())
        lines = files["trace.csv"].decode().splitlines()
        shifted = [lines[0]]
        for line in lines[1:]:
            cells = line.split(",")
            cells[4] = f"{float(cells[4]) + 0.5:.6f}"
            shifted.append(",".join(cells))
        files["trace.csv"] = ("\n".join(shifted) + "\n").encode()
        found = self.motion(files)
        self.assertTrue(found["available"])
        self.assertEqual(found["placement"]["status"], "mismatch")
        self.assertAlmostEqual(found["placement"]["worst_mm"], 0.5, places=5)

    def test_unusable_records_are_refused_with_a_reason(self):
        def edit_record(change):
            files = recorded(doodle())
            record = json.loads(files["simulation.json"])
            change(record)
            files["simulation.json"] = json.dumps(record).encode()
            return files

        def edit_trace(change):
            files = recorded(doodle())
            lines = files["trace.csv"].decode().splitlines()
            files["trace.csv"] = ("\n".join(change(lines)) + "\n").encode()
            return files

        cases = {
            "unsupported format": edit_record(lambda r: r.update(format_version=2)),
            "unsupported simulator": edit_record(lambda r: r["simulator"].update(version=99)),
            "does not match source/plan.json": edit_record(lambda r: r["inputs"].update({"source/plan.json": "0" * 64})),
            "does not match assembly.step": edit_record(lambda r: r["inputs"].pop("assembly.step")),
            "unsupported number of samples": edit_record(lambda r: r.update(samples=10**7)),
            "rows do not match": edit_record(lambda r: r.update(samples=800)),
            "recorded duration": edit_record(lambda r: r.update(duration_s=9)),
            "columns do not match": edit_trace(lambda lines: [lines[0].replace("tool_x_mm", "pen_x_mm")] + lines[1:]),
            "non-finite x_mm": edit_trace(lambda lines: cell(lines, 1, 1, "nan")),
            "non-numeric y_mm": edit_trace(lambda lines: cell(lines, 5, 2, "y")),
            "does not start at 0 s": edit_trace(lambda lines: cell(lines, 1, 0, "0.005000")),
            "not in order": edit_trace(lambda lines: lines[:2] + [lines[3], lines[2]] + lines[4:]),
        }
        for reason, files in cases.items():
            with self.subTest(reason):
                found = self.motion(files)
                self.assertFalse(found["available"])
                self.assertIn(reason, found["reason"])

    def test_the_first_failure_comes_with_its_exact_pose(self):
        plan = doodle()
        for command in plan["motion"]["commands"][::2]:
            command["counts"] = {"left_drive": 172, "right_drive": 172}  # 60 mm strokes overshoot
        found = self.motion(recorded(plan))
        failures = [m for m in found["marks"] if m["kind"] == "failure"]
        self.assertEqual([m["check"] for m in failures], ["motion_path", "motion_corners"])
        self.assertEqual([m["first"] for m in failures], [True, False])
        path, corners = failures
        detail = path["failure"]
        self.assertEqual(
            {k: detail[k] for k in ("measure", "parts", "limit", "unit")},
            {"measure": "path_error", "parts": ["marker"], "limit": 1, "unit": "mm"},
        )
        self.assertGreater(detail["observed"], 1)
        # The pose is recorded at the failing instant, between two samples, with every channel.
        self.assertEqual(list(detail["sample"]), found["channels"])
        self.assertEqual(detail["sample"]["time_s"], path["at_s"])
        self.assertNotIn(path["at_s"], found["trace"]["time_s"])
        self.assertEqual(detail["sample"]["path_error_mm"], detail["observed"])
        self.assertEqual((corners["failure"]["measure"], corners["failure"]["corner"]), ("corner_error", 3))
        # Placement reproduces the recorded tool at the exact poses as well as at every sample.
        self.assertEqual(found["placement"]["status"], "checked")

        limited = flag()
        limited["motion"]["commands"][0]["counts"]["servo"] = 120
        found = self.motion(recorded(limited))
        (mark,) = [m for m in found["marks"] if m["kind"] == "failure"]
        self.assertEqual((mark["check"], mark["first"]), ("motion_limits", True))
        self.assertEqual(
            {k: mark["failure"][k] for k in ("measure", "joint", "parts", "limit", "unit")},
            {"measure": "joint_angle", "joint": "hinge", "parts": ["flag"], "limit": 95, "unit": "deg"},
        )
        self.assertAlmostEqual(mark["failure"]["sample"]["hinge_deg"], 95)

    def test_rotation_diagnosis_marks_the_first_wrong_sample(self):
        plan = flag()
        plan["motion"]["rotation"] = dict(requirement="R1", joint="hinge", degrees=-90,
                                            duration_s=1, tolerance_deg=0.001)
        mark, = self.motion(recorded(plan))["marks"]
        self.assertEqual((mark["check"], mark["at_s"], mark["first"]), ("motion_rotation", 0.01, True))
        failure = mark["failure"]
        self.assertEqual((failure["measure"], failure["parts"]), ("rotation_angle", ["flag"]))
        self.assertEqual((failure["observed"], failure["limit"]), (0.9, -0.9))

    def test_rotation_archive_recomputes_the_check_even_if_trace_is_consistent(self):
        from types import SimpleNamespace
        from mango import archive_replay, replay_diff

        plan = flag()
        target = dict(requirement="R1", joint="hinge", degrees=90, duration_s=1, tolerance_deg=0.001)
        plan["motion"]["rotation"] = target
        files = recorded(plan)
        record = json.loads(files["simulation.json"])
        bundle = SimpleNamespace(json=lambda _: record, read=files.__getitem__,
                                 hashes={name: sha(data) for name, data in files.items()})
        self.assertEqual(archive_replay._motion(bundle, plan)["status"], "matched")
        record["metrics"]["motion_rotation"]["angle_deg"] = 45
        with self.assertRaises(replay_diff.Mismatch):
            archive_replay._motion(bundle, plan)
        target["degrees"] = -90
        files.update(recorded(plan))
        record = json.loads(files["simulation.json"])
        bundle.hashes = {name: sha(data) for name, data in files.items()}
        with self.assertRaisesRegex(ValueError, "misses the requested rotation"):
            archive_replay._motion(bundle, plan)

    def test_obstacles_are_served_for_drawing(self):
        plan = doodle()
        plan["format_version"] = 3
        plan["motion"]["obstacles"] = [
            {"id": "block", "requirement": "R4", "box": {"min": [-10, 70, 0], "max": [10, 80, 30]}},
            {"id": "post", "requirement": "R4", "clearance": 3, "cylinder": {"at": [60, 50], "radius": 5, "height": 40}},
        ]
        found = self.motion(recorded(plan))
        self.assertEqual(found["obstacles"], [
            {"id": "block", "requirement": "R4", "clearance_mm": 0, "box": {"min": [-10, 70, 0], "max": [10, 80, 30]}},
            {"id": "post", "requirement": "R4", "clearance_mm": 3, "cylinder": {"at": [60, 50], "radius": 5, "height": 40}},
        ])
        self.assertEqual(self.motion(recorded(doodle()))["obstacles"], [])

    def test_failure_records_are_checked_like_the_trace(self):
        plan = doodle()
        for command in plan["motion"]["commands"][::2]:
            command["counts"] = {"left_drive": 172, "right_drive": 172}

        def edit(change):
            files = recorded(plan)
            record = json.loads(files["simulation.json"])
            change(record["metrics"]["motion_path"])
            files["simulation.json"] = json.dumps(record).encode()
            return files

        # A record from before failures were described marks the time and says nothing more.
        found = self.motion(edit(lambda m: m.pop("failure")))
        mark = next(m for m in found["marks"] if m["kind"] == "failure")
        self.assertEqual((mark["check"], mark["first"], mark["failure"]), ("motion_path", True, None))
        # A recorded pose the placement rule cannot reproduce offers paths only.
        def nudge(metrics, name, by):
            metrics["failure"]["sample"][name] += by

        found = self.motion(edit(lambda m: nudge(m, "tool_x_mm", 0.5)))
        self.assertEqual(found["placement"]["status"], "mismatch")

        unsupported = "unsupported failure for motion_path"
        cases = {
            "another check's measure": (lambda m: m["failure"].update(measure="gap"), unsupported),
            "another unit": (lambda m: m["failure"].update(unit="deg"), unsupported),
            "an unknown part": (lambda m: m["failure"].update(parts=["ghost"]), unsupported),
            "no parts": (lambda m: m["failure"].update(parts=[]), unsupported),
            "a value that is not a number": (lambda m: m["failure"].update(observed="1.2"), unsupported),
            "a missing channel": (lambda m: m["failure"]["sample"].pop("left_axle_deg"), unsupported),
            "a pose at another time": (lambda m: nudge(m, "time_s", 0.01), unsupported),
            "a failure after the end": (lambda m: m.update(failed_at_s=99), "failing outside the replay"),
        }
        for name, (change, reason) in cases.items():
            with self.subTest(name):
                found = self.motion(edit(change))
                self.assertFalse(found["available"])
                self.assertIn(reason, found["reason"])

    def test_changed_oversized_or_absent_evidence(self):
        files = recorded(doodle())
        project, get = self.serve(files)
        (project / "runs/001/trace.csv").write_bytes(files["trace.csv"] + b"0,0,0,0,0,0,0,0,0\n")
        found = json.loads(get("001/motion")[1])
        self.assertFalse(found["available"])
        self.assertIn("differs from this run's manifest", found["reason"])
        self.assertIn("Rebuild", found["reason"])
        with patch.object(playback, "MAX_TRACE_BYTES", 1000):
            found = self.motion(recorded(doodle()))
        self.assertFalse(found["available"])
        self.assertIn("larger than supported", found["reason"])
        static = self.serve({})[1]
        self.assertFalse(json.loads(static("001/summary")[1])["motion"])
        self.assertEqual(json.loads(static("001/motion")[1]),
                         {"format_version": 1, "available": False, "reason": "This run has no motion record."})



FAILED = [{"id": "width", "requirement": "R1", "status": "fail", "value": 125, "unit": "mm", "detail": "125 mm (max 119.9)"}]


def make_attempt(project, number, extra=None, report=None, geometry=True):
    """A failed run as a build leaves it: no manifest, and attempt.json listing what it kept."""
    run = project / "runs" / number
    (run / "source").mkdir(parents=True)
    sources = {"intent.txt": b"brief", "plan.json": json.dumps(PLAN).encode(), "model.py": b"x", "guide.md": b"g"}
    for name, data in sources.items():
        (project / name).write_bytes(data)
    report = report or {"format_version": 1, "status": "failed", "checks": FAILED}
    payloads = {
        "report.json": json.dumps(report).encode(),
        **({"preview.html": studio.MODEL_TAG + b'{"meshes":[]}</script>'} if geometry else {}),
        **{"source/" + k: v for k, v in sources.items()},
        **(extra or {}),
    }
    for name, data in payloads.items():
        (run / name).write_bytes(data)
    record = {"format_version": 1, "run": number, "status": "failed", "files": {k: sha(v) for k, v in payloads.items()}}
    (run / "attempt.json").write_text(json.dumps(record))
    return number + "-" + sha((run / "attempt.json").read_bytes())[:12]


class AttemptTests(unittest.TestCase):
    """A failed run's recorded evidence opens for review, apart from candidates and approval."""

    def project(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def read(self, get, path):
        status, body = get(path)
        self.assertEqual(status, 200, path)
        return json.loads(body)

    def test_a_failed_run_is_listed_apart_and_never_approvable(self):
        project = self.project()
        make_run(project, "001")
        attempt = make_attempt(project, "002")
        before = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
        with session(project) as get:
            self.assertEqual([row["id"] for row in self.read(get, "runs")], ["001"])
            with patch.object(studio, "contexts", side_effect=AssertionError("unrelated review")):
                self.assertEqual(self.read(get, "attempts"), [{"id": "002", "attempt": attempt}])
            # The reviewable run stays the default, labelled earlier, and points at the failure.
            earlier = self.read(get, "latest/summary")
            self.assertEqual(earlier["attempts"], [{"id": "002", "attempt": attempt}])
            self.assertEqual(earlier["decision"]["state"], "previous")
            self.assertIn("Run 002, the latest, did not reach review", earlier["decision"]["headline"])
            self.assertEqual(earlier["decision"]["actions"][0], {"id": "attempt", "label": "See what failed", "run": "002"})
            failed = self.read(get, "002/summary")
            self.assertEqual((failed["candidate"], failed["attempt"], failed["geometry"]), (None, attempt, True))
            decision = failed["decision"]
            self.assertEqual((decision["state"], decision["revision"]), ("failed", "Run 002 · failed"))
            self.assertEqual(decision["headline"], "1 of 1 automatic checks failed.")
            self.assertEqual(decision["approval"], {"allowed": False, "reason": "A failed run cannot be approved."})
            self.assertEqual([a["id"] for a in decision["actions"]], ["review", "inspect", "reviewable"])
            self.assertEqual(decision["actions"][2], {"id": "reviewable", "label": "Back to run 001", "run": "001"})
            self.assertEqual(get("002/model")[0], 200)
            self.assertEqual(get("002/manifest.json")[0], 404)  # A failed run has no candidate listing
            self.assertEqual(get("003/summary")[0], 404)
        self.assertEqual(before, {p: p.read_bytes() for p in project.rglob("*") if p.is_file()})

    def test_a_build_that_stopped_offers_a_diagnostic_summary(self):
        project = self.project()
        error = "model.py stopped with ValueError: deck.steps[2] cut misses the part"
        make_attempt(project, "001", report={"format_version": 1, "status": "failed", "error": error}, geometry=False)
        with session(project) as get:  # A failed first build still opens, on its own evidence
            failed = self.read(get, "latest/summary")
            decision = failed["decision"]
            self.assertEqual((failed["geometry"], failed["motion"], failed["checks"]), (False, False, []))
            self.assertEqual(decision["headline"], "The build stopped before review.")
            self.assertEqual(decision["finding"]["title"], "Build stopped")
            self.assertEqual([a["id"] for a in decision["actions"]], ["review"])
            self.assertEqual(get("001/model")[0], 404)

    def test_a_failed_replay_plays_with_its_failure_marked(self):
        plan = doodle()
        plan["motion"]["target"]["path"][2] = [-50, 56]  # The third corner moves, so one side drifts
        project = self.project()
        make_run(project, "001")
        make_attempt(project, "002", recorded(plan))
        with session(project) as get:
            self.assertTrue(self.read(get, "002/summary")["motion"])
            motion = self.read(get, "002/motion")
        self.assertTrue(motion["available"])
        failure = next(m for m in motion["marks"] if m["kind"] == "failure" and m["check"] == "motion_path")
        self.assertGreater(failure["at_s"], 2)
        self.assertLess(failure["at_s"], 3)

    def test_unsupported_or_changed_records_are_refused(self):
        project = self.project()
        make_run(project, "001")
        record = project / "runs/002/attempt.json"
        make_attempt(project, "002")
        valid = json.loads(record.read_text())
        for broken in (
            {**valid, "run": "003"},
            {**valid, "status": "review"},
            {**valid, "format_version": 2},
            {**valid, "files": {**valid["files"], "attempt.json": "0" * 64}},
            {**valid, "files": {"report.json": "short"}},
        ):
            record.write_text(json.dumps(broken))
            with session(project) as get:
                self.assertEqual(self.read(get, "attempts"), [], broken)
        record.write_text(json.dumps(valid))
        # A report that says review is never treated as a failed run, with or without a record.
        report = project / "runs/002/report.json"
        original = report.read_bytes()
        report.write_text(json.dumps({"format_version": 1, "status": "review", "checks": CHECKS}))
        with session(project) as get:
            self.assertEqual((self.read(get, "attempts"), len(self.read(get, "runs"))), ([], 1))
        report.write_bytes(original)
        with session(project) as get:
            self.assertEqual(len(self.read(get, "attempts")), 1)
            report.write_bytes(original + b" ")  # Evidence changed after listing
            self.assertEqual(get("002/summary")[0], 404)
            report.write_bytes(original)
            record.write_text(json.dumps(valid, indent=1))  # The record itself changed after listing
            self.assertEqual(get("002/summary")[0], 404)
