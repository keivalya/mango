"""Approve and export only the current, completed managed Studio run."""

import asyncio
import io
import re
import zlib
from zipfile import BadZipFile, ZipFile

from . import archive, runner, workflow
from .jobs import Conflict


def verified_bundle(result):
    """Check the exact bytes returned to the browser, without extracting the archive."""
    data = result.archive.read_bytes()
    try:
        with ZipFile(io.BytesIO(data)) as bundle:
            archive.Approved(bundle, result.candidate, run=result.run)
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError, BadZipFile, zlib.error, EOFError) as exc:
        raise Conflict(str(exc)) from exc
    return data


def release(transport, body, *, download):
    """Called on an HTTP worker. Keep ZIP and helper work off the job service loop."""
    if not isinstance(body, dict) or set(body) != {"candidate"}:
        raise ValueError("Expected a candidate")
    candidate = body["candidate"]
    if not isinstance(candidate, str) or not re.fullmatch(r"[0-9]{3,}-[0-9a-f]{12}", candidate):
        raise ValueError("Invalid candidate")
    project = transport.project
    try:
        with workflow.locks.hold(project):
            number = candidate.split("-")[0]
            if transport.call(transport.completed_run) != number or workflow.session(project).get("phase") != "done":
                raise Conflict("No completed job for this version")
            result = runner.snapshot(project)
            if result.candidate != candidate or result.pending:
                raise Conflict("Review the latest version")
            if download:
                if not result.archive:
                    raise Conflict("Approval required")
                return verified_bundle(result)
            if not runner.summarize(result)["approval"]["allowed"]:
                raise Conflict("This version cannot be approved")
            asyncio.run(workflow.approve_locked(project, candidate, lambda _: None))
            return {"candidate": candidate}
    except (ValueError, TypeError, KeyError, BadZipFile, zlib.error, EOFError, RuntimeError, OSError) as exc:
        raise Conflict("Review the current project before continuing") from exc
