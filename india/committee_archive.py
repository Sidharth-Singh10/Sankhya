"""Adapt one archived QARP equity review without leaking the previous verdict."""

import csv
import hashlib
import io
import json
from datetime import date, datetime

from . import committee, qarp


def freeze(report_bytes, evidence_bytes, exchange_bytes, symbol, day):
    """Caller chooses the three local archives; never follow paths in input JSON."""
    row = json.loads(report_bytes)
    evidence = json.loads(evidence_bytes)
    when = date.fromisoformat(day)
    if (
        row["version"] != qarp.VERSION
        or hashlib.sha256(evidence_bytes).hexdigest() != row["sha256"]
        or any(v["symbol"] != symbol or v["day"] != day for v in (row, evidence))
        or evidence["at"][:10] != day
    ):
        raise ValueError("archive identity, version or hash mismatch")
    bars = csv.DictReader(
        io.StringIO(exchange_bytes.decode("utf-8-sig")), skipinitialspace=True
    )
    (bar,) = [r for r in bars if r["SYMBOL"] == symbol and r["SERIES"] == "EQ"]
    if (
        datetime.strptime(bar["DATE1"], "%d-%b-%Y").date() != when
        or float(bar["CLOSE_PRICE"]) != row["price"]
        or int(bar["TTL_TRD_QNTY"]) != row["volume"]
        or not 0 < float(bar["LOW_PRICE"]) <= row["price"] <= float(bar["HIGH_PRICE"])
    ):
        raise ValueError("unmatched NSE close or volume")
    ctx = evidence["market_context"]
    portfolio = ctx["portfolio"]
    if (
        portfolio["through"] != day
        or portfolio["stale_snapshot"] is not False
        or portfolio["snapshot"] != row["snapshot"]
        or row["snapshot"][:10] != day
        or ctx["market"]["observed"][:10] != day
        or ctx["overlap"]["held"] != row["held"]
        or (row["held"] and ctx["position"]["close"] != row["price"])
    ):
        raise ValueError("stale or unmatched portfolio context")
    if any(type(row[k]) is not bool for k in ("risk_hold", "valuation_hold", "held")):
        raise ValueError("explicit review flags required")
    sources = {}

    def add(key, data, origin=evidence_bytes, observed=day):
        sources[key] = {
            "data": data,
            "date": observed,
            "archive_sha256": hashlib.sha256(origin).hexdigest(),
        }

    add(
        "exchange",
        {
            "symbol": symbol,
            "url": row["exchange"],
            "close": row["price"],
            "volume": row["volume"],
            "low": float(bar["LOW_PRICE"]),
            "high": float(bar["HIGH_PRICE"]),
        },
        exchange_bytes,
    )
    fin = evidence["financials"]
    filing = fin["latest"].get("Consolidated")
    if filing:
        add("filing", filing, observed=filing["published"][:10])
    add(
        "disclosures",
        [x for x in evidence["filing_notes"] if x["checked"] <= day <= x["expires"]],
    )
    sector = evidence["sector_report"]
    if (
        sector["symbol"] != symbol
        or sector["as_of"][:10] > day
        or any(ref["at"][:10] > day for ref in sector["sources"])
    ):
        raise ValueError("wrong sector evidence")
    add(
        "sector",
        {
            k: sector.get(k)
            for k in ("sector", "reported", "bank_changes", "unknown", "sources")
        },
    )
    owner = fin.get("ownership", {})
    if owner.get("symbol", symbol) != symbol or owner.get("retrieved", day)[:10] > day:
        raise ValueError("wrong ownership evidence")
    add(
        "ownership",
        {
            k: owner.get(k)
            for k in ("qoq_percentage_points", "unknown", "pledge_snapshot")
        },
    )
    add(
        "limitations",
        {
            "errors": evidence["errors"],
            "discrepancies": fin.get("discrepancies"),
            "currency": fin["currency"],
        },
    )
    add("macro", ctx["market"]["rbi"])
    add("exposure", {"position": ctx["position"], "overlap": ctx["overlap"]})
    if row.get("model"):
        model = row["model"]
        add("scenarios", {"hurdle": model["hurdle"], **model["cases"]}, report_bytes)
    packet = {
        "symbol": symbol,
        "day": day,
        "held": row["held"],
        "blocked": row["risk_hold"] or row["valuation_hold"],
        "timing": "unknown",
        "sources": sources,
    }
    committee.validate(packet)
    return packet
