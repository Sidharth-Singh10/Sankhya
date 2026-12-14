"""Long-horizon ownership reviews. No execution, sizing or price-based exits."""

from datetime import date
from urllib.parse import urlsplit


def _text(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= 500


def _source(ref, day):
    try:
        age = (day - date.fromisoformat(ref["date"])).days
        url = urlsplit(ref["url"])
        return 0 <= age <= 150 and url.scheme == "https" and bool(url.hostname)
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def _assessment(proposal, sources, day):
    """Resolve references in the supplied archive, never accept model-generated URLs."""
    if not isinstance(proposal, dict):
        return None
    fields = {
        "condition": ("intact", "uncertain", "deteriorating", "structural"),
        "valuation": ("attractive", "fair", "expensive", "unknown"),
        "duration": ("temporary", "persistent", "uncertain"),
    }
    if any(proposal.get(k) not in choices for k, choices in fields.items()):
        return None
    descriptions = ("change", "recovery", "consequence")
    if not all(_text(proposal.get(k)) for k in descriptions):
        return None
    refs = proposal.get("refs")
    if (
        not isinstance(refs, list)
        or not refs
        or not all(_text(k) and _source(sources.get(k), day) for k in refs)
    ):
        return None
    return {
        **{k: proposal[k] for k in (*fields, *descriptions)},
        "evidence": {k: sources[k] for k in refs},
    }


def assess(
    symbol,
    day,
    baseline,
    proposal,
    sources,
    *,
    fresh,
    reason,
    previous=None,
    caution=False,
    event=False,
    addition_blocked=False,
    in_zone=False,
    review=None,
):
    """Classify a held asset. `review` is a separate, trusted human finding.

    Feed only verified session data. A structural break or its subsequent
    resolution requires an issuer-specific review, never a model label.
    """
    as_of = date.fromisoformat(day)
    prior = previous or {}
    if prior and (prior["symbol"] != symbol or prior["day"] > day):
        raise ValueError("unrelated or future ownership report")
    if prior and prior["baseline"] != baseline:
        raise ValueError("baseline changed without a new ownership record")
    if not all(_text(baseline.get(k)) for k in ("rationale", "risks")):
        raise ValueError("missing ownership rationale or risks")
    view = _assessment(proposal, sources, as_of)
    trusted = review or {}
    finding = None
    if (
        trusted.get("symbol") == symbol
        and trusted.get("finding") in ("structural_break", "resolved")
        and trusted.get("reviewed_on") == day
        and _source(trusted, as_of)
        and all(_text(trusted.get(k)) for k in ("change", "recovery", "consequence"))
        and trusted.get("driver")
        in ("governance", "solvency", "franchise", "fund_mandate", "earning_power")
    ):
        finding = trusted["finding"]

    old = prior.get("state")
    usable = bool(view and fresh)
    condition = view["condition"] if view else "unknown"
    valuation = view["valuation"] if usable else "unknown"
    expensive = valuation == "expensive" or (
        valuation == "unknown" and prior.get("valuation_block", False)
    )
    unresolved = prior.get("exit_finding")
    if finding == "structural_break":
        unresolved = trusted
    elif (
        finding == "resolved"
        and unresolved
        and trusted["driver"] == unresolved["driver"]
        and trusted["date"] >= unresolved["date"]
        and usable
        and condition == "intact"
        and reason == "clear"
        and not event
    ):
        unresolved = None

    reassess_since = prior.get("reassess_since") or day
    refreshed = bool(
        usable
        and any(ref["date"] > reassess_since for ref in view["evidence"].values())
    )
    if unresolved:
        state = "Exit review"
    elif (
        event
        or reason == "adverse"
        or condition in ("structural", "deteriorating")
        or old == "Reassess"
        and (not refreshed or reason != "clear" or condition != "intact")
    ):
        state = "Reassess"
    elif not usable or caution or condition != "intact" or reason == "missing":
        state = "Caution"
    elif (
        valuation == "attractive"
        and in_zone
        and not addition_blocked
        and reason == "clear"
    ):
        state = "Accumulate"
    else:
        state = "Hold"

    return {
        "symbol": symbol,
        "day": day,
        "baseline": baseline,
        "state": state,
        "previous": old,
        "changed": old is not None and old != state,
        "reassess_since": reassess_since if state == "Reassess" else None,
        "assessment": view,
        "evidence_current": usable,
        "research_reason": reason,
        "event": bool(event),
        "in_zone": bool(in_zone),
        "existing_block": bool(addition_blocked),
        "valuation_block": expensive,
        "exit_finding": unresolved,
        "review": trusted if finding else None,
        "block_additions": expensive or state in ("Reassess", "Exit review"),
    }


def summary(report):
    """Compact notification; retain the full evidence and decision in the archive."""
    label = report["state"]
    if report["changed"]:
        label = f"{report['previous']} → {label}"
    if report["valuation_block"]:
        label += " · valuation hold"
    if not report["evidence_current"]:
        label += " · evidence incomplete"
    if report["state"] != "Exit review" or not report["changed"] and report["previous"]:
        return label
    finding = report["exit_finding"]
    return (
        f"{label} · review only\nThesis: {report['baseline']['rationale']}\n"
        f"Structural change: {finding['change']}\nRisk of holding: {finding['consequence']}\n"
        f"Recovery evidence: {finding['recovery']}\nSource: {finding['date']} {finding['url']}"
    )
