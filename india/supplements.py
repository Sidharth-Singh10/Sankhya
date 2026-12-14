"""Dated Indian-market cross-checks. Observed snapshots are not historical vintages."""

import csv
import hashlib
import html
import io
import json
import math
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .financials import ROOT, cached

RATES = "https://www.rbi.org.in/Scripts/PublicationsView.aspx?id=23865"
DEALS = "https://www.nseindia.com/api/historicalOR/bulk-block-short-deals?"


def deals(raw, first, last):
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")))
    header = [x.strip() for x in next(reader, [])]
    if header[:7] != [
        "Date",
        "Symbol",
        "Security Name",
        "Client Name",
        "Buy / Sell",
        "Quantity Traded",
        "Trade Price / Wght. Avg. Price",
    ]:
        raise ValueError("unexpected transactions file")
    out = []
    for r in reader:
        if not r:
            continue
        stamp = datetime.strptime(r[0], "%d-%b-%Y").date()
        qty = int(r[5].replace(",", ""))
        price = float(r[6].replace(",", ""))
        if not (
            first <= stamp <= last
            and r[4] in ("BUY", "SELL")
            and qty > 0
            and math.isfinite(price)
            and price > 0
            and r[1].strip()
        ):
            raise ValueError("invalid transaction")
        out.append(
            {
                "date": str(stamp),
                "symbol": r[1].strip(),
                "client": r[3],
                "side": r[4],
                "quantity": qty,
                "price": price,
            }
        )
    if not out:
        raise ValueError("empty transaction export")
    return out


def deal_archive(day, kind):
    if kind not in ("bulk", "block"):
        raise ValueError("unknown transaction type")
    end = date.fromisoformat(day)
    start = end - timedelta(days=90)
    url = DEALS + urlencode(
        {
            "optionType": kind + "_deals",
            "from": start.strftime("%d-%m-%Y"),
            "to": end.strftime("%d-%m-%Y"),
            "csv": "true",
        }
    )
    path = ROOT / "deals" / day / (kind + ".csv")
    raw = cached(url, path)
    rows = deals(raw, start, end)
    return {
        "url": url,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "from": str(start),
        "through": day,
        "latest_observed": max(x["date"] for x in rows),
        "records": rows,
    }


def rate_history(raw, day, source=RATES):
    """RBI Handbook: only explicitly changed cells, no forward filling."""
    page = raw.decode("utf-8-sig")
    if "Major Monetary Policy Rates and Reserve Requirements" not in page:
        raise ValueError("unexpected RBI table")
    keys = ("bank", "repo", "reverse_repo", "sdf", "msf", "crr", "slr")
    if "Standing Deposit Facility" not in re.sub(
        r"\s+", " ", re.sub("<[^>]+>", " ", page)
    ):
        keys = tuple(k for k in keys if k != "sdf")
    series = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", page, re.IGNORECASE | re.DOTALL):
        cells = [
            html.unescape(re.sub("<[^>]+>", "", x)).strip()
            for x in re.findall(
                r"<td\b[^>]*>(.*?)</td>", row, re.IGNORECASE | re.DOTALL
            )
        ]
        if not cells or not re.fullmatch(r"\d\d-\d\d-\d{4}", cells[0]):
            continue
        stamp = datetime.strptime(cells[0], "%d-%m-%Y").date()
        if stamp > date.fromisoformat(day):
            continue
        values = {k: float(v) for k, v in zip(keys, cells[1:], strict=True) if v != "-"}
        if not values or not all(0 <= v <= 100 for v in values.values()):
            raise ValueError("invalid rate change")
        series.append({"effective": str(stamp), "changes_pct": values})
    if not series:
        raise ValueError("no dated RBI observations")
    return {
        "source": source,
        "observed": day,
        "vintage_verified": False,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "series": sorted(series, key=lambda r: r["effective"]),
    }


def rate_vintage(index, raw, observed):
    """Bind the separately dated annual index to its policy table. No release-time inference."""
    page = index.decode("utf-8-sig")
    (stamp,) = re.findall(
        r'<td class="tableheader"[^>]+><b>([A-Z][a-z]+ \d+, \d{4})<b>', page
    )
    (link,) = re.findall(
        r"""href=["']?(PublicationsView\.aspx\?id=\d+)["']?>Table [^<]*Policy Rates""",
        page,
        re.IGNORECASE,
    )
    published = datetime.strptime(stamp, "%b %d, %Y").date()
    if published > date.fromisoformat(
        observed
    ) or f"Date : {stamp}</b>" not in raw.decode("utf-8-sig"):
        raise ValueError("unmatched RBI release")
    result = rate_history(raw, observed, "https://www.rbi.org.in/Scripts/" + link)
    if result["series"][-1]["effective"] > str(published):
        raise ValueError("post-release change in archive")
    return result | {
        "published": str(published),
        "index_sha256": hashlib.sha256(index).hexdigest(),
        "earliest_use": str(published + timedelta(days=1)),
    }


def rate_revisions(vintages, day):
    """Compare only shared coverage. Release dates do not certify immutable original bytes."""
    snapshots = []
    revisions = []
    previous = {}
    for v in sorted(vintages, key=lambda x: x["published"]):
        if v["earliest_use"] > day:
            continue
        current = {x["effective"]: x["changes_pct"] for x in v["series"]}
        if len(current) != len(v["series"]):
            raise ValueError("duplicate change date")
        if previous:
            start = max(min(previous), min(current))
            end = min(max(previous), max(current))
            for d in sorted(previous.keys() | current.keys()):
                if start <= d <= end and previous.get(d) != current.get(d):
                    revisions.append(
                        {
                            "effective": d,
                            "release": v["published"],
                            "before": previous.get(d),
                            "after": current.get(d),
                        }
                    )
        snapshots.append(
            {k: v[k] for k in ("published", "sha256", "source", "earliest_use")}
        )
        previous = current
    return {
        "releases": snapshots,
        "revisions": revisions,
        "historical_simulation": False,
    }


def fund_flows(rows, month):
    """AMFI scheme-category aggregates, never individual ETF unit creations."""
    at = datetime.strptime(month, "%Y-%m")
    headings = rows[2]
    stamp = at.strftime("%B %Y")
    for i, field in enumerate(
        ("Funds Mobilized", "Repurchase/Redemption", "Net Inflow"), 4
    ):
        name = " ".join(headings[i].split()).replace("/ ", "/")
        if (
            not name.startswith(field)
            or stamp not in name
            or "INR in crore" not in name
        ):
            raise ValueError("unmatched AMFI month or units")
    result = {}
    for category in ("Gold ETF", "Equity ETF", "Other ETFs"):
        matches = [x for x in rows if str(x[1]).strip().lower() == category.lower()]
        if not matches and category != "Gold ETF":
            continue
        (row,) = matches
        gross, redeemed, net = map(float, row[4:7])
        if (
            not all(math.isfinite(x) for x in (gross, redeemed, net))
            or min(gross, redeemed) < 0
            or abs(gross - redeemed - net) > 0.02
        ):
            raise ValueError("unreconciled fund flow")
        result[category] = {"subscriptions": gross, "redemptions": redeemed, "net": net}
    return {
        "month": month,
        "unit": "INR crore, industry category only",
        "categories": result,
    }


VAHAN = "https://analytics.parivahan.gov.in/analytics/publicdashboard/vahandashboard/"
CERC = "https://www.cercind.gov.in/recent_orders.html"


def registration_urls(maker, year):
    """Calendar-year VAHAN dashboard with both default active registration categories."""
    params = dict.fromkeys(
        (
            "stateCode",
            "vehicleClasses",
            "vehicleSubCategories",
            "vehicleEmissions",
            "vehicleFuels",
            "vehicleCategoryGroup",
            "evType",
            "vehicleStatus",
            "vehicleOwnerType",
            "vehicleType",
            "archiveTypePA",
            "archiveTypeTA",
            "archiveTypeNA",
        ),
        "",
    )
    params.update(
        fromYear=year,
        toYear=year,
        rtoCode=0,
        fitnessCheck=0,
        timePeriod=0,
        vehicleMakers=maker,
        archiveTypeAC="ACTIVE_COMPLIANT",
        archiveTypeANC="ACTIVE_NON_COMPLIANT",
    )
    return [
        VAHAN + "top5Makerchart?" + urlencode(params),
        VAHAN
        + "durationWiseRegistrationTable?"
        + urlencode(params | {"calendarType": 3}),
    ]


def registrations(maker, year, day, chart, table):
    """Reconcile the maker total, including the unfinished month, before excluding it."""
    data = json.loads(chart)
    if not maker or [s.upper() for s in data["labels"]] != [maker.upper()]:
        raise ValueError("unmatched vehicle maker")
    (series,) = data["datasets"]
    (total,) = series["data"]
    values = {}
    for row in json.loads(table):
        period = datetime.strptime(row["yearAsString"], "%Y-%B")
        key = period.strftime("%Y-%m")
        n = row["registeredVehicleCount"]
        if (
            key > day[:7]
            or period.year != year
            or key in values
            or type(n) is not int
            or n < 0
        ):
            raise ValueError("unexpected registration month")
        values[key] = n
    expected = min(
        12, (date.fromisoformat(day).year - year) * 12 + date.fromisoformat(day).month
    )
    if not values or len(values) != expected or sum(values.values()) != total:
        raise ValueError("incomplete or inconsistent maker series")
    values.pop(day[:7], None)
    return {
        "maker": maker,
        "observed": day,
        "values": values,
        "sources": registration_urls(maker, year),
        "sha256": [hashlib.sha256(raw).hexdigest() for raw in (chart, table)],
        "scope": "VAHAN active registrations, completed months; subject to revision. Not wholesale sales.",
    }


def transmission_orders(raw, day, petitioner):
    page = raw.decode("utf-8-sig")
    if "Date of posting Order on website" not in page:
        raise ValueError("unknown CERC index")
    records = []
    skipped = 0
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", page, re.IGNORECASE | re.DOTALL):
        fields = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.IGNORECASE | re.DOTALL)
        cells = [
            " ".join(html.unescape(re.sub("<[^>]+>", " ", v)).split()) for v in fields
        ]
        if (
            len(cells) != 6
            or cells[-1] != "Transmission"
            or not cells[2].endswith(petitioner)
        ):
            continue
        try:
            names = re.findall(
                r"<strong\b[^>]*>(.*?)</strong>", fields[2], re.IGNORECASE | re.DOTALL
            )
            if [" ".join(html.unescape(n).split()) for n in names] != [petitioner]:
                raise ValueError("ambiguous participant")
            ordered, posted = [
                datetime.strptime(d, "%d.%m.%Y").date() for d in cells[3:5]
            ]
            (path,) = re.findall(
                r'href="(\d{4}/orders/[\w. -]+\.pdf)"', row, re.IGNORECASE
            )
            if ordered > posted or not re.fullmatch(r"\d+/TT/\d{4}", cells[1]):
                raise ValueError("ambiguous petition")
        except ValueError:
            skipped += 1
            continue
        if 0 <= (date.fromisoformat(day) - posted).days <= 90:
            records.append(
                {
                    "petition": cells[1],
                    "posted": str(posted),
                    "order_date": str(ordered),
                    "subject": cells[2],
                    "url": "https://www.cercind.gov.in/" + path.replace(" ", "%20"),
                }
            )
    if not records:
        raise ValueError("no dated matching CERC orders")
    return {
        "source": CERC,
        "observed": day,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "scope": "Transmission petition titles, not findings or portfolio-wide tariff approvals.",
        "records": sorted(records, key=lambda r: r["posted"], reverse=True),
        "unparsed": skipped,
    }


def match_recalls(feed, members):
    """Match only legal names of dated constituents, not related subsidiaries."""

    def key(name):
        return re.sub(
            r"\bltd$", "limited", " ".join(re.findall(r"[a-z0-9]+", name.lower()))
        )

    issuers = {
        key(r["Company Name"]): r["Symbol"] for r in members if r["Series"] == "EQ"
    }
    if (
        not issuers
        or len(issuers) != len(members)
        or len(set(issuers.values())) != len(members)
    ):
        raise ValueError("ambiguous constituent list")
    matches = [
        r | {"symbol": issuers[key(r["firm"])]}
        for r in feed["records"]
        if key(r["firm"]) in issuers
    ]
    return {
        "matched": matches,
        "unmatched": len(feed["records"]) - len(matches),
        "truncated": feed["total"] != len(feed["records"]),
        "scope": "Exact legal name only. No subsidiary, US distributor or plant-level clearance.",
    }


def ppac_link(day, kind):
    """Resolve the current fiscal-year workbook through the public PPAC table."""
    at = date.fromisoformat(day)
    year = at.year - int(at.month < 4)
    feed, report, page = {
        "production": ("Production", 1, 3),
        "basket": ("InternationalPricesCrudeOil", 4, 30),
    }[kind]
    query = urlencode(
        {"financialYear": f"{year}-{year + 1}", "reportBy": report, "pageId": page}
    )
    request = Request(
        "https://ppac.gov.in/AjaxController/get" + feed,
        data=query.encode(),
        headers={"User-Agent": "Mozilla/5.0"},
    )
    with urlopen(request, timeout=12) as response:
        rows = json.loads(response.read(2_000_000))["result"]
    if isinstance(rows, dict):
        rows = rows.values()
    (link,) = {
        row["file_name"]
        for row in rows
        if isinstance(row, dict) and row.get("file_name")
    }
    if not re.fullmatch(
        r"https://ppac\.gov\.in/download\.php\?file=reports/[\w. ()%-]+\.xlsx", link
    ):
        raise ValueError("unexpected PPAC download")
    return link.replace(" ", "%20")


def ppac(raw, day, kind):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:

        def part(name):
            path = "xl/" + name + ".xml"
            if z.getinfo(path).file_size > 5000000:
                raise ValueError("oversized workbook")
            data = z.read(path)
            if b"<!DOCTYPE" in data:
                raise ValueError("DTD not allowed")
            return ET.fromstring(data)

        strings = ["".join(x.itertext()).strip() for x in part("sharedStrings")]
        cells = {
            c.get("r"): strings[int(v)] if c.get("t") == "s" else v
            for c in part("worksheets/sheet1").findall(".//{*}c")
            if (v := c.findtext("{*}v"))
        }
    if "Petroleum Planning & Analysis Cell" not in cells.values():
        raise ValueError("unknown workbook")
    if (
        kind == "production"
        and cells.get("A12") == "ONGC (Nomination)"
        and cells.get("C7") == "(Million Metric Tonnes)"
    ):
        year = int(cells["A7"][:4])
        row, unit = 12, "million tonnes, nomination blocks only, provisional"
        if any(
            cells.get(c + "9") != month
            for c, month in zip(
                "BCDEFGHIJKLM",
                [
                    "April",
                    "May",
                    "June",
                    "July",
                    "August",
                    "September",
                    "October",
                    "November",
                    "December",
                    "January",
                    "February",
                    "March",
                ],
                strict=True,
            )
        ):
            raise ValueError("unexpected production months")
    elif (
        kind == "basket"
        and cells.get("A9") == "Crude Oil FOB Price (Indian Basket)"
        and cells.get("M13") == "($/bbl.)"
    ):
        year = int(cells["A15"][:4])
        row, unit = 15, "USD/bbl, imported Indian basket, not producer realisation"
        posted = datetime.strptime(cells["A11"], "Table Posted: (%d.%m.%Y)").date()
        if not 0 <= (date.fromisoformat(day) - posted).days <= 45:
            raise ValueError("stale or future price release")
    else:
        raise ValueError("unexpected PPAC table")
    values = {}
    for i, c in enumerate("BCDEFGHIJKLM", 3):
        month = f"{year + i // 12}-{i % 12 + 1:02d}"
        value = float(cells.get(c + str(row), 0))
        if month < day[:7] and 0 < value < 1000:
            values[month] = value
    if (
        not values
        or (date.fromisoformat(day) - date.fromisoformat(max(values) + "-01")).days
        > 100
    ):
        raise ValueError("stale PPAC workbook")
    return {
        "unit": unit,
        "observed": day,
        "values": values,
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def enforcement(raw, day):
    data = json.loads(raw)
    updated = data["meta"]["last_updated"]
    if not 0 <= (date.fromisoformat(day) - date.fromisoformat(updated)).days <= 45:
        raise ValueError("stale or future enforcement feed")
    records = []
    for r in data["results"]:
        stamp = datetime.strptime(r["report_date"], "%Y%m%d").date()
        if (
            r["country"].lower() != "india"
            or not 0 <= (date.fromisoformat(day) - stamp).days <= 90
        ):
            raise ValueError("wrong country or report date")
        records.append(
            {
                "firm": r["recalling_firm"],
                "report": str(stamp),
                "classification": r["classification"],
                "recall": r["recall_number"],
            }
        )
    return {
        "updated": updated,
        "observed": day,
        "records": records,
        "total": data["meta"]["results"]["total"],
        "note": "India-domiciled recalling firms only; no inferred listed-company link or clearance.",
    }
