"""Dated issuer operating evidence. Text matches are leads, never trading gates."""

import hashlib
import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from .financials import IST, asof

TRAI = (
    "https://www.trai.gov.in/release-publication/reports/telecom-subscriptions-reports"
)


def broadband(html, day, load):
    """TRAI's combined wired and wireless broadband series; not mobile ARPU users."""
    for match in re.finditer(
        r"Telecom Subscription Data as on (\w+),? (\d{4})</div>.{0,180}?(\d{2}/\d{2}/\d{4})</div>.{0,200}?href=\"(/sites/default/files/[\w./-]+\.pdf)\"",
        html,
        re.DOTALL,
    ):
        month, year, stamp, path = match.groups()
        published = datetime.strptime(stamp, "%d/%m/%Y").date()
        if published > day:
            continue
        period = datetime.strptime(month + " " + year, "%B %Y").date()
        end = (period.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(
            days=1
        )
        if not end <= published or (day - end).days > 75 or (day - published).days > 45:
            raise ValueError("ineligible TRAI month")
        url = "https://www.trai.gov.in" + path
        text = load({"url": url})
        for page in re.split(r"(?m)^PAGE ", text)[1:]:
            num, _, body = page.partition(" ")
            body = " ".join(body.split())
            marker = f"Top five Broadband (Wired & Wireless) Service providers at the end of {month} {year}"
            if marker not in body or "Subscriber base (In million)" not in body:
                continue
            table = body.split(marker, 1)[1].split("Market Share", 1)[0]
            pairs = re.findall(r"\b[1-5]\. ([A-Za-z&. ]+?) (\d+\.\d+)\b", table)
            if len(pairs) == len(dict(pairs)) == 5 and all(
                float(v) > 0 for _, v in pairs
            ):
                return {
                    "published": str(published),
                    "period": str(end),
                    "url": url,
                    "page": int(num),
                    "cadence": "monthly",
                    "max_period_age_days": 75,
                    "max_release_age_days": 45,
                    "wired_and_wireless_broadband_million": {
                        k: float(v) for k, v in pairs
                    },
                    "note": "TRAI publication listing date. Operator subscriptions, not unique customers or listed parent totals.",
                }
        raise ValueError("unverified TRAI table")
    raise ValueError("no dated TRAI report")


def bank_changes(records, cutoff, filing):
    rows = asof(records, cutoff, "Standalone")
    if (
        not rows
        or any(
            rows[0][key] != filing[key]
            for key in (
                "url",
                "period",
                "symbol",
                "scope",
                "isin",
                "published",
                "metrics",
            )
        )
        or age(rows[0]["period"], cutoff) > 150
    ):
        raise ValueError("latest standalone filing mismatch")
    out = {}
    for row in rows[1:]:
        if row["isin"] != filing["isin"] or row["symbol"] != filing["symbol"]:
            continue
        days = age(row["period"], cutoff) - age(filing["period"], cutoff)
        horizon = "qoq" if 89 <= days <= 92 else "yoy" if days in (365, 366) else None
        if not horizon:
            continue
        changes = {
            k: round(filing["metrics"][k] - row["metrics"][k], 5)
            for k in ("cet1_pct", "gnpa_pct", "nnpa_pct")
            if k in filing["metrics"] and k in row["metrics"]
        }
        if changes:
            out[horizon] = {
                "prior_period": row["period"],
                "prior_published": row["published"],
                "prior_url": row["url"],
                "change_percentage_points": changes,
            }
    return out


TOPICS = {
    "Banking": r"NIM|net interest margin;CASA;slippage\w*;credit cost;CET.?1;GNPA|gross NPA;NNPA|net NPA",
    "Telecom": r"ARPU;subscriber\w*|customer base;churn;tariff\w*;spectrum (?:dues|liabilit\w*|payment\w*)",
    "Automotive / EV": r"registrations?|VAHAN;market share;wholesales?|retails?|volumes?;inventory|inventories;ASP|average selling price;EBIT(?:DA)? margin",
    "Defence": r"order inflows?|orders received;order book|backlog;execution|delivery schedule;procurement|tender\w*",
    "Healthcare": r"occupancy;ARPOB|revenue per occupied bed;bed capacity|operational beds;expansion|capex",
    "Oil & Gas": r"crude oil price;crude oil production;gas production;reali[sz]ation;levies|royalty|cess",
    "Power": r"tariff|CERC;commission\w*;regulated equity;capitali[sz]ation;system availability",
    "Cement": r"pricing|cement prices?;utili[sz]ation;EBITDA per tonne|EBITDA/t;sales volume",
    "Metals": r"spreads?;coking coal;iron ore;Chin(?:a|ese) exports?;deliveries;crude steel production",
    "Beverages": r"sales volumes?;reali[sz]ation per case;sugar;PET|preforms?",
}

# Deliberately narrow matches. Keep the original excerpt, not an inferred period,
# geography or comparison series. Numeric candidates still require source review.
FIELDS = {
    "Banking": [
        (
            "nim",
            "%",
            r"(?:Net Interest Margin \(NIM\) at|Whole Bank NIM and Domestic NIM stood at) @%",
        ),
        (
            "domestic_nim",
            "%",
            r"Whole Bank NIM and Domestic NIM stood at [\d.]+% and @%",
        ),
        ("casa", "%", r"CASA Ratio stands at @%"),
        (
            "credit_cost",
            "%",
            r"Credit Cost (?:for Q\dFY\d\d stands at|\(annualized\) for the quarter ended [\w ]+ stood at) @%",
        ),
    ],
    "Telecom": [
        ("mobile_arpu", "INR", r"mobile ARPU increased to Rs\.? @ from"),
        ("monthly_arpu", "INR", r"Monthly ARPU ₹ @ "),
        ("customers", "million", r"Customer Base Million @ "),
        ("monthly_churn", "%", r"Monthly Churn % @ "),
    ],
    "Automotive / EV": [
        ("sales", "units", r"volumes up [\d.]+% YoY to @ units"),
        ("wholesale", "thousand units", r"Q\d wholesales of @k,"),
        ("retail", "thousand units", r"Q\d retails of @k,"),
    ],
    "Defence": [
        (
            "order_book",
            "INR crore",
            r"order book position as on [\d/]+ is INR ?@ crores",
        )
    ],
    "Healthcare": [
        ("occupancy", "%", r"Bed occupancy for the quarter was at @%"),
        (
            "beds",
            "beds",
            r"Operational bed capacity at end of \w+[’']\d+ stood at @, up",
        ),
    ],
    "Oil & Gas": [
        (
            "nominated_realisation",
            "USD/bbl",
            r"Crude Oil Price-Nominated Realization \(US\$/bbl\) @ ",
        ),
        (
            "standalone_crude",
            "MMT",
            r"Crude Oil Production ?\(MMT\) [\w ’']{1,70}Crude Oil [–-] \w+ Standalone @ ",
        ),
        (
            "standalone_gas",
            "BCM",
            r"Natural Gas Production \(BCM\) Gas [–-] \w+ Standalone @ ",
        ),
    ],
    "Power": [("availability", "%", r"@% System availability \(H[12] FY\d\d\)")],
    "Cement": [
        ("ebitda_per_tonne", "INR/t", r"EBITDA per tonne of Rs\.? @(?=\. | )"),
        ("volume", "Mt", r"Cement sales volume stood at @ MnT"),
    ],
    "Metals": [
        (
            "production",
            "Mt",
            r"Crude steel production was up [\d.]+% QoQ to @ million tons",
        ),
        ("deliveries", "Mt", r"Deliveries were up [\d.]+% QoQ to @ million tons"),
    ],
    "Beverages": [
        (
            "sales",
            "million cases",
            r"Consolidated sales volume grew by [\d.]+% to @ million cases",
        ),
        (
            "realisation_growth",
            "%",
            r"Consolidated beverage realization per case improved by @%",
        ),
    ],
}


def age(stamp, cutoff):
    observed = datetime.fromisoformat(stamp)
    if not observed.tzinfo:
        observed = observed.replace(tzinfo=IST)
    if not cutoff.tzinfo or observed > cutoff:
        raise ValueError("publication outside cutoff")
    return (cutoff.astimezone(IST).date() - observed.astimezone(IST).date()).days


def operating_report(symbol, sector, cutoff, filing, documents, *, issuer_host=None):
    """documents: iterable of (NSE disclosure metadata, page-marked plain text)."""
    labels = {
        "Banking": "nim casa slippages credit_cost cet1 gnpa nnpa",
        "Telecom": "arpu customers churn tariffs spectrum_liabilities",
        "Automotive / EV": "registrations market_share sales inventory asp margin",
        "Defence": "inflow backlog execution procurement",
        "Healthcare": "occupancy arpob beds expansion",
        "Oil & Gas": "crude_price oil gas realisation levies",
        "Power": "tariffs commissioning regulated_equity capitalisation availability",
        "Cement": "pricing utilisation ebitda_per_tonne volume",
        "Metals": "spreads coking_coal iron_ore chinese_exports deliveries production",
        "Beverages": "volume realisation sugar pet",
    }
    topics = dict(zip(labels[sector].split(), TOPICS[sector].split(";"), strict=True))
    report = {
        "symbol": symbol,
        "sector": sector,
        "as_of": cutoff.isoformat(),
        "cadence": "quarterly",
        "max_period_age_days": 150,
        "max_document_age_days": 110,
        "sources": [],
        "reported": {},
        "candidates": {},
        "passages": {},
        "excluded": [],
        "usage": "Candidates and passages require page, period, scope and unit verification. Never infer a trend from table order or treat guidance as actuals.",
    }
    period = filing.get("period", "")
    try:
        if (
            filing.get("symbol") != symbol
            or not 0 <= age(period, cutoff) <= 150
            or age(filing["published"], cutoff) < 0
        ):
            raise ValueError("issuer or period")
    except (ValueError, KeyError):
        report["excluded"].append("missing, stale or mismatched filing")
        report["unknown"] = list(topics)
        return report
    report["filing"] = {k: filing[k] for k in ("period", "published", "scope", "url")}
    if sector == "Banking" and filing["scope"] == "Standalone":
        report["reported"] = {
            k: filing["metrics"][k]
            for k in ("cet1_pct", "gnpa_pct", "nnpa_pct")
            if k in filing["metrics"]
        }
    priority = ["release", "presentation", "transcript", "results"]
    exchanges = {
        "nsearchives.nseindia.com",
        "nsearchives.nseindia.in",
        "archives.nseindia.com",
    }
    for doc, text in sorted(
        documents, key=lambda pair: priority.index(pair[0]["kind"])
    ):
        url = urlsplit(doc["url"])
        verification = doc.get("verification") or {}
        notice = urlsplit(verification.get("announcement", ""))
        digest = hashlib.sha256(text.encode()).hexdigest()
        linked = bool(
            issuer_host
            and url.hostname == issuer_host
            and doc["kind"] == "transcript"
            and notice.scheme == "https"
            and notice.hostname in exchanges
            and verification.get("symbol") == symbol
            and verification.get("source") == doc["url"]
            and verification.get("text_sha256") == digest
            and all(
                re.fullmatch(r"[a-f0-9]{64}", verification.get(k, ""))
                for k in ("pdf_sha256", "announcement_sha256")
            )
        )
        try:
            if (
                doc.get("symbol") != symbol
                or url.scheme != "https"
                or (url.hostname not in exchanges and not linked)
                or (verification and verification.get("text_sha256") != digest)
                or age(doc["at"], cutoff) > 110
                or doc["at"][:10] < period
            ):
                raise ValueError("ineligible disclosure")
        except ValueError:
            report["excluded"].append(doc["url"])
            continue
        source = len(report["sources"])
        report["sources"].append(
            {
                **{k: doc[k] for k in ("url", "kind", "at")},
                "text_sha256": digest,
                **({"announcement": verification["announcement"]} if linked else {}),
            }
        )
        for page in re.split(r"(?m)^PAGE ", text)[1:]:
            number, _, body = page.partition(" ")
            if not number.isdigit():
                continue
            body = " ".join(body.split())

            def cite(match, body=body, number=number, source=source):
                return {
                    "source": source,
                    "page": int(number),
                    "excerpt": body[max(0, match.start() - 88) : match.end() + 100],
                }

            for topic, expression in topics.items():
                if topic not in report["passages"] and (
                    hit := re.search(
                        r"\b(?:" + expression + r")\b", body, re.IGNORECASE
                    )
                ):
                    report["passages"][topic] = cite(hit)
            for key, unit, pattern in FIELDS[sector]:
                regex = pattern.replace(
                    "@", r"(?<![\d.,-])(\d{1,9}(?:,\d{2,3})*(?:\.\d+)?)"
                )
                for hit in re.finditer(regex, body, re.IGNORECASE):
                    val = float(hit[1].replace(",", ""))
                    values = report["candidates"].setdefault(key, [])
                    if (
                        not any(item["value"] == val for item in values)
                        and len(values) < 3
                    ):
                        values.append(dict(value=val, unit=unit, **cite(hit)))
    report["ambiguous"] = [k for k, v in report["candidates"].items() if len(v) > 1]
    report["unknown"] = [t for t in topics if t not in report["passages"]]
    return report


EVENTS = {
    "Defence": (
        r"receiving of orders",
        r"additional orders worth|secured orders|received orders",
    ),
    "Automotive / EV": (
        r"monthly sales|capacity addition",
        r"announced sales of|domestic sales|capacity addition",
    ),
    "Power": (
        r"commissioned|regulated tariff",
        r"project namely|approved the inter-state|has been commissioned",
    ),
    "Cement": (r"commissioning|capacity addition", r"commissioned|capacity addition"),
    "Healthcare": (r"capacity addition|expansion", r"beds|expansion"),
    "Telecom": (r"spectrum|tariff", r"spectrum|tariff"),
    "Pharma": (
        r"USFDA|US FDA|inspection|drug approval|warning letter|form 483",
        r"USFDA|US FDA|inspection|approval|warning letter|form 483",
    ),
}


def event_report(symbol, sector, cutoff, rows, load):
    """Scan recent issuer notifications separately from periodic results."""
    title, detail = EVENTS[sector]
    limit = 45 if sector == "Automotive / EV" else 30
    result = {"cadence": "event", "lookback_days": limit, "events": [], "unread": []}
    seen = set()
    for r in sorted(rows, key=lambda item: item["at"], reverse=True):
        if r.get("symbol") != symbol or not re.search(
            title, r["type"] + " " + r["title"], re.IGNORECASE
        ):
            continue
        try:
            if age(r["at"], cutoff) > limit or r["url"] in seen:
                continue
        except ValueError:
            continue
        seen.add(r["url"])
        if len(seen) > 3:
            result["unread"].append(r["url"])
            continue
        try:
            text = load(r)
        except (OSError, ValueError, RuntimeError):
            result["unread"].append(r["url"])
            continue
        for page in re.split(r"(?m)^PAGE ", text)[1:]:
            num, _, body = page.partition(" ")
            body = " ".join(body.split())
            hit = re.search(detail, body, re.IGNORECASE)
            if hit and num.isdigit():
                result["events"].append(
                    {
                        **r,
                        "page": int(num),
                        "excerpt": body[max(0, hit.start() - 65) : hit.end() + 280],
                    }
                )
                break
        else:
            result["unread"].append(r["url"])
    return result
