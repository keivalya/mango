"""One local Studio session. Only the native host can opt into editing."""

import json
import os
import sys
import threading
from contextlib import ExitStack
from pathlib import Path

from . import desktop_jobs, studio
from .project_store import locks


def project_root(selection):
    if not isinstance(selection, str) or not selection or not Path(selection).is_absolute():
        raise ValueError("Choose a local project.")
    path = Path(selection)
    if path.is_file() and path.name in {"plan.json", ".mango.json"} and not path.is_symlink():
        path = path.parent
    if not path.is_dir():
        raise ValueError("Choose a project folder or its plan.json file.")
    return path.resolve(strict=True)


def main():
    with ExitStack() as resources:
        return _serve(resources)


def _created():
    # A single acknowledgement on the private pipe, without any project data.
    sys.stdout.buffer.write(b"+")
    sys.stdout.buffer.flush()


def _editor_environment():
    # The packaged interpreter uses -IB. Its helper processes need the same
    # isolation from shell overrides and must leave the app bundle unchanged.
    for key in (locks.INHERITED, "PYTHONHOME", "PYTHONPATH", "PYTHONPYCACHEPREFIX"):
        os.environ.pop(key, None)
    os.environ.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    paths = [p for p in os.get_exec_path() if os.path.isabs(p)]
    if sys.platform == "darwin":
        # Finder launches do not inherit a login shell's PATH.
        paths.extend([str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"])
    elif sys.platform.startswith("linux"):
        paths.append(str(Path.home() / ".local/bin"))
    os.environ["PATH"] = os.pathsep.join(dict.fromkeys(paths))


def _serve(resources):
    # One bounded JSON line selects the project. No path or session URL in diagnostics.
    control = sys.stdin.buffer
    acknowledge = os.environ.pop("MANGO_DESKTOP_CREATED_EVENT", "") == "1"
    try:
        line = control.readline(65536)
        if not line.endswith(b"\n"):
            return 1
        selection = json.loads(line)
        trial = None
        if (isinstance(selection, dict) and selection.get("mode") == "edit"
                and set(selection) in ({"mode", "project"}, {"mode", "project", "copy_draft"})):
            project = project_root(selection["project"])
            _editor_environment()
            trial = resources.enter_context(desktop_jobs.editing(project))
        elif isinstance(selection, dict) and set(selection) == {"mode", "project"} and selection["mode"] == "create":
            project = desktop_jobs.destination_path(selection["project"])
            _editor_environment()
            trial = resources.enter_context(desktop_jobs.creating(project))
            if acknowledge:
                trial.on_created = _created
        else:
            project = project_root(selection)
        service, url = studio.server(project, trial=trial)
    except locks.Busy:
        print("busy", flush=True)
        return 1
    except desktop_jobs.Exists:
        print("exists", flush=True)
        return 1
    except desktop_jobs.Unsupported:
        print("unsupported", flush=True)
        return 1
    except (ValueError, OSError, TypeError, KeyError, RecursionError):
        print("unavailable", flush=True)
        return 1

    with service:
        # Only the native picker can request a copy, after normal project validation.
        if isinstance(selection, dict) and "copy_draft" in selection:
            try:
                trial.copy_draft(selection["copy_draft"])
            except (OSError, ValueError, locks.Busy):
                print("draft", flush=True)
                return 1
        worker = threading.Thread(target=service.serve_forever, kwargs={"poll_interval": 0.05})
        worker.start()
        try:
            print(url, flush=True)
            # Closing the pipe also stops the service if the host disappears unexpectedly.
            control.read(1)
        except BrokenPipeError:
            pass
        finally:
            service.shutdown()
            worker.join()
    return 0


if __name__ == "__main__":
    sys.exit(main())
