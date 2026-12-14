"""Approve and export only the current, completed managed Studio run."""

import asyncio
import hashlib
import io
import json
import re
import stat
import zlib
from datetime import datetime
from zipfile import BadZipFile, ZipFile

from . import runner, verification, workflow
from .jobs import Conflict


def verified_bundle(result):
    """Check the exact bytes returned to the browser, without extracting the archive."""
    data = result.archive.read_bytes()
    listing = (result.run / "manifest.json").read_bytes()
    identity = result.run.name + "-" + hashlib.sha256(listing).hexdigest()[:12]
    if identity != result.candidate:
        raise Conflict("Manifest changed")
    hashes = json.loads(listing)
    expected = set(hashes) | {"manifest.json", "approval.json"}
    with ZipFile(io.BytesIO(data)) as bundle:
        for entry in bundle.infolist():
            if (entry.orig_filename != entry.filename or not runner.schema.portable_path(entry.filename)
                    or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)):
                raise Conflict("Unsafe archive entry")
        names = bundle.namelist()
        if len(names) != len(expected) or set(names) != expected:
            raise Conflict("Unexpected or duplicate files")
        if bundle.getinfo("manifest.json").file_size != len(listing) or bundle.read("manifest.json") != listing:
            raise Conflict("Manifest mismatch")
        if bundle.getinfo("approval.json").file_size > 4096:
            raise Conflict("Invalid receipt")
        receipt = json.loads(bundle.read("approval.json"))
        if not isinstance(receipt, dict) or receipt.get("candidate") != identity:
            raise Conflict("Receipt mismatch")
        if (receipt.get("scope") != "Design review only. Manual checks remain open."
                or datetime.fromisoformat(receipt["approved_at"]).tzinfo is None):
            raise Conflict("Invalid approval record")
        for name, digest in hashes.items():
            if bundle.getinfo(name).file_size != (result.run / name).stat().st_size:
                raise Conflict("Archived file size changed")
            with bundle.open(name) as member:
                if hashlib.file_digest(member, "sha256").hexdigest() != digest:
                    raise Conflict("Archived file changed")
        try:
            name = "verification/index.json"
            verification.check_receipt(receipt, json.loads(bundle.read(name)) if name in hashes else None)
        except (KeyError, TypeError, ValueError) as exc:
            raise Conflict("Controller checks differ from approval") from exc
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
