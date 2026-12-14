"""Point-in-time research from NSE integrated financial filings. Python 3.11+."""

import csv
import hashlib
import io
import itertools
import json
import math
import os
import re
import statistics
import subprocess
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

from .actions import classify, on_basis

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(os.getenv("SANKHYA_DATA", Path.home() / ".local/share/sankhya"))
INDEX = "https://www.nseindia.com/api/integrated-filing-results?"
ACTIONS = "https://www.nseindia.com/api/corporates-corporateActions?"
UNIVERSE = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"
SCOPES = ("Consolidated", "Standalone")


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(data)
    os.replace(out.name, path)


def cached(url, path):
    if path.exists():
        return path.read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as response:
        raw = response.read(10_000_001)
    if not raw or len(raw) > 10_000_000 or b"<html" in raw[:500].lower():
        raise ValueError("unusable exchange response")
    if path.suffix == ".json":
        json.loads(raw)
    if path.suffix == ".xml" and (
        b"<!DOCTYPE" in raw or ET.fromstring(raw).tag.split("}")[-1] != "xbrl"
    ):
        raise ValueError("invalid instance")
    save(path, raw)
    return raw


def stamp(text):
    return datetime.strptime(text, "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST)


def parse(row, raw):
    """Keep actual units (INR, not display crores), contexts and accession metadata."""
    if b"<!DOCTYPE" in raw:
        raise ValueError("DTD not supported")
    root = ET.fromstring(raw)
    period = datetime.strptime(row["qe_Date"], "%d-%b-%Y").date()
    contexts = {}
    for c in root.findall("{*}context"):
        if c.find(".//{*}scenario") is not None or c.find(".//{*}segment") is not None:
            continue
        end = c.findtext(".//{*}endDate") or c.findtext(".//{*}instant")
        if end != period.isoformat():
            continue
        start = c.findtext(".//{*}startDate")
        days = (period - date.fromisoformat(start)).days + 1 if start else 0
        contexts[c.get("id")] = (
            "instant"
            if not start
            else "quarter"
            if 80 <= days <= 100
            else "cumulative",
            start,
        )
    units = {
        u.get("id"): "/".join(m.text.split(":")[-1] for m in u.findall(".//{*}measure"))
        for u in root.findall("{*}unit")
    }
    fields, meta, warnings = {}, {}, []
    for x in root:
        ctx = x.get("contextRef")
        if (
            ctx not in contexts
            or not x.text
            or x.get("{http://www.w3.org/2001/XMLSchema-instance}nil") == "true"
        ):
            continue
        name = x.tag.split("}")[-1]
        kind, start = contexts[ctx]
        if name in (
            "Symbol",
            "ISIN",
            "NatureOfReportStandaloneConsolidated",
            "LevelOfRounding",
        ):
            if name in meta and meta[name] != x.text.strip():
                raise ValueError("conflicting identity or scope")
            meta[name] = x.text.strip()
        unit = units.get(x.get("unitRef"))
        if unit not in ("INR", "INR/shares", "pure", "shares"):
            continue
        value = float(x.text)
        if not math.isfinite(value):
            raise ValueError("nonfinite fact")
        key = f"{kind}.{name}"
        if key in fields and (
            fields[key]["value"],
            fields[key]["unit"],
            fields[key]["start"],
        ) != (value, unit, start):
            raise ValueError(f"conflicting {key}")
        fields[key] = {"value": value, "unit": unit, "context": ctx, "start": start}
    if (
        meta.get("Symbol") != row["symbol"]
        or not re.fullmatch("IN[A-Z0-9]{10}", meta.get("ISIN", ""))
        or meta.get("NatureOfReportStandaloneConsolidated") != row["consolidated"]
    ):
        raise ValueError("filing identity or scope mismatch")

    def fact(kind, name, unit="INR"):
        f = fields.get(kind + "." + name, {})
        return f.get("value") if f.get("unit") == unit else None

    def q(name, unit="INR"):
        return fact("quarter", name, unit)

    def instant(name):
        return fact("instant", name)

    metrics = {}
    for key, names in {
        "eps": [
            "DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
            "DilutedEarningsPerShareAfterExtraordinaryItems",
        ],
        "profit": ["ProfitLossForThePeriod", "ProfitLossForPeriod"],
        "revenue": ["RevenueFromOperations"],
        "share_capital": ["PaidUpValueOfEquityShareCapital"],
        "face": ["FaceValueOfEquityShareCapital"],
    }.items():
        for name in names:
            v = q(name, "INR/shares" if key in ("eps", "face") else "INR")
            if v is not None:
                metrics[key] = v
                break
    for key, name in (
        ("cet1_pct", "CET1Ratio"),
        ("gnpa_pct", "PercentageOfGrossNpa"),
        ("nnpa_pct", "PercentageOfNpa"),
    ):
        v = q(name, "pure")
        if v is not None:
            if 0 < v <= 1:
                metrics[key] = round(100 * v, 5)
            else:
                warnings.append(f"{key}: zero or ambiguous ratio, excluded")
    for key, name in (
        ("cash", "CashAndCashEquivalents"),
        ("borrowings", "Borrowings"),
        ("current_debt", "BorrowingsCurrent"),
        ("long_debt", "BorrowingsNoncurrent"),
        ("parent_equity", "EquityAttributableToOwnersOfParent"),
        ("reserves", "ReservesAndSurplus"),
    ):
        if instant(name) is not None:
            metrics[key] = instant(name)
    if {"current_debt", "long_debt"} <= metrics.keys():
        metrics["borrowings"] = metrics["current_debt"] + metrics["long_debt"]
    if metrics.get("face", 0) > 0 and metrics.get("share_capital", 0) > 0:
        metrics["implied_shares"] = metrics["share_capital"] / metrics["face"]
    for kind in ("cumulative", "quarter"):
        flow = fields.get(kind + ".CashFlowsFromUsedInOperatingActivities")
        if flow and flow["unit"] == "INR":
            metrics.update(
                operating_cash_flow=flow["value"], cash_flow_start=flow["start"]
            )
            break
    published = stamp(row.get("revised_Date") or row["broadcast_Date"])
    if published.date() < period or not metrics:
        raise ValueError("invalid publication or no usable facts")
    return {
        "symbol": row["symbol"],
        "isin": meta["ISIN"],
        "scope": row["consolidated"],
        "period": period.isoformat(),
        "published": published.isoformat(),
        "revision": row.get("type_Sub"),
        "url": row["xbrl"],
        "sha256": hashlib.sha256(raw).hexdigest(),
        "metrics": metrics,
        "warnings": warnings,
        "facts": fields,
    }


def asof(records, when, scope):
    if when.tzinfo is None:
        raise ValueError("timezone required")
    available = {}
    for r in sorted(records, key=lambda item: item["published"]):
        if r["scope"] == scope and datetime.fromisoformat(r["published"]) <= when:
            available[r["period"]] = r
    return [available[p] for p in sorted(available, reverse=True)]


def suspect_zero_diluted(record):
    """Some instances use zero for an unreported diluted EPS. Never substitute basic."""
    if record["metrics"].get("eps") != 0:
        return False
    for tag in (
        "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
        "BasicEarningsPerShareAfterExtraordinaryItems",
    ):
        basic = record.get("facts", {}).get("quarter." + tag, {})
        if basic.get("unit") == "INR/shares" and basic.get("value") not in (0, None):
            return True
    return False


def valuation(records, when, close, actions):
    rows = asof(records, when, "Consolidated")[:4]
    if not rows or not math.isfinite(close) or close <= 0:
        return {"excluded": "no eligible observations"}
    if actions is None:
        return {"excluded": "corporate actions unavailable"}
    dates = [date.fromisoformat(r["period"]) for r in rows]
    if (when.date() - dates[0]).days > 150:
        return {"excluded": "stale issuer"}
    for a in actions:
        ex = datetime.strptime(a["exDate"], "%d-%b-%Y").date()
        if (
            dates[-1] - timedelta(days=95) <= ex <= when.date()
            and classify(a["subject"])[1] is None
        ):
            return {
                "excluded": "corporate action requires share-basis reconciliation",
                "event": a["subject"],
            }
    try:
        metrics, adjustments = on_basis(rows, actions, when.date())
    except ValueError as exc:
        return {"excluded": "ambiguous share basis", "event": str(exc)}
    for new, old in itertools.pairwise(rows):
        if old["isin"] != new["isin"] and not (
            old.get("symbol")
            and old.get("symbol") == new.get("symbol")
            and any(
                old["period"] < a["ex_date"] <= new["period"]
                and classify(a["subject"])[0] == "split"
                for a in adjustments
            )
        ):
            return {"excluded": "changed issuer"}
    out = {
        "as_of": when.isoformat(),
        "close": close,
        "adjustments": adjustments,
        "periods": [r["period"] for r in rows],
        "filings": [
            {
                k: r[k]
                for k in ("published", "url", "sha256", "xml_url", "xml_sha256")
                if k in r
            }
            for r in rows
        ],
    }
    if any(suspect_zero_diluted(row) for row in rows):
        out["eps_gap"] = "zero diluted EPS with nonzero basic EPS needs filing review"
    elif (
        len(rows) == 4
        and all(80 <= (a - b).days <= 100 for a, b in itertools.pairwise(dates))
        and all("eps" in m and m.get("face", 0) > 0 for m in metrics)
        and len({m["face"] for m in metrics}) == 1
    ):
        eps = round(sum(m["eps"] for m in metrics), 6)
        out["four_quarter_diluted_eps"] = eps
        if eps > 0:
            out["pe"] = round(close / eps, 3)
    else:
        out["eps_gap"] = "four comparable quarters unavailable"
    for m in metrics[:2]:
        equity = m.get("parent_equity")
        if not equity and "reserves" in m and "share_capital" in m:
            equity = m["reserves"] + m["share_capital"]
        if equity and equity > 0 and m.get("implied_shares"):
            out["approx_pb"] = round(close * m["implied_shares"] / equity, 3)
            break
    return out


def bse_reconciliation(symbol, records, when):
    """Compare separately archived exchange instances on identical periods/scopes."""
    directory = ROOT / "bse" / symbol
    results = []
    for p in directory.glob("*.json"):
        meta = json.loads(p.read_bytes())
        link = urlsplit(meta["xbrl"])
        if (
            link.scheme != "https"
            or not (link.hostname or "").endswith(".bseindia.com")
            or meta["symbol"] != symbol
        ):
            raise ValueError("unverified BSE metadata")
        raw = p.with_suffix(".xml").read_bytes()
        if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
            raise ValueError("BSE checksum mismatch")
        other = parse(meta, raw)
        if datetime.fromisoformat(other["published"]) > when:
            continue
        local = next(
            (
                x
                for x in asof(records, when, other["scope"])
                if x["period"] == other["period"] and x["isin"] == other["isin"]
            ),
            None,
        )
        if not local:
            continue
        keys = sorted(local["metrics"].keys() & other["metrics"].keys())
        results.append(
            {
                "period": other["period"],
                "scope": other["scope"],
                "bse": other["url"],
                "nse": local["url"],
                "published": other["published"],
                "compared": keys,
                "differences": {
                    k: [local["metrics"][k], other["metrics"][k]]
                    for k in keys
                    if local["metrics"][k] != other["metrics"][k]
                },
            }
        )
    return results


def filings(symbol, day):
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9&.-]{0,29}", symbol):
        raise ValueError("invalid ticker")
    date.fromisoformat(day)
    directory = ROOT / "filings" / symbol
    url = INDEX + urlencode({"index": "equities", "symbol": symbol})
    data = json.loads(cached(url, directory / f"{day}.json"))["data"]
    issues = []
    for row in data:
        if row.get("symbol") != symbol or row.get("consolidated") not in SCOPES:
            continue
        url = row.get("xbrl") or ""
        loc = urlsplit(url)
        if (
            loc.scheme != "https"
            or loc.hostname
            not in ("nsearchives.nseindia.in", "nsearchives.nseindia.com")
            or not loc.path.endswith(".xml")
        ):
            issues.append("invalid or missing XBRL link")
            continue
        key = hashlib.sha256(url.encode()).hexdigest()
        path = directory / (key + ".facts.json")
        if not path.exists():
            try:
                result = parse(row, cached(url, directory / (key + ".xml")))
                save(path, json.dumps(result).encode())
            except (OSError, ValueError, TypeError, KeyError, ET.ParseError) as exc:
                issues.append(f"{row['qe_Date']} {row['consolidated']}: {exc}")
    records = [json.loads(p.read_bytes()) for p in directory.glob("*.facts.json")]
    if not records:
        raise ValueError(f"no usable XBRL: {issues[:2]}")
    return records, issues


def fiscal_revisions(old, new):
    """Do not compare rolling labels when the provider changes fiscal years."""

    def values(snapshot):
        result = {}
        for label, stamp in (snapshot.get("eps_fiscal_end") or {}).items():
            value = (snapshot.get("eps_estimate") or {}).get(label)
            if not stamp or type(value) not in (int, float) or not math.isfinite(value):
                continue
            date.fromisoformat(stamp)
            if stamp in result:
                return {}
            result[stamp] = (value, (snapshot.get("eps_analysts") or {}).get(label))
        return result

    if (
        not old.get("currency")
        or not old.get("source")
        or any(old.get(k) != new.get(k) for k in ("currency", "source"))
        or datetime.fromisoformat(old["as_of"]) >= datetime.fromisoformat(new["as_of"])
    ):
        return {}
    a, b = values(old), values(new)
    return {
        k: {
            "from": a[k][0],
            "to": b[k][0],
            "change": round(b[k][0] - a[k][0], 6),
            "analysts_before": a[k][1],
            "analysts_after": b[k][1],
        }
        for k in sorted(a.keys() & b.keys())
    }


def estimates(symbol, day):
    path = ROOT / "consensus" / symbol / f"{day}.json"
    if not path.exists():
        proc = subprocess.run(
            ["node", str(Path(__file__).with_name("estimates.mjs")), symbol],
            capture_output=True,
            timeout=35,
            check=True,
        )
        result = json.loads(proc.stdout)
        if (
            datetime.fromisoformat(result["as_of"]).astimezone(IST).date().isoformat()
            != day
        ):
            raise ValueError("consensus date mismatch")
        save(path, proc.stdout)
    result = json.loads(path.read_bytes())
    previous = sorted(p for p in path.parent.glob("*.json") if p.name < path.name)
    keys = (
        "as_of",
        "source",
        "target_mean_price",
        "forward_eps",
        "analysts",
        "trailing_eps",
        "shares_outstanding",
        "total_cash",
        "total_debt",
        "operating_cashflow",
        "return_on_equity_pct",
        "price_to_book",
        "eps_estimate",
        "eps_fiscal_end",
        "eps_analysts",
        "currency",
    )
    current = {k: result.get(k) for k in keys}
    if previous:
        old = json.loads(previous[-1].read_bytes())
        current["fixed_fiscal_eps_revisions"] = fiscal_revisions(old, result)
        current["previous_snapshot"] = {k: old.get(k) for k in keys[:5]}
        current["rolling_changes"] = {
            k: round(result[k] - old[k], 5)
            for k in ("target_mean_price", "forward_eps", "analysts")
            if all(isinstance(s.get(k), (float, int)) for s in (result, old))
        }
        current["basis"] = (
            "Consecutive vendor snapshots, rolling horizon; not fixed fiscal year revisions."
        )
    return current


def cashflow_ttm(records, when):
    rows = asof(records, when, "Consolidated")
    flows = []
    for r in rows:
        m = r["metrics"]
        if m.get("cash_flow_start") and "operating_cash_flow" in m:
            flows.append(
                (
                    date.fromisoformat(m["cash_flow_start"]),
                    date.fromisoformat(r["period"]),
                    m["operating_cash_flow"],
                    r,
                )
            )
    if not flows:
        return None
    start, end, value, latest = flows[0]
    if latest["isin"] != rows[0]["isin"] or (when.date() - end).days > 235:
        return None
    components = [latest]
    if (end - start).days not in (364, 365):
        annual = next(
            (
                x
                for x in flows
                if (start - x[1]).days == 1 and (x[1] - x[0]).days in (364, 365)
            ),
            None,
        )
        if not annual:
            return None
        prior = next(
            (
                x
                for x in flows
                if x[0] == annual[0]
                and (end - x[1]).days in (365, 366)
                and x[1].month == end.month
            ),
            None,
        )
        if not prior:
            return None
        components.extend([annual[3], prior[3]])
        if len({r["isin"] for r in components}) != 1:
            return None
        value += annual[2] - prior[2]
    return {
        "value_inr": value,
        "end": str(end),
        "method": "annual" if len(components) == 1 else "YTD + prior FY - prior YTD",
        "sources": [
            {k: r[k] for k in ("period", "published", "url")} for r in components
        ],
    }


def cash_bridge(record, vendor):
    """Reconcile vendor liquidity without reclassifying restricted balances as cash."""
    parts = {}
    for tag in (
        "CashAndCashEquivalents",
        "BankBalanceOtherThanCashAndCashEquivalents",
        "CurrentInvestments",
    ):
        fact = record.get("facts", {}).get("instant." + tag, {})
        if (
            fact.get("unit") != "INR"
            or not isinstance(fact.get("value"), (int, float))
            or not math.isfinite(fact["value"])
        ):
            return None
        parts[tag] = fact["value"]
    total = sum(parts.values())
    observed = vendor.get("total_cash")
    if (
        not isinstance(observed, (int, float))
        or not math.isfinite(observed)
        or observed <= 0
    ):
        return None
    return {
        "period": record["period"],
        "url": record["url"],
        "components_inr": parts,
        "broad_liquidity_inr": total,
        "vendor_total_cash": observed,
        "matches_broad_total": math.isclose(total, observed, rel_tol=1e-6, abs_tol=1),
        "note": "Numerical bridge only. Other bank balances and investments are not necessarily unrestricted cash.",
    }


def reconcile(value, latest, vendor, bridge=None):
    differences = []
    for key, filed in (
        ("trailing_eps", value.get("four_quarter_diluted_eps")),
        ("shares_outstanding", latest.get("implied_shares")),
        ("total_cash", latest.get("cash")),
        ("total_debt", latest.get("borrowings")),
    ):
        other = vendor.get(key)
        if key == "total_cash" and bridge and bridge["matches_broad_total"]:
            continue
        if (
            filed is not None
            and other is not None
            and abs(other - filed) > max(0.01, abs(filed) * 0.05)
        ):
            differences.append(
                {
                    "metric": key,
                    "filing_basis": filed,
                    "vendor": other,
                    "action": "check period and definition before use",
                }
            )
    if latest.get("operating_cash_flow") is not None:
        differences.append(
            "Do not compare interim operating cash flow with vendor TTM without aligning periods."
        )
    return differences


def financial_checks(point, record, flow, vendor):
    """Expose missing inputs and arithmetic differences without asserting equivalent definitions."""
    metrics = record.get("metrics", {})
    checks = {}
    for key, reported, period in (
        (
            "trailing_eps",
            point.get("four_quarter_diluted_eps"),
            next(iter(point.get("periods", [])), None),
        ),
        ("shares_outstanding", metrics.get("implied_shares"), record.get("period")),
        ("total_cash", metrics.get("cash"), record.get("period")),
        ("total_debt", metrics.get("borrowings"), record.get("period")),
        ("operating_cashflow", flow.get("value_inr"), flow.get("end")),
    ):
        other = vendor.get(key)
        item = {
            "filing_period": period,
            "filed": reported,
            "vendor": other,
            "status": "missing",
        }
        if all(type(v) in (float, int) and math.isfinite(v) for v in (reported, other)):
            delta = other - reported
            item.update(
                difference=delta,
                status="check discrepancy"
                if abs(delta) > max(0.01, abs(reported) * 0.05)
                else "within tolerance",
            )
        checks[key] = item
    return {
        "scope": "Consolidated; vendor periods and definitions unverified. Numerical comparisons only.",
        "vendor_as_of": vendor.get("as_of"),
        "metrics": checks,
    }


def report(symbol, day, bars):
    records, errors = filings(symbol, day)
    when = min(
        datetime.now(IST), datetime.fromisoformat(day + "T23:59:59").replace(tzinfo=IST)
    )
    out = {
        "currency": "INR; EPS per share, ratios in percent",
        "version": 3,
        "errors": errors,
        "latest": {},
    }
    for scope in SCOPES:
        rows = asof(records, when, scope)
        if rows:
            out["latest"][scope] = {k: v for k, v in rows[0].items() if k != "facts"}
    if not out["latest"]:
        raise ValueError("no published financials at cutoff")
    start = (when.date() - timedelta(days=900)).strftime("%d-%m-%Y")
    query = urlencode(
        {
            "index": "equities",
            "symbol": symbol,
            "from_date": start,
            "to_date": when.strftime("%d-%m-%Y"),
        }
    )
    try:
        actions = json.loads(
            cached(ACTIONS + query, ROOT / "actions" / day / f"{symbol}.json")
        )
        if (
            not actions
            or not isinstance(actions, list)
            or any(r["symbol"] != symbol for r in actions)
        ):
            raise ValueError("action coverage unknown")
        for action in actions:
            datetime.strptime(action["exDate"], "%d-%b-%Y")
            if not isinstance(action["subject"], str):
                raise TypeError("missing corporate action description")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        errors.append(str(exc))
        actions = None
    points = {}
    for b in sorted(bars, key=lambda bar: bar["date"]):
        if b["date"] > day or b.get("provisional"):
            continue
        at = datetime.fromisoformat(
            b["date"] + "T" + b.get("session_close", "15:30:00")
        ).replace(tzinfo=IST)
        if at <= when:
            point = valuation(records, at, b["close"], actions)
            if point.get("adjustments") and not b.get("official"):
                point = {
                    "excluded": "requires original exchange close for adjusted share basis"
                }
            point["price_source"] = b.get("url", "provider daily bar")
            points[b["date"][:7]] = point
    out["monthly_close_valuations"] = list(points.values())[-6:]
    flow = cashflow_ttm(records, when)
    if (
        flow
        and actions is not None
        and not any(
            classify(a["subject"])[1] is None
            and 0
            <= (when.date() - datetime.strptime(a["exDate"], "%d-%b-%Y").date()).days
            <= 730
            for a in actions
        )
    ):
        out["operating_cashflow_ttm"] = flow
    try:
        out["bse_checks"] = bse_reconciliation(symbol, records, when)
    except (OSError, ValueError, TypeError, KeyError, ET.ParseError) as exc:
        errors.append(f"BSE comparison failed: {exc}")
    try:
        vendor = estimates(symbol, day)
        out["vendor_snapshot"] = vendor
        consolidated = asof(records, when, "Consolidated")
        out["financial_checks"] = financial_checks(
            out["monthly_close_valuations"][-1] if points else {},
            consolidated[0] if consolidated else {},
            out.get("operating_cashflow_ttm", {}),
            vendor,
        )
        out["cash_bridge"] = (
            cash_bridge(consolidated[0], vendor) if consolidated else None
        )
        out["discrepancies"] = reconcile(
            out["monthly_close_valuations"][-1] if points else {},
            out["latest"].get("Consolidated", {}).get("metrics", {}),
            vendor,
            out["cash_bridge"],
        )
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        subprocess.SubprocessError,
    ) as exc:
        errors.append(f"consensus unavailable: {exc}")
    save(ROOT / "reports" / day / f"{symbol}.json", json.dumps(out).encode())
    return out


def peers(symbol, day):
    """Same-day filed comparison, never a cross-period or cross-industry median."""
    data = cached(UNIVERSE, ROOT / "industries" / f"{day}.csv")
    members = {
        r["Symbol"]: r for r in csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    }
    if symbol not in members:
        return {"excluded": "outside Nifty 500 classification"}
    industry = members[symbol]["Industry"]
    pool = [s for s, r in members.items() if r["Industry"] == industry and s != symbol]
    source = UNIVERSE
    if industry == "Financial Services":
        source = (
            "https://nsearchives.nseindia.com/content/indices/ind_niftybanklist.csv"
        )
        banks = cached(source, ROOT / "industries" / f"{day}-bank.csv")
        group = {
            r["Symbol"] for r in csv.DictReader(io.StringIO(banks.decode("utf-8-sig")))
        }
        if symbol not in group:
            return {"excluded": "not in Nifty Bank; no comparable financial peer set"}
        pool = sorted(group.intersection(pool))
        industry = "Nifty Bank"

    def values(t):
        data = json.loads((ROOT / "reports" / day / f"{t}.json").read_bytes())
        if data["latest"]["Consolidated"]["isin"] != members[t]["ISIN Code"]:
            raise ValueError("ISIN mismatch")
        return data["monthly_close_valuations"][-1]

    base = values(symbol)
    if not base.get("as_of", "").startswith(day):
        return {"excluded": "no eligible closing valuation"}
    included = {}
    excluded = {}
    for t in pool:
        try:
            val = values(t)
            if (
                val.get("as_of") != base["as_of"]
                or val.get("periods") != base.get("periods")
                or len(val.get("periods", [])) != 4
            ):
                raise ValueError("incomparable window")
            included[t] = {k: val[k] for k in ("pe", "approx_pb") if k in val}
        except (OSError, ValueError, KeyError, IndexError):
            excluded[t] = "missing or incompatible current filing/valuation"
    median = {}
    for k in ("pe", "approx_pb"):
        vals = [v[k] for v in included.values() if k in v]
        if len(vals) >= 3:
            median[k] = statistics.median(vals)
    return {
        "source": source,
        "group": industry,
        "included": included,
        "excluded": sorted(excluded),
        "median": median,
        "note": "Current research subset; excluded = missing or incompatible. Minimum three comparable peers.",
    }
