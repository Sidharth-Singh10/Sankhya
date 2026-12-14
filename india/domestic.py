"""Office of the Economic Adviser: distinct domestic price and output series."""

import hashlib
import math
import re
from datetime import datetime, timedelta
from urllib.parse import quote

from .financials import IST

BASE = "https://eaindustry.nic.in/"
PAGES = {"wpi": BASE + "download_data_2223.asp", "core": BASE + "ici_download_data.asp"}
ITEMS = {
    "1103010005": "Iron Ore",
    "1201010100": "Coking Coal",
    "1204010001": "Crude Petroleum",
    "1204010002": "Natural Gas",
    "1301090003": "Sugar incl. sugar cube",
    "1310030002": "Polyethylene terephthalate (PET)/Poly Ethylene(PE)",
    "1313050001": "Cement clinkers",
    "1313050003": "Ordinary Portland Cement (OPC)",
    "1313050004": "Portland Pozzolana Cement (PPC)",
    "1314010010": "Hot Rolled Steel Coils/Sheets/Strips",
    "1314020002": "Copper cathodes and sections of cathodes",
    "1314020004": "Aluminium Semi-Finished Products (Ingots, Billets, and Wire Bars)",
}
OUTPUT = (
    "Overall Index",
    "Coal",
    "Natural Gas",
    "Crude Oil",
    "Refinery Products",
    "Fertilizers",
    "Steel",
    "Cement",
    "Electricity",
    "Iron Ore",
)


def links(page, kind):
    """Only the current 2022-23 series, excluding OPPI, IPPI and old bases."""
    patterns = {
        "wpi": (
            r"indx_download_2223/wpi_monthly_index_\d{6}\.xlsx",
            r"press_release/press_release_\d{6}\.pdf",
        ),
        "core": (
            r"eight_core_infra/Core_Industries_2022_23_\d{8}\.xlsx",
            r"eight_core_infra/Press_Release_ICI_\d{8}\.pdf",
        ),
    }
    out = {}
    for key, pattern in zip(("workbook", "release"), patterns[kind], strict=True):
        (path,) = set(re.findall(r"""href=["'](""" + pattern + r""")["']""", page))
        out[key] = BASE + quote(path)
    return out


def dates(kind, text, now):
    embargo = re.search(
        r"till (\d+:\d+) (Noon|AM|PM) of (\d+)(?:st|nd|rd|th) (\w+) (\d{4})", text[:320]
    )
    label = {"wpi": "Wholesale Price Index", "core": "Index of Core Industries"}[kind]
    stamp = re.search(
        r"Provisional (?:Estimates of )?"
        + label
        + r" (?:\(Base Year 2022-23\) )?for the month of (\w+ \d{4})",
        text[:900],
    )
    final = re.search(r"FINAL INDEX FOR THE MONTH OF ([A-Z]+ \d{4})", text[:800])
    if not (
        now.tzinfo
        and embargo
        and stamp
        and final
        and "(Base Year 2022-23)" in text[:900]
        and "OFFICE OF THE ECONOMIC ADVISER" in text[:550]
    ):
        raise ValueError("unverified release identity, base or embargo")
    release = datetime.strptime(
        " ".join(embargo.groups()).replace("Noon", "PM"), "%I:%M %p %d %B %Y"
    ).replace(tzinfo=IST)
    period = datetime.strptime(stamp[1], "%B %Y").date()
    final_month = datetime.strptime(final[1], "%B %Y").date()
    prior = (period - timedelta(days=1)).replace(day=1)
    if (
        not timedelta(0) <= now - release <= timedelta(days=45)
        or not (release.date().replace(day=1) - timedelta(days=1)).replace(day=1)
        == period
        or (
            final_month
            != ((prior - timedelta(days=1)).replace(day=1) if kind == "wpi" else prior)
        )
    ):
        raise ValueError("future, stale or inconsistent index months")
    return release, period, prior, final_month


def parse(kind, rows, text, now):
    """Read decoded worksheet rows, binding the latest period to the embargoed PDF."""
    text = " ".join(text.split())
    release, period, prior, final_month = dates(kind, text, now)
    month = period.strftime("%b-%y")
    previous = prior.strftime("%b-%y")
    year_ago = period.replace(year=period.year - 1).strftime("%b-%y")
    values = {}

    def add(name, numbers):
        if name in values or not all(
            type(v) in (float, int) and math.isfinite(v) and v > 0 for v in numbers
        ):
            raise ValueError("duplicate or invalid index")
        level, prev, last = numbers
        values[name] = {
            "index": level,
            "prior": prev,
            "year_ago": last,
            "mom_pct": round((level / prev - 1) * 100, 3),
            "yoy_pct": round((level / last - 1) * 100, 3),
        }

    if kind == "wpi":
        head = list(rows[0])
        if head[:4] != [
            "Level",
            "Commodity Name",
            "Commodity Code",
            "Commodity Weight",
        ] or head[-2:] != [previous, month]:
            raise ValueError("unmatched WPI release month")
        cols = []
        for key in (month, previous, year_ago):
            if head.count(key) != 1:
                raise ValueError("missing or duplicate WPI month")
            cols.append(head.index(key))
        for r in rows[1:]:
            code = str(r[2])
            if code not in ITEMS and code != "1000000000":
                continue
            name = ITEMS.get(code, "All Commodities")
            if str(r[1]).strip() != name or r[0] != (
                "Item" if code in ITEMS else "ALL"
            ):
                raise ValueError("unmatched commodity code")
            add(name, [r[i] for i in cols])
            values[name]["code"] = code
        headline = re.search(
            r"index for All Commodities for "
            + period.strftime("%B %Y")
            + r" stands at ([\d.]+), whereas it was ([\d.]+) in "
            + prior.strftime("%B %Y"),
            text,
        )
        if (
            not headline
            or len(values) != len(ITEMS) + 1
            or any(
                values["All Commodities"][k] != float(v)
                for k, v in zip(("index", "prior"), headline.groups(), strict=True)
            )
        ):
            raise ValueError("WPI and release disagree")
    else:
        if (
            rows[0][0] != "Index: Overall and Sector-wise (Base Year 2022-23)"
            or tuple(str(x).strip() for x in rows[1][1:11]) != OUTPUT
        ):
            raise ValueError("unmatched output series")
        selected = []
        for key in (month, previous, year_ago):
            (row,) = [r for r in rows[2:] if r[0] == key]
            selected.append(row)
        for i, name in enumerate(OUTPUT, 1):
            add(name, [row[i] for row in selected])
        for label, key in (
            (month, "index"),
            (previous, "prior"),
            (year_ago, "year_ago"),
        ):
            flag = r" \(P\)" if key == "index" else ""
            (numbers,) = re.findall(
                re.escape(label) + flag + r" ((?:\d+(?:\.\d+)? ){10})(?=[A-Za-z])", text
            )
            if list(map(float, numbers.split())) != [
                values[n][key] for n in (*OUTPUT[1:], OUTPUT[0])
            ]:
                raise ValueError("output indices and release disagree")
    return {
        "series": kind,
        "base": "2022-23=100",
        "released": release.isoformat(),
        "observed": now.isoformat(),
        "provisional_month": month,
        "final_through": final_month.strftime("%b-%y"),
        "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "values": values,
        "scope": "National wholesale price indices, not rupee prices or issuer costs."
        if kind == "wpi"
        else "National production indices, not price indices or issuer output.",
    }
