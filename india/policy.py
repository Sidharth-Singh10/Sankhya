"""Reconcile RBI MPC resolutions with retrospective Handbook observations."""

import hashlib
import re
from datetime import date, datetime, timedelta

from .macro import POLICY, flatten

RESOLUTION = "Resolution of the Monetary Policy Committee"
RELEASE = "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid="


def resolutions(raw, fiscal_end, day):
    """Resolve both full-document links and directly linked special meetings."""
    page = raw.decode("utf-8-sig")
    sections = re.split(
        r'<td class="tableheader"[^>]*><b>([A-Z][a-z]+ \d+, \d{4})</b>', page
    )
    entries = {}
    for label, block in zip(sections[1::2], sections[2::2], strict=True):
        if RESOLUTION not in block:
            continue
        stamp = datetime.strptime(label, "%b %d, %Y").date()
        if stamp.year + int(stamp.month >= 4) != fiscal_end:
            raise ValueError("unmatched policy archive year")
        if stamp > day:
            continue
        (cell,) = [
            s
            for s in re.findall(
                r"<td\b[^>]*>(.*?)</td>", block, re.IGNORECASE | re.DOTALL
            )
            if RESOLUTION in s
        ]
        (prid,) = re.findall(
            r"""href=["']https?://(?:www\.)?rbi\.org\.in/scripts/BS_PressReleaseDisplay\.aspx\?prid=(\d+)["']""",
            cell,
            re.IGNORECASE,
        )
        if str(stamp) in entries:
            raise ValueError("duplicate MPC decision")
        entries[str(stamp)] = {
            "published": str(stamp),
            "url": RELEASE + prid,
            "index": POLICY,
            "fiscal_end": fiscal_end,
            "index_sha256": hashlib.sha256(raw).hexdigest(),
        }
    if not entries:
        raise ValueError("no dated MPC entries")
    return list(entries.values())


def decision(entry, raw, day):
    """Read the announced rate, not the previous rate or the corridor."""
    text = flatten(raw.decode("utf-8-sig"))
    (label,) = re.findall(r"Date : ([A-Z][a-z]+ \d+, \d{4})", text)
    published = datetime.strptime(label, "%b %d, %Y").date()
    body = text.split("Date : " + label, 1)[1][:1400]
    if (
        published > day
        or str(published) != entry["published"]
        or RESOLUTION not in body[:260]
    ):
        raise ValueError("unmatched policy release")
    hit = re.search(
        r"(keep|maintain|increase|raise|reduce) the policy repo rate"
        r"(?: under the liquidity adjustment facility \(LAF\))?"
        r"(?: by (\d+) (?:basis points(?: \(bps\))?|bps)(?: from ([\d.]+) per cent)?)?"
        r" (?:unchanged at|at|to) (\d+(?:\.\d+)?) per cent",
        body,
        re.IGNORECASE,
    )
    if (
        not hit
        or not 0 < float(hit[4]) < 100
        or body.lower().find("policy repo rate") < hit.start()
    ):
        raise ValueError("unrecognised MPC decision")
    action = hit[1].lower()
    direction = 0 if action in ("keep", "maintain") else -1 if action == "reduce" else 1
    change = int(hit[2]) * direction if hit[2] else None if direction else 0
    rate = float(hit[4])
    if hit[3] and abs((rate - float(hit[3])) * 100 - change) > 0.001:
        raise ValueError("inconsistent announced rate change")
    return entry | {
        "repo_pct": rate,
        "action": action,
        "announced_bps": change,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "earliest_use": str(published + timedelta(days=1)),
    }


def reconcile(decisions, book, day):
    """Compare levels as of each resolution within the Handbook's publication window."""
    if date.fromisoformat(book["published"]) > day:
        raise ValueError("future Handbook")
    changes = sorted(
        (r["effective"], r["changes_pct"]["repo"])
        for r in book["series"]
        if "repo" in r["changes_pct"]
    )
    if not changes or len(dict(changes)) != len(changes):
        raise ValueError("invalid Handbook repo series")
    rows = sorted(
        (r for r in decisions if r["published"] <= str(day)),
        key=lambda r: r["published"],
    )
    if (
        not rows
        or len({r["published"] for r in rows}) != len(rows)
        or len({r["url"] for r in rows}) != len(rows)
    ):
        raise ValueError("empty or duplicated resolutions")
    issues = []
    counts = {"matched": 0, "outside": 0, "conflict": 0}
    for n, r in enumerate(rows):
        stamp = r["published"]
        if n > 0:
            move = round((r["repo_pct"] - rows[n - 1]["repo_pct"]) * 100, 6)
            if (
                (r["announced_bps"] is not None and r["announced_bps"] != move)
                or (r["action"] == "reduce" and move >= 0)
                or (r["action"] in ("increase", "raise") and move <= 0)
            ):
                issues.append(
                    {
                        "date": stamp,
                        "reason": "change from preceding archived resolution differs",
                    }
                )
        eligible = [v for d, v in changes if d <= stamp]
        if not eligible or stamp > book["published"]:
            counts["outside"] += 1
        elif eligible[-1] == r["repo_pct"]:
            counts["matched"] += 1
        else:
            counts["conflict"] += 1
            issues.append(
                {
                    "date": stamp,
                    "reason": "Handbook level differs",
                    "handbook_pct": eligible[-1],
                }
            )
    return {
        "observed": str(day),
        "records": rows,
        "checks": counts,
        "issues": issues,
        "handbook": {k: book[k] for k in ("published", "sha256", "source")},
        "scope": "Dated resolutions retrieved retrospectively. Not DBIE, original publication vintages or a complete meeting calendar.",
    }
