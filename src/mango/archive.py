"""Verify a version against an independently supplied candidate ID, without extraction."""
import hashlib
import json
import re
import stat
import unicodedata
import zlib
from contextlib import contextmanager
from datetime import datetime
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from . import interfaces, playback, runner, verification

MIB = 1024 * 1024
MAX_MEMBERS = 4096
MAX_MEMBER = 512 * MIB
MAX_TOTAL = 2 * 1024 * MIB
MAX_RECORD = 16 * MIB
MANIFEST = "manifest.json"
RECEIPT = "approval.json"
SCOPE = "Design review only. Manual checks remain open."


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _inventory(bundle):
    entries = bundle.infolist()
    _require(len(entries) <= MAX_MEMBERS, "Too many archive members")
    names = set()
    total = 0
    for entry in entries:
        name = entry.filename
        _require(entry.orig_filename == name and runner.schema.portable_path(name)
                 and stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG), "Unsafe archive entry")
        _require(not entry.flag_bits & 1 and entry.compress_type in (ZIP_STORED, ZIP_DEFLATED),
                 "Unsupported ZIP encoding")
        key = unicodedata.normalize("NFC", name).casefold()
        _require(key not in names, "Duplicate archive member")
        names.add(key)
        total += entry.file_size
        _require(entry.file_size <= MAX_MEMBER and total <= MAX_TOTAL, "Archive exceeds review limits")
    for name in names:
        parts = name.split("/")
        _require(not any("/".join(parts[:i]) in names for i in range(1, len(parts))), "Conflicting archive paths")
    _require({MANIFEST, RECEIPT} <= set(bundle.namelist()), "Missing manifest or approval record")


def _json(raw):
    return json.loads(raw, object_pairs_hook=interfaces.unique_pairs)


class Approved:
    """Read only verified members, and retain no open handles beyond the caller's ZipFile."""

    def __init__(self, bundle, candidate, *, run=None):
        _require(re.fullmatch(r"[0-9]{3,}-[0-9a-f]{12}", candidate), "Expected the version ID from Review")
        self.bundle = bundle
        self.candidate = candidate
        self.number, fingerprint = candidate.split("-")
        _inventory(bundle)
        _require(bundle.getinfo(MANIFEST).file_size <= 2 * MIB, "Manifest too large")
        _require(bundle.getinfo(RECEIPT).file_size <= 4096, "Approval record too large")
        listing = bundle.read(MANIFEST)
        _require(hashlib.sha256(listing).hexdigest()[:12] == fingerprint, "Manifest differs from expected version")
        if run is not None:
            _require(run.name == self.number and listing == (run / MANIFEST).read_bytes(), "Manifest changed")
        hashes = _json(listing)
        _require(isinstance(hashes, dict) and not ({MANIFEST, RECEIPT} & hashes.keys())
                 and set(bundle.namelist()) == set(hashes) | {MANIFEST, RECEIPT}, "Unexpected or missing files")
        self.hashes = hashes
        receipt = _json(bundle.read(RECEIPT))
        _require(isinstance(receipt, dict) and receipt.get("candidate") == candidate, "Approval version mismatch")
        _require(receipt.get("scope") == SCOPE and datetime.fromisoformat(receipt["approved_at"]).tzinfo is not None,
                 "Invalid approval record")
        for name, digest in hashes.items():
            if run is not None:
                _require(bundle.getinfo(name).file_size == (run / name).stat().st_size, "Archived file size changed")
            with bundle.open(name) as stream:
                _require(hashlib.file_digest(stream, "sha256").hexdigest() == digest, f"Archived file changed: {name}")
        self.index = None
        if any(name.startswith("verification/") for name in hashes):
            self.index = verification.check_records(self.number, hashes, self.json)
            _require(self.index["result"] != "fail", "Controller checks failed")
        verification.check_receipt(receipt, self.index)

    def copy_verified(self, name, target):
        """Stream a large member to a caller-owned scratch file. Use only after success."""
        _require(name in self.hashes, f"Missing evidence: {name}")
        digest = hashlib.sha256()
        with self.bundle.open(name) as source:
            for block in iter(lambda: source.read(MIB), b""):
                digest.update(block)
                target.write(block)
        _require(digest.hexdigest() == self.hashes[name], f"Record changed: {name}")

    def read(self, name):
        _require(name in self.hashes, f"Missing evidence: {name}")
        _require(self.bundle.getinfo(name).file_size <= MAX_RECORD, f"Record too large: {name}")
        data = self.bundle.read(name)
        _require(hashlib.sha256(data).hexdigest() == self.hashes[name], f"Record changed: {name}")
        return data

    def json(self, name):
        return _json(self.read(name))


@contextmanager
def checked(path, candidate, *, replay=False):
    """No project lookup, archive extraction, provider, compiler or archived program."""
    try:
        with ZipFile(path) as bundle:
            archive = Approved(bundle, candidate)
            report = archive.json("report.json")
            _require(report["status"] == "review" and isinstance(report["checks"], list)
                     and all(row["status"] in ("pass", "manual") for row in report["checks"]),
                     "Archive does not contain a passing design review")
            for name in ("source/plan.json", "source/intent.txt", "source/model.py", "assembly.step", "BOM.csv", "preview.html"):
                _require(name in archive.hashes and bundle.getinfo(name).file_size, f"Missing required file: {name}")
            motion = {"simulation.json", "trace.csv"}
            if archive.json(verification.PLAN).get("motion") or motion.intersection(archive.hashes):
                _require(motion <= archive.hashes.keys(), "Incomplete motion evidence")
                inputs = archive.json("simulation.json")["inputs"]
                for name in playback.INPUTS:
                    _require(inputs.get(name) == archive.hashes[name], f"Motion input changed: {name}")
            result = {
                "candidate": candidate, "integrity": "verified", "files": len(archive.hashes),
                "manual_checks": sum(row["status"] == "manual" for row in report["checks"]),
                "verification": verification.summary(archive.index) if archive.index else None,
            }
            if replay:
                from .archive_replay import reproduce

                result["replay"] = reproduce(archive)
            yield archive, result
    except (BadZipFile, zlib.error, EOFError, RecursionError, KeyError, IndexError,
            AttributeError, TypeError, ArithmeticError, NotImplementedError) as exc:
        raise ValueError("Invalid or incomplete approval archive") from exc


def inspect(path, candidate, *, replay=False):
    with checked(path, candidate, replay=replay) as (_, result):
        return result
