"""NSE listing-event evidence. Never substitute it for quarterly ownership or earnings."""

import csv
import hashlib
import io
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, timedelta
from urllib.parse import urlencode

from .financials import ACTIONS, IST
from .ownership import publication, trading_date

MASTER = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"


def listing(raw, symbol, isin, day):
    rows = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), skipinitialspace=True)
    (row,) = [r for r in rows if r["SYMBOL"] == symbol or r["ISIN NUMBER"] == isin]
    listed = trading_date(row["DATE OF LISTING"])
    face = float(row["FACE VALUE"])
    if (
        row["SYMBOL"] != symbol
        or row["ISIN NUMBER"] != isin
        or not re.fullmatch(r"IN[A-Z0-9]{10}", isin)
        or row["SERIES"] != "EQ"
        or listed > date.fromisoformat(day)
        or not 0 < float(row["PAID UP VALUE"]) == face < float("inf")
    ):
        raise ValueError("unmatched equity master")
    return {
        "symbol": symbol,
        "isin": isin,
        "listed": str(listed),
        "observed": day,
        "face": face,
        "source": MASTER,
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def action_urls(year, end):
    start = date(year, 1, 1)
    if end.year != year:
        raise ValueError("expected a single calendar year")
    url = ACTIONS + urlencode(
        {
            "index": "equities",
            "from_date": start.strftime("%d-%m-%Y"),
            "to_date": end.strftime("%d-%m-%Y"),
        }
    )
    return url, url + "&csv=true"


def action_screen(identity, exports, *, since=None):
    """Reconcile both market exports including duplicates, then screen by symbol AND ISIN."""
    listed = date.fromisoformat(identity["listed"])
    observed = date.fromisoformat(identity["observed"])
    if listed > observed:
        raise ValueError("listing after evidence date")
    start_date = max(listed, since) if since else listed
    if start_date > observed:
        raise ValueError("action window after evidence date")
    evidence = []
    events = []
    for year in range(start_date.year, observed.year + 1):
        start = date(year, 1, 1)
        end = min(observed, date(year, 12, 31))
        raw, sheet = exports[year]
        rows = json.loads(raw)
        fields = ("symbol", "series", "exDate", "subject", "recDate")
        columns = ("SYMBOL", "SERIES", "EX-DATE", "PURPOSE", "RECORD DATE")
        table = csv.DictReader(io.StringIO(sheet.decode("utf-8-sig")))
        if (
            not isinstance(rows, list)
            or not rows
            or Counter(tuple(r[k] for k in fields) for r in rows)
            != Counter(tuple(r[k] for k in columns) for r in table)
        ):
            raise ValueError("market action export mismatch")
        dates = [trading_date(r["exDate"]) for r in rows]
        if (
            min(dates) < start
            or max(dates) > end
            or (min(dates) - start).days > 14
            or (end - max(dates)).days > 14
            or not set(range(1, end.month)).issubset({d.month for d in dates})
        ):
            raise ValueError("market action window incomplete")
        for r, ex in zip(rows, dates, strict=True):
            if since and ex < since:
                continue
            if not r.get("isin") or not r.get("symbol"):
                raise ValueError("missing market identifier")
            symbol = r["symbol"] == identity["symbol"]
            isin = r["isin"] == identity["isin"]
            if symbol != isin or (isin and (ex < listed or r["series"] != "EQ")):
                raise ValueError("action requires issuer or share-basis review")
            if isin:
                events.append({k: r[k] for k in (*fields, "isin")})
        evidence.append(
            {
                "urls": action_urls(year, end),
                "rows": len(rows),
                "first": str(min(dates)),
                "last": str(max(dates)),
                "sha256": [hashlib.sha256(b).hexdigest() for b in (raw, sheet)],
            }
        )
    return {
        "identity": identity,
        "exports": evidence,
        "events": events,
        "scope": (
            f"NSE market ex-date screen from {start_date}. Earlier changes not assessed."
            if since
            else "NSE market ex-date screen since listing. Same-provider exports, not proof of no dilution or pre-listing changes."
        ),
    }


def listing_pattern(identity, row, raw, cutoff):
    """Require listing-date contexts, a reconciled share count and dated exchange index."""
    listed = date.fromisoformat(identity["listed"])
    period = trading_date(row["date"])
    at = publication(row)
    if (
        not cutoff.tzinfo
        or at > cutoff
        or date.fromisoformat(identity["observed"]) > cutoff.astimezone(IST).date()
        or at.date() < listed
        or not timedelta(0) <= listed - period <= timedelta(days=7)
        or row["symbol"] != identity["symbol"]
        or row["isin"] != identity["isin"]
        or not re.fullmatch(
            r"https://nsearchives\.nseindia\.(?:in|com)/corporate/xbrl/[\w.-]+\.xml",
            row["xbrl"],
        )
        or b"<!DOCTYPE" in raw
    ):
        raise ValueError("unverified listing event")
    root = ET.fromstring(raw)
    for tag, expected in (
        ("ISIN", row["isin"]),
        ("Symbol", row["symbol"]),
        ("DateOfReport", str(period)),
        ("DateOfListing", str(listed)),
    ):
        if {v.text for v in root.findall("{*}" + tag)} != {expected}:
            raise ValueError("listing identity mismatch")
    (code,) = {n.text for n in root.findall("{*}ScripCode")}
    if not re.fullmatch(r"\d{6}", code or ""):
        raise ValueError("missing equity scrip")
    groups = {
        "ShareholdingOfPromoterAndPromoterGroupMember": "promoter",
        "PublicShareholdingMember": "public",
        "ShareholdingPatternMember": "total",
    }
    for unit in ("pure", "shares"):
        (node,) = root.findall(f"{{*}}unit[@id='{unit}']")
        if node.findtext("{*}measure") != "xbrli:" + unit:
            raise ValueError("unmatched share unit")
    counts = {}
    percentages = {}
    schemes = {
        "http://www.bseindia.com/in-bse-shp/ScripCode": code,
        "http://www.nseindia.com/NSESymbol": row["symbol"],
    }
    identifiers = set()
    contexts = root.findall("{*}context")
    context_ids = Counter(ctx.get("id") for ctx in contexts)
    for ctx in contexts:
        members = ctx.findall(".//{*}explicitMember")
        if len(members) != 1 or ctx.find(".//{*}typedMember") is not None:
            continue
        member = members[0]
        key = groups.get((member.text or "").split(":")[-1])
        if (
            not key
            or member.get("dimension", "").split(":")[-1]
            != "CategoryOfShareholdersAxis"
        ):
            continue
        (identifier,) = ctx.findall(".//{*}identifier")
        scheme = identifier.get("scheme")
        identifiers.add(scheme)
        if (
            scheme not in schemes
            or identifier.text != schemes[scheme]
            or ctx.findtext(".//{*}instant") != str(listed)
            or not ctx.get("id")
            or context_ids[ctx.get("id")] != 1
            or key in counts
        ):
            raise ValueError("ambiguous listing context")
        for tag, unit, target in (
            ("NumberOfShares", "shares", counts),
            ("ShareholdingAsAPercentageOfTotalNumberOfShares", "pure", percentages),
        ):
            (fact,) = [
                v
                for v in root.findall("{*}" + tag)
                if v.get("contextRef") == ctx.get("id")
            ]
            if fact.get("unitRef") != unit:
                raise ValueError("unexpected ownership unit")
            target[key] = int(fact.text) if unit == "shares" else float(fact.text)
    # Older instances report percentages as points, newer ones as fractions.
    # Only the explicit total, never an individual holder's size, selects the scale.
    if percentages.get("total") not in (1, 100) or len(identifiers) != 1:
        raise ValueError("unverified percentage scale or context identity")
    scale = percentages["total"]
    percentages = {k: round(100 * v / scale, 6) for k, v in percentages.items()}
    if (
        set(counts) != set(groups.values())
        or min(counts.values()) < 0
        or not counts["total"]
        or counts["promoter"] + counts["public"] != counts["total"]
        or not all(
            abs(percentages[k] - 100 * v / counts["total"]) <= 0.01
            for k, v in counts.items()
        )
        or not all(
            abs(percentages[k] - float(row[field])) <= 0.01
            for k, field in (("promoter", "pr_and_prgrp"), ("public", "public_val"))
        )
    ):
        raise ValueError("unreconciled listing ownership")
    return {
        "symbol": row["symbol"],
        "isin": row["isin"],
        "bse_code": code,
        "period": str(period),
        "listing_date": str(listed),
        "published": at.astimezone(IST).isoformat(),
        "shares": counts,
        "percentages": percentages,
        "reported_total": scale,
        "url": row["xbrl"],
        "sha256": hashlib.sha256(raw).hexdigest(),
        "scope": "Listing baseline only; not a quarterly change or pledge snapshot.",
    }
