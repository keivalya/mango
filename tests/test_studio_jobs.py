import io
import json
import zipfile
import tempfile
import threading
import unittest
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from mango import cli, runner, studio, workflow
from mango.studio_jobs import managed
from test_web_studio import make_run


@contextmanager
def api(project, trial=None):
    server, url = studio.server(project, trial=trial)
    origin = url.rstrip("/").rsplit("/", 1)[0]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    thread.start()

    def call(route, body=None, **headers):
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=45)
        try:
            defaults = {"Origin": origin, "Content-Type": "application/json"}
            if trial:
                defaults["X-Mango-Token"] = trial.token
            payload = body if body is None or isinstance(body, bytes) else json.dumps(body)
            conn.request("GET" if body is None else "POST", urlsplit(url).path + route,
                         payload, {**defaults, **headers})
            res = conn.getresponse()
            data = res.read()
            if res.getheader("Content-Type") == "application/json":
                data = json.loads(data)
            return res.status, data
        finally:
            conn.close()

    try:
        yield call
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_offline_launch_modes(self):
        from unittest.mock import patch

        with (
            patch("mango.studio_jobs.managed") as workspace,
            patch("mango.studio.serve") as serve,
            patch("builtins.print") as output,
        ):
            workspace.return_value.__enter__.return_value.workspace.name = "example"
            for flags, launch in (
                (["--doodle"], True),
                (["--doodle", "--plain"], False),
                (["--doodle-jobs"], False),
            ):
                self.assertEqual(cli.main(["studio", *flags]), 0)
                output.assert_called_with("Reopen with mango studio --doodle example")
                workspace.assert_called_with(None, design=None)
                self.assertEqual(serve.call_args.kwargs["launch"], launch)

    def test_read_only_and_workspace_boundary(self):
        self.assertTrue(cli.arguments(["studio", "--doodle-jobs"]).doodle_jobs)
        self.assertFalse(cli.arguments(["studio", "doodle"]).doodle_jobs)
        make_run(self.root, "001")
        with api(self.root) as call:
            self.assertIn(b'data-workspace="review"', call("")[1])
            self.assertEqual(call("jobs/session")[0], 404)
            self.assertEqual(call("doodle.json")[0], 404)
            self.assertEqual(call("jobs", {"request": "a"})[0], 404)
        for value in ("../project", "f" * 32):
            with self.assertRaises(ValueError), managed(value, self.root):
                self.fail("Opened an unmanaged project")

    def test_rejections_do_not_start_work(self):
        with managed(root=self.root) as trial, api(trial.project, trial) as call:
            with self.assertRaises(workflow.locks.Busy), managed(trial.workspace.name, self.root):
                self.fail("Opened two writers")
            self.assertEqual(call("jobs/session")[1]["token"], trial.token)
            self.assertIn(b'data-workspace="doodle"', call("")[1])
            self.assertIsNone(call("jobs/session")[1]["job"])
            status, preview = call("doodle.json")
            self.assertEqual(status, 200)
            self.assertEqual(preview["name"], "Doodle")
            self.assertTrue(all(part["points"] and part["faces"] for part in preview["meshes"]))
            self.assertIn("marker", {part["id"] for part in preview["meshes"]})
            self.assertEqual(call("latest/summary")[0], 404)
            for headers, expected in [
                ({"Origin": "null"}, 404), ({"Host": "other"}, 404),
                ({"X-Mango-Token": "bad"}, 403), ({"Content-Type": "text/plain"}, 400),
            ]:
                self.assertEqual(call("jobs", {"request": "a"}, **headers)[0], expected)
            for field in ("path", "command", "prompt", "project", "base", "operation"):
                self.assertEqual(call("jobs", {"request": "a", field: "other"})[0], 400)
            self.assertEqual(call("jobs", {"request": "x" * 2000})[0], 413)
            self.assertEqual(call("jobs/" + "e" * 32)[0], 404)
            self.assertEqual(call("jobs/session")[1]["job"], None)
            self.assertFalse((trial.project / "runs").exists())

    def test_stop_reopen_resume_and_replay(self):
        with managed(root=self.root) as trial, api(trial.project, trial) as call:
            identifier, token = trial.workspace.name, trial.token
            status, data = call("jobs", {"request": "first"})
            self.assertEqual(status, 202)
            job = data["job"]
            self.assertEqual(call("jobs", {"request": "first"})[1], data)
            self.assertEqual(call("jobs", {"request": "other"})[0], 409)
            self.assertEqual(call(f"jobs/{job}/stop", {"request": "stop"})[0], 202)
            self.assertIn(b'"interrupted"', call(f"jobs/{job}/events")[1])
        with managed(identifier, self.root) as trial, api(trial.project, trial) as call:
            self.assertEqual(call("jobs/session")[1]["job"], job)
            route = f"jobs/{job}/resume"
            self.assertEqual(call(route, {"request": "retry"}, **{"X-Mango-Token": token})[0], 403)
            status, data = call(route, {"request": "retry"})
            self.assertEqual(status, 202)
            next_job = data["job"]
            self.assertNotEqual(next_job, job)
            status, stream = call(f"jobs/{next_job}/events?after=1")
            self.assertEqual(status, 200)
            events = [json.loads(line[6:]) for line in stream.splitlines() if line.startswith(b"data: ")]
            self.assertEqual([e["sequence"] for e in events], list(range(2, len(events) + 2)))
            self.assertEqual(events[-1]["state"], "completed")
            self.assertEqual(call(f"jobs/{next_job}")[1], events[-1])
            self.assertEqual(call(f"jobs/{next_job}/events?after=999")[0], 409)
            self.assertEqual(call("latest/summary")[0], 200)

    def test_approve_and_download_exact_verified_zip(self):
        with managed(root=self.root) as trial, api(trial.project, trial) as call:
            job = call("jobs", {"request": "start"})[1]["job"]
            call(f"jobs/{job}/events")
            project = trial.project
            candidate = call("latest/summary")[1]["candidate"]
            body = {"candidate": candidate}
            self.assertEqual(call("jobs/bundle", body)[0], 409)
            self.assertEqual(call("jobs/offline", body)[0], 409)
            self.assertEqual(call("jobs/approve", body, **{"X-Mango-Token": "other"})[0], 403)
            self.assertEqual(call("jobs/approve", {**body, "path": "/tmp"})[0], 400)
            self.assertEqual(call("jobs/approve", {"candidate": "latest"})[0], 400)
            with workflow.locks.hold(project):
                self.assertEqual(call("jobs/approve", body)[0], 409)
            guide = project / "guide.md"
            original = guide.read_bytes()
            guide.write_bytes(original + b"edited")
            self.assertEqual(call("jobs/approve", body)[0], 409)
            guide.write_bytes(original)
            state = workflow.session(project)
            workflow.write_session(project, {**state, "phase": "demo"})
            self.assertEqual(call("jobs/approve", body)[0], 409)
            workflow.write_session(project, state)
            self.assertFalse((project / "releases/v001.zip").exists())
            self.assertEqual(call("jobs/approve", body), (200, body))
            self.assertEqual(call("jobs/approve", body)[0], 409)
            self.assertEqual(call("latest/summary")[1]["decision"]["state"], "approved")
            local = runner.snapshot(project)
            status, data = call("jobs/bundle", body)
            self.assertEqual(status, 200)
            self.assertEqual(data, local.archive.read_bytes())
            status, html = call("jobs/offline", body)
            self.assertEqual(status, 200)
            self.assertIn(candidate.encode(), html)
            self.assertIn(b"Content-Security-Policy", html)
            self.assertEqual(data, local.archive.read_bytes())
            with zipfile.ZipFile(io.BytesIO(data)) as source:
                self.assertEqual(json.loads(source.read("approval.json"))["candidate"], candidate)
                with zipfile.ZipFile(local.archive, "w") as changed:
                    for name in source.namelist():
                        content = source.read(name)
                        if name == "report.json":
                            content = b"!" + content[1:]
                        changed.writestr(name, content)
            self.assertEqual(call("jobs/bundle", body)[0], 409)
            self.assertEqual(call("jobs/offline", body)[0], 409)
            local.archive.write_bytes(data)
            (local.run / "guide.md").write_text("added evidence")
            self.assertEqual(call("jobs/bundle", body)[0], 409)

    def test_first_visit_doodle_is_separate_and_provider_free(self):
        from unittest.mock import patch
        from mango.design_jobs import Design

        self.enterContext(patch.object(workflow.providers, "installed", return_value=[]))
        generate = self.enterContext(patch.object(workflow.providers, "generate"))
        with managed(root=self.root, design=Design()) as trial, api(trial.project, trial) as call:
            self.assertIsNone(call("jobs/session")[1]["provider"])
            self.assertEqual(call("example/")[0], 404)
            self.assertEqual(call("jobs/example", {}, **{"X-Mango-Token": "wrong"})[0], 403)
            self.assertEqual(call("jobs/example", {"prompt": "other"})[0], 400)
            self.assertIsNone(trial.example)
            status, demo = call("jobs/example", {})
            self.assertEqual(status, 202)
            self.assertEqual(call("jobs/example", {}), (202, demo))
            self.assertIn(b'data-workspace="example"', call("example/")[1])
            first = call("example/jobs/session")[1]
            self.assertNotEqual(first["token"], trial.token)
            self.assertEqual(call("example/jobs", {"request": "x"})[0], 403)
            self.assertEqual(call("example/jobs/" + first["job"] + "/events")[0], 200)
            self.assertEqual(call("example/latest/summary")[0], 200)
            self.assertEqual(call("runs")[1], [])
            self.assertIsNone(call("jobs/session")[1]["job"])
            self.assertEqual(call("jobs/" + first["job"])[0], 404)
            generate.assert_not_called()
        with managed(demo["workspace"], root=self.root) as reopened:
            self.assertEqual(reopened.call(reopened.read, "jobs/session")["job"], first["job"])

    def test_reference_is_local_to_design_session(self):
        import hashlib
        from unittest.mock import patch
        from PIL import Image
        from mango.design_jobs import Design

        image = io.BytesIO()
        Image.new("RGB", (48, 32)).save(image, "PNG")
        data = image.getvalue()
        route = "jobs/reference/png"
        headers = {"Content-Type": "application/octet-stream"}
        with managed(root=self.root, design=Design()) as trial, api(trial.project, trial) as call:
            before = list(trial.project.rglob("*"))
            with patch("mango.providers.generate") as generate:
                status, result = call(route, data, **headers)
                self.assertEqual(status, 200)
                self.assertEqual(result["pixels"], [48, 32])
                self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())
                self.assertEqual(result["status"], "pending")
                self.assertEqual(call(route, data, **{**headers, "X-Mango-Token": "wrong"})[0], 403)
                self.assertEqual(call(route, b"broken", **headers)[0], 400)
                self.assertEqual(call(route, {"path": "/tmp/local.png"})[0], 400)
                with patch("mango.reference.MAX_BYTES", 10):
                    self.assertEqual(call(route, data, **headers)[0], 413)
                generate.assert_not_called()
            self.assertEqual(list(trial.project.rglob("*")), before)
            self.assertIsNone(trial.call(trial.jobs.latest_job))
        with managed(root=self.root) as demo, api(demo.project, demo) as call:
            self.assertEqual(call(route, data, **headers)[0], 400)

    def test_measurement_follows_version_and_survives_reopen(self):
        from unittest.mock import patch
        from PIL import Image
        from mango.design_jobs import Design
        from test_workflow import BRIEF, response

        self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        generate = self.enterContext(patch.object(workflow.providers, "generate"))
        generate.side_effect = [response(75), response(70)]
        with managed(root=self.root, design=Design()) as trial, api(trial.project, trial) as call:
            identifier = trial.workspace.name
            buf = io.BytesIO()
            Image.new("RGB", (300, 200)).save(buf, "PNG")
            receipt = call("jobs/reference/png", buf.getvalue(), **{"Content-Type": "application/octet-stream"})[1]["receipt"]
            line = "Base (image span 75 × 50 mm)."
            item = {**receipt, "meaning": "Base", "line": line, "calibration": {
                "points": [{"x": 0, "y": .5}, {"x": 1, "y": .5}], "length": 75, "unit": "mm"}}
            body = {"request": "one", "prompt": BRIEF + "\n" + line, "measurements": [item]}
            self.assertEqual(call("jobs", {**body, "prompt": BRIEF})[0], 400)
            self.assertEqual(call("jobs", {**body, "measurements": [{**item, "proof": "bad"}]})[0], 400)
            status, first = call("jobs", body)
            self.assertEqual(status, 202)
            self.assertEqual(call("jobs", body)[1], first)
            self.assertEqual(call("jobs", {"request": "one", "prompt": body["prompt"]})[0], 409)
            self.assertIn(b'"completed"', call("jobs/" + first["job"] + "/events")[1])
            base = call("latest/summary")[1]["candidate"]
            change = {"request": "two", "base": base, "prompt": "Make it 70 mm wide"}
            status, second = call("jobs", change)
            self.assertEqual(status, 202)
            self.assertIn(b'"completed"', call("jobs/" + second["job"] + "/events")[1])
            for sent in generate.await_args_list:
                self.assertNotIn(receipt["source"]["sha256"], sent.args[1])
                self.assertNotIn(receipt["proof"], sent.args[1])
        with managed(identifier, self.root, design=Design()) as trial, api(trial.project, trial) as call:
            first = call("001/summary")[1]
            latest = call("latest/summary")[1]
            self.assertNotEqual(first["candidate"], latest["candidate"])
            self.assertEqual(first["measurements"], latest["measurements"])
            self.assertEqual(first["measurements"][0]["line"], line)
            body = {"candidate": latest["candidate"]}
            self.assertEqual(call("jobs/approve", body)[0], 200)
            with zipfile.ZipFile(io.BytesIO(call("jobs/bundle", body)[1])) as bundle:
                paths = [name for name in bundle.namelist() if "mango-reference-" in name]
                self.assertEqual(len(paths), 1)
                saved = json.loads(bundle.read(paths[0]))["measurements"][0]
                self.assertEqual(saved["dimensions_mm"], [75, 50])
                self.assertEqual(saved["source"], receipt["source"])
                self.assertNotIn("proof", saved)
            (trial.project / "runs/002" / paths[0]).write_text("{}")
            self.assertEqual(call("jobs/bundle", body)[0], 409)

    def test_design_session(self):
        from unittest.mock import patch
        from mango.design_jobs import Design
        from test_workflow import BRIEF, response

        self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        generate = self.enterContext(patch.object(workflow.providers, "generate"))
        generate.side_effect = [response(75), response(70)]
        with managed(root=self.root, design=Design()) as trial, api(trial.project, trial) as call:
            identifier = trial.workspace.name
            self.assertEqual(call("jobs/session")[1]["workspace"], identifier)
            self.assertIn(b'data-workspace="design"', call("")[1])
            body = {"request": "one", "prompt": BRIEF}
            for changes in ({"prompt": " "}, {"prompt": "x"*3001}, {"path": "."}, {"model": "bad"}):
                self.assertEqual(call("jobs", {**body, **changes})[0], 400)
            generate.assert_not_awaited()
            status, first = call("jobs", body)
            self.assertEqual(status, 202)
            self.assertIn(b'"completed"', call("jobs/" + first["job"] + "/events")[1])
            base = call("latest/summary")[1]["candidate"]
            change = {"request": "two", "base": base, "prompt": "Make it 70 mm wide", "part": "base"}
            self.assertEqual(call("jobs", {**change, "part": "../base"})[0], 400)
            self.assertEqual(call("jobs", {**change, "part": "missing"})[0], 409)
            self.assertEqual(call("jobs", {**body, "part": "base"})[0], 400)
            generate.assert_awaited_once()
            status, second = call("jobs", change)
            self.assertEqual(status, 202)
            self.assertEqual(call("jobs", change)[1], second)
            self.assertIn(b'"completed"', call("jobs/" + second["job"] + "/events")[1])
            self.assertEqual(call("jobs", {**change, "request": "stale"})[0], 409)
            self.assertEqual(call("jobs", {**change, "part": "other"})[0], 409)
            self.assertIn("Revision for part base (Base plate)", generate.await_args.args[1])
            self.assertIn(BRIEF, generate.await_args.args[1])
            self.assertIn(change["prompt"], generate.await_args.args[1])
            self.assertEqual(generate.await_count, 2)
        with managed(identifier, self.root, design=Design()) as trial, api(trial.project, trial) as call:
            self.assertEqual(call("jobs/session")[1]["turns"], [BRIEF, "Base plate · Make it 70 mm wide"])
            self.assertEqual(call("jobs/session")[1]["replies"]["2"]["run"], "002")
            self.assertEqual(call("jobs/session")[1]["replies"]["2"]["part"], "base")
            self.assertEqual(len(call("runs")[1]), 2)
            self.assertEqual(call("002/model")[1]["size"][0], 70)
            # A second tab still displaying the earlier run cannot approve the newer one.
            self.assertEqual(call("jobs/approve", {"candidate": base})[0], 409)
            self.assertFalse((trial.project / "releases").exists())

    def test_correct_a_recorded_failure_and_reopen(self):
        from unittest.mock import patch
        from mango.design_jobs import Design
        from test_workflow import BRIEF, response

        self.enterContext(patch.object(workflow.providers, "installed", return_value=["codex"]))
        generate = self.enterContext(patch.object(workflow.providers, "generate"))
        generate.side_effect = [response(90)] * workflow.ATTEMPTS
        with managed(root=self.root, design=Design()) as trial, api(trial.project, trial) as call:
            identifier = trial.workspace.name
            status, created = call("jobs", {"request": "one", "prompt": BRIEF})
            self.assertIn(b'"failed"', call("jobs/" + created["job"] + "/events")[1])
            shown = call("attempts")[1]
            self.assertEqual(call("jobs/approve", {"candidate": shown[0]["attempt"]})[0], 409)
            self.assertEqual([row["id"] for row in shown], ["003", "002", "001"])
        # The failure shown before a restart can still be corrected after it.
        generate.side_effect = [response(75)]
        with managed(identifier, self.root, design=Design()) as trial, api(trial.project, trial) as call:
            self.assertEqual(call("jobs/session")[1]["job"], created["job"])
            fix = {"request": "fix", "prompt": "Keep the plate within 80 mm", "correct": created["job"],
                   "attempt": shown[0]["attempt"], "check": "base_width", "part": "base"}
            for changes in ({"check": None}, {"attempt": "003"}, {"part": "../base"}, {"base": "001-" + "a" * 12}):
                self.assertEqual(call("jobs", {**fix, **changes})[0], 400, changes)
            partial = {k: v for k, v in fix.items() if k != "part"}
            self.assertEqual(call("jobs", partial)[0], 400)
            for changes in ({"attempt": shown[1]["attempt"]}, {"part": "other"}, {"check": "other"}):
                self.assertEqual(call("jobs", {**fix, **changes, "request": "x"})[0], 409, changes)
            self.assertEqual(generate.await_count, workflow.ATTEMPTS)
            status, corrected = call("jobs", fix)
            self.assertEqual(status, 202)
            self.assertIn(b'"completed"', call("jobs/" + corrected["job"] + "/events")[1])
        with managed(identifier, self.root, design=Design()) as trial, api(trial.project, trial) as call:
            session = call("jobs/session")[1]
            self.assertEqual(session["turns"][-1], "Base plate · Keep the plate within 80 mm")
            reply = session["replies"][str(len(session["turns"]))]
            self.assertEqual(reply["corrects"], {"run": "003", "attempt": shown[0]["attempt"], "check": "base_width"})
            self.assertEqual([row["id"] for row in call("runs")[1]], ["004"])
            self.assertEqual(call("attempts")[1][0], shown[0])
            for run in ("003", "004"):
                self.assertEqual(call(run + "/summary")[0], 200)
                self.assertEqual(call(run + "/model")[0], 200)
            checks = {row["id"]: row["status"] for row in call("003/summary")[1]["decision"]["checks"]}
            self.assertEqual(checks["base_width"], "fail")
