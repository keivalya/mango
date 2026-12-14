"""Read-only project review with a separate opt-in managed Doodle trial."""

import gzip
import hashlib
import json
import secrets
import threading
import webbrowser
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zipfile import BadZipFile

from . import SKILL, measurements, playback, runner

ASSETS = Path(__file__).parent / "web"
STATIC = {
    "": ("index.html", "text/html"),
    "studio.css": ("studio.css", "text/css"),
    "reference.js": ("reference.js", "text/javascript"),
    "composer.js": ("composer.js", "text/javascript"),
    "studio.js": ("studio.js", "text/javascript"),
    "dimensions.js": ("dimensions.js", "text/javascript"),
    "drive.js": ("drive.js", "text/javascript"),
    "release.js": ("release.js", "text/javascript"),
    "motion.js": ("motion.js", "text/javascript"),
    "viewport.js": ("viewport.js", "text/javascript"),
}
DOWNLOADS = {
    "assembly.step",
    "costs.csv",
    "energy.csv",
    "connections.csv",
    "balance.json",
    "quantities.csv",
}
MODEL_TAG = b'<script type="application/json" id="model">'


def encode(data):
    return json.dumps(data, allow_nan=False, separators=(",", ":")).encode()


def read(run, name, hashes=None, limit=None):
    # All names here are code constants, never manifest-supplied paths.
    path = run / name
    if any(p.is_symlink() for p in (run.parent, run, path.parent, path)) or not path.is_file():
        raise ValueError("Missing or linked artifact")
    if limit is not None and path.stat().st_size > limit:
        raise ValueError("Artifact larger than supported")  # Refuse before reading it
    data = path.read_bytes()
    if hashes is not None and hashlib.sha256(data).hexdigest() != hashes.get(name):
        raise ValueError("Artifact differs from manifest")
    return data


def optional(run, name, hashes, missing):
    """Read a recorded study. A changed or absent file is reported, not silently skipped."""
    if name not in hashes:
        return None
    try:
        return json.loads(read(run, name, hashes))
    except (ValueError, OSError):
        missing.append(name)
        return None


def artifact(run, name, identity, context=None, history=None, failed=None, attempt=False):
    """One route of a run, pinned by its candidate's manifest or, for a failed run, its record."""
    listing = read(run, runner.ATTEMPT if attempt else "manifest.json")
    if identity != run.name + "-" + hashlib.sha256(listing).hexdigest()[:12]:
        raise ValueError("Run changed. Restart Studio.")
    hashes = runner.attempt_files(listing, run.name) if attempt else json.loads(listing)
    if name == "manifest.json" and not attempt:
        return listing
    if name in DOWNLOADS:
        return read(run, name, hashes)
    if name in ("model", "dimensions"):
        # Older builds embed centered meshes in an offline HTML viewer. Extract JSON only.
        data = read(run, "preview.html", hashes).partition(MODEL_TAG)[2].partition(b"</script>")[0]
        model = json.loads(data)
        if name == "dimensions" or "part_bounds_mm" in model:
            from .dimensions import drawing

            step = run / "assembly.step"
            try:
                if step.is_symlink() or not step.is_file() or runner._digest(step) != hashes.get("assembly.step"):
                    raise ValueError("Assembly changed")
                record = drawing(model, identity)
            except (ValueError, TypeError, OSError, KeyError, OverflowError):
                if name == "dimensions":
                    raise ValueError("Cannot verify dimensions") from None
                # Preserve mesh inspection when the solid measurements are unavailable.
                model.pop("part_bounds_mm", None)
            else:
                if name == "dimensions":
                    return encode(record)
        return encode(model)
    if name == "motion":
        return encode(motion(run, hashes))
    if name != "summary":
        raise ValueError("Unknown artifact")
    report = json.loads(read(run, "report.json", hashes))
    checks = report["checks"] if not attempt else report.get("checks") or []  # A stopped build has none
    summary = {
        "candidate": None if attempt else identity,
        "attempt": identity if attempt else None,
        "history": history,
        "attempts": failed or [],
        "intent": read(run, "source/intent.txt", hashes).decode() if "source/intent.txt" in hashes else "",
        "checks": checks,
        "downloads": sorted(DOWNLOADS.intersection(hashes)),
        # Playback is offered when the build recorded a replay. RUN/motion checks it when asked.
        "motion": {"simulation.json", "trace.csv"} <= set(hashes),
        # A build that stopped before CAD leaves a diagnostic summary only.
        "geometry": "preview.html" in hashes,
    }
    missing, studies = [], {}
    for path in hashes:
        if not measurements.PATH.fullmatch(path):
            continue
        try:
            data = read(run, path, hashes, 65536)
            summary.setdefault("measurements", []).extend(measurements.rows(path, data))
        except (ValueError, TypeError, KeyError, OSError):
            missing.append("reference measurements")
    if "measurements" in summary:
        summary["measurements"].sort(key=lambda row: row["turn"])
    if not attempt and any(key.startswith("verification/") for key in hashes):
        from . import verification

        try:
            index = runner.verify_evidence(run, hashes)
            if index["result"] == "fail":
                missing.append("controller checks")
            else:
                summary["verification"] = verification.summary(index)
        except (ValueError, OSError):
            missing.append("controller checks")
    plan = optional(run, "source/plan.json", hashes, missing) or {}
    for key in runner.STUDIES:
        found = optional(run, key + ".json", hashes, missing)
        if found is not None:
            summary[key] = studies[key] = found
    records = optional(run, "source/components.json", hashes, missing)
    if records is not None:
        studies["components"] = records
    if "electrical.json" in hashes and not attempt:
        electrical = optional(run, "electrical.json", hashes, missing) or {}
        number = electrical.get("motor_part_number")
        lines = studies.get("costs", {}).get("lines", [])
        pair = next((line for line in lines if line.get("id") == "drive_motor"), None)
        connected = any(c.get("id") == "electrical_connections" and c.get("status") == "pass" for c in checks)
        if (number and connected and pair and pair.get("part_number") == number
                and pair.get("quantity") == 2 and set(pair.get("instances", [])) == {"left_motor", "right_motor"}):
            summary["drive"] = {
                "number": number, "nets": len(electrical["nets"]), "quantity": pair["quantity"],
                "counts": plan["parameters"]["counts_per_rev"],
                "forward": plan["motion"]["commands"][0]["counts"]["left_drive"],
            }
            board = electrical.get("driver_part_number")
            driver_line = next((line for line in lines if line.get("id") == "motor_driver"), None)
            if board and driver_line and driver_line.get("part_number") == board:
                pins = [
                    [net[0].removeprefix("controller."), target.removeprefix("driver.")]
                    for net in electrical["nets"].values() if net and net[0].startswith("controller.")
                    for target in net[1:] if target.startswith("driver.")
                ]
                summary["drive"].update(driver=board, pins=pins)
    replay = optional(run, "simulation.json", hashes, missing)
    if replay is not None:
        studies["simulation"] = replay  # For when each motion check first failed, not served whole
    summary["requirements"] = plan.get("requirements", [])
    summary["assumptions"] = plan.get("assumptions", [])
    summary["name"] = plan.get("name")
    state = {
        "run": run.name,
        "candidate": summary["candidate"],
        "status": report.get("status"),
        "checks": checks,
        "error": report.get("error"),
        **(context or {}),
    }
    if attempt:
        state.update(attempt=True, geometry=summary["geometry"])
    if "controller checks" in missing:
        state["missing"] = ["controller checks"]
    else:
        state["missing"] = missing + state.get("missing", [])
    summary["decision"] = runner.decision.decide(state, plan, studies, runner.decision.BROWSER)
    return encode(summary)


def motion(run, hashes):
    """The recorded replay, checked against this run's manifest and plan. Never replays anything."""
    if not {"simulation.json", "trace.csv"} <= set(hashes):
        return {"format_version": playback.FORMAT, "available": False, "reason": "This run has no motion record."}
    try:
        runner.verify_evidence(run, hashes)
        record = json.loads(read(run, "simulation.json", hashes, playback.MAX_TRACE_BYTES))
        plan = json.loads(read(run, "source/plan.json", hashes))
        trace = read(run, "trace.csv", hashes, playback.MAX_TRACE_BYTES)
        result = playback.recorded(record, trace, plan, hashes)
        from . import motor_playback

        def verified(name):
            return read(run, name, hashes, playback.MAX_TRACE_BYTES)

        model = motor_playback.nominal(plan, hashes, verified)
        if model:
            result["motor"] = model
        return result
    except (KeyError, TypeError, AttributeError, OSError):
        reason = "The saved motion is incomplete. Rebuild to replay it."
    except playback.Unavailable as exc:
        reason = str(exc)
    except ValueError as exc:  # Changed, missing or oversized evidence. Name it without serving it.
        reason = f"The motion record differs from this run's manifest ({exc}). Rebuild to replay it."
    return {"format_version": playback.FORMAT, "available": False, "reason": reason}


def approved(project, number, candidate):
    """True only when the release receipt names this exact candidate."""
    with suppress(OSError, ValueError, KeyError, BadZipFile):
        return runner.approved_archive(project, number, candidate) is not None
    return False


def discover(project, runs, attempts):
    """Add runs built since the last look. A listed run keeps the first ID it was listed with.

    Reviewable runs are keyed to their candidate. Failed runs that recorded their evidence are
    keyed to their attempt record instead, and are never offered for approval.
    """
    for row in runner.history(project):
        if row["candidate"] and row["run"] not in runs and row["run"] not in attempts:
            runs[row["run"]] = row["candidate"]
        elif row["attempt"] and row["run"] not in attempts and row["run"] not in runs:
            attempts[row["run"]] = row["attempt"]


def contexts(project, runs, attempts):
    """Check each run's freshness now. Only the newest run can be current."""
    latest = runner.snapshot(project)
    newest = latest.run.name if latest.run else None
    found = {}
    for number, candidate in runs.items():
        context = {"approved": approved(project, number, candidate)}
        if number != newest:
            context.update(freshness="previous", latest=newest, latest_failed=newest not in runs)
            if newest in attempts:
                context["latest_attempt"] = newest
        else:
            context.update(freshness=latest.freshness, pending=latest.pending)
            if latest.missing:
                context["missing"] = latest.missing
        found[number] = context
    return found


def _reader(project, trial, *, embedded=False):
    """Keep each workspace’s run identities and freshness checks separate."""
    if trial is not None and project != trial.project:
        raise ValueError("Trial workspace mismatch")
    runs, attempts = {}, {}
    discover(project, runs, attempts)
    if not runs and not attempts and trial is None:
        raise ValueError("Build a reviewable run before opening Studio.")
    # Request threads share the run map. Each reads it under the lock and never sees a half update.
    guard = threading.Lock()

    def catalog():
        """List run identities without hashing unrelated geometry for the failures list."""
        with guard:
            discover(project, runs, attempts)
            known = dict(sorted(runs.items(), key=lambda item: int(item[0]), reverse=True))
            failed = dict(sorted(attempts.items(), key=lambda item: int(item[0]), reverse=True))
        return known, failed

    def current():
        known, failed = catalog()
        return known, failed, contexts(project, known, failed)

    def listing(known, found):
        return [
            {"id": k, "candidate": v, "approved": found[k]["approved"],
             "current": found[k].get("freshness") == "current"}
            for k, v in known.items()
        ]

    def read(handler, route):
        mime = "application/json"
        download = None
        try:
            if trial and route.startswith("jobs/"):
                if "/events" in route:
                    return trial.stream(handler, route)
                data = encode(trial.call(trial.read, route))
            elif trial and route == "doodle.json":
                data = gzip.decompress((ASSETS / "doodle.json.gz").read_bytes())
            elif route in STATIC:
                filename, mime = STATIC[route]
                data = (ASSETS / filename).read_bytes()
                if route == "":
                    mode = b"review" if not trial else b"design" if trial.design else b"doodle"
                    if embedded:
                        mode = b"example"
                    data = data.replace(b'<html lang="en"', b'<html lang="en" data-workspace="' + mode + b'"', 1)
            elif route == "raster.js":
                data = (SKILL / "scripts/raster.js").read_bytes()
                mime = "text/javascript"
            elif route == "runs":
                known, _, found = current()
                data = encode(listing(known, found))
            elif route == "attempts":
                data = encode([{"id": k, "attempt": v} for k, v in catalog()[1].items()])
            else:
                number, _, name = route.partition("/")
                context = history = failed = None
                if name == "summary":
                    # One freshness check supplies both the active decision and its history.
                    known, failed, found = current()
                    if number == "latest":  # The newest reviewable run, else the newest failure
                        number = next(iter(known), None) or next(iter(failed), None)
                    attempt = number not in known
                    identity = failed[number] if attempt else known[number]
                    context = {"reviewable": next(iter(known), None)} if attempt else found[number]
                    history = listing(known, found)
                    failed = [{"id": k, "attempt": v} for k, v in failed.items()]
                else:
                    with guard:
                        attempt = number not in runs
                        identity = attempts[number] if attempt else runs[number]
                run = project / "runs" / number
                data = artifact(run, name, identity, context, history, failed, attempt)
                if name in DOWNLOADS or name == "manifest.json":
                    mime = "application/octet-stream"
                    download = name
        except (ValueError, KeyError, TypeError, OSError, AttributeError):
            handler.send_error(404)
            return
        handler.reply(data, mime, download)

    return read


def server(project, *, trial=None):
    read = _reader(project, trial)
    example_read = None
    example_lock = threading.Lock()

    def resolve(path):
        nonlocal example_read
        route = path[len(prefix):]
        if not route.startswith("example/"):
            return trial, read, route
        example = trial.example if trial else None
        if not example:
            return None, None, None
        with example_lock:
            if example_read is None:
                example_read = _reader(example.project, example, embedded=True)
        return example, example_read, route.removeprefix("example/")

    prefix = "/" + secrets.token_urlsafe(24) + "/"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Do not log the session URL.

        def allowed(self, write=False):
            host = f"127.0.0.1:{self.server.server_port}"
            origins = self.headers.get_all("Origin", [])
            return (
                self.headers.get_all("Host", []) == [host]
                and self.path.startswith(prefix)
                and (origins == [f"http://{host}"] or (not write and not origins))
            )

        def do_POST(self):
            if trial is None or not self.allowed(write=True):
                self.send_error(404)
                return
            target, _, route = resolve(self.path)
            if target is None:
                self.send_error(404)
                return
            target.post(self, route)

        def do_GET(self):
            if not self.allowed():
                self.send_error(404)
                return
            _, reader, route = resolve(self.path)
            if reader is None:
                self.send_error(404)
                return
            reader(self, route)

        def reply(self, data, mime="application/json", download=None, status=200):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
            )
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{download}"')
            self.end_headers()
            self.wfile.write(data)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    return httpd, f"http://127.0.0.1:{httpd.server_port}{prefix}"


def serve(project, launch, *, trial=None):
    httpd, url = server(project, trial=trial)
    with httpd:
        mode = "Read only" if not trial else "Design" if trial.design else "Doodle"
        print(f"Mango Studio · {url}\n{mode}. Press Ctrl+C to stop.", flush=True)
        if launch:
            webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
