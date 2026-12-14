"""Share basis changes. Never infer a rights price or demerger allocation."""

import re
from datetime import datetime
from fractions import Fraction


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
