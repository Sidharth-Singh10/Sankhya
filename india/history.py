"""Rebuild historical NSE month-end multiples from dated results and Bhavcopies."""

import argparse
import csv
import hashlib
import io
import json
import math
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

from . import financials as f
from .actions import classify

BASE = "https://www.nseindia.com/api/corporates-financial-results"
ARCHIVE = "https://nsearchives.nseindia.com/"


def detail_url(r):
    return (
        BASE
        + "-data?"
        + urlencode(
            {
                "index": "equities",
                "params": r["params"],
                "seq_id": r["seqNumber"],
                "industry": r["industry"],
                "ind": r["indAs"],
                "format": r["format"],
            }
        )
    )


def bank_book(root, symbol, end, face):
    """Pair quarterly INR capital with unsegmented same-issuer closing reserves."""
    reserves = root.findall("{*}ReservesAndSurplus[@contextRef='OneI']")
    if not reserves:
        return {}
    for key in ("OneD", "OneI"):
        (context,) = root.findall(f"{{*}}context[@id='{key}']")
        if (
            context.findtext(".//{*}identifier") != symbol
            or context.find(".//{*}segment") is not None
            or context.find(".//{*}scenario") is not None
        ):
            raise ValueError("unmatched banking context")
    if context.findtext(".//{*}instant") != str(end):
        raise ValueError("unmatched balance sheet date")
    (unit,) = root.findall("{*}unit[@id='INR']")
    (capital,) = root.findall("{*}PaidUpValueOfEquityShareCapital[@contextRef='OneD']")
    (reserve,) = reserves
    if unit.findtext("{*}measure") != "iso4217:INR" or any(
        n.get("unitRef") != "INR" for n in (capital, reserve)
    ):
        raise ValueError("unexpected balance sheet units")
    amount, retained = float(capital.text), float(reserve.text)
    if not all(math.isfinite(x) and x > 0 for x in (amount, retained, face)):
        raise ValueError("invalid banking balance")
    return {
        "share_capital": amount,
        "implied_shares": amount / face,
        "reserves": retained,
    }


def legacy(row, raw, xml=None):
    """NSE legacy detail endpoint only. Never assign cumulative FourD facts to OneD."""
    data = json.loads(raw)
    if (
        row["period"] != "Quarterly"
        or row["cumulative"].lower() != "non-cumulative"
        or row["consolidated"] != "Consolidated"
        or data.get("conNonCon") not in (None, "Consolidated")
        or (data.get("cumlativeNonCumlative") or "non-cumulative").lower()
        != "non-cumulative"
        or not re.fullmatch("IN[A-Z0-9]{10}", row["isin"])
        or data.get("seqnum") != row["seqNumber"]
        or data["longname"] != row["companyName"]
        or data["periodEndDT"] != row["toDate"]
        or data["filingDate"] != row["filingDate"]
    ):
        raise ValueError("unmatched legacy result")
    start, end = [
        datetime.strptime(row[k], "%d-%b-%Y").date() for k in ("fromDate", "toDate")
    ]
    at = max(f.stamp(row[k]) for k in ("exchdisstime", "broadCastDate") if row.get(k))
    if not 80 <= (end - start).days + 1 <= 100 or at.date() < end:
        raise ValueError("not a published three-month period")
    facts = data.get("resultsData2") or data["resultsData"]
    (eps,) = [
        float(facts[k])
        for k in ("re_diluted_eps", "re_dilut_eps_for_cont_dic_opr")
        if facts.get(k) is not None
    ]
    face = float(facts["re_face_val"])
    if not math.isfinite(eps) or not math.isfinite(face) or face <= 0:
        raise ValueError("invalid per-share facts")
    out = {
        "symbol": row["symbol"],
        "isin": row["isin"],
        "scope": "Consolidated",
        "period": str(end),
        "published": at.isoformat(),
        "metrics": {"eps": eps, "face": face},
        "sha256": hashlib.sha256(raw).hexdigest(),
        "url": detail_url(row),
        "source": "NSE quarterly results, INR/share",
        "isin_basis": "legacy index",
    }
    if xml:
        if b"<!DOCTYPE" in xml:
            raise ValueError("DTD not supported")
        root = ET.fromstring(xml)
        contexts = root.findall("{*}context[@id='OneD']")
        if contexts:
            (context,) = contexts
            if context.findtext(".//{*}startDate") != str(start) or context.findtext(
                ".//{*}endDate"
            ) != str(end):
                raise ValueError("contradictory quarter context")
        else:
            # The structured NSE result is primary. Undeclared XML references
            # can flag contradictions but cannot establish a quarter.
            if facts.get("re_seq_num") != row["seqNumber"]:
                raise ValueError("missing quarterly accession")
            out["scope_basis"] = (
                "NSE quarterly index matched to detail and nested result accession"
            )
            out["xml_context_missing"] = True
        (unit,) = root.findall("{*}unit[@id='INRPerShare']")
        if (
            unit.findtext(".//{*}unitNumerator/{*}measure") != "iso4217:INR"
            or unit.findtext(".//{*}unitDenominator/{*}measure") != "xbrli:shares"
            or any(
                x.get("unitRef") != "INRPerShare"
                for x in root
                if x.get("contextRef") == "OneD"
                and x.tag.split("}")[-1]
                in {
                    "FaceValueOfEquityShareCapital",
                    "DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
                    "DilutedEarningsPerShareAfterExtraordinaryItems",
                }
            )
        ):
            raise ValueError("unexpected per-share unit")

        def values(name):
            return {
                x.text.strip()
                for x in root.findall("{*}" + name)
                if x.get("contextRef") == "OneD" and x.text
            }

        if (
            values("Symbol") != {row["symbol"]}
            or values("NatureOfReportStandaloneConsolidated") != {"Consolidated"}
            or values("DateOfEndOfReportingPeriod") != {str(end)}
            or values("DateOfStartOfReportingPeriod") - {str(start)}
        ):
            raise ValueError("legacy XML issuer, scope or period mismatch")
        if values("ISIN"):
            (out["isin"],) = values("ISIN")
            if (
                not re.fullmatch("IN[A-Z0-9]{10}", out["isin"])
                or out["isin"][:7] != row["isin"][:7]
            ):
                raise ValueError("invalid XML issuer")
            out["isin_basis"] = "XML"
        checks = values(
            "DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations"
        ) | values("DilutedEarningsPerShareAfterExtraordinaryItems")
        if {float(x) for x in checks} != {eps} or {
            float(x) for x in values("FaceValueOfEquityShareCapital")
        } != {face}:
            raise ValueError("quarterly detail differs from XML")
        out.update(xml_url=row["xbrl"], xml_sha256=hashlib.sha256(xml).hexdigest())
        if row.get("bank") == "B" and contexts:
            try:
                out["metrics"].update(bank_book(root, row["symbol"], end, face))
            except (TypeError, ValueError) as exc:
                out["book_excluded"] = str(exc)
    elif data.get("conNonCon") != "Consolidated":
        raise ValueError("unverified consolidation")
    return out


def bhav(path, symbols):
    day = date.fromisoformat(path.stem)
    raw = path.read_bytes()
    if path.suffix == ".zip":
        token = day.strftime("%d%b%Y").upper()
        name = "cm" + token + "bhav.csv"
        url = (
            ARCHIVE + f"content/historical/EQUITIES/{day.year}/{token[2:5]}/{name}.zip"
        )
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if z.getinfo(name).file_size > 10000000:
                raise ValueError("unexpected archive size")
            raw = z.read(name)
    else:
        url = ARCHIVE + f"products/content/sec_bhavdata_full_{day:%d%m%Y}.csv"
    out = {}
    for r in csv.DictReader(
        io.StringIO(raw.decode("utf-8-sig")), skipinitialspace=True
    ):
        symbol = r["SYMBOL"].strip()
        if r["SERIES"].strip() != "EQ" or symbol not in symbols:
            continue
        stamp = (r.get("DATE1") or r["TIMESTAMP"]).strip()
        close = float(r.get("CLOSE_PRICE") or r["CLOSE"])
        if (
            datetime.strptime(stamp, "%d-%b-%Y").date() != day
            or symbol in out
            or not math.isfinite(close)
            or close <= 0
        ):
            raise ValueError("invalid Bhavcopy")
        out[symbol] = {
            "symbol": symbol,
            "close": close,
            "url": url,
            "day": str(day),
            "isin": r.get("ISIN"),
        }
    return out


def rebuild(folder, symbol, day, bars, integrated, events):
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9&.-]{0,29}", symbol):
        raise ValueError("invalid issuer")
    date.fromisoformat(day)
    folder = folder / symbol
    records = []
    issues = {}
    for r in json.loads((folder / (day + ".json")).read_bytes()):
        if (
            r["symbol"] != symbol
            or r["consolidated"] != "Consolidated"
            or r["toDate"][-4:] < "2015"
        ):
            continue
        seq = r["seqNumber"]
        if not seq.isdigit():
            raise ValueError("invalid accession")
        try:
            path = folder / (
                hashlib.sha256((r["xbrl"] or "").encode()).hexdigest() + ".xml"
            )
            records.append(
                legacy(
                    r,
                    (folder / (seq + ".json")).read_bytes(),
                    path.read_bytes() if path.exists() else None,
                )
            )
        except (ValueError, TypeError, KeyError, OSError, ET.ParseError) as error:
            issues[seq] = (
                type(error).__name__ if isinstance(error, OSError) else str(error)
            )
    if any(x["symbol"] != symbol for x in integrated) or any(
        x["symbol"] != symbol for x in events
    ):
        raise ValueError("mixed issuer archive")
    if any(b["symbol"] != symbol for b in bars):
        raise ValueError("mixed price archive")
    # Legacy index ISINs sometimes predate a split. Use only a contemporaneous
    # EQ security identifier, never today's mapping or an unrelated issuer.
    by_month = {b["day"][:7]: b for b in bars if b.get("isin")}
    for record in records:
        bar = by_month.get(record["period"][:7])
        if (
            not bar
            or bar["day"] > record["period"]
            or record["isin_basis"] != "legacy index"
        ):
            continue
        if bar["isin"][:7] != record["isin"][:7]:
            raise ValueError("historical issuer mismatch")
        record.update(
            index_isin=record["isin"], isin=bar["isin"], isin_basis=bar["url"]
        )
    points = []
    for bar in sorted(bars, key=lambda b: b["day"]):
        if bar["day"] > day:
            continue
        # A conservative publication cutoff also covers shortened sessions.
        at = datetime.fromisoformat(bar["day"] + "T00:00:00").replace(tzinfo=f.IST)
        rows = records + integrated
        chosen = f.asof(rows, at, "Consolidated")[:4]
        result = f.valuation(rows, at, bar["close"], events or None)
        if chosen and bar.get("isin") and bar["isin"] != chosen[0]["isin"]:
            result = {"excluded": "price ISIN differs from filing"}
        result.update(price_source=bar["url"], session=bar["day"])
        points.append(result)
    return {
        "symbol": symbol,
        "through": day,
        "records": records,
        "excluded_accessions": issues,
        "points": points,
    }


def collect(symbol, day):
    """Cache source bytes for one legacy issuer, separate from the live filing store."""
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9&.-]{0,29}", symbol):
        raise ValueError("invalid issuer")
    when = date.fromisoformat(day)
    directory = f.ROOT / "legacy" / symbol
    query = {"index": "equities", "symbol": symbol}
    rows = json.loads(
        f.cached(
            BASE + "?" + urlencode(query | {"period": "Quarterly"}),
            directory / (day + ".json"),
        )
    )
    events = json.loads(
        f.cached(
            f.ACTIONS
            + urlencode(
                query
                | {"from_date": "01-01-2015", "to_date": when.strftime("%d-%m-%Y")}
            ),
            directory / ("events-" + day + ".json"),
        )
    )
    errors = {}
    for r in rows:
        seq = r["seqNumber"]
        if (
            r["symbol"] != symbol
            or r["consolidated"] != "Consolidated"
            or not seq.isdigit()
            or r["period"] != "Quarterly"
            or r["toDate"][-4:] < "2015"
        ):
            continue
        try:
            f.cached(detail_url(r), directory / (seq + ".json"))
            url = r.get("xbrl") or ""
            if re.fullmatch(
                r"https://nsearchives\.nseindia\.(in|com)/corporate/xbrl/[A-Za-z0-9_.-]+\.xml",
                url,
            ):
                f.cached(
                    url, directory / (hashlib.sha256(url.encode()).hexdigest() + ".xml")
                )
        except (OSError, ValueError, ET.ParseError) as exc:
            errors[seq] = type(exc).__name__
    return events, errors


def month_end(last, symbols):
    """Look back at most a week. Reject files that silently serve another date."""
    for offset in range(7):
        d = last - timedelta(days=offset)
        token = d.strftime("%d%b%Y").upper()
        sources = (
            ("csv", f"products/content/sec_bhavdata_full_{d:%d%m%Y}.csv"),
            (
                "zip",
                f"content/historical/EQUITIES/{d.year}/{token[2:5]}/cm{token}bhav.csv.zip",
            ),
        )
        # Older zipped EQ files carry an ISIN that the newer full CSV omits.
        for suffix, link in reversed(sources) if d < date(2024, 7, 1) else sources:
            path = f.ROOT / "legacy" / "prices" / f"{d}.{suffix}"
            if d.weekday() > 4 and not path.exists():
                continue
            try:
                f.cached(ARCHIVE + link, path)
                result = bhav(path, symbols)
                if result:
                    return result
            except (OSError, ValueError, KeyError, zipfile.BadZipFile):
                continue
    return {}


def historical_wealth(first, last, events):
    """Same-calendar-month five-year diagnostic. Use gross ex-date cash entitlements."""
    start, end = [date.fromisoformat(x["session"]) for x in (first, last)]
    if (
        events is None
        or end.year - start.year != 5
        or end.month != start.month
        or not 1820 <= (end - start).days <= 1832
    ):
        raise ValueError("unmatched endpoints or missing actions")
    shares, cash = 1.0, 0.0
    seen = set()
    for event in sorted(
        events, key=lambda e: datetime.strptime(e["exDate"], "%d-%b-%Y")
    ):
        ex = datetime.strptime(event["exDate"], "%d-%b-%Y").date()
        if not start < ex <= end:
            continue
        text = event["subject"].strip()
        kind, factor = classify(text)
        if kind == "meeting":
            continue
        if ex in seen or not factor:
            raise ValueError("unresolved or simultaneous actions")
        seen.add(ex)
        if kind == "dividend":
            match = re.fullmatch(
                r"(?:annual general meeting\s*/\s*)?(?:(?:interim|final|special)\s+)?dividend\s*-?\s*r[se]\.?\s*(\d+(?:\.\d+)?)\s*(?:/-)?\s*per share",
                text,
                re.IGNORECASE,
            )
            if not match:
                raise ValueError("uncertain cash entitlement")
            cash += float(match[1]) * shares
        else:
            shares *= float(factor)
    if not all(
        math.isfinite(x) and x > 0 for x in (first["close"], last["close"], shares)
    ):
        raise ValueError("invalid endpoint")
    wealth = last["close"] * shares + cash
    return {
        "start": str(start),
        "end": str(end),
        "cash": cash,
        "ending_shares": shares,
        "wealth": wealth,
        "cagr": (wealth / first["close"]) ** (365.2425 / (end - start).days) - 1,
    }


def historical_cohort(points, events, bank=False):
    """Current universe, overlapping observations. Never replay today's analyst opinion."""
    key = "approx_pb" if bank else "pe"
    endpoints = {p["session"][:7]: p for p in points if p.get("close")}
    outcomes = []
    for start in points:
        if not start.get(key):
            continue
        target = str(int(start["session"][:4]) + 5) + start["session"][4:7]
        if target not in endpoints:
            continue
        try:
            result = historical_wealth(start, endpoints[target], events)
        except ValueError:
            continue
        outcomes.append(result | {"multiple": start[key], "basis": key})
    return outcomes


def backfill(symbol, first, bank=False):
    """Rebuild completed months from public exchange archives into a private store."""
    today = datetime.now(f.IST).date()
    if not date(2016, 1, 1) <= first < today.replace(day=1) or first.day != 1:
        raise ValueError("start with a completed month from 2016 onwards")
    day = str(today)
    events, errors = collect(symbol, day)
    integrated, filing_errors = f.filings(symbol, day)
    bars = []
    missing = []
    last = today.replace(day=1) - timedelta(days=1)
    while last >= first:
        bar = month_end(last, {symbol}).get(symbol)
        if bar:
            bars.append(bar)
        else:
            missing.append(last.strftime("%Y-%m"))
        last = last.replace(day=1) - timedelta(days=1)
    folder = f.ROOT / "legacy"
    result = rebuild(folder, symbol, day, bars, integrated, events)
    result.update(
        missing_months=missing,
        download_errors=errors,
        integrated_errors=filing_errors,
        historical_cohort=historical_cohort(result["points"], events, bank),
    )
    path = folder / symbol / f"history-{day}.json"
    f.save(path, json.dumps(result, allow_nan=False).encode())
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=backfill.__doc__)
    parser.add_argument("symbol")
    parser.add_argument("first", type=date.fromisoformat, help="YYYY-MM-01")
    parser.add_argument(
        "--bank", action="store_true", help="Require P/B in the five-year diagnostic"
    )
    args = parser.parse_args()
    print(backfill(args.symbol, args.first, args.bank))
