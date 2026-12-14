"""Reconcile an exchange-wide discovery index before taking issuer-level facts."""

import hashlib
import json
import re
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlsplit

from . import financials as f


def window(start, end, root, load=f.cached):
    """Fetch one bounded, replayable publication window, not one request per issuer."""
    if start > end or (end - start).days > 92:
        raise ValueError("use a quarterly or shorter window")
    cache = root / f"window-{start:%d-%m-%Y}-{end:%d-%m-%Y}" / "bulk"
    payloads = []
    for page in range(1, 101):
        url = f.INDEX + urlencode(
            {
                "index": "equities",
                "from_date": start.strftime("%d-%m-%Y"),
                "to_date": end.strftime("%d-%m-%Y"),
                "page": page,
                "size": 500,
            }
        )
        raw = load(url, cache / f"{page}.json")
        payloads.append(raw)
        obj = json.loads(raw)
        if obj["size"] <= 0 or obj["page"] != page - 1 or not obj["data"]:
            raise ValueError("invalid exchange page")
        if page * obj["size"] >= obj["totalCount"]:
            break
    data = pages(payloads)
    if any(
        not start <= f.stamp(x.get("revised_Date") or x["broadcast_Date"]).date() <= end
        for x in data
    ):
        raise ValueError("publication outside archive window")
    return data


def announcements(start, cutoff, root, identities, load=f.cached):
    """Keep unmatched ISINs as leads, and failed/empty days distinct from no matches."""
    if (
        not cutoff.tzinfo
        or start > cutoff.astimezone(f.IST).date()
        or not all(identities.values())
    ):
        raise ValueError("invalid announcement cutoff")
    results = {s: {"matched": [], "leads": []} for s in identities}
    gaps = {}
    day = start
    while day <= cutoff.astimezone(f.IST).date():
        stamp = day.strftime("%d-%m-%Y")
        url = f"https://www.nseindia.com/api/corporate-announcements?index=equities&from_date={stamp}&to_date={stamp}"
        try:
            data = json.loads(load(url, root / "notices" / f"{day}.json"))
            if (
                not isinstance(data, list)
                or not data
                or any(f.stamp(x["an_dt"]).date() != day for x in data)
            ):
                raise ValueError("empty or mismatched session")
        except (ValueError, TypeError, KeyError, OSError) as exc:
            if getattr(exc, "code", None) in (403, 429):
                raise
            gaps[str(day)] = str(exc)
        else:
            for item in data:
                symbol = item.get("symbol")
                if symbol not in identities or f.stamp(item["an_dt"]) > cutoff:
                    continue
                key = (
                    "matched" if item.get("sm_isin") == identities[symbol] else "leads"
                )
                results[symbol][key].append(item)
        day += timedelta(days=1)
    return results, gaps


def pages(payloads):
    """NSE requests are one-based; returned page numbers start at zero."""
    rows = []
    ids = {}
    count = 0
    total = size = None
    for i, raw in enumerate(payloads):
        page = json.loads(raw)
        if i == 0:
            total, size = page["totalCount"], page["size"]
        if (
            page["page"] != i
            or page["totalCount"] != total
            or page["size"] != size
            or size <= 0
            or not page["data"]
            or len(page["data"]) != min(size, total - i * size)
        ):
            raise ValueError("inconsistent exchange pagination")
        for row in page["data"]:
            count += 1
            accession = str(row["seq_Id"])
            if not accession.isdecimal():
                raise ValueError("invalid accession")
            # Some pages repeat an accession with and without size/processing
            # metadata. Never collapse a pagination overlap or changed filing.
            ignored = {
                "attFileSize",
                "ixbrlFileSize",
                "xbrlFileSize",
                "creation_Date",
                "diff",
            }
            filing = {k: v for k, v in row.items() if k not in ignored}
            if accession in ids:
                old_page, old, original = ids[accession]
                if old_page != i or filing != old or original == row:
                    raise ValueError("overlapping or conflicting accession")
                continue
            ids[accession] = (i, filing, row)
            rows.append(row)
    if not rows or count != total:
        raise ValueError("incomplete exchange index")
    return rows


def latest(rows, period, cutoff):
    """Return one accession per issuer and scope; a newer bad link must not revive an old result."""
    if cutoff.tzinfo is None or period > cutoff.astimezone(f.IST).date():
        raise ValueError("invalid archive cutoff")
    choices = {}
    for row in rows:
        scope = row.get("consolidated")
        if (
            scope not in f.SCOPES
            or row.get("type", "Integrated Filing- Financials")
            != "Integrated Filing- Financials"
            or datetime.strptime(row["qe_Date"], "%d-%b-%Y").date() != period
        ):
            continue
        when = f.stamp(row.get("revised_Date") or row["broadcast_Date"])
        if when > cutoff:
            continue
        key = (row["symbol"], scope)
        if key not in choices or when > choices[key][0]:
            choices[key] = (when, [row])
        elif when == choices[key][0]:
            choices[key][1].append(row)
    return {
        key: items[0] if len(items) == 1 else None
        for key, (_, items) in choices.items()
    }


def resolve(row, symbol, isin, scope, period, cutoff, load):
    if not row or row.get("symbol") != symbol or row.get("consolidated") != scope:
        raise ValueError("missing or ambiguous accession")
    url = row.get("xbrl") or ""
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc not in ("nsearchives.nseindia.com", "nsearchives.nseindia.in")
        or not re.fullmatch(r"/corporate/xbrl/[\w.-]+\.xml", parsed.path)
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("invalid NSE filing URL")
    raw = load(url)
    result = f.parse(row, raw)
    if (
        result["isin"] != isin
        or result["period"] != period.isoformat()
        or datetime.fromisoformat(result["published"]) > cutoff
    ):
        raise ValueError("issuer, period or publication mismatch")
    result["accession"] = row["seq_Id"]
    if f.suspect_zero_diluted(result):
        result["warnings"].append(
            "zero diluted EPS conflicts with basic EPS; exclude from P/E"
        )
    return result


def recover(rows, identities, period, cutoff, root, load=f.cached):
    """Resolve the preferred scope for each security without substituting a rejected filing."""
    table = latest(rows, period, cutoff)

    def xml(url):
        key = hashlib.sha256(url.encode()).hexdigest()
        return load(url, root / "xml" / f"{key}.xml")

    results = {}
    for symbol, isin in identities.items():
        scope = "Consolidated" if (symbol, "Consolidated") in table else "Standalone"
        row = table.get((symbol, scope))
        try:
            filing = resolve(row, symbol, isin, scope, period, cutoff, xml)
        except (ValueError, TypeError, KeyError, OSError, f.ET.ParseError) as exc:
            if getattr(exc, "code", None) in (403, 429):
                raise
            results[symbol] = {
                "status": "insufficient",
                "error": str(exc),
                "accession": row["seq_Id"] if row else None,
            }
        else:
            results[symbol] = {"status": scope, "filing": filing}
    return results


def attachment(url, raw, issuer_host=None):
    """Fingerprint a manual-review lead, not a financial observation."""
    loc = urlsplit(url)
    if (
        loc.scheme != "https"
        or not loc.hostname
        or loc.netloc != loc.hostname
        or not raw.startswith(b"%PDF-")
        or len(raw) > 30_000_000
        or b"%%EOF" not in raw[-4096:]
    ):
        raise ValueError("unusable PDF")
    if loc.hostname == "www.bseindia.com" and re.fullmatch(
        r"/xml-data/corpfiling/Attach(?:Live|His)/[0-9A-Fa-f-]{36}\.pdf", loc.path
    ):
        source = "BSE"
    elif loc.hostname in (
        "nsearchives.nseindia.com",
        "nsearchives.nseindia.in",
    ) and loc.path.startswith("/corporate/"):
        source = "NSE"
    elif issuer_host and loc.hostname == issuer_host:
        source = "issuer"
    else:
        raise ValueError("unverified document origin")
    return {
        "source": source,
        "url": url,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "status": "manual",
    }


def corroborate(record, metadata, raw, cutoff):
    """Only matched BSE instances qualify; identical bytes are not a second source."""
    url = urlsplit(metadata["xbrl"])
    if (
        url.scheme != "https"
        or not (url.hostname or "").endswith(".bseindia.com")
        or hashlib.sha256(raw).hexdigest() != metadata["sha256"]
    ):
        raise ValueError("invalid BSE source")
    other = f.parse(metadata, raw)
    if any(record[k] != other[k] for k in ("symbol", "isin", "scope", "period")) or any(
        datetime.fromisoformat(r["published"]) > cutoff for r in (record, other)
    ):
        raise ValueError("unmatched filing comparison")
    common = record["metrics"].keys() & other["metrics"].keys()
    return {
        "same_document": record["sha256"] == other["sha256"],
        "compared": sorted(common),
        "conflicts": {
            k: [record["metrics"][k], other["metrics"][k]]
            for k in sorted(common)
            if record["metrics"][k] != other["metrics"][k]
        },
    }
