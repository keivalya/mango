"""Opt-in transport for one managed workspace, independent of review sessions."""

import asyncio
import json
import re
import secrets
import threading
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import asdict
from pathlib import Path

from . import board_change, drive, measurements, providers, reference_drive, studio_release, workflow
from . import project_store as store
from .doodle_jobs import Doodle
from .jobs import Command, Conflict, Jobs, Rejection

ID = r"[0-9a-f]{32}"
LIMIT = 1024


class Transport:
    """HTTP worker threads dispatch to the one loop that owns SQLite and the tasks."""

    desktop = False

    def __init__(self, loop, workspace, design, *, project=None):
        self.design = design
        self.loop = loop
        self.workspace = workspace
        self.project = project if project is not None else workspace / "project"
        self.measurement_key = secrets.token_bytes(32)
        self.token = secrets.token_urlsafe(32)
        self.closed = threading.Event()
        self.account_action = threading.Lock()
        self.resources = ExitStack()
        self.example = None

    def call(self, fn, *args):
        if self.closed.is_set():
            raise Conflict("Session closed")

        async def dispatch():
            if self.closed.is_set():
                raise Conflict("Session closed")
            return fn(*args)

        return asyncio.run_coroutine_threadsafe(dispatch(), self.loop).result(timeout=10)

    def start(self):
        self.jobs = Jobs(self.workspace.name, self.project, self.workspace / "jobs.db", self.design or Doodle())
        self.jobs.recover()

    async def shutdown(self):
        self.closed.set()
        tasks = list(self.jobs.tasks.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.jobs.db.close()
        self.resources.close()

    def completed_run(self):
        job = self.jobs.latest_job()
        if job:
            event = self.jobs.status(job)
            if event.state == "completed":
                return event.run
        return None

    def _account(self, state, latest_job):
        """Live provider availability and in-memory recovery state. Never saved to project files."""
        preferred = self.design.provider or state.get("provider")
        model = self.design.model if self.design.provider else self.design.model or state.get("model")
        info = providers.status(preferred, model)
        if info["available"] and latest_job:
            with suppress(Conflict):
                last = self.jobs.status(latest_job)
                if last.state == "interrupted":
                    code = providers.error_code(last.message)
                    if code and code != "missing":
                        info["state"] = code
        info["needs_provider"] = state.get("phase") not in {"publish", "build"}
        return info

    def project_state(self):
        return store.session(self.project)

    def login_target(self, expected):
        """Bind a user action to the same provider and request the window displayed."""
        if self.jobs.tasks:
            raise Conflict("A request is running")
        job = self.jobs.latest_job()
        info = self._account(self.project_state(), job)
        if expected and (expected["job"] != job or expected["provider"] != info["provider"]):
            raise Conflict("Refresh the current project")
        if not info["provider"] or not info["available"] or info["provider"] not in providers.LOGIN_COMMANDS:
            raise Rejection("provider", "Provider unavailable")
        return info["provider"]

    def provider_request(self, route, body):
        # Older login clients send {}. A status check always names the displayed
        # session. The server alone selects the executable and its arguments.
        checking = route == "jobs/provider/check"
        if (checking or body != {}) and (not isinstance(body, dict) or set(body) != {"job", "provider"}):
            raise ValueError
        if not self.account_action.acquire(blocking=False):
            raise Conflict("Account action in progress")
        try:
            selected = self.call(self.login_target, body)
            if checking:
                return {"state": providers.sign_in_status(selected)}
            return providers.launch_login(selected)
        except providers.ProviderError as exc:
            raise Rejection("provider", "Provider unavailable") from exc
        finally:
            self.account_action.release()

    def read(self, route):
        if route == "jobs/session":
            session = {"token": self.token, "job": self.jobs.latest_job()}
            if self.design:
                state = self.project_state()
                session["workspace"] = self.jobs.project_id
                with suppress(ValueError, OSError, KeyError, TypeError):
                    slots = board_change.choices(self.project, state)
                    if slots:
                        session["slots"] = slots
                        session["drivers"] = drive.drivers()
                        change = state.get("board_change")
                        if change and change["operation"] == "swap" and session["job"] == state.get("attempt"):
                            session["undoBoard"] = state["attempt"]
                session["turns"] = workflow.conversation(state)
                session["replies"] = state.get("replies", {})
                account = self._account(state, session["job"])
                session["provider"] = account["provider"] if account["available"] else None
                session["account"] = account
                if self.desktop:
                    account["can_check"] = account["provider"] in providers.STATUS_COMMANDS
                    if state.get("phase") == "design":
                        session["pendingPrompt"] = state.get("request", "")
            elif (state := store.session(self.project)).get("motor"):
                session["motors"] = drive.choices()
                if (self.workspace / "boards").is_dir():
                    session["drivers"] = reference_drive.offered()
                fields = ("job", "operation", "part", "from", "to", "base", "run", "status")
                if state.get("changes"):
                    last = state["changes"][-1]
                    session["change"] = {key: last.get(key) for key in fields}
                    session["change"]["undo"] = None
                    # The candidate an undo starts from, while this change can still be undone. Studio offers no
                    # undo of an undo: choosing the part again repeats the change.
                    if state.get("phase") == "done" and last.get("operation") != "undo":
                        with suppress(Conflict):
                            Doodle.undoable(state, last["job"])
                            session["change"]["undo"] = Doodle().candidate(self.project)
                if state.get("change"):  # Being rebuilt. Studio keeps the base run on screen meanwhile.
                    session["pending"] = {key: state["change"].get(key) for key in fields[1:6]}
            return session
        match = re.fullmatch(r"jobs/board/([A-Za-z0-9_-]{1,64})/([0-9]{1,12})", route)
        if self.design and match:
            part, number = match.groups()
            state = store.session(self.project)
            if part not in board_change.choices(self.project, state):
                raise KeyError
            candidate = self.design.candidate(self.project)
            if not candidate:
                raise KeyError
            check, _ = board_change.preview(self.project, candidate, part, number)
            return check
        match = re.fullmatch(r"jobs/proposal/(driver|motor)/([0-9A-Za-z_-]{1,64})", route)
        if match:
            # Checks the newest reviewed run. Reading it never writes or starts work.
            part, number = match.groups()
            if self.design or not store.session(self.project).get("motor"):
                raise KeyError
            if part == "driver" and (not (self.workspace / "boards").is_dir()
                                     or number not in {board["number"] for board in reference_drive.offered()}):
                raise KeyError
            if part == "motor" and number not in drive.motor_numbers():
                raise KeyError
            candidate = Doodle().candidate(self.project)
            if not candidate:
                raise KeyError
            check = reference_drive.propose if part == "driver" else reference_drive.propose_motor
            return check(self.project, candidate, number)
        match = re.fullmatch(f"jobs/({ID})", route)
        if not match:
            raise KeyError
        return asdict(self.jobs.status(match[1]))

    def submit(self, route, body):
        # Serialized on the design loop. A retry or second tab shares one isolated demo.
        if self.design and route == "jobs/example":
            if body != {}:
                raise ValueError
            if self.example is None:
                if self.jobs.latest_job():
                    raise Conflict("Start Doodle from a blank design")
                with ExitStack() as resources:
                    demo = resources.enter_context(managed(root=self.workspace.parent.parent))
                    demo.call(demo.submit, "jobs", {"request": "example"})
                    self.resources.enter_context(resources.pop_all())
                    self.example = demo
            return {"workspace": self.example.workspace.name}
        match = re.fullmatch(f"jobs(?:/({ID})/(stop|resume))?", route)
        if not match:
            raise KeyError
        target, operation = match.groups()
        fields = {"request"}
        records = ""
        prompt, base, part, attempt, check = "", "", "", "", ""
        if not isinstance(body, dict):
            raise ValueError
        if self.design and not operation and "board" in body:
            fields.update(("board", "part", "base"))
            prompt, part, base = body["board"], body.get("part"), body.get("base")
            drive.driver(prompt)
            if (not store.schema.identifier(part) or not isinstance(base, str)
                    or not re.fullmatch(r"[0-9]{3,}-[a-f0-9]{12}", base)):
                raise ValueError
            operation = "swap"
        elif self.design and not operation and "undo" not in body:
            fields.add("prompt")
            prompt = body.get("prompt")
            if (not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 3000
                    or "\0" in prompt):
                raise ValueError
            prompt.encode("utf-8")
            if "measurements" in body:
                fields.add("measurements")
                records = measurements.confirmed(body["measurements"], prompt, self.measurement_key)
            if "correct" in body:
                fields.add("correct")
                target = body["correct"]
                if not isinstance(target, str) or not re.fullmatch(ID, target):
                    raise ValueError
                operation = "correct"
                if "attempt" in body:  # A failure shown in Studio, answered for one part
                    fields.update(("attempt", "check", "part"))
                    attempt, check, part = body["attempt"], body.get("check"), body.get("part")
                    if (not isinstance(attempt, str) or not re.fullmatch(r"[0-9]{3,}-[a-f0-9]{12}", attempt)
                            or not store.schema.identifier(check) or not store.schema.identifier(part)):
                        raise ValueError
            elif "base" in body:
                fields.add("base")
                base = body["base"]
                if not isinstance(base, str) or not re.fullmatch(r"[0-9]{3,}-[a-f0-9]{12}", base):
                    raise ValueError
                operation = "revise"
                if "part" in body:
                    fields.add("part")
                    part = body["part"]
                    if not store.schema.identifier(part):
                        raise ValueError
        elif not operation and "undo" in body:
            fields.update(("undo", "base"))
            target, base = body["undo"], body.get("base")
            if not isinstance(target, str) or not re.fullmatch(ID, target):
                raise ValueError
            if not isinstance(base, str) or not re.fullmatch(r"[0-9]{3,}-[a-f0-9]{12}", base):
                raise ValueError
            operation = "undo"
        elif not operation and ("motor" in body or "driver" in body):
            field = "driver" if "driver" in body else "motor"
            fields.update((field, "base"))
            prompt, base = body[field], body.get("base")
            if field == "driver":
                drive.driver(prompt)
                part = "driver"
            elif prompt not in drive.motor_numbers():
                raise ValueError
            if not isinstance(base, str) or not re.fullmatch(
                r"[0-9]{3,}-[a-f0-9]{12}", base
            ):
                raise ValueError
            operation = "revise"
        elif not operation:
            prompt = Doodle.prompt
        if set(body) != fields:
            raise ValueError
        request = body["request"]
        if not isinstance(request, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request):
            raise ValueError
        command = Command(
            self.jobs.project_id, request, operation or "create",
            prompt=prompt, base=base, target=target or "", part=part, attempt=attempt, check=check, measurements=records,
        )
        return {"job": self.jobs.submit(command)}

    def post(self, handler, route):
        headers = handler.headers
        tokens = headers.get_all("X-Mango-Token", [])
        if len(tokens) != 1 or not secrets.compare_digest(tokens[0].encode(), self.token.encode()):
            handler.send_error(403)
            return
        reference_route = re.fullmatch(r"jobs/reference/(png|jpeg|step)", route) if self.design else None
        mime = "application/octet-stream" if reference_route else "application/json"
        limit = 16384 if self.design else LIMIT
        if route == "jobs/draft" and self.design:
            limit = 65536  # Two full drafts, including JSON escapes.
        if reference_route:
            from . import reference

            limit = reference.MAX_BYTES
        lengths = headers.get_all("Content-Length", [])
        if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0])
                or "Transfer-Encoding" in headers or headers.get_content_type() != mime):
            handler.send_error(400)
            return
        size = int(lengths[0])
        if size > limit:
            handler.send_error(413)
            return
        try:
            handler.connection.settimeout(5)
            data = handler.rfile.read(size)
            if len(data) != size:
                raise ValueError
            if reference_route:
                record = reference.inspect_bytes(data, "." + reference_route[1])
                record["receipt"] = measurements.inspected(record, self.measurement_key)
                return handler.reply(json.dumps(record).encode())
            body = json.loads(data.decode("utf-8"))
            if self.design and (route == "jobs/provider/login" or (self.desktop and route == "jobs/provider/check")):
                return handler.reply(json.dumps(self.provider_request(route, body)).encode())
            if route in {"jobs/approve", "jobs/bundle", "jobs/offline"}:
                download = route != "jobs/approve"
                result = studio_release.release(self, body, download=download)
                if route == "jobs/offline":
                    from . import offline

                    return handler.reply(offline.render(result), "text/html", f"v{body['candidate'].split('-')[0]}.html")
                if download:
                    return handler.reply(result, "application/zip", f"v{body['candidate'].split('-')[0]}.zip")
                return handler.reply(json.dumps(result).encode())
            result = self.call(self.submit, route, body)
        except Rejection as exc:
            handler.reply(json.dumps({"reason": exc.reason}).encode(), status=409)
        except (Conflict, store.locks.Busy):
            handler.send_error(409)
        except KeyError:
            handler.send_error(404)
        except (ValueError, RecursionError):
            handler.send_error(400)
        except (OSError, RuntimeError):
            handler.send_error(503)
        else:
            handler.reply(json.dumps(result).encode(), status=202)

    def stream(self, handler, route):
        match = re.fullmatch(rf"jobs/({ID})/events(?:\?after=([0-9]{{1,12}}))?", route)
        if not match:
            raise KeyError
        job = match[1]
        after = int(match[2] or 0)
        current = self.call(self.jobs.status, job)
        if after > current.sequence:
            handler.send_error(409)
            return
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.end_headers()
        try:
            while not self.closed.is_set():
                events = self.call(self.jobs.events, job, after)
                for event in events:
                    after = event.sequence
                    data = json.dumps(asdict(event))
                    handler.wfile.write(f"id: {after}\ndata: {data}\n\n".encode())
                    current = event
                if current.state in {"interrupted", "completed", "failed"}:
                    return
                self.closed.wait(0.2)
        except (OSError, RuntimeError, Conflict):
            return  # A detached listener never cancels the build.


@contextmanager
def managed(identifier=None, root=None, *, design=None, cad_dir=None, power=False, motor=None, board="2130"):
    if (cad_dir or power or motor or board != "2130") and (identifier or design):
        raise ValueError("Motor options require a new Doodle workspace")
    root = root or Path.home() / ".mango" / "studio"
    if design:
        root = root / "designs"
    if identifier is not None and not re.fullmatch(ID, identifier):
        raise ValueError("Expected a managed workspace ID")
    workspace = root / (identifier or secrets.token_hex(16))
    if identifier is None:
        models = {}
        boards = reference_drive.offered() if cad_dir else []
        if boards and all((cad_dir / reference_drive.board_file(b["number"])).is_file() for b in boards):
            # Inactive geometry stays outside the project and its release ZIP.
            models = {reference_drive.board_file(b["number"]): drive.vendor_bytes(
                cad_dir / reference_drive.board_file(b["number"]), b) for b in boards}
        workspace.mkdir(mode=0o700, parents=True)
        if design:
            (workspace / "project").mkdir()
        else:
            workflow.demo(workspace / "project", cad_dir, power=power, motor=motor, board=board)
            if models:
                folder = workspace / "boards"
                folder.mkdir()
                for name, data in models.items():
                    store.write(folder / name, data)
    elif (workspace.is_symlink() or (workspace / "project").is_symlink()
          or (workspace / "jobs.db").is_symlink() or not (workspace / "jobs.db").is_file()
          or not (workspace / "project").is_dir()):
        raise ValueError("Unknown Studio workspace")

    # Separate from the project writer lock, which each build acquires itself.
    with store.locks.hold(workspace), _running(workspace, design) as transport:
        yield transport


@contextmanager
def _running(workspace, design, *, transport_type=Transport, **options):
    loop = asyncio.new_event_loop()
    transport = transport_type(loop, workspace, design, **options)
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        transport.call(transport.start)
        yield transport
    finally:
        try:
            if hasattr(transport, "jobs"):
                asyncio.run_coroutine_threadsafe(transport.shutdown(), loop).result()
        finally:
            loop.call_soon_threadsafe(loop.stop)
            thread.join()
            loop.close()
