"""Choose what a reviewer sees first: one state, one leading finding, a few facts and the next actions.

A pure function of evidence that is already recorded. It reads no files and runs no project code,
so the terminal, the browser and the skill can each call it on what they trust and show the same
answer. It never hides a failure, never infers a pass from a missing file and never offers an
action the workflow would refuse.
"""

import math

FORMAT = 1

# Labels shown beside a value. A green status or an approval never stands in for these.
EVIDENCE = {
    "measured": "Measured in CAD",
    "simulated": "Simulated",
    "estimated": "Estimated",
    "records": "From records",
    "verified": "Verified by reviewer",
    "missing": "Missing",
    "unknown": "Unclassified",
}
SIMULATED = ("motion_path", "motion_corners", "motion_limits", "motion_rotation", "motion_clear_")
MEASURED = ("topology", "interference", "bed_", "motion_")
TOPICS = {"static_balance": "balance", "motion_energy": "energy", "components": "parts"}
PREFIXES = (
    ("component_", "parts"),
    ("electrical_", "wiring"),
    ("motion_", "motion"),
    ("bed_", "printing"),
)

NOUNS = {"parts": "part records", "checks": "checks"}

# What each state offers, most useful first. A surface shows the first three it supports.
ACTIONS = {
    "draft": ("rebuild", "revise", "review"),
    "pending": ("resume", "discard", "review"),
    "missing": ("rebuild", "review", "latest"),
    "stale": ("rebuild", "review", "revise", "inspect", "export"),
    "previous": ("latest", "attempt", "review", "inspect", "export"),
    "failed": ("revise", "review", "inspect", "open", "export"),
    "ready": ("review", "revise", "inspect", "open", "export"),
    "approved": ("review", "revise", "inspect", "open", "export"),
}
# A failed run opened for its recorded evidence. It is never revised, exported or approved there.
ATTEMPT_ACTIONS = ("review", "inspect", "reviewable")
LABELS = {
    "rebuild": "Rebuild",
    "revise": "Revise",
    "review": "Review",
    "resume": "Resume",
    "discard": "Discard",
    "latest": "Return to latest",
    "attempt": "See what failed",
    "reviewable": "Back to the reviewable run",
    "inspect": "Inspect",
    "open": "Open 3D",
    "export": "Export draft",
}
TERMINAL = frozenset({"review", "revise", "open", "resume", "discard", "rebuild"})
BROWSER = frozenset({"review", "inspect", "export", "latest", "attempt", "reviewable"})


def humanize(key):
    return key.replace("_", " ").capitalize()


def first_sentence(text):
    text = " ".join(str(text).split())
    head, dot, _ = text.partition(". ")
    return head + "." if dot else text


def amount(value, unit):
    """A display string with at most three decimals, never scientific notation."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    shown = f"{value:.3f}".rstrip("0").rstrip(".")
    shown = "0" if shown in ("-0", "") else shown
    return f"{shown} {unit}".strip() if unit else shown


def topic(key, spec=None):
    if key in TOPICS:
        return TOPICS[key]
    for prefix, name in PREFIXES:
        if key.startswith(prefix):
            return name
    if key in ("topology", "interference"):
        return "geometry"
    kind = (spec or {}).get("kind")
    return {"size": "fit", "gap": "fit", "mass": "mass"}.get(kind, "checks")


def classify(row, spec=None):
    """Return the evidence kind and the files that support one recorded check."""
    key, status = str(row.get("id", "")), row.get("status")
    if key == "static_balance":
        return "estimated", ["balance.json"]
    if key == "motion_energy":
        return "estimated", ["energy.json", "energy.csv"]
    if key.startswith(SIMULATED):
        return "simulated", ["simulation.json", "trace.csv"]
    if key == "components" or key.startswith("component_"):
        verified = status == "pass" and "Verified on" in str(row.get("detail", ""))
        kind = "verified" if verified else "records" if status == "pass" else "estimated"
        return kind, ["source/components.json"]
    if key.startswith("electrical_"):
        return ("records" if status == "pass" else "missing"), ["electrical.json", "connections.csv"]
    if spec is not None:
        kind = spec.get("kind")
        if kind == "review":
            return "missing", ["source/plan.json"]
        if kind == "mass":
            return "estimated", ["assembly.step"]
        return "measured", ["assembly.step"]
    if key.startswith(MEASURED):
        return "measured", ["assembly.step"]
    return "unknown", []


def replayed(key, studies):
    """What the run's motion record says about one check, or an empty dict."""
    metrics = (studies.get("simulation") or {}).get("metrics")
    data = metrics.get(key) if isinstance(metrics, dict) else None
    return data if isinstance(data, dict) else {}


def first_failed(row, studies):
    """When a failed motion check first failed, in seconds into the replay, or None if untimed."""
    key = str(row.get("id", ""))
    if row.get("status") != "fail" or not key.startswith(SIMULATED):
        return None
    at = replayed(key, studies).get("failed_at_s")
    finite = isinstance(at, (int, float)) and not isinstance(at, bool) and math.isfinite(at)
    return at if finite and at >= 0 else None


def parts_of(row, spec, studies):
    """Name the parts a check is about, from the plan, the records, the balance study or the parts
    a motion check recorded at its first failure."""
    key = str(row.get("id", ""))
    found = [spec.get(k) for k in ("part", "a", "b")] if spec else []
    if key.startswith(SIMULATED) and row.get("status") == "fail":
        failure = replayed(key, studies).get("failure")
        found.extend((failure.get("parts") if isinstance(failure, dict) else None) or [])
    if key.startswith("component_"):
        for record in (studies.get("components") or {}).get("components", []):
            if key == "component_" + str(record.get("id")):
                found.extend(record.get("parts") or [])
    if key == "static_balance":
        found.extend(p.get("id") for p in (studies.get("balance") or {}).get("parts", [])
                     if p.get("source") == "estimated")
    return [p for p in dict.fromkeys(found) if isinstance(p, str) and p != "assembly"]


def evidence_rows(checks, plan=None, studies=None):
    """Every recorded check with its requirement, evidence label, supporting files and parts."""
    plan, studies = plan or {}, studies or {}
    specs = {c.get("id"): c for c in plan.get("checks", []) if isinstance(c, dict)}
    texts = {r.get("id"): r.get("text") for r in plan.get("requirements", []) if isinstance(r, dict)}
    rows = []
    for row in checks:
        if not isinstance(row, dict):
            continue
        key = str(row.get("id", ""))
        spec = specs.get(key)
        kind, sources = classify(row, spec)
        requirement = row.get("requirement")
        rows.append(
            {
                "id": key,
                "status": str(row.get("status", "unknown")),
                "detail": str(row.get("detail", "")),
                "requirement": requirement,
                "requirement_text": texts.get(requirement),
                "value": row.get("value"),
                "unit": row.get("unit"),
                "shown": amount(row.get("value"), row.get("unit")),
                "evidence": EVIDENCE[kind],
                "sources": [*sources, "report.json"],
                "topic": topic(key, spec),
                "parts": parts_of(row, spec, studies),
                "at_s": first_failed(row, studies),
            }
        )
    return rows


def uncertain(row, studies):
    """True when an estimate passes nominally but its recorded bounds could overturn it."""
    balance = studies.get("balance") or {}
    if row["id"] == "static_balance" and balance.get("status") == "estimate":
        lower = balance.get("margin_lower_mm")
        return isinstance(lower, (int, float)) and lower <= 0
    return False


def balance_detail(balance):
    parts = balance.get("parts") or []
    estimated = sum(p.get("source") == "estimated" for p in parts)
    margin, lower = balance.get("margin_mm"), balance.get("margin_lower_mm")
    where = "inside" if margin > 0 else "outside"
    return (
        f"{estimated} of {len(parts)} part masses are estimated. The estimated centre lies "
        f"{abs(margin):.2f} mm {where} the supports, but the uncertainty bounds extend "
        f"{abs(lower):.2f} mm outside."
    )


def findings(rows, plan=None, studies=None):
    """Group open and failed checks by requirement and topic, most consequential first."""
    plan, studies = plan or {}, studies or {}
    order = {r.get("id"): i for i, r in enumerate(plan.get("requirements", [])) if isinstance(r, dict)}
    groups = {}
    for row in rows:
        if row["status"] == "pass":
            continue
        failed = row["status"] == "fail"
        tier = (1 if row["requirement"] else 2) if failed else 3 if uncertain(row, studies) else 4
        key = (tier, row["requirement"], row["topic"] if tier != 2 else row["id"])
        groups.setdefault(key, []).append(row)
    result = []
    for (tier, requirement, _), members in groups.items():
        lead = members[0]
        # One check is named by itself. Several are named by their requirement or topic.
        name = humanize(lead["id"]) if len(members) == 1 else requirement or lead["topic"].capitalize()
        if tier in (1, 2):
            title = f"{name} failed" if len(members) == 1 else f"{name} failed {len(members)} checks"
        elif tier == 3:
            title = f"{lead['topic'].capitalize()} needs review"
        else:
            noun = NOUNS.get(lead["topic"], lead["topic"] + " checks")
            title = f"{name} needs a check" if len(members) == 1 else f"{len(members)} {noun} open"
        detail = lead["detail"]
        if tier == 3 and lead["id"] == "static_balance":
            detail = balance_detail(studies["balance"])
        if len(members) > 1:
            more, noun = len(members) - 1, "failure" if tier < 3 else "check"
            detail += f" {more} more {noun}{'s' if more > 1 else ''} for the same issue."
        consequential = tier < 4
        result.append(
            {
                "id": lead["id"] if len(members) == 1 else f"{requirement or lead['topic']}:{tier}",
                "tier": tier,
                "status": "fail" if tier < 3 else "manual",
                "title": title,
                "detail": detail,
                "requirement": requirement,
                "requirement_text": lead["requirement_text"],
                "topic": lead["topic"],
                "checks": [m["id"] for m in members],
                "parts": list(dict.fromkeys(p for m in members for p in m["parts"])),
                # The earliest timed failure in the group, where a replay can open
                "at_s": min((m["at_s"] for m in members if m["at_s"] is not None), default=None),
                "evidence": lead["evidence"],
                "sources": lead["sources"],
                "action": "Review " + lead["topic"] if consequential and lead["topic"] != "checks" else "Review",
                "_order": (tier, order.get(requirement, len(order)), lead["id"]),
            }
        )
    result.sort(key=lambda g: g["_order"])
    for group in result:
        del group["_order"]
    return result


def facts(rows, plan=None, limit=3):
    """Up to three measured or simulated results, one per requirement. Failures come first."""
    plan = plan or {}
    chosen = []
    for index, requirement in enumerate(r for r in plan.get("requirements", []) if isinstance(r, dict)):
        valued = [r for r in rows if r["requirement"] == requirement.get("id") and r["shown"]]
        if not valued:
            continue
        failed = [r for r in valued if r["status"] == "fail"]
        simulated = [r for r in valued if r["evidence"] == EVIDENCE["simulated"]]
        row = (failed or simulated or valued)[0]
        rank = (0 if failed else 1 if simulated else 2, index)
        chosen.append((rank, row))
    chosen.sort(key=lambda item: item[0])
    keys = ("id", "status", "requirement", "requirement_text", "value", "unit", "shown", "evidence",
            "sources", "detail", "topic", "parts", "at_s")
    return [{k: row[k] for k in keys} for _, row in chosen[:limit]]


def state_of(snapshot):
    if snapshot.get("pending"):
        return "pending"
    if not snapshot.get("run"):
        return "draft"
    if snapshot.get("missing"):
        return "missing"
    if snapshot.get("freshness") == "changed":
        return "stale"
    if snapshot.get("freshness") == "previous":
        return "previous"
    failed = any(isinstance(c, dict) and c.get("status") == "fail" for c in snapshot.get("checks", []))
    # A build summarizes itself before writing the manifest, so its candidate ID does not exist yet.
    issued = snapshot.get("candidate") or snapshot.get("building")
    if failed or snapshot.get("status") != "review" or not issued:
        return "failed"
    return "approved" if snapshot.get("approved") else "ready"


def headline(state, snapshot, rows, lead_facts):
    run = snapshot.get("run")
    counts = {s: sum(r["status"] == s for r in rows) for s in ("pass", "fail", "manual")}
    if state == "pending":
        return f"Unfinished request: {snapshot['pending']}"
    if state == "draft":
        return "No build yet."
    if state == "missing":
        names = ", ".join(snapshot["missing"])
        return f"Run {run} no longer matches its record: {names}."
    if state == "stale":
        return f"The design files changed after run {run}."
    if state == "previous":
        latest = snapshot.get("latest")
        if latest and snapshot.get("latest_failed"):
            return f"Run {run} is an earlier revision. Run {latest}, the latest, did not reach review."
        return f"Run {run} is an earlier revision." + (f" Run {latest} is the latest." if latest else "")
    if state == "failed" and not counts["fail"]:
        return "The build stopped before review."
    if state == "failed":
        return f"{counts['fail']} of {counts['pass'] + counts['fail']} automatic checks failed."
    if lead_facts:
        fact = lead_facts[0]
        return f"{fact['evidence']}: {first_sentence(fact['detail'])}"
    automatic = counts["pass"] + counts["fail"]
    return f"All {automatic} automatic checks pass."


def state_finding(state, snapshot):
    """A finding about the snapshot itself. It outranks anything the checks say."""
    run = snapshot.get("run")
    if state == "pending":
        detail = "Any candidate shown predates it. Resume or discard it."
        return {"title": "Request not finished", "detail": detail}
    if state == "draft":
        return {"title": "Nothing to review", "detail": "Build the project to measure it."}
    if state == "missing":
        return {
            "title": "Evidence missing or changed",
            "detail": f"Rebuild to regenerate {', '.join(snapshot['missing'])}. The run cannot be approved.",
        }
    if state == "stale":
        detail = f"Run {run} describes earlier files. Approval is unavailable."
        return {"title": "Rebuild before review", "detail": detail}
    if state == "previous":
        return {"title": "Earlier revision", "detail": "Approval applies only to the latest run."}
    failed = any(isinstance(c, dict) and c.get("status") == "fail" for c in snapshot.get("checks") or [])
    if state == "failed" and snapshot.get("error") and not failed:
        # A failed check speaks for itself. This covers a build that stopped before checking.
        return {"title": "Build stopped", "detail": first_sentence(snapshot["error"])}
    return None


def decide(snapshot, plan=None, studies=None, surface=TERMINAL):
    """Summarize one snapshot for one surface.

    snapshot: run, candidate, status (the report's), checks, error, pending, approved,
    freshness ("current", "changed" or "previous"), latest and missing artifact names. building is
    true while a build writes review.md and preview.html, before its candidate ID exists.
    latest_attempt names a newer failed run whose evidence was recorded. attempt is true when the
    snapshot is that failed run itself, with geometry false when it stopped before any, and
    reviewable naming the newest run that can be reviewed instead.
    plan: the run's plan, for requirements and declared checks. studies: optional balance,
    costs, energy, components and simulation data from the same run. A failed motion check takes
    its first failing time and the parts it concerns from the simulation record.
    surface: the actions it can show.
    """
    studies = studies or {}
    state = state_of(snapshot)
    rows = evidence_rows(snapshot.get("checks") or [], plan, studies)
    groups = findings(rows, plan, studies)
    lead_facts = facts(rows, plan)
    finding = state_finding(state, snapshot)
    if finding:
        finding.update(tier=0, status="state", action="Review", checks=[], parts=[], sources=[])
    elif groups:
        finding = groups[0]
    review = finding["action"] if finding else "Review"
    actions = []
    attempt = bool(snapshot.get("attempt"))
    # Actions that open another run name it, so a surface never has to guess which.
    targets = {"attempt": snapshot.get("latest_attempt"), "reviewable": snapshot.get("reviewable")}
    for key in ATTEMPT_ACTIONS if attempt else ACTIONS[state]:
        if key == "latest" and (snapshot.get("latest_failed") or not snapshot.get("latest")):
            continue
        if key in targets and not targets[key]:
            continue
        if key == "inspect" and snapshot.get("geometry") is False:
            continue
        if key in surface and len(actions) < 3:
            label = review if key == "review" else LABELS[key]
            if key == "export" and state == "approved":
                label = "Export files"
            if key == "rebuild" and state == "draft":
                label = "Build"
            if key == "reviewable":
                label = f"Back to run {targets[key]}"
            actions.append({"id": key, "label": label, **({"run": targets[key]} if key in targets else {})})
    run, candidate = snapshot.get("run"), snapshot.get("candidate")
    label = f"Run {run}" if run else "No run"
    if state == "approved":
        label += " · approved"
    elif state == "previous":
        label += " · previous revision"
    elif attempt:
        label += " · failed"
    allowed = state == "ready"
    return {
        "format_version": FORMAT,
        "state": state,
        "run": run,
        "candidate": candidate,
        "revision": label,
        "headline": headline(state, snapshot, rows, lead_facts),
        "finding": finding,
        "more": len(groups) - bool(finding and finding["tier"]),  # Findings not shown first
        "facts": lead_facts,
        "actions": actions,
        "approval": {
            "allowed": allowed,
            "reason": "" if allowed else "A failed run cannot be approved." if attempt else {
                "approved": "This run is already approved.",
                "failed": "Failed checks block approval.",
            }.get(state, "Only the latest current run can be approved."),
        },
        "counts": {s: sum(r["status"] == s for r in rows) for s in ("pass", "fail", "manual")},
        "findings": groups,
        "checks": rows,
    }
