"""Run fresh generation trials or summarize an existing JSON Lines ledger offline."""
import argparse
import asyncio
import csv
import hashlib
import json
import math
import platform
import re
import time
from collections import Counter
from importlib.metadata import version
from pathlib import Path

from mango import providers, runner, workflow


def case_digest(case):
    return hashlib.sha256(json.dumps(case, sort_keys=True, allow_nan=False).encode()).hexdigest()


def protocol(case, provider, trials, seconds):
    requirements = case["requirements"]
    if not requirements or not all(re.fullmatch(r"R[0-9]+", key) for key in requirements):
        raise ValueError("Freeze requirement IDs as R1, R2, ...")
    if not case["brief"].strip() or not set(case.get("unsupported", [])) <= requirements.keys():
        raise ValueError("Invalid brief or unsupported requirement IDs")
    if any(not isinstance(text, str) or not text.strip() for text in requirements.values()):
        raise ValueError("Expected nonempty frozen requirement text")
    if len({spec["id"] for spec in case["checks"]}) != len(case["checks"]):
        raise ValueError("Duplicate frozen check ID")
    if any(spec["requirement"] not in requirements for spec in case["checks"]):
        raise ValueError("Unknown requirement in frozen checks")
    if trials < 1 or not math.isfinite(seconds) or seconds <= 0 or provider not in {*providers.PROVIDERS, "on_device"}:
        raise ValueError("Invalid trial settings")
    settings = dict(provider=provider, trials=trials, timeout_s=seconds, repair_limit=workflow.ATTEMPTS - 1)
    if "protocol" in case and case["protocol"] != settings:
        raise ValueError("Trial settings differ from the frozen protocol")
    digest = case_digest(case)
    return dict(type="protocol", format_version=1, case_sha256=digest, trials=trials,
                timeout_s=seconds, repair_limit=workflow.ATTEMPTS - 1, provider=provider,
                tools=["generation", "recipe", "local_build"], mango=version("mango-robotics"),
                system=platform.system(), machine=platform.machine(), python=platform.python_version())


def evidence(case, snapshot):
    unsupported = set(case.get("unsupported", []))
    unresolved = set(case["requirements"]) - unsupported
    row = dict(unsupported=sorted(unsupported), manual_checks=0, missing_bom=None, controller="unknown")
    if snapshot and snapshot.run and snapshot.status in ("failed", "review", "approved"):
        run = snapshot.run
        row["manual_checks"] = sum(c.get("status") == "manual" for c in snapshot.checks)
        try:
            plan = json.loads((run / "source/plan.json").read_bytes())
            texts = {r["id"]: r["text"] for r in plan["requirements"]}
            checks = {c["id"]: c for c in snapshot.checks}
            for key in tuple(unresolved):
                specs = [c for c in case["checks"] if c["requirement"] == key]
                if texts.get(key) == case["requirements"][key] and specs and all(
                    spec in plan["checks"] and checks.get(spec["id"], {}).get("status") == "pass"
                    and checks[spec["id"]].get("requirement") == key for spec in specs
                ):
                    unresolved.remove(key)
            rotation = (plan.get("motion") or {}).get("rotation")
            if rotation and rotation["requirement"] in case["requirements"].keys() - unsupported:
                verdict = checks.get("motion_rotation", {})
                if verdict.get("status") != "pass" or verdict.get("requirement") != rotation["requirement"]:
                    unresolved.add(rotation["requirement"])
            parts = {part["id"] for part in plan["parts"]}
            row["missing_bom"] = len(parts)
            if (run / "BOM.csv").is_file():
                with (run / "BOM.csv").open(encoding="utf-8", newline="") as stream:
                    listed = Counter(r["id"] for r in csv.DictReader(stream)
                                     if all((r.get(k) or "").strip() for k in ("name", "material", "process")))
                row["missing_bom"] = sum(listed[key] != 1 for key in parts)
            index = run / "verification/index.json"
            outcome = json.loads(index.read_bytes()).get("controller") if index.is_file() else None
            row["controller"] = outcome if outcome in ("pass", "fail") else "unavailable"
        except (OSError, ValueError, TypeError, KeyError, AttributeError, csv.Error):
            row["incomplete_evidence"] = True
    row["unresolved"] = sorted(unresolved)
    return row


class Trial:
    """Observe fixed event names only. Never persist prompts, replies, paths or diagnostics."""
    def __init__(self, number, case, write):
        self.number, self.case, self.write = number, case, write
        self.started = time.monotonic()
        self.calls = 0
        self.active = self.build = self.last = None
        self.project = None
        self.previous_run = None

    def event(self, name):
        if name == "call":
            self.calls += 1
            self.active = time.monotonic()
        elif name == "build":
            self.build = time.monotonic()
        elif name in ("invalid_plan", "build_failed"):
            snapshot = runner.snapshot(self.project) if name == "build_failed" else None
            if snapshot and snapshot.run == self.previous_run:
                snapshot = None
            self.finish(name, snapshot)

    def finish(self, status, snapshot=None):
        now = time.monotonic()
        row = dict(type="attempt", trial=self.number, attempt=self.calls, status=status,
                   elapsed_ms=round(1000 * (now - (self.active or self.started))),
                   build_ms=round(1000 * (now - self.build)) if self.build is not None else 0,
                   **evidence(self.case, snapshot))
        if snapshot and snapshot.run:
            self.previous_run = snapshot.run
            row["run"] = snapshot.run.name
            if snapshot.candidate:
                row["candidate"] = snapshot.candidate
        self.write(row)
        self.last = row
        self.active = self.build = None

    async def run(self, destination, settings, backend=providers):
        status = "error"
        try:
            async with asyncio.timeout(settings["timeout_s"]):
                self.project = workflow.begin(self.case["brief"], settings["provider"], destination=destination, backend=backend)
                result = await workflow.resume(self.project, emit=lambda _: None, observe=self.event, backend=backend)
                status = "review" if result.status == "review" and result.candidate else "error"
                self.finish(status, result)
        except (TimeoutError, providers.ProviderTimeout):
            status = "timeout"
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except (OSError, ValueError, RuntimeError):
            if self.calls == settings["repair_limit"] + 1 and self.active is None:
                status = "exhausted"
        finally:
            if self.active is not None or self.last is None:
                self.finish(status)
            self.write(dict(type="trial", trial=self.number, status=status, calls=self.calls,
                            repairs=max(0, self.calls - 1), elapsed_ms=round(1000 * (time.monotonic() - self.started))))


def summarize(records):
    if not records:
        raise ValueError("Empty ledger")
    header, *rows = records
    if header.get("type") != "protocol" or header.get("format_version") != 1:
        raise ValueError("Unknown trial protocol")
    trials, attempts, pending, last = [], [], [], []
    for row in rows:
        if row["trial"] != len(trials) + 1 or row["trial"] > header["trials"]:
            raise ValueError("Duplicate or out-of-order trial")
        if row["type"] == "attempt":
            if pending and pending[-1]["status"] == "review":
                raise ValueError("Another attempt followed a review in the same trial")
            pending.append(row)
            attempts.append(row)
            continue
        if row["type"] != "trial" or not pending:
            raise ValueError("Missing attempt or unexpected record")
        calls = row["calls"]
        if not 0 <= calls <= header["repair_limit"] + 1 or row["repairs"] != max(0, calls - 1):
            raise ValueError("Invalid call or repair count")
        if [a["attempt"] for a in pending] != (list(range(1, calls + 1)) or [0]):
            raise ValueError("Missing or duplicate attempt")
        if (row["status"] == "review") != (pending[-1]["status"] == "review"):
            raise ValueError("Trial outcome disagrees with final attempt")
        trials.append(row)
        last.append(pending[-1])
        pending.clear()
    ready = [t for t in trials if t["status"] == "review"]
    first = sum(t["calls"] == 1 for t in ready)
    repaired = sum(t["repairs"] > 0 for t in trials)
    resolved = sum(a["status"] == "review" and not a["unresolved"] and not a["unsupported"]
                   and not a.get("incomplete_evidence") for a in last)
    return dict(planned=header["trials"], completed=len(trials), remaining=header["trials"] - len(trials),
                outcomes=dict(Counter(t["status"] for t in trials)),
                incomplete_attempts=len(pending),
                frozen_requirements_met={"success": resolved, "total": len(trials)},
                attempt_outcomes=dict(Counter(a["status"] for a in attempts)),
                first_pass={"success": first, "total": len(trials)},
                after_repairs={"success": len(ready), "total": len(trials)},
                repair_recovery={"success": len(ready) - first, "total": repaired},
                calls=sum(a["attempt"] > 0 for a in attempts), repairs=sum(a["attempt"] > 1 for a in attempts),
                elapsed_ms=sum(t["elapsed_ms"] for t in trials), build_ms=sum(a["build_ms"] for a in attempts),
                unresolved=dict(Counter(k for a in last for k in a["unresolved"])),
                unsupported=dict(Counter(k for a in last for k in a["unsupported"])),
                manual_checks=sum(a["manual_checks"] for a in last),
                missing_bom=sum(a["missing_bom"] or 0 for a in last),
                unknown_bom=sum(a["missing_bom"] is None for a in last),
                controller_failures=sum(a["controller"] == "fail" for a in attempts),
                controller_outcomes=dict(Counter(a["controller"] for a in last)))


async def run(case, folder, provider, trials, seconds, *, backend_factory=None):
    settings = protocol(case, provider, trials, seconds)
    folder.mkdir(parents=True, exist_ok=False)
    ledger = folder / "trials.jsonl"
    with ledger.open("x", encoding="utf-8", newline="\n") as stream:
        def write(record):
            stream.write(json.dumps(record, allow_nan=False) + "\n")
            stream.flush()

        write(settings)
        for number in range(1, trials + 1):
            project = folder / f"trial-{number:03}"
            backend = backend_factory(number, project) if backend_factory else providers
            await Trial(number, case, write).run(project, settings, backend)
    return report(ledger)


def report(path):
    with path.open(encoding="utf-8") as stream:
        return summarize([json.loads(line) for line in stream])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("report").add_argument("ledger", type=Path)
    start = commands.add_parser("run")
    start.add_argument("case", type=Path)
    start.add_argument("folder", type=Path)
    start.add_argument("--provider", choices=providers.PROVIDERS, required=True)
    start.add_argument("--trials", type=int, required=True)
    start.add_argument("--seconds", type=float, required=True)
    args = parser.parse_args()
    if args.command == "report":
        summary = report(args.ledger)
    else:
        summary = asyncio.run(run(json.loads(args.case.read_bytes()), args.folder, args.provider,
                                  args.trials, args.seconds))
    print(json.dumps(summary, indent=2))
