"""Published Indian macro observations, exchange breadth and sector rotation."""

import csv
import html
import io
import math
import re
from datetime import date, datetime, timedelta
from urllib.parse import quote

from .financials import IST

MOSPI = "https://www.mospi.gov.in/api/main-site/get-home-main-site-data"
RBI = "https://www.rbi.org.in/home.aspx"
POLICY = "https://www.rbi.org.in/scripts/Annualpolicy.aspx"
WEEKLY = "https://www.rbi.org.in/Scripts/BS_NSDPDisplay.aspx?param=4"
NSDL = "https://www.fpi.nsdl.co.in/web/Reports/Latest.aspx"
FLOW = "https://www.nseindia.com/api/fiidiiTradeReact"
BREADTH = "https://www.nseindia.com/api/allIndices"
SECTORS = {
    "Banking": "Nifty Bank",
    "Oil & Gas": "Nifty Oil & Gas",
    "Automotive / EV": "Nifty Auto",
    "Defence": "Nifty India Defence",
    "Healthcare": "Nifty Healthcare Index",
    "Telecom": "Nifty Telecommunications",
    "Metals": "Nifty Metal",
    "Cement": "Nifty Cement",
    "Beverages": "Nifty FMCG",
    "Power": "Nifty Power",
    "Pharma": "Nifty Pharma",
}


def flatten(page):
    return " ".join(html.unescape(re.sub("<[^>]+>", " ", page)).split())


def inflation(listing, now, load):
    """Use the later of ministry listing, creation and publication embargo."""
    for r in sorted(
        listing["latestReleasesData"], key=lambda x: x["published_date"], reverse=True
    ):
        if not re.search(r"\bCPI\b|consumer price index", r["title"], re.IGNORECASE):
            continue
        path = r["file_one"]["path"]
        if not re.fullmatch(r"uploads/latestReleases/[\w .()-]+\.pdf", path):
            continue
        created = datetime.fromisoformat(r["created_at"])
        if not created.tzinfo or created > now:
            continue
        url = "https://www.mospi.gov.in/" + quote(path)
        body = " ".join(load({"url": url}).split())
        embargo = re.search(
            r"till (\d+:\d+ [AP]M) of (\d+)(?:st|nd|rd|th) (\w+), (\d{4})", body
        )
        if not embargo:
            raise ValueError("unverified CPI release time")
        allowed = datetime.strptime(
            " ".join(embargo.groups()), "%I:%M %p %d %B %Y"
        ).replace(tzinfo=IST)
        if allowed.date().isoformat() != r["published_date"] or now < allowed:
            continue
        hit = re.search(
            r"All India Consumer Price Index \(CPI\) with base year (\d+) for the month of (\w+),? (\d+) over \w+,? \d+ is (-?[\d.]+)\s*%\s*\(Provisional\)",
            body,
        )
        if not hit:
            raise ValueError("unverified combined CPI")
        period = datetime.strptime(hit[2] + " " + hit[3], "%B %Y").date()
        end = (period.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(
            days=1
        )
        if not end < allowed.date() or (now.date() - end).days > 62:
            raise ValueError("stale CPI")
        data = {
            "url": url,
            "published_after": max(created, allowed).astimezone(IST).isoformat(),
            "period": str(end),
            "base": hit[1],
            "cpi_yoy_pct": float(hit[4]),
            "status": "provisional",
            "page": 1,
        }
        table = re.search(
            r"Rural Urban Combined Rural Urban Combined Inflation \(%\) CPI \(General\) ((?:-?[\d.]+ ){6})CFPI ((?:-?[\d.]+ ){6})Index",
            body,
        )
        if table:
            general, food = (
                [float(v) for v in group.split()] for group in table.groups()
            )
            if general[-1] != data["cpi_yoy_pct"]:
                raise ValueError("conflicting CPI")
            data.update(previous_cpi_yoy_pct=general[2], food_yoy_pct=food[-1])
        return data
    raise ValueError("no eligible MoSPI CPI release")


def rates(page, day):
    body = flatten(page)
    repo = re.search(r"Policy Repo Rate\s*:\s*([\d.]+)%", body)
    updated = re.search(r"Website last updated date: (\w+ \d+, \d{4})", body)
    if (
        not repo
        or not updated
        or not 0 <= (day - datetime.strptime(updated[1], "%b %d, %Y").date()).days <= 5
    ):
        raise ValueError("undated or stale RBI snapshot")
    out = {"url": RBI, "observed": str(day), "repo_pct": float(repo[1]), "unknown": []}
    for label, key in [
        ("CRR", "crr_pct"),
        ("SLR", "slr_pct"),
        ("Standing Deposit Facility Rate", "sdf_pct"),
    ]:
        if hit := re.search(r"\b" + label + r"\s*:\s*([\d.]+)%", body):
            out[key] = float(hit[1])
    for key, pattern in (
        ("fx", r"INR / 1 USD : ([\d.]+).{0,240}?\(As at [^)]*? of (\w+ \d+, \d{4})\)"),
        ("gsec", r"Government Securities Market (.{1,600}?)# as on (\w+ \d+, \d{4})"),
    ):
        hit = re.search(pattern, body)
        if (
            not hit
            or not 0 <= (day - datetime.strptime(hit[2], "%B %d, %Y").date()).days <= 5
        ):
            out["unknown"].append(key)
            continue
        at = str(datetime.strptime(hit[2], "%B %d, %Y").date())
        if key == "fx":
            out[key] = {"as_of": at, "inr_per_usd": float(hit[1])}
        else:
            curve = {
                label: float(y)
                for label, y in re.findall(r"([\d.]+% GS \d{4}) : ([\d.]+)%", hit[1])
            }
            if curve:
                out[key] = {"as_of": at, "yield_pct": curve}
            else:
                out["unknown"].append(key)
    return out


def decisions(archive, day, load):
    history = []
    pattern = r'Resolution of the Monetary Policy Committee \(MPC\) (\w+) \d+ to (\d+), (\d{4})[^"]{0,100}"(https://www.rbi.org.in/[Ss]cripts/BS_PressReleaseDisplay.aspx\?prid=\d+)"'
    for month, d, year, url in re.findall(pattern, archive)[:8]:
        when = datetime.strptime(f"{month} {d} {year}", "%B %d %Y").date()
        if when > day:
            continue
        try:
            body = flatten(load(url))
            hit = re.search(
                r"policy repo rate[^.]{0,135}?(?:to|at) (\d+(?:\.\d+)?) per cent",
                body,
                re.IGNORECASE,
            )
            if hit:
                history.append(
                    {"decision_date": str(when), "repo_pct": float(hit[1]), "url": url}
                )
        except (OSError, ValueError):
            continue
    if not history or (day - date.fromisoformat(history[0]["decision_date"])).days > 90:
        raise ValueError("no recent MPC resolution")
    return history


def flows(rows, day):
    values = {}
    for row in rows:
        if datetime.strptime(row["date"], "%d-%b-%Y").date() != day:
            raise ValueError(
                "NSE flow date " + row["date"] + " is not the requested session"
            )
        category = row["category"]
        buy, sell, net = (float(row[k]) for k in ("buyValue", "sellValue", "netValue"))
        if (
            category in values
            or not all(map(math.isfinite, (buy, sell, net)))
            or min(buy, sell) < 0
            or abs(buy - sell - net) > 0.021
        ):
            raise ValueError("inconsistent NSE flow data")
        values[category] = net
    if set(values) != {"FII/FPI", "DII"}:
        raise ValueError("incomplete NSE flows")
    return {"date": str(day), "url": FLOW, "provisional_cash_net_inr_crore": values}


def weekly(page, day):
    """Weekly RBI NSDP table: omit prior-year comparator, check exact week spacing."""
    body = flatten(page)
    title = re.search(
        r"Date : (\w+ \d+, \d{4}) Cash Reserve Ratio and Interest Rates", body
    )
    header = re.search(
        r"Item/Week Ended [\d ]+((?:[A-Za-z]+\.? \d+ ){6})1 2 3 4 5 6 Ratios", body
    )
    if not title or not header:
        raise ValueError("unrecognised weekly RBI layout")
    release = datetime.strptime(title[1], "%b %d, %Y").date()
    if not 0 <= (day - release).days <= 14:
        raise ValueError("stale or future RBI release")
    dates = []
    for month, d in re.findall(r"([A-Za-z]+)\.? (\d+)", header[1])[1:]:
        stamp = date(release.year, datetime.strptime(month[:3], "%b").month, int(d))
        if stamp > release:
            stamp = stamp.replace(year=release.year - 1)
        if dates and (stamp - dates[-1]).days != 7:
            raise ValueError("weekly series gap")
        dates.append(stamp)
    if (release - dates[-1]).days > 14:
        raise ValueError("stale rate observations")
    out = {
        "url": WEEKLY,
        "published": str(release),
        "weeks_ended": [str(d) for d in dates],
    }
    for k, label in (
        ("repo_pct", "Policy Repo Rate"),
        ("par_yield_10y_pct", "10-Year G-Sec Par Yield (FBIL)"),
    ):
        hit = re.search(re.escape(label) + r" ((?:\d+\.\d+ ){6})", body + " ")
        if not hit:
            raise ValueError("incomplete " + label)
        out[k] = [float(n) for n in hit[1].split()[1:]]
    return out


def nsdl_equity(text, day):
    """Parse only the equity rows of the Firecrawl markdown handoff."""
    stamp = day.strftime("%d-%b-%Y")
    if (
        "Daily Trends in FPI Investments on " + stamp not in text
        or "Net Investment (Rs. Crore)" not in text
    ):
        raise ValueError("missing or stale NSDL table")
    rows = [
        [v.strip() for v in line.strip().strip("|").split("|")]
        for line in text.splitlines()
        if "|" in line
    ]
    (i,) = [
        i for i, r in enumerate(rows) if r[:3] == [stamp, "Equity", "Stock Exchange"]
    ]

    def amount(v):
        x = v.replace(",", "")
        return -float(x[1:-1]) if x.startswith("(") and x.endswith(")") else float(x)

    result = {}
    for offset, label in enumerate(
        ("Stock Exchange", "Primary market & others", "Sub-total")
    ):
        row = rows[i + offset][2 if offset == 0 else 0 :]
        buy, sell, net = map(amount, row[1:4])
        if (
            row[0] != label
            or not all(map(math.isfinite, (buy, sell, net)))
            or min(buy, sell) < 0
            or abs(buy - sell - net) > 0.021
        ):
            raise ValueError("inconsistent NSDL equity row")
        result[label] = net
    if (
        abs(
            result["Stock Exchange"]
            + result["Primary market & others"]
            - result["Sub-total"]
        )
        > 0.021
    ):
        raise ValueError("NSDL subtotal mismatch")
    return {
        "url": NSDL,
        "report_date": str(day),
        "equity_net_inr_crore": result,
        "basis": "Custodian reports may cover earlier trading days. Never combine with provisional exchange flows.",
    }


def index_url(day):
    return f"https://nsearchives.nseindia.com/content/indices/ind_close_all_{day:%d%m%Y}.csv"


def indices(raw, day):
    prices = {}
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        key = row["Index Name"].strip()
        if key not in {
            *SECTORS.values(),
            "Nifty 50",
            "Nifty 500",
            "India VIX",
            "Nifty 10 yr Benchmark G-Sec",
        }:
            continue
        value = float(row["Closing Index Value"])
        if (
            key in prices
            or not math.isfinite(value)
            or value <= 0
            or row["Index Date"] != day.strftime("%d-%m-%Y")
        ):
            raise ValueError("invalid index close")
        prices[key] = value
    if "Nifty 50" not in prices:
        raise ValueError("missing benchmark")
    return prices


def breadth(payload, day):
    stamp = datetime.strptime(payload["timestamp"], "%d-%b-%Y %H:%M")
    if stamp.date() != day:
        raise ValueError("stale NSE breadth")
    out = {"url": BREADTH, "at_ist": stamp.isoformat()}
    for name, count in (("NIFTY 50", 50), ("NIFTY 500", 500)):
        (row,) = [r for r in payload["data"] if r["index"] == name]
        stats = {k: int(row[k]) for k in ("advances", "declines", "unchanged")}
        if min(stats.values()) < 0 or sum(stats.values()) != count:
            raise ValueError("incomplete index breadth")
        out[name] = stats
    return out


def rotation(series, sessions):
    out = {}
    for window in (5, 20, 60):
        if len(sessions) <= window:
            continue
        start, end = sessions[-1 - window], sessions[-1]
        changes = {
            k: round((v[end] / v[start] - 1) * 100, 3)
            for k, v in series.items()
            if start in v and end in v
        }
        if "Nifty 50" not in changes:
            continue
        excess = {
            k: round(v - changes["Nifty 50"], 3)
            for k, v in changes.items()
            if k in SECTORS.values()
        }
        out[str(window)] = {
            "from": start,
            "to": end,
            "nifty50_pct": changes["Nifty 50"],
            "sector_excess_pp": dict(
                sorted(excess.items(), key=lambda x: x[1], reverse=True)
            ),
            "gsec_index_return_pct": changes.get("Nifty 10 yr Benchmark G-Sec"),
        }
    return out
