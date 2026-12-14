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


def rate_history(raw, day):
    """RBI Handbook table 40: only explicitly changed cells, no forward filling."""
    page = raw.decode("utf-8-sig")
    if "Major Monetary Policy Rates and Reserve Requirements" not in page:
        raise ValueError("unexpected RBI table")
    keys = ("bank", "repo", "reverse_repo", "sdf", "msf", "crr", "slr")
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
        "source": RATES,
        "observed": day,
        "vintage_verified": False,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "series": sorted(series, key=lambda r: r["effective"]),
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
