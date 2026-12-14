"""Dated NSE shareholding patterns, pledge snapshots, transactions and actions."""

import calendar
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from urllib.parse import urlencode, urlsplit

from .financials import ACTIONS, IST, ROOT, cached, save, stamp

API = "https://www.nseindia.com/api/"
GROUPS = {
    "ShareholdingOfPromoterAndPromoterGroupMember": "promoter",
    "InstitutionsDomesticMember": "domestic_institutions",
    "InstitutionsForeignMember": "foreign_institutions",
    "MutualFundsOrUTIMember": "mutual_funds",
    "InstitutionsForeignPortfolioInvestorCategoryOneMember": "fpi_i",
    "InstitutionsForeignPortfolioInvestorCategoryTwoMember": "fpi_ii",
}


def trading_date(value):
    return datetime.strptime(value, "%d-%b-%Y").date()


def publication(row):
    return max(
        stamp(v if " " in v else v + " 23:59:59")
        for k in ("broadcastDate", "revisionDate", "revisedDate")
        if (v := row.get(k))
    )


def pattern(row, raw):
    if b"<!DOCTYPE" in raw:
        raise ValueError("unexpected DTD")
    root = ET.fromstring(raw)
    period = trading_date(row["date"]).isoformat()
    for tag, expected in (
        ("ISIN", row["isin"]),
        ("Symbol", row["symbol"]),
        ("DateOfReport", period),
    ):
        if {x.text for x in root.findall("{*}" + tag)} != {expected}:
            raise ValueError(f"{tag} mismatch")
    contexts = {}
    for c in root.findall("{*}context"):
        members = c.findall(".//{*}explicitMember")
        if (
            len(members) != 1
            or c.findtext(".//{*}instant") != period
            or c.find(".//{*}typedMember") is not None
        ):
            continue
        member = members[0]
        if member.get("dimension", "").split(":")[-1] == "CategoryOfShareholdersAxis":
            contexts[c.get("id")] = GROUPS.get(member.text.split(":")[-1])
    facts = {}
    for x in root:
        group = contexts.get(x.get("contextRef"))
        if not group or not x.text or x.text == "******":
            continue
        tag = x.tag.split("}")[-1]
        if (
            tag == "ShareholdingAsAPercentageOfTotalNumberOfShares"
            and x.get("unitRef") == "pure"
        ):
            key = group + "_pct"
            val = round(float(x.text) * 100, 6)
            if not 0 <= val <= 100:
                raise ValueError("percentage outside range")
        elif (
            group == "promoter"
            and x.get("unitRef") == "shares"
            and tag in ("NumberOfShares", "NumberOfSharesEncumberedUnderPledged")
        ):
            key = (
                "promoter_shares"
                if tag == "NumberOfShares"
                else "pledged_promoter_shares"
            )
            val = int(x.text)
            if val < 0:
                raise ValueError("negative shares")
        else:
            continue
        if facts.setdefault(key, val) != val:
            raise ValueError("ambiguous ownership fact")
    if not facts:
        raise ValueError("no scoped shareholding facts")
    if root.findtext(
        "{*}WhetherAnySharesHeldByPromotersAreEncumberedUnderPledgedForPromoterAndPromoterGroup"
    ) == "false" and facts.setdefault("pledged_promoter_shares", 0):
        raise ValueError("contradictory pledge disclosure")
    if facts.get("promoter_shares") and "pledged_promoter_shares" in facts:
        ratio = facts["pledged_promoter_shares"] / facts["promoter_shares"]
        if ratio > 1:
            raise ValueError("pledge exceeds holdings")
        facts["pledged_of_promoter_pct"] = round(100 * ratio, 6)
    if (
        "promoter_pct" in facts
        and abs(float(row["pr_and_prgrp"]) - facts["promoter_pct"]) > 0.02
    ):
        raise ValueError("promoter total mismatch")
    return {
        "period": period,
        "published": publication(row).isoformat(),
        "isin": row["isin"],
        "bse_code": root.findtext("{*}ScripCode"),
        "url": row["xbrl"],
        "sha256": hashlib.sha256(raw).hexdigest(),
        "facts": facts,
    }


def announcement_identity(pattern, xml, bse, symbol, cutoff):
    """Resolve the equity scrip from a previously verified ownership filing."""
    code = pattern["bse_code"]
    if (
        not re.fullmatch(r"\d{6}", code or "")
        or hashlib.sha256(xml).hexdigest() != pattern["sha256"]
    ):
        raise ValueError("unverified scrip mapping")
    if b"<!DOCTYPE" in xml:
        raise ValueError("DTD not supported")
    root = ET.fromstring(xml)
    if (
        any(
            {x.text for x in root.findall("{*}" + tag)} != {expected}
            for tag, expected in (
                ("ScripCode", code),
                ("ISIN", pattern["isin"]),
                ("Symbol", symbol),
                ("DateOfReport", pattern["period"]),
            )
        )
        or bse["scripcode"] != code
        or not re.fullmatch(
            r"https://www\.bseindia\.com/xml-data/corpfiling/Attach(?:Live|His)/[0-9a-fA-F-]{36}\.pdf",
            bse["url"],
            re.IGNORECASE,
        )
    ):
        raise ValueError("unmatched issuer or attachment")
    at = datetime.fromisoformat(bse["at"])
    at = at.astimezone(IST) if at.tzinfo else at.replace(tzinfo=IST)
    mapping = datetime.fromisoformat(pattern["published"])
    if not cutoff.tzinfo or not mapping.tzinfo or not mapping <= at <= cutoff:
        raise ValueError("scrip mapping unavailable at publication")
    return at


def announcement_match(pattern, xml, bse, nse, bse_pdf, nse_pdf, cutoff):
    """Verify one dual-posted PDF. Duplicate bytes are one disclosure, not two facts."""
    at = announcement_identity(pattern, xml, bse, nse["symbol"], cutoff)
    other = datetime.fromisoformat(nse["at"])
    other = other.astimezone(IST) if other.tzinfo else other.replace(tzinfo=IST)
    if (
        not re.fullmatch(
            r"https://(?:nsearchives|archives)\.nseindia\.(?:in|com)/corporate/[\w.%-]+\.pdf",
            nse["url"],
            re.IGNORECASE,
        )
        or not datetime.fromisoformat(pattern["published"]) <= other <= cutoff
        or at.date() != other.date()
        or not bse_pdf.startswith(b"%PDF-")
        or nse_pdf != bse_pdf
    ):
        raise ValueError("publication or PDF mismatch")
    return {
        "symbol": nse["symbol"],
        "isin": pattern["isin"],
        "bse_code": pattern["bse_code"],
        "bse": bse["url"],
        "nse": nse["url"],
        "bse_at": at.isoformat(),
        "nse_at": other.isoformat(),
        "mapping_sha256": pattern["sha256"],
        "pdf_sha256": hashlib.sha256(bse_pdf).hexdigest(),
        "scope": "Identical exchange attachments; one disclosure, not independent XBRL.",
    }


def bse_checks(symbol, isin, patterns, when):
    """Compare separately archived BSE ownership XML on matching issuer and period."""
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9&.-]{0,29}", symbol) or when.tzinfo is None:
        raise ValueError("issuer and publication cutoff required")
    results = []
    for path in sorted((ROOT / "bse-patterns" / symbol).glob("*.json")):
        row = json.loads(path.read_bytes())
        url = urlsplit(row["xbrl"])
        if (
            row["symbol"] != symbol
            or row["isin"] != isin
            or url.scheme != "https"
            or not (url.hostname or "").endswith(".bseindia.com")
        ):
            raise ValueError("BSE source mismatch")
        raw = path.with_suffix(".xml").read_bytes()
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError("BSE pattern hash mismatch")
        if publication(row) > when:
            continue
        other = pattern(row, raw)
        local = next(
            (
                x
                for x in patterns
                if x["period"] == other["period"]
                and x["isin"] == isin
                and datetime.fromisoformat(x["published"]) <= when
            ),
            None,
        )
        if (
            not local
            or not local.get("bse_code")
            or local["bse_code"] != other["bse_code"]
        ):
            continue
        keys = sorted(local["facts"].keys() & other["facts"].keys())
        if keys:
            results.append(
                {
                    "period": local["period"],
                    "nse": local["url"],
                    "bse": other["url"],
                    "compared": keys,
                    "differences": {
                        k: [local["facts"][k], other["facts"][k]]
                        for k in keys
                        if local["facts"][k] != other["facts"][k]
                    },
                }
            )
    return results


def changes(history):
    if len(history) < 2:
        return {}
    a, b = history[:2]
    days = (date.fromisoformat(a["period"]) - date.fromisoformat(b["period"])).days
    if a["isin"] != b["isin"] or not 80 <= days <= 100:
        return {}
    return {
        k: round(v - b["facts"][k], 6)
        for k, v in a["facts"].items()
        if k.endswith("_pct") and k in b["facts"]
    }


def insider_events(symbol, isin, raw):
    if b"<!DOCTYPE" in raw:
        raise ValueError("unexpected DTD")
    root = ET.fromstring(raw)
    if root.findtext("{*}Symbol") != symbol or root.findtext("{*}ISINCode") != isin:
        raise ValueError("insider filing issuer mismatch")
    fields = {
        "CategoryOfPerson": "role",
        "ModeOfAcquisitionOrDisposal": "mode",
        "TypeOfInstrument": "instrument",
        "SecuritiesAcquiredOrDisposedNumberOfSecurity": "quantity",
        "SecuritiesAcquiredOrDisposedValueOfSecurity": "value",
        "SecuritiesAcquiredOrDisposedTransactionType": "side",
        "DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyToDate": "transaction_end",
    }
    entries = {}
    for x in root:
        key = fields.get(x.tag.split("}")[-1])
        if key and x.get("contextRef") and x.text:
            row = entries.setdefault(x.get("contextRef"), {})
            if row.setdefault(key, x.text) != x.text:
                raise ValueError("conflicting insider transaction")
    return [
        dict(context=k, **v)
        for k, v in entries.items()
        if "side" in v and "quantity" in v
    ]


def collect(symbol, day, isin):
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9&.-]{0,29}", symbol) or not re.fullmatch(
        "IN[A-Z0-9]{10}", isin
    ):
        raise ValueError("invalid issuer")
    end = date.fromisoformat(day)
    now = datetime.now(IST)
    if end != now.date():
        raise ValueError("use archived snapshots for historical ownership")
    folder = ROOT / "ownership" / day
    query = urlencode({"index": "equities", "symbol": symbol})
    errors = {}
    sources = {}
    out = {
        "symbol": symbol,
        "isin": isin,
        "retrieved": now.isoformat(),
        "sources": sources,
        "unknown": errors,
        "version": 2,
    }

    def load(name, url, shared=False):
        sources[name] = url
        path = folder / ("market" if shared else symbol) / (name + ".json")
        return json.loads(cached(url, path))

    failures = (ValueError, TypeError, KeyError, OSError, ET.ParseError, IndexError)
    history = []
    try:
        rows = load("patterns", API + "corporate-share-holdings-master?" + query)
        eligible = {}
        for r in rows:
            if r.get("symbol") != symbol:
                continue
            at = publication(r)
            period = trading_date(r["date"])
            if (
                period <= at.date()
                and at <= now
                and (period not in eligible or at > eligible[period][0])
            ):
                eligible[period] = (at, r)
        quarters = [
            p
            for p in sorted(eligible, reverse=True)
            if p.month % 3 == 0 and p.day == calendar.monthrange(p.year, p.month)[1]
        ]
        for period in (quarters or sorted(eligible, reverse=True))[:5]:
            r = eligible[period][1]
            url = r["xbrl"]
            if not re.fullmatch(
                r"https://nsearchives\.nseindia\.(in|com)/corporate/xbrl/[A-Za-z0-9_.-]+\.xml",
                url,
            ):
                raise ValueError("unexpected pattern URL")
            try:
                raw = cached(
                    url,
                    ROOT
                    / "patterns"
                    / (hashlib.sha256(url.encode()).hexdigest() + ".xml"),
                )
                item = pattern({**r, "isin": isin}, raw)
                item["index_isin"] = r.get("isin")
                history.append(item)
            except failures as exc:
                errors[f"pattern_{period}"] = str(exc)
        if eligible and (not history or history[0]["period"] != str(max(eligible))):
            errors["latest_event"] = (
                "latest report not a verified quarter; check event filing"
            )
        if not history or (end - date.fromisoformat(history[0]["period"])).days > 150:
            errors["patterns"] = "no recent issuer-matched filing"
    except failures as exc:
        errors["patterns"] = str(exc)
    out["patterns"] = history
    out["qoq_percentage_points"] = changes(history)
    try:
        rows = load("pledges", API + "corporate-pledgedata?" + query)["data"]
        if len(rows) != 1 or not history:
            raise ValueError("ambiguous issuer or missing ownership baseline")
        r = rows[0]
        at = stamp(r["broadcastDt"])
        if (
            not 0 <= (now - at).total_seconds() <= 7 * 86400
            or trading_date(r["shp"]).isoformat() != history[0]["period"]
        ):
            raise ValueError("pledge snapshot stale or unmatched")
        pct = float(r["percSharesPledged"])
        promoter = int(r["totPromoterShares"])
        if not 0 <= pct <= 100 or not 0 <= promoter <= int(r["totPromoterHolding"]):
            raise ValueError("invalid pledge totals")
        out["pledge_snapshot"] = {
            "at": at.isoformat(),
            "all_holders_pct_of_issued": pct,
            "promoter_pledged_shares": promoter,
        }
        facts = history[0]["facts"]
        if (
            promoter != facts.get("pledged_promoter_shares", promoter)
            or abs(
                float(r["percPromoterHolding"])
                - facts.get("promoter_pct", float(r["percPromoterHolding"]))
            )
            > 0.02
        ):
            errors["pledge_reconciliation"] = (
                "snapshot differs from quarterly filing; verify basis"
            )
    except failures as exc:
        errors["pledges"] = str(exc)
    try:
        rows = load("insiders", API + "corporates-pit?" + query)["data"]
        events = []
        for r in rows:
            if r["symbol"] != symbol:
                continue
            at = datetime.strptime(r["date"], "%d-%b-%Y %H:%M").replace(tzinfo=IST)
            if now - timedelta(days=90) <= at <= now:
                events.append(
                    {
                        "published": at.isoformat(),
                        **{
                            k: r.get(k)
                            for k in (
                                "acqName",
                                "personCategory",
                                "acqMode",
                                "tdpTransactionType",
                                "secType",
                                "secAcq",
                                "secVal",
                                "acqtoDt",
                                "xbrl",
                            )
                        },
                    }
                )
        out["insiders_90d"] = sorted(events, key=lambda e: e["published"], reverse=True)
    except failures as exc:
        errors["insiders"] = str(exc)
    try:
        rows = load("pit", API + "corporates-pit-gg?" + query)["data"]
        superseded = {
            str(r["prevAppId"])
            for r in rows
            if r.get("prevAppId") and stamp(r["broadcastDateTime"]) <= now
        }
        for r in rows:
            at = stamp(r["broadcastDateTime"])
            if (
                r["symbol"] != symbol
                or str(r["appId"]) in superseded
                or not now - timedelta(days=90) <= at <= now
            ):
                continue
            url = r["xmlFileName"]
            if not re.fullmatch(
                r"https://nsearchives\.nseindia\.(in|com)/corporate/xbrl/[A-Za-z0-9_.-]+\.xml",
                url,
            ):
                raise ValueError("unexpected PIT URL")
            raw = cached(
                url, ROOT / "pit" / (hashlib.sha256(url.encode()).hexdigest() + ".xml")
            )
            for event in insider_events(symbol, isin, raw):
                out.setdefault("insiders_90d", []).append(
                    {**event, "published": at.isoformat(), "xbrl": url}
                )
        if not out.get("insiders_90d"):
            errors["pit"] = "no recent dated disclosures returned; coverage unknown"
    except failures as exc:
        errors["pit"] = str(exc)
    out.setdefault("insiders_90d", []).sort(key=lambda e: e["published"], reverse=True)
    try:
        deals = load("deals", API + "snapshot-capital-market-largedeal", True)
        session = trading_date(deals["as_on_date"])
        out["deal_session"] = session.isoformat()
        if session != end:
            raise ValueError("not current session")
        for kind in ("BULK", "BLOCK"):
            out[kind.lower()] = [
                r
                for r in deals[kind + "_DEALS_DATA"]
                if r["symbol"] == symbol and trading_date(r["date"]) == session
            ]
    except failures as exc:
        errors["deals"] = str(exc)
    for kind in ("bulk", "block"):
        try:
            url = (
                API
                + "historicalOR/bulk-block-short-deals?"
                + urlencode(
                    {
                        "optionType": kind + "_deals",
                        "from": end.strftime("%d-%m-%Y"),
                        "to": end.strftime("%d-%m-%Y"),
                    }
                )
            )
            rows = load(kind + "_history", url, True)["data"]
            if rows and all(trading_date(r["BD_DT_DATE"]) == end for r in rows):
                out[kind] = [r for r in rows if r["BD_SYMBOL"] == symbol]
            elif kind not in out:
                errors[kind] = "current deal coverage unknown"
        except failures as exc:
            errors[kind] = str(exc)
    try:
        url = (
            ACTIONS
            + query
            + "&"
            + urlencode(
                {
                    "from_date": (end - timedelta(days=365)).strftime("%d-%m-%Y"),
                    "to_date": (end + timedelta(days=60)).strftime("%d-%m-%Y"),
                }
            )
        )
        rows = load("actions", url)
        if not rows or any(r["symbol"] != symbol for r in rows):
            raise ValueError("empty or unmatched corporate actions")
        out["actions"] = [
            {
                "ex_date": trading_date(r["exDate"]).isoformat(),
                "subject": r["subject"],
                "record_date": r.get("recDate"),
                "announced": r.get("caBroadcastDate"),
            }
            for r in rows
        ]
    except failures as exc:
        errors["actions"] = str(exc)
    try:
        out["bse_checks"] = bse_checks(symbol, isin, out.get("patterns", []), now)
        if not out["bse_checks"]:
            errors["bse_patterns"] = "no independently matched BSE pattern"
    except failures as exc:
        errors["bse_patterns"] = str(exc)
    save(folder / symbol / "report.json", json.dumps(out, allow_nan=False).encode())
    return out
