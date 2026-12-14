"""Nippon India issuer workbook: separate daily tracking error and monthly difference."""

import hashlib
import io
import math
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime

URL = "https://mf.nipponindiaim.com/TotalExpenseRatio/Tracking-Error-and-Tracking-Difference-of-ETFs-and-Index-Funds.xlsx"


def tracking(raw, scheme, day):
    report = {
        "scheme": scheme,
        "url": URL,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "unknown": {},
    }
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:

        def sheet(path):
            with archive.open("xl/" + path + ".xml") as f:
                data = f.read(2000001)
            if len(data) > 2000000 or b"<!DOCTYPE" in data:
                raise ValueError("unexpected spreadsheet XML")
            return ET.fromstring(data)

        strings = ["".join(node.itertext()).strip() for node in sheet("sharedStrings")]
        styles = sheet("styles").find("{*}cellXfs")
        for i, (metric, title, cadence, limit) in enumerate(
            (
                ("tracking_error_pct", "Error", "daily", 7),
                ("tracking_difference_1y_pct", "Difference", "monthly", 45),
            ),
            1,
        ):
            rows = sheet(f"worksheets/sheet{i}").findall(".//{*}row")

            def value(cell, strings=strings):
                v = cell.findtext("{*}v")
                return strings[int(v)] if cell.get("t") == "s" else v

            try:
                header = value(rows[0].find("{*}c[@r='D1']"))
                stamp = header.removeprefix(f"Tracking {title} (%) as on ")
                when = datetime.strptime(
                    stamp, "%d-%b-%Y" if i == 1 else "%d-%b-%y"
                ).date()
                if stamp == header or not 0 <= (day - when).days <= limit:
                    raise ValueError("stale or future observation: " + stamp)
                if i == 2 and value(rows[1].find("{*}c[@r='D2']")) != "1 Year":
                    raise ValueError("unexpected horizon")
                cells = [
                    {re.sub(r"\d", "", c.get("r")): c for c in row.findall("{*}c")}
                    for row in rows
                ]
                (cell,) = [
                    r["D"] for r in cells if "B" in r and value(r["B"]) == scheme
                ]
                if styles[int(cell.get("s"))].get("numFmtId") not in {"9", "10"}:
                    raise ValueError("ambiguous percentage scale")
                pct = float(value(cell)) * 100
                if not math.isfinite(pct) or (i == 1 and pct < 0):
                    raise ValueError("invalid observation")
                report[metric] = {
                    "value": round(pct, 6),
                    "as_of": when.isoformat(),
                    "cadence": cadence,
                    "max_age_days": limit,
                }
            except (ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
                report["unknown"][metric] = str(exc)
    return report


def fund_size(text, scheme, day):
    body = " ".join(text.split())
    if scheme + " Type of Scheme:" not in body:
        raise ValueError("scheme mismatch")
    (stamp,) = set(re.findall(r"Date as on (\w+ \d+, \d{4})", body))
    when = datetime.strptime(stamp, "%B %d, %Y").date()
    if not 0 <= (day - when).days <= 62:
        raise ValueError("stale or future factsheet")
    (amount,) = re.findall(r"\bAUM: ₹ ([\d,]+\.\d+) Cr\b", body)
    return {
        "as_of": str(when),
        "aum_inr_crore": float(amount.replace(",", "")),
        "cadence": "monthly",
        "max_age_days": 62,
        "note": "Month-end assets, not average AUM or net creations.",
    }
