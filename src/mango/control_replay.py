"""Replay a controller contract on the virtual clock and check what it did.

An ideal plant stands in for the robot: a driven actuator reaches the requested count by
the next tick and a stopped one stays put. That isolates controller logic from physics, and
stays as the oracle for it. Each scenario writes one canonical CSV trace. Its checks read the
saved trace and the contract record, and decode the saved pin levels through the datasheet
truth tables, so they do not reuse the controller's own encoding. When the design has a motor
model (plant.py), the report adds the closed-loop cases.
"""

import csv
import hashlib
import io
import json
from dataclasses import dataclass, replace
from pathlib import Path

from . import control
from .control import Move
from .virtual_controller import Sample, bridge, initial, signals, step

FORMAT = 2  # Format 2 adds the closed-loop section
WAIT_TICKS = 10  # Pause between the forward and reverse halves of the reverse scenario


@dataclass(frozen=True)
class Scenario:
    name: str
    title: str  # What a person should see happen, in plain words
    ticks: int
    events: dict  # tick -> events
    silent: tuple = ()  # (actuator index, first tick) whose readings stop arriving
    program: tuple | None = None  # Replaces the contract program when set
    reversed: tuple = ()  # Actuator indexes whose encoder counts the wrong way
    missed: tuple = ()  # (actuator index, first tick, counts) lost by the encoder from that tick on


def scenarios(config):
    """The standard cases for any contract. Events land in the middle of the first real move."""
    index = next((i for i, m in enumerate(config.program) if any(m.counts)), 0)
    first = config.program[index]
    begin = 1 + sum(m.ticks for m in config.program[:index])
    mid = begin + first.ticks // 2
    total = sum(m.ticks for m in config.program)
    seconds = total * config.tick_us / 1e6
    back = Move(f"reverse {first.note}", first.ticks, tuple(-c for c in first.counts), first.duty)
    pause = Move("wait", WAIT_TICKS, (0,) * len(first.counts), (0,) * len(first.counts))
    quiet_ms = config.timeout * config.tick_us / 1000
    rest = config.rest  # Waiting to stand still can add a tick to each move
    return [
        Scenario("startup", "Starts idle with every motor stopped", 3, {}),
        Scenario("nominal", f"Runs the plan: {len(config.program)} moves in {seconds:g} s, every motor on target",
                 1 + total + 2 + rest * len(config.program), {1: ("start",)}),
        Scenario("reverse", f"Runs {first.note}, stops, then reverses it",
                 1 + 2 * first.ticks + WAIT_TICKS + 2 + rest * 3, {1: ("start",)}, program=(first, pause, back)),
        Scenario("cancel", "Cancel stops every motor at once", mid + 5, {1: ("start",), mid: ("cancel",)}),
        Scenario("fault", "A fault stops every motor and holds until reset", mid + 9,
                 {1: ("start",), mid: ("fault:injected",), mid + 3: ("start",), mid + 6: ("reset",)}),
        Scenario("feedback", f"A silent motor sensor stops the robot within {quiet_ms:g} ms", mid + config.timeout + 3,
                 {1: ("start",)}, silent=((0, mid),)),
    ]


def columns(config):
    names = ["tick", "state", "move", "events", "fault"]
    for a in config.actuators:
        names += [f"{a.id}.{field}" for field in ("target", "setpoint", "observed", "drive", "output")]
    names += [pin for a in config.actuators for pin in a.control]
    return names


def _shares(share):
    return " ".join(f"{name}:{value}" for name, value in share.items())


def _reading(scenario, index, position, tick):
    """What the encoder reports: the plant position, reversed or short of lost counts if the case says so."""
    seen = -position if index in scenario.reversed else position
    return seen - sum(n for i, start, n in scenario.missed if i == index and tick >= start)


def row(config, tick, state, result, counts):
    """One trace row: the controller's state, outputs and pin levels after `tick`."""
    values = [tick, state.mode, state.move + 1 if state.mode == "running" else "", " ".join(result.events),
              state.fault]
    pins = {}
    for i, (levels, share) in enumerate(signals(config, result)):
        pins.update(levels)
        values += [
            "" if result.target is None else result.target[i],
            "" if result.setpoint is None else result.setpoint[i],
            "" if counts[i] is None else counts[i],
            result.drive[i],
            _shares(share),
        ]
    return values + [pins[pin] for a in config.actuators for pin in a.control]


def run(config, scenario):
    """Replay one scenario. Returns the canonical CSV text."""
    if scenario.program is not None:
        config = replace(config, program=scenario.program)
    n = len(config.actuators)
    silent = dict(scenario.silent)
    state, position = initial(config), (0,) * n
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns(config))
    for tick in range(scenario.ticks):
        counts = tuple(None if tick >= silent.get(i, scenario.ticks) else _reading(scenario, i, p, tick)
                       for i, p in enumerate(position))
        state, result = step(state, tick, Sample(counts, scenario.events.get(tick, ())), config)
        writer.writerow(row(config, tick, state, result, counts))
        # Ideal plant: a driven actuator reaches its setpoint by the next tick.
        position = tuple(s if d else p for p, s, d in
                         zip(position, result.setpoint or position, result.drive))
    return out.getvalue()


def read(text):
    return list(csv.DictReader(io.StringIO(text)))


def diverge(expected, actual):
    """The first tick and field where two traces differ, or None when they match exactly."""
    want, got = (list(csv.reader(io.StringIO(text))) for text in (expected, actual))
    header = want[0] if want else []
    if (got[0] if got else []) != header:
        return {"tick": None, "field": "columns", "expected": header, "actual": got[0] if got else []}
    for a, b in zip(want[1:], got[1:]):
        for field, x, y in zip(header, a, b):
            if x != y:
                return {"tick": int(a[0]), "field": field, "expected": x, "actual": y}
    if len(want) != len(got):
        return {"tick": min(len(want), len(got)) - 1, "field": "rows", "expected": len(want) - 1,
                "actual": len(got) - 1}
    return None


# ---- Checks against the saved trace ---------------------------------------------------------------


def _decoded(contract, row):
    """Check every channel's pins through the truth table. Returns a failure or None."""
    table = contract["driver"]["control"]
    for a in contract["actuators"]:
        high = tuple(int(row[pin]) for pin in a["control"])
        share = bridge(table, high)
        drive = int(row[f"{a['id']}.drive"]) * a["polarity"]
        moving = share.get("forward", 0) - share.get("reverse", 0)
        rest = 1000 - abs(drive)
        stopped = share in ({"brake": 1000}, {"coast": 1000})
        shown = row[a["id"] + ".output"]
        if _shares(share) != shown:
            return f"tick {row['tick']} {a['id']} output {shown} differs from its pins"
        if drive and (moving != drive or share.get("brake", 0) != rest):
            return f"tick {row['tick']} {a['id']} pins give {_shares(share)} for drive {drive}"
        if not drive and not stopped:
            return f"tick {row['tick']} {a['id']} pins give {_shares(share)} while stopped"
    return None


def _travel(contract, rows):
    return [int(rows[-1][f"{a['id']}.observed"]) - int(rows[0][f"{a['id']}.observed"]) for a in contract["actuators"]]


def check(contract, scenario, text):
    """Findings for one trace: (id, passed, detail). Expectations come from the contract record."""
    rows = read(text)
    ids = [a["id"] for a in contract["actuators"]]
    program = contract["program"]
    if scenario.program is not None:
        program = [{"counts": dict(zip(ids, m.counts)), "ticks": m.ticks} for m in scenario.program]
    findings = []

    def add(key, passed, detail):
        findings.append((key, bool(passed), detail))

    problem = next((p for p in map(lambda r: _decoded(contract, r), rows) if p), None)
    add("signals", problem is None, problem or "Every pin level decodes to the commanded drive.")
    stopped = [r for r in rows if r["state"] != "running" and any(int(r[f"{k}.drive"]) for k in ids)]
    add("stopped_outputs", not stopped,
        f"tick {stopped[0]['tick']} drives a motor while {stopped[0]['state']}" if stopped else
        "Every motor is stopped whenever the program is not running.")
    states = [r["state"] for r in rows]
    events = {int(t): e for t, e in scenario.events.items()}

    if scenario.name == "startup":
        add("idle", set(states) == {"idle"}, f"States {sorted(set(states))}")
    elif scenario.name in ("nominal", "reverse"):
        # Waiting for the robot to stand still before the next move can add a tick to each move.
        low = 1 + sum(m["ticks"] for m in program)
        high = low + (len(program) if contract["policy"].get("rest_between_moves") else 0)
        done = next((int(r["tick"]) for r in rows if r["state"] == "done"), None)
        add("finished", done is not None and low <= done <= high,
            f"Done at tick {done}, expected {low}" + (f" to {high}" if high > low else ""))
        want = [sum(m["counts"][k] for m in program) for k in ids]
        got = _travel(contract, rows)
        add("travel", got == want, f"Net counts {got}, expected {want}")
        wrong, began = [], {}
        for r in rows:
            if r["state"] == "running":
                number = int(r["move"])
                began.setdefault(number, int(r["tick"]))
                move = program[number - 1]
                ramping = int(r["tick"]) - began[number] < move["ticks"]
                for k in ids:
                    sign = (move["counts"][k] > 0) - (move["counts"][k] < 0)
                    drive = int(r[f"{k}.drive"])
                    shown = (drive > 0) - (drive < 0)
                    if shown != sign and (ramping or shown):
                        wrong.append(f"tick {r['tick']} {k}")
        add("direction", not wrong, wrong[0] + " drives against its move" if wrong else
            "Each motor drives in the direction of its move, and only while it moves.")
    elif scenario.name == "cancel":
        at = next(t for t, e in events.items() if "cancel" in e)
        after = rows[at:]
        add("cancelled", {r["state"] for r in after} == {"cancelled"}, f"Cancelled from tick {at}")
        frozen = {tuple(r[f"{k}.observed"] for k in ids) for r in rows[at + 1:]}
        add("held", len(frozen) == 1, "Counts stay fixed after the cancel tick")
    elif scenario.name == "fault":
        at = next(t for t, e in events.items() if any(x.startswith("fault") for x in e))
        retry = next(t for t, e in events.items() if t > at and "start" in e)
        reset = next(t for t, e in events.items() if "reset" in e)
        held = {r["state"] for r in rows[at:reset]}
        add("held", held == {"fault"} and rows[at]["fault"] == "injected",
            f"Fault from tick {at} until the reset at {reset}")
        add("start_refused", "ignored:start" in rows[retry]["events"].split(), "Start is ignored during a fault")
        add("reset", {r["state"] for r in rows[reset:]} == {"idle"}, "Reset returns to idle and waits for start")
    elif scenario.name == "feedback":
        # The feedback timeout catches the silence by this tick. The tracking limit may catch it sooner.
        index, silent = scenario.silent[0]
        expected = silent + contract["policy"]["feedback_timeout_ticks"] - 1
        first = next((r for r in rows if r["state"] == "fault"), None)
        reasons = [f"feedback_lost:{ids[index]}"]
        if contract["policy"].get("tracking_limit_counts"):
            reasons.append(f"tracking:{ids[index]}")
        caught = first is not None and first["fault"] in reasons and (
            int(first["tick"]) == expected if first["fault"] == reasons[0] else int(first["tick"]) <= expected)
        add("detected", caught,
            f"Expected {' or '.join(reasons)} by tick {expected}, got "
            f"{(first['fault'] + ' at tick ' + first['tick']) if first else 'no fault'}")
    return findings


def replay(contract, plant=None):
    """Run every standard scenario, and the closed-loop cases when a plant record is given.
    Returns the report and the traces it names."""
    config = control.load(contract)
    traces, results = {}, []
    for scenario in scenarios(config):
        text = run(config, scenario)
        repeat = run(config, scenario)
        findings = check(contract, scenario, text)
        findings.append(("repeat", text == repeat, "A second replay gives identical bytes"))
        rows = read(text)
        name = f"traces/{scenario.name}.csv"
        traces[name] = text
        results.append({
            "name": scenario.name,
            "title": scenario.title,
            "result": "pass" if all(ok for _, ok, _ in findings) else "fail",
            "ticks": scenario.ticks,
            "final_state": rows[-1]["state"],
            "fault": next((r["fault"] for r in rows if r["fault"]), None),
            "trace": name,
            "trace_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "checks": [{"id": key, "result": "pass" if ok else "fail", "detail": detail}
                       for key, ok, detail in findings],
        })
    from . import plant as plants

    closed, closed_traces = plants.study(contract, plant or {"status": "unresolved",
                                                              "reason": "No motor model was given."})
    traces.update(closed_traces)
    report = {
        "format_version": FORMAT,
        "candidate": config.candidate,
        "contract_sha256": hashlib.sha256(control.dumps(contract).encode()).hexdigest(),
        "plant": "ideal",
        "scope": "logic" if contract["supply"]["motor_v"] is None else "logic and feed-forward duty",
        "result": "pass" if all(r["result"] == "pass" for r in results) and closed.get("result") != "fail"
        else "fail",
        "scenarios": results,
        "closed_loop": closed,
        "assumptions": contract["assumptions"],
    }
    if plant and plant.get("status") == "resolved":
        report["closed_loop"]["plant_sha256"] = hashlib.sha256(plants.dumps(plant).encode()).hexdigest()
        report["closed_loop"]["assumptions"] = plant["assumptions"]
    return report, traces


def save(out, contract, report, traces, plant=None):
    """Write the contract, report, traces and any plant record into a new or empty directory."""
    from . import plant as plants

    out = Path(out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError(f"{out} already has files. Choose a new folder.")
    (out / "traces").mkdir(parents=True, exist_ok=True)
    (out / "controller.json").write_text(control.dumps(contract), encoding="utf-8", newline="")
    if plant is not None:
        (out / "plant.json").write_text(plants.dumps(plant), encoding="utf-8", newline="")
    for name, text in traces.items():
        (out / name).write_text(text, encoding="utf-8", newline="")
    (out / "controller-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="")


def summary(contract, report, plant=None):
    """Plain lines for the terminal: one per scenario, then what the replay cannot show."""
    from . import plant as plants

    driver = contract["driver"]
    scheme = {"in_in": "IN/IN", "phase_enable": "PHASE/ENABLE"}[driver["control"]]
    tick_ms = contract["clock"]["tick_us"] / 1000
    lines = [f"Controller  {report['candidate']}  ·  {driver['part_number']} {scheme}  ·  {tick_ms:g} ms clock",
             "  On an ideal plant, which reaches each setpoint by the next tick"]
    for result in report["scenarios"]:
        mark = "pass" if result["result"] == "pass" else "FAIL"
        lines.append(f"  {mark}  {result['title']}")
        lines.extend(f"        {c['detail']}" for c in result["checks"] if c["result"] == "fail")
    lines.extend(plants.lines(plant, report["closed_loop"]))
    if report["closed_loop"]["status"] == "run":
        lines.append("Simulated. Real friction, inertia, rotation sense and timing are unverified.")
    else:
        lines.append("Simulated with an ideal plant. Rotation sense, loads and real timing are unverified.")
    if contract["supply"]["motor_v"] is None:
        lines.append("The motor supply has no recorded voltage, so this shows control logic only.")
    return lines
