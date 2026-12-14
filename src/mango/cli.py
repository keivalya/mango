"""Terminal entry point. Interactive and redirected runs share the same workflow."""

import argparse
import asyncio
import json
import subprocess
import sys
import webbrowser
from importlib.metadata import version
from pathlib import Path
from zipfile import BadZipFile

from rich.console import Console
from rich.text import Text

from . import providers, runner, workflow

HELP = """Design
  mango "A tabletop robot that waves a flag"
  mango demo                      Build Doodle without a model call
  mango reference FILE            Check a local image or STEP model
  mango providers                 Show local provider commands
  mango login PROVIDER            Open the provider's own sign-in

Projects
  mango studio                    Design a robot in the browser
  mango studio --doodle [ID]      Try Doodle without signing in
  mango studio --design ID        Reopen a browser design
  mango studio --cad-dir PATH     Try Doodle with local vendor CAD
  mango studio PROJECT            Open the read-only local 3D workspace
  mango verify ARCHIVE ID         Check an approved ZIP against the reviewed version
  mango replay ARCHIVE ID         Recompute recorded motion and controller traces
  mango offline PROJECT --out review.html  Save the approved design for offline review
  mango bom PROJECT               Review costs or use --compare OTHER for a substitution
  mango drive PROJECT             Compare a reference drive with the export
  mango control PROJECT           Replay the controller on a virtual clock
  mango firmware PROJECT          Generate controller firmware and check it compiles
  mango list                      List projects under ./robots
  mango review PROJECT            Inspect checks and review files
  mango open PROJECT              Open the interactive 3D view
  mango revise PROJECT "Change…"  Generate a revised design
  mango build PROJECT             Rebuild trusted project files locally
  mango resume PROJECT            Continue an interrupted design
  mango status PROJECT            Verify the current candidate
  mango approve PROJECT ID        Archive the reviewed design once
  mango discard PROJECT           Drop an unfinished change request

Launch mango with no arguments for the terminal workspace.
PROJECT can be a folder path or a name under ./robots.
"""
COMMANDS = {
    "reference": 1,
    "studio": 1,
    "offline": 1,
    "verify": 2,
    "replay": 2,
    "bom": 1,
    "drive": 1,
    "control": 1,
    "firmware": 1,
    "demo": 0,
    "providers": 0,
    "login": 1,
    "list": 0,
    "review": 1,
    "open": 1,
    "revise": 2,
    "build": 1,
    "resume": 1,
    "status": 1,
    "approve": 2,
    "discard": 1,
}


def arguments(argv):
    parser = argparse.ArgumentParser(
        prog="mango",
        usage='mango [options] ["robot idea" | command]',
        description="Mango  /  Describe a robot in plain words and get a checked design",
        epilog=HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version="mango " + version("mango-robotics"))
    parser.add_argument(
        "--provider", "-p", choices=providers.PROVIDERS, help="provider to use for design"
    )
    parser.add_argument("--model", "-m", help="model name passed to that provider")
    parser.add_argument("--project", "-o", type=Path, help="new output directory for a prompt or demo")
    parser.add_argument("--cad-dir", type=Path, help="vendor models for Studio, demo or drive")
    parser.add_argument("--driver", choices=("2130", "2135"), help="Pololu driver for a new drive demo")
    parser.add_argument("--motor", help="Pololu motor number for a new drive demo (5133 or 5135)")
    parser.add_argument("--compare", help="second project for a BOM comparison")
    parser.add_argument("--out", type=Path, help="controller or firmware folder, or a new reference JSON or review HTML file")
    parser.add_argument("--width", help="full image width with units, e.g. 120mm")
    parser.add_argument("--meaning", help="confirm what the reference represents")
    parser.add_argument("--pico", action="store_true", help="also cross-compile firmware for the Raspberry Pi Pico")
    parser.add_argument("--verify", action="store_true", help="check a saved firmware folder against its records")
    parser.add_argument("--power", action="store_true", help="include regulator.step in the drive demo")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--doodle", action="store_true", help="try Doodle in Studio without signing in")
    mode.add_argument("--doodle-jobs", action="store_true", help=argparse.SUPPRESS)
    mode.add_argument("--design", action="store_true", help="open a managed browser design")
    parser.add_argument("--plain", action="store_true", help="use plain text or print the Studio link without opening a browser")
    parser.add_argument("args", nargs="*", help=argparse.SUPPRESS)
    opts = parser.parse_intermixed_args(argv)
    opts.action = opts.args[0] if opts.args else "home"
    if (opts.doodle or opts.doodle_jobs or opts.design) and opts.action != "studio":
        parser.error("Browser workspace options require studio")
    if opts.args:
        if opts.action in COMMANDS:
            opts.args.pop(0)
            if len(opts.args) != COMMANDS[opts.action] and not (opts.action == "studio" and not opts.args):
                parser.error(f"Wrong number of arguments for {opts.action}. See mango --help.")
        else:
            opts.action = "design"
    if opts.project and opts.action not in ("design", "demo", "home"):
        parser.error("--project sets the destination for a new design or demo")
    new_demo = opts.action == "demo" or (opts.action == "studio" and not opts.design and not opts.args)
    if opts.cad_dir and not (new_demo or opts.action == "drive"):
        parser.error("--cad-dir requires drive, demo or a new Studio example")
    if opts.driver and not (new_demo and opts.cad_dir):
        parser.error("--driver requires a new demo with --cad-dir")
    if opts.motor is not None and not (new_demo and opts.cad_dir):
        parser.error("--motor requires a new demo with --cad-dir")
    if opts.compare is not None and opts.action != "bom":
        parser.error("--compare is only used with bom")
    if (opts.width is not None or opts.meaning is not None) and opts.action != "reference":
        parser.error("--width and --meaning require reference")
    if opts.out is not None and opts.action not in ("control", "firmware", "reference", "offline"):
        parser.error("--out requires control, firmware, reference or offline")
    if opts.action == "offline" and not opts.out:
        parser.error("Use mango offline PROJECT --out review.html")
    if (opts.pico or opts.verify) and opts.action != "firmware":
        parser.error("--pico and --verify are only used with firmware")
    if opts.verify and (opts.pico or opts.out is not None):
        parser.error("--verify checks a saved folder. Leave out --pico and --out.")
    if opts.power and (not new_demo or not opts.cad_dir):
        parser.error("--power requires local CAD for a new demo")
    return opts


def locate(value):
    project = Path(value).expanduser()
    if not project.exists() and project.name == value:
        project = Path("robots") / value
    if not project.is_dir():
        raise ValueError(f"No project at {value}. Try mango list.")
    return project.resolve()


def open_preview(result):
    if not result.run or not (result.run / "preview.html").is_file():
        raise ValueError("No 3D preview yet. Build this project first.")
    path = result.run / "preview.html"
    if path.is_symlink() or not webbrowser.open(path.as_uri()):
        raise ValueError(f"Open {path} in a browser.")


def say(text):
    Console(highlight=False).print(Text(str(text)), soft_wrap=True)


def unfinished(result):
    """Never let an earlier candidate pass for the change the user is waiting on."""
    if result.pending:
        say(f"  Pending    {result.pending}")
        say("             Unfinished. Any candidate shown predates it. mango resume finishes it.")
        say("             mango discard drops it and keeps the current files.")


def tolerate_console():
    """Show characters the console cannot encode as "?" rather than stopping with an error."""
    for stream in (sys.stdout, sys.stderr):
        if callable(getattr(stream, "reconfigure", None)):
            stream.reconfigure(errors="replace")


def firmware_command(opts, args):
    from . import firmware, firmware_build

    def nothing_saved(prefix="Nothing was saved."):
        if opts.out is not None and Path(opts.out).exists():
            return f"{prefix} {opts.out} is unchanged."
        return prefix

    if opts.verify:
        folder = Path(args[0]).expanduser()
        findings = firmware.verify(folder)
        for problem in findings["problems"]:
            say(f"  FAIL  {problem}")
        for key, label in (("changed", "Changed since Mango wrote it"), ("missing", "Missing")):
            for path in findings[key]:
                say(f"  FAIL  {label}: {path}")
        for path in findings["extra"]:
            say(f"  note  Not from Mango: {path}")
        if findings["built"]:
            say(f"  note  {len(findings['built'])} files from a local build (host/mango-host, pico/build/)")
        bad = findings["problems"] or findings["changed"] or findings["missing"]
        if not bad:
            say(f"  pass  Every file matches firmware.json{' and build/build.json' if (folder / 'build/build.json').exists() else ''}")
        return int(bool(bad))
    project = locate(args[0])
    result = runner.snapshot(project)
    unfinished(result)
    if not result.candidate:
        raise ValueError("Finish a valid build before generating its firmware.")
    if opts.out is not None:
        firmware.check_destination(opts.out)
    from . import plant

    contract, binding = firmware.from_run(project, result.candidate)
    model = plant.from_run(project, result.candidate, contract)
    files = firmware.generate(contract, binding, model)
    try:
        record, outputs = firmware_build.build(files, board=opts.pico)
    except firmware_build.BuildError as exc:
        say(f"Mango  ·  {exc}")
        details = exc.details.strip().splitlines()
        for line in details[-40:]:
            say(f"    {line}")
        say(nothing_saved())
        return 1
    except KeyboardInterrupt:
        say(nothing_saved("Stopped. Nothing was saved."))
        return 130
    for line in firmware_build.summary(contract, binding, record, model):
        say(line)
    if record["result"] != "pass":
        say(nothing_saved())
        return 1
    if opts.out is None:
        say("Add --out FOLDER to save the source and build evidence.")
        return 0
    try:
        firmware.save(opts.out, files, outputs)
    except KeyboardInterrupt:
        say(nothing_saved("Stopped. Nothing was saved."))
        return 130
    say(f"Saved the source, README and build evidence in {opts.out}")
    return 0


def main(argv=None):
    tolerate_console()
    opts = arguments(argv)
    action, args = opts.action, opts.args
    interactive = not opts.plain and sys.stdin.isatty() and sys.stdout.isatty()
    try:
        if action in ("verify", "replay"):
            from . import archive

            from . import replay_diff

            try:
                result = archive.inspect(Path(args[0]).expanduser(), args[1], replay=action == "replay")
            except replay_diff.Mismatch as exc:
                if interactive:
                    raise
                print(json.dumps({"candidate": args[1], "integrity": "verified", "replay": {
                    "status": "mismatch", "difference": exc.details, "runtime": replay_diff.runtime(),
                }}, indent=2))
                return 1
            replay = result.get("replay")
            if interactive:
                say(f"Verified {result['candidate']} · {result['files']} files · {result['manual_checks']} open checks")
                if replay:
                    motion, controller = replay["motion"], replay["controller"]
                    say(f"Motion matched · {motion['samples']} samples" if motion["status"] == "matched"
                        else "No recorded motion")
                    say(f"Controller matched · {controller['scenarios']} scenarios · {controller['motor_cases']} motor cases"
                        if controller["status"] == "matched" else "No controller replay available")
                    say("CAD and compiled firmware were not rerun.")
            else:
                print(json.dumps(result, indent=2))
            return 2 if replay and replay["status"] == "unavailable" else 0
        if action == "offline":
            from . import offline

            offline.export(locate(args[0]), opts.out)
            say(f"Saved offline review to {opts.out}")
            return 0
        if action == "reference":
            from .reference import describe, inspect

            record = inspect(Path(args[0]).expanduser(), width=opts.width, meaning=opts.meaning)
            data = json.dumps(record, indent=2, allow_nan=False)
            if opts.out is not None:
                with opts.out.open("x", encoding="utf-8") as output:
                    output.write(data + "\n")
            if interactive:
                say(describe(record))
                say(record.get("question", "Reference confirmed locally."))
                if opts.out:
                    say(f"Saved to {opts.out}")
            else:
                print(data)
            return 0
        if action == "studio":
            from .design_jobs import Design
            from .studio import serve
            from .studio_jobs import managed

            doodle = opts.doodle or opts.doodle_jobs or opts.cad_dir is not None
            if args and not (opts.design or doodle):
                serve(locate(args[0]), launch=not opts.plain)
            else:
                adapter = None if doodle else Design(opts.provider, opts.model)
                flag = "--doodle" if doodle else "--design"
                options = dict(cad_dir=opts.cad_dir, power=opts.power, motor=opts.motor, board=opts.driver or "2130") if opts.cad_dir else {}
                with managed(args[0] if args else None, design=adapter, **options) as trial:
                    print(f"Reopen with mango studio {flag} {trial.workspace.name}")
                    # Preserve the original link-only flag for scripts.
                    serve(trial.project, launch=not (opts.plain or opts.doodle_jobs), trial=trial)
            return 0
        if action == "bom":
            from . import bom

            result = bom.inspect(locate(args[0]))
            if opts.compare is not None:
                result = bom.compare(result, bom.inspect(locate(opts.compare)))
            if interactive:
                bom.display(result, Console())
            else:
                print(json.dumps(result, indent=2))
            return 0
        if action == "drive":
            from .drive import study

            result = study(locate(args[0]), opts.cad_dir)
            print(json.dumps(result, indent=2))
            return int(not all(result["checks"].values()))
        if action == "control":
            from . import control, control_replay, plant

            project = locate(args[0])
            result = runner.snapshot(project)
            unfinished(result)
            if not result.candidate:
                raise ValueError("Finish a valid build before running its controller.")
            contract = control.from_run(project, result.candidate)
            model = plant.from_run(project, result.candidate, contract)
            report, traces = control_replay.replay(contract, model)
            if opts.out is not None:
                control_replay.save(opts.out, contract, report, traces, model)
            for line in control_replay.summary(contract, report, model):
                say(line)
            if opts.out is not None:
                say(f"Saved controller.json, plant.json, controller-report.json and {len(traces)} traces in {opts.out}")
            else:
                say("Add --out FOLDER to save the contract, motor model, report and traces.")
            return int(report["result"] != "pass")
        if action == "firmware":
            return firmware_command(opts, args)
        if action == "providers":
            found = providers.installed()
            for key, name in providers.PROVIDERS.items():
                status = "installed" if key in found else "missing"
                say(f"  {name:14}  {status:10}  mango login {key}")
            say("Sign-in is managed by each provider. Availability only checks PATH.")
            return 0
        if action == "login":
            return subprocess.call(providers.login_command(workflow.provider_name(args[0])))
        if action == "list":
            paths = workflow.projects()
            for path in paths:
                result = runner.snapshot(path)
                status = "pending" if result.pending else result.status
                change = f"  ·  {result.pending[:60]}" if result.pending else ""
                say(f"  {status:10}  {path.name:32}  {result.name}{change}")
            if not paths:
                say("No projects in ./robots yet. Try mango demo.")
            return 0
        if action == "home" and not interactive:
            if sys.stdin.isatty() or not (prompt := sys.stdin.read().strip()):
                say(HELP)
                return 0
            action, args = "design", [prompt]
        project = None
        if action == "design":
            project = workflow.begin(" ".join(args), opts.provider, opts.model, opts.project)
        elif action == "demo":
            project = workflow.demo(opts.project, opts.cad_dir, power=opts.power, motor=opts.motor, board=opts.driver or "2130")
        elif action != "home":
            project = locate(args[0])
            if action == "revise":
                project = workflow.begin(args[1], opts.provider, opts.model, revise=project)
        if interactive and action in {"home", "design", "demo", "review", "revise", "resume", "build"}:
            from .ui import Studio

            studio = Studio(
                project, action, opts.provider, opts.model, opts.project if not project else None
            )
            studio.run()
            return 0
        if project:
            say(f"  Project    {project}")
        if action in ("design", "demo", "resume", "revise"):
            asyncio.run(workflow.resume(project, say, opts.provider, opts.model))
        elif action == "open":
            open_preview(runner.snapshot(project))
        elif action == "review":
            result = runner.snapshot(project)
            say(f"  {result.name}  ·  {result.status}  ·  {result.candidate or 'no candidate'}")
            unfinished(result)
            for check in result.checks:
                say(f"  {check['status']:10} {check['id']}  ·  {check['detail']}")
            if result.run:
                say(result.run / "review.md")
            earlier = runner.history(project)[1:]
            if earlier:
                say("  Earlier runs")
            for row in earlier:
                label = "approved" if row["archive"] else "superseded" if row["candidate"] else row["status"]
                say(f"  {row['run']}        {label:10} {row['candidate'] or ''}".rstrip())
            if result.error:
                raise RuntimeError(result.error)
        elif action == "discard":
            request = workflow.discard(project)
            say(f"  Dropped    {request}")
            say("  The project files and earlier runs are unchanged.")
        elif action == "build":
            asyncio.run(workflow.build(project, say))
        elif action == "approve":
            asyncio.run(workflow.approve(project, args[1], say))
        else:
            unfinished(runner.snapshot(project))
            asyncio.run(runner.run(project, "status", emit=say))
        return 0
    except KeyboardInterrupt:
        say("Stopped. Use mango resume PROJECT to continue.")
        return 130
    except (BadZipFile, KeyError, OSError, ValueError, TypeError, RuntimeError) as exc:
        Console(stderr=True).print(Text(f"Mango  ·  {exc}", style="bold red"))
        return 1
