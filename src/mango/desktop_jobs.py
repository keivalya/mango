"""Bind Studio to one existing project. The CLI checkpoint is the durable job record."""

import hashlib
import json
import os
import re
from contextlib import contextmanager, suppress
from pathlib import Path

from . import project_store as store
from . import publication, runner, studio_jobs, workflow
from .design_jobs import Design
from .doodle_jobs import Doodle
from .jobs import Conflict, Jobs, Rejection


class Unsupported(ValueError):
    """The selected folder can only be reviewed."""


class Exists(ValueError):
    """The destination folder already exists."""


def _identity(project, state):
    # Older CLI requests have no attempt ID. Bind Resume to exactly what was opened.
    if "attempt" in state:
        attempt = state["attempt"]
        if not isinstance(attempt, str) or not re.fullmatch(studio_jobs.ID, attempt):
            raise Unsupported
        return attempt
    data = [state, publication.digests(project)]
    return store.text_digest(json.dumps(data, sort_keys=True, allow_nan=False))[:32]


class ProjectDesign(Design):
    checkpoint = staticmethod(_identity)

    def inputs_match(self, project, state):
        # Legacy CLI checkpoints are bound to the inputs by _identity instead.
        return ("attempt" not in state and "inputs" not in state) or super().inputs_match(project, state)

    def validate(self, project, command):
        state = store.session(project)
        if state.get("kind") not in self.kinds or not store.editable(project, {}):
            raise Conflict("Reopen the project in review")
        super().validate(project, command)


class ProjectCreate(ProjectDesign):
    """Reserve a brand-new desktop destination folder only when creation is submitted."""

    reserves_folder = True

    def reserve(self, project, command, owner):
        if not command.prompt.strip():
            raise Conflict("Expected a design prompt")
        try:
            workflow.provider_name(self.provider)
        except RuntimeError as exc:
            raise Rejection("provider", "Provider unavailable") from exc
        parent = project.parent
        if parent.is_symlink() or not parent.is_dir():
            raise Conflict("Choose an existing destination folder")
        try:
            project.mkdir(parents=False, exist_ok=False)
        except FileExistsError as exc:
            raise Rejection("exists", "That folder already exists") from exc

        def rollback():
            # Only remove the empty folder if admission failed before the job started.
            if not (project / store.STATE).exists():
                with suppress(OSError):
                    (project / ".mango" / "lock").unlink(missing_ok=True)
                with suppress(OSError):
                    (project / ".mango").rmdir()
                with suppress(OSError):
                    project.rmdir()

        owner.callback(rollback)

    def validate(self, project, command):
        if command.operation == "create":
            return Design.validate(self, project, command)
        super().validate(project, command)


class ProjectDemo(Doodle):
    checkpoint = staticmethod(_identity)


class DesktopTransport(studio_jobs.Transport):
    desktop = True
    on_created = None

    def start(self):
        key = hashlib.sha256(os.fsencode(self.project)).hexdigest()[:32]
        self.jobs = Jobs(key, self.project, ":memory:", self.design or ProjectDemo())
        self.draft = Path.home() / ".mango" / "desktop" / "drafts" / key / "request.txt"
        self.last_seen = None
        self.refresh()

    def _revision(self):
        # Avoid hashing a large assembly three times during initial Studio connection.
        # This hint only affects display. Admission still verifies the full candidate.
        marker = (self.project / store.STATE).stat()
        runs = self.project / "runs"
        return (marker.st_ino, marker.st_mtime_ns, runs.stat().st_mtime_ns if runs.is_dir() else None)

    def _unreserved(self):
        return bool(getattr(self.design, "reserves_folder", False) and self.jobs.latest_job() is None)

    def project_state(self):
        return {} if self._unreserved() else store.session(self.project)

    def _account(self, state, latest_job):
        info = super()._account(state, latest_job)
        if self._unreserved() and not self.design.provider and info["available"]:
            # Keep the provider shown in the composer even if PATH changes
            # between sign-in and creation.
            self.design.provider = info["provider"]
        return info

    def login_target(self, expected):
        self.refresh()
        return super().login_target(expected)

    def refresh(self):
        """Import an external writer's last saved state. Never run a job on open."""
        if self._unreserved() or self.jobs.tasks or self.last_seen == self._revision():
            return
        with store.locks.hold(self.project):
            revision = self._revision()
            state = store.session(self.project)
            adapter = self.jobs.adapter
            if state.get("kind") not in adapter.kinds or (self.design and not store.editable(self.project, {})):
                raise Unsupported
            job = adapter.checkpoint(self.project, state)
            phase = state.get("phase")
            if phase in adapter.phases:
                if self.design and not {"intent", "provider", "model", "attempts_left"} <= state.keys():
                    raise Unsupported
                if adapter.resumable(self.project, job):
                    self.jobs.restore(job, "interrupted", "Progress saved")
                else:
                    self.jobs.restore(job, "failed", "Design needs a change")
            elif phase == "done":
                result = runner.snapshot(self.project)
                if result.candidate:
                    self.jobs.restore(job, "completed", "Run recorded", run=result.run.name)
                elif result.status == "failed" and result.run and not self.design:
                    self.jobs.restore(job, "failed", "Build failed")
                else:
                    raise Unsupported
            else:
                raise Unsupported
            self.last_seen = revision

    def read(self, route):
        if route == "jobs/session":
            with suppress(store.locks.Busy):
                self.refresh()
        data = super().read(route)
        if route == "jobs/session" and self.design:
            data["example"] = False
            data["draft"] = ""
            with suppress(OSError, UnicodeError):
                data["draft"] = self.read_draft()
        return data

    def _ensure_draft_dir(self):
        home = Path.home()
        for folder in (
            home / ".mango",
            home / ".mango" / "desktop",
            home / ".mango" / "desktop" / "drafts",
            self.draft.parent,
        ):
            if folder.is_symlink():
                raise ValueError("Use a local drafts folder")
            folder.mkdir(mode=0o700, exist_ok=True)

    def read_draft(self):
        if any(p.is_symlink() for p in (self.draft, self.draft.parent, self.draft.parent.parent)):
            return ""
        if not self.draft.is_file() or self.draft.stat().st_size > 12000:
            return ""
        return self.draft.read_text(encoding="utf-8")

    def copy_draft(self, proof):
        """Copy an explicitly chosen revision draft before serving the new editor."""
        if (not self.design or not isinstance(proof, dict) or set(proof) != {"slot", "digest"}
                or not isinstance(proof["slot"], str) or not re.fullmatch("[0-9a-f]{32}", proof["slot"])):
            raise ValueError
        source = self.draft.parent.parent / proof["slot"] / "request.txt"
        self._ensure_draft_dir()
        if (source == self.draft or source.parent.is_symlink() or source.is_symlink()
                or not source.is_file() or not 0 < source.stat().st_size <= 12000):
            raise ValueError
        with store.locks.hold(source.parent), store.locks.hold(self.draft.parent):
            if self.draft.is_symlink() or self.draft.exists():
                raise ValueError
            with source.open("rb") as stream:
                data = stream.read(12001)
            if (not 0 < len(data) <= 12000 or hashlib.sha256(data).hexdigest() != proof["digest"]
                    or b"\0" in data or len(data.decode("utf-8")) > 3000):
                raise ValueError
            store.write(self.draft, data)

    def submit(self, route, body):
        if route == "jobs/draft" and self.design:
            if not isinstance(body, dict) or set(body) != {"text", "previous"}:
                raise ValueError
            if not all(isinstance(s, str) and len(s) <= 3000 and "\0" not in s for s in body.values()):
                raise ValueError
            self._ensure_draft_dir()
            with store.locks.hold(self.draft.parent):
                if self.read_draft() != body["previous"]:
                    raise Conflict("Draft changed in another window")
                if body["text"]:
                    store.write(self.draft, body["text"])
                else:
                    self.draft.unlink(missing_ok=True)
            return {}
        if route == "jobs/example":
            raise Conflict("Open an existing project to edit it")
        if (route == "jobs" and isinstance(body, dict)
                and not ({"base", "correct"} & body.keys())
                and not getattr(self.design, "reserves_folder", False)):
            raise Conflict("Open an existing project to edit it")
        result = super().submit(route, body)
        if route == "jobs" and self.on_created is not None:
            # Admission succeeded. A retry or later edit must not send another event.
            notify, self.on_created = self.on_created, None
            with suppress(OSError):
                notify()
        return result

    async def shutdown(self):
        self.closed.set()
        for task in self.jobs.tasks.values():
            task.cancel()
        await super().shutdown()


@contextmanager
def editing(project):
    project = project.resolve(strict=True)
    kind = store.session(project).get("kind")
    if kind not in (*Design.kinds, *Doodle.kinds):
        raise Unsupported
    design = ProjectDesign() if kind in Design.kinds else None
    with studio_jobs._running(project.parent, design, transport_type=DesktopTransport, project=project) as transport:
        yield transport


def destination_path(selection):
    """Validate a new desktop project path without creating any folder on disk."""
    if not isinstance(selection, str) or not selection or "\0" in selection:
        raise ValueError("Choose a local destination folder.")
    path = Path(selection)
    if not path.is_absolute() or not path.name or path.name in {".", ".."}:
        raise ValueError("Choose a new project folder name.")
    parent = path.parent
    if parent.is_symlink() or not parent.is_dir():
        raise ValueError("Choose an existing parent folder.")
    if (parent / store.STATE).exists() or parent.name in {".mango", "runs", "releases"}:
        raise Unsupported("Choose a folder outside existing Mango projects.")
    resolved = parent.resolve(strict=True) / path.name
    if resolved.exists() or resolved.is_symlink():
        raise Exists("That folder already exists.")
    return resolved


@contextmanager
def creating(destination, *, provider=None, model=None):
    """Open the blank Studio composer for a new project. Reserves no folder until submission."""
    project = destination_path(str(destination))
    design = ProjectCreate(provider, model)
    with studio_jobs._running(project.parent, design, transport_type=DesktopTransport, project=project) as transport:
        yield transport
