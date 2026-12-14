"""Share basis changes. Never infer a rights price or demerger allocation."""

import hashlib
import itertools
import math
import re
from datetime import date, datetime
from fractions import Fraction


def continuing_basis(rows, events, review, documents, when):
    """Verify a reviewed demerger before using four wholly post-scheme quarters.

    Tax cost allocation is evidence of the scheme, never an EPS multiplier.
    """
    effective = date.fromisoformat(review["effective"])
    ex = date.fromisoformat(review["record_date"])
    if (
        when.tzinfo is None
        or not effective <= ex <= when.date()
        or review["symbol"] == review["resulting_symbol"]
        or Fraction(review["ratio"]) <= 0
    ):
        raise ValueError("invalid scheme terms")
    costs = [Fraction(review[k]) for k in ("retained_pct", "resulting_pct")]
    if sum(costs) != 100 or min(costs) <= 0:
        raise ValueError("invalid cost allocation")
    for kind in ("allotment", "allocation"):
        source = review[kind]
        at = datetime.fromisoformat(source["published"])
        if (
            not at.tzinfo
            or at > when
            or at.date() < ex
            or not re.fullmatch(
                r"https://nsearchives\.nseindia\.(in|com)/corporate/[^/]+\.pdf",
                source["url"],
            )
            or hashlib.sha256(documents[kind]).hexdigest() != source["sha256"]
        ):
            raise ValueError("unverified scheme source")
    if len(rows) != 4 or [r["sha256"] for r in rows] != review["filings"]:
        raise ValueError("unreviewed filing set")
    dates = [date.fromisoformat(r["period"]) for r in rows]
    if (
        dates[0] > when.date()
        or (dates[-1] - effective).days < 80
        or any(not 80 <= (a - b).days <= 100 for a, b in itertools.pairwise(dates))
    ):
        raise ValueError("period overlaps scheme or is incomplete")
    for r in rows:
        if (
            r["symbol"] != review["symbol"]
            or r["isin"] != review["isin"]
            or r["scope"] != "Consolidated"
            or datetime.fromisoformat(r["published"]) > when
        ):
            raise ValueError("unmatched issuer or reporting scope")
        facts = r["facts"]
        prefix = "quarter.DilutedEarningsLossPerShareFrom"
        eps = r["metrics"]["eps"]
        continuing = facts[prefix + "ContinuingOperations"]
        if (
            not math.isfinite(eps)
            or continuing["value"] != eps
            or date.fromisoformat(continuing["start"]) < effective
            or any(
                facts[prefix + suffix]["unit"] != "INR/shares"
                for suffix in ("ContinuingOperations", "DiscontinuedOperations")
            )
            or facts[prefix + "DiscontinuedOperations"]["value"] != 0
        ):
            raise ValueError("discontinued earnings or missing continuing basis")
    matched = [
        e
        for e in events
        if e["symbol"] == review["symbol"]
        and e.get("isin") == review["isin"]
        and classify(e["subject"])[0] == "demerger"
        and e["recDate"] == e["exDate"]
        and datetime.strptime(e["exDate"], "%d-%b-%Y").date() == ex
    ]
    if len(matched) != 1:
        raise ValueError("unmatched scheme event")
    return [e for e in events if e is not matched[0]]


def classify(subject):
    text = " ".join(subject.lower().split())
    bonus = re.fullmatch(
        r"bonus(?: issue)?(?: shares)?\s*[-:]?\s*(\d+)\s*:\s*(\d+)", text
    )
    if bonus:
        n, d = map(int, bonus.groups())
        if n and d:
            return "bonus", Fraction(n + d, d)
    split = re.fullmatch(
        r"(?:face value )?split(?: \(sub-division\))? ?-? ?from (?:rs\.? ?)?(\d+(?:\.\d+)?)(?:/-)?(?: per share)? to (?:rs\.? ?)?(\d+(?:\.\d+)?)(?:/-)?(?: per share)?",
        text,
    )
    if split:
        before, after = map(Fraction, split.groups())
        if before > after > 0:
            return "split", before / after
    for kind in (
        "demerger",
        "merger",
        "rights",
        "qip",
        "buyback",
        "bonus",
        "split",
        "amalgamation",
        "scheme of arrangement",
        "preferential",
        "consolidation",
    ):
        if kind in text:
            return kind, None
    if "dividend" in text:
        return "dividend", Fraction(1)
    if text in ("annual general meeting", "agm", "extraordinary general meeting"):
        return "meeting", Fraction(1)
    return "unclassified", None


def on_basis(rows, actions, at):
    """Translate as-filed quarterly metrics onto the observation's share basis."""
    events = {}
    for a in actions:
        ex = datetime.strptime(a["exDate"], "%d-%b-%Y").date()
        if ex > at:
            continue
        kind, factor = classify(a["subject"])
        if factor == 1:
            continue
        if ex in events and events[ex] != a["subject"]:
            raise ValueError("ambiguous simultaneous actions")
        events[ex] = a["subject"]
    metrics = []
    applied = []
    for r in rows:
        m = r["metrics"].copy()
        period = datetime.fromisoformat(r["period"]).date()
        published = datetime.fromisoformat(r["published"]).date()
        for ex, text in sorted(events.items()):
            if ex <= period:
                continue
            kind, factor = classify(text)
            if not factor or published >= ex:
                raise ValueError(text)
            if "eps" in m:
                m["eps"] /= float(factor)
            if "implied_shares" in m:
                m["implied_shares"] *= float(factor)
            if kind == "split" and "face" in m:
                m["face"] /= float(factor)
            applied.append(
                {
                    "period": r["period"],
                    "ex_date": str(ex),
                    "subject": text,
                    "shares_multiplier": str(factor),
                }
            )
        metrics.append(m)
    return metrics, applied
