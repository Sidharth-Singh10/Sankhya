"""World Bank monthly Pink Sheet benchmarks for sector research."""

import hashlib
import io
import math
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta

INDEX = "https://www.worldbank.org/en/research/commodity-markets"
SERIES = {
    "Metals": ["Iron ore, cfr spot"],
    "Oil & Gas": ["Crude oil, Brent", "Crude oil, Dubai"],
    "Beverages": ["Sugar, world", "Aluminum"],
    "Cement": ["Coal, Australian"],
    "Automotive / EV": ["Aluminum", "Copper"],
    "Power": ["Copper", "Aluminum"],
    "Gold": ["Gold"],
}


def workbook_url(html):
    urls = set(
        re.findall(
            r"https://thedocs\.worldbank\.org/en/doc/[\w-]+/related/CMO-Historical-Data-Monthly\.xlsx",
            html,
        )
    )
    if len(urls) != 1:
        raise ValueError("ambiguous World Bank workbook")
    return urls.pop()


def parse(raw, url, day):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:

        def xml(path):
            with z.open("xl/" + path + ".xml") as f:
                data = f.read(5000001)
            if len(data) > 5000000 or b"<!DOCTYPE" in data:
                raise ValueError("unexpected spreadsheet XML")
            return ET.fromstring(data)

        strings = ["".join(n.itertext()).strip() for n in xml("sharedStrings")]
        rows = {}
        for row in xml("worksheets/sheet2").findall(".//{*}row"):
            cells = {}
            for c in row.findall("{*}c"):
                v = c.findtext("{*}v")
                if v:
                    cells[c.get("r").rstrip("0123456789")] = (
                        strings[int(v)] if c.get("t") == "s" else v
                    )
            rows[int(row.get("r"))] = cells
    if "World Bank Commodity Price Data" not in rows[1]["A"]:
        raise ValueError("wrong source table")
    released = datetime.strptime(rows[4]["A"], "Updated on %B %d, %Y").date()
    month = released.replace(day=1) - timedelta(days=1)
    if not 0 <= (day - released).days <= 45 or (day - month).days > 62:
        raise ValueError("stale or future Pink Sheet")
    (current,) = [r for r in rows.values() if r.get("A") == month.strftime("%YM%m")]
    previous = month.replace(day=1) - timedelta(days=1)
    (prior,) = [r for r in rows.values() if r.get("A") == previous.strftime("%YM%m")]
    out = {
        "url": url,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "published": str(released),
        "period_end": str(month),
        "cadence": "monthly",
        "max_release_age_days": 45,
        "max_period_age_days": 62,
        "note": "Global monthly benchmarks, not company prices, domestic input costs, coking coal, ETF benchmarks or live quotes.",
        "values": {},
    }
    for name in set().union(*SERIES.values()):
        try:
            (key,) = [k for k, v in rows[5].items() if v == name]
            unit = rows[6][key]
            a, b = float(current[key]), float(prior[key])
            if not all(math.isfinite(x) and x > 0 for x in (a, b)) or "$/" not in unit:
                continue
            out["values"][name] = {
                "unit": unit,
                "mean": a,
                "prior_mean": b,
                "mom_pct": round((a / b - 1) * 100, 3),
            }
        except (KeyError, ValueError):
            continue
    return out
