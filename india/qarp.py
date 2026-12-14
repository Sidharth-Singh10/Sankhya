"""Quality at a reasonable price. Pure shadow research, rates in decimals."""

from datetime import date, datetime
from math import isfinite
from statistics import median
from urllib.parse import urlsplit

from . import actions, financials

VERSION = "qarp-shadow-1"
METHODS = {
    "Banking": ("justified_pb",),
    "Healthcare": ("ev_ebitda", "capacity", "fcf"),
    "Defence": ("fcf",),
    "Beverages": ("fcf",),
    "Cement": ("capacity", "ev_ebitda"),
    "Metals": ("ev_ebitda", "segments"),
    "Oil & Gas": ("fcf", "ev_ebitda"),
    "Power": ("dividend", "fcf"),
    "Automotive / EV": ("segments", "ev_ebitda"),
    "Telecom": ("ev_ebitda", "fcf"),
}
WEIGHTS = {
    "moat": 20,
    "growth": 20,
    "returns": 15,
    "balance": 15,
    "cash": 10,
    "management": 10,
    "predictability": 10,
}
CASES = ("bear", "base", "bull")


def number(x):
    return type(x) in (float, int) and isfinite(x)


def positive(x):
    return number(x) and x > 0


def cited(item, sources, day):
    if not isinstance(item, dict) or not isinstance(item.get("ref"), str):
        return False
    # A model may cite several filings. Every key must independently qualify.
    keys = [key.strip() for key in item["ref"].split(",")]
    return all(key and _valid_source(sources.get(key), day) for key in keys) and bool(
        isinstance(item.get("why"), str) and item["why"].strip()
    )


def _valid_source(ref, day):
    try:
        url = urlsplit(ref["url"])
        return bool(
            url.scheme == "https"
            and url.hostname
            and 0
            <= (date.fromisoformat(day) - date.fromisoformat(ref["date"])).days
            <= 150
        )
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def quality(items, sources, day):
    """Missing factors remain unknown; never redistribute their weights."""
    valid = {}
    for k in WEIGHTS:
        item = items.get(k)
        if (
            cited(item, sources, day)
            and type(item.get("score")) is int
            and 0 <= item["score"] <= 5
        ):
            valid[k] = {key: item[key] for key in ("score", "why", "ref")}
    low = sum(WEIGHTS[k] * v["score"] / 5 for k, v in valid.items())
    missing = sorted(WEIGHTS.keys() - valid.keys())
    return {
        "factors": valid,
        "missing": missing,
        "range": [low, low + sum(WEIGHTS[k] for k in missing)],
        "score": None if missing else low,
        "status": "analyst judgement, unverified",
    }


def trends(symbol, records, when, events, scope="Consolidated"):
    """Same-quarter comparisons only. No inference about recurring earnings."""
    rows = financials.asof(records, when, scope)
    if not rows or events is None:
        return {"gap": "missing disclosures or actions"}
    latest = rows[0]
    stamp = date.fromisoformat(latest["period"])
    if not 0 <= (when.date() - stamp).days <= 150:
        return {"gap": "invalid filing age"}
    previous = next(
        (r for r in rows if r["period"] == f"{stamp.year - 1}{latest['period'][4:]}"),
        None,
    )
    if (
        not previous
        or previous["isin"] != latest["isin"]
        or not all(
            r.get("symbol") == symbol and r.get("sha256") for r in (latest, previous)
        )
    ):
        return {"gap": "no comparable prior issuer quarter"}
    if any(a.get("symbol") != symbol for a in events):
        return {"gap": "issuer mismatch"}
    try:
        (new, old), adjustments = actions.on_basis(
            [latest, previous], events, when.date()
        )
    except ValueError as exc:
        return {"gap": str(exc)}
    out = {
        "scope": scope,
        "adjustments": adjustments,
        "periods": [
            {k: r[k] for k in ("period", "published", "url", "sha256")}
            for r in (latest, previous)
        ],
        "changes": {},
    }
    for k in ("eps", "profit", "revenue", "cet1_pct", "gnpa_pct", "nnpa_pct"):
        if not number(new.get(k)) or not number(old.get(k)):
            continue
        change = {"current": new[k], "prior": old[k]}
        if k.endswith("_pct"):
            change["percentage_points"] = new[k] - old[k]
        elif old[k] > 0:
            change["growth"] = new[k] / old[k] - 1
        out["changes"][k] = change
    return out


def history(points, day, bank=False):
    """One observation per month; compare only against earlier months."""
    rows = {}
    key = "approx_pb" if bank else "pe"
    for p in points:
        if (
            p.get("excluded")
            or not positive(p.get(key))
            or not positive(p.get("close"))
        ):
            continue
        at = datetime.fromisoformat(p["as_of"])
        if not at.tzinfo or str(at.date()) > day or not p.get("filings"):
            continue
        if any(
            not f.get("sha256") or datetime.fromisoformat(f["published"]) > at
            for f in p["filings"]
        ):
            continue
        row = {
            "day": str(at.date()),
            "multiple": p[key],
            "close": p["close"],
            "basis": p["close"] / p[key] if bank else p["four_quarter_diluted_eps"],
            "filings": [f["sha256"] for f in p["filings"]],
            "source": p["price_source"],
        }
        if (
            not positive(row["basis"])
            or abs(row["close"] / row["basis"] - p[key]) > 0.002
        ):
            continue
        if row["day"] >= rows.get(row["day"][:7], {}).get("day", ""):
            rows[row["day"][:7]] = row
    data = [rows[k] for k in sorted(rows)]
    prior = [r["multiple"] for r in data if r["day"][:7] < day[:7]]
    out = {
        "basis": "approximate P/B" if bank else "trailing diluted P/E",
        "observations": data,
        "prior_months": len(prior),
        "long_history": len(prior) >= 36,
    }
    if len(prior) >= 3:
        out["prior_low_median_high"] = [min(prior), median(prior), max(prior)]
        if data[-1]["day"] == day:
            out["basis_change_since_first"] = data[-1]["basis"] / data[0]["basis"] - 1
            out["fraction_prior_lower"] = sum(
                x < data[-1]["multiple"] for x in prior
            ) / len(prior)
    return out


def cross_check(method, **x):
    """Independent sensitivities. All monetary inputs must share units and scope."""

    def pos(k):
        if not positive(x[k]):
            raise ValueError(k)
        return x[k]

    if method in ("justified_pb", "dividend", "fcf"):
        rate = pos("rate")
        g = x["perpetual_growth"]
        if not number(g) or not -1 < g < rate:
            raise ValueError("unsustainable perpetual growth")
        if method == "justified_pb":
            roe = pos("roe")
            if roe <= g:
                raise ValueError("unsustainable retention")
            return pos("book") * (roe - g) / (rate - g)
        if method == "dividend":
            return pos("next_dividend") / (rate - g)
        flows = x["fcf_per_share"]
        if len(flows) != 5 or not all(map(number, flows)) or flows[-1] <= 0:
            raise ValueError(
                "need five FCFE observations and positive terminal cash flow"
            )
        return (
            sum(v / (1 + rate) ** i for i, v in enumerate(flows, 1))
            + flows[-1] * (1 + g) / (rate - g) / (1 + rate) ** 5
        )
    if method == "ev_ebitda":
        ev = pos("normalised_ebitda") * pos("ev_multiple")
    elif method == "capacity":
        ev = pos("capacity") * pos("ev_per_unit")
    elif method == "segments":
        if not x["segment_ev"] or not all(map(number, x["segment_ev"])):
            raise ValueError("invalid segment values")
        ev = sum(x["segment_ev"])
    else:
        raise ValueError("unsupported valuation")
    if not number(x["net_claims"]):
        raise ValueError("net claims required")
    return (ev - x["net_claims"]) / pos("shares")


def sector_checks(sector, checks, sources, day):
    """Require a separately sourced, scope-aligned cross-check for the sector."""
    results = {}
    for method in METHODS.get(sector, ()):
        record = checks.get(method)
        if (
            not cited(record, sources, day)
            or record.get("scope") != "consolidated"
            or record.get("currency") != "INR"
        ):
            results[method] = {"missing": "dated consolidated INR inputs required"}
            continue
        try:
            results[method] = {
                "per_share": cross_check(method, **record["inputs"]),
                "evidence": record,
            }
        except (ValueError, TypeError, KeyError, OverflowError) as error:
            results[method] = {"missing": str(error)}
    return results


def reasonable_range(model):
    """Prices at the return hurdle, not technical levels or price targets."""
    return {
        k: min(r["present_value"], r["wealth"] / (1 + model["hurdle"]) ** 5)
        for k, r in model["cases"].items()
    }


def preview(symbol, model, quality_result, label, technical):
    """Plain-text preview only. Delivery is intentionally outside this module."""
    score = quality_result.get("score")
    text = f"SHADOW · {symbol} · {label} · technical: {technical}"
    if model:
        rates = " / ".join(f"{model['cases'][k]['cagr']:.1%}" for k in CASES)
        text += f"\n5y bear / base / bull: {rates} · {model['band']} · hurdle {model['hurdle']:.1%}"
    if quality_result:
        text += "\nProvisional quality: " + (
            f"{score:g}/100" if score is not None else "incomplete"
        )
    return text


def project(price, basis, case, hurdle, bank=False):
    """Five-year cash wealth with dividends held as cash; no taxes or fees."""
    g, m, p = (case.get(k) for k in ("growth", "multiple", "payout"))
    if (
        not all(map(positive, (price, basis, m, hurdle)))
        or not number(g)
        or not -0.95 < g <= 1
        or not number(p)
        or not 0 <= p <= 1
    ):
        raise ValueError(
            "invalid growth, price, hurdle, multiple, payout or earnings basis"
        )
    roe = case.get("roe")
    if bank and (not positive(roe) or roe > 1):
        raise ValueError("bank ROE required")

    def paths(rate):
        units = [basis * (1 + rate) ** n for n in range(6)]
        earnings = [v * roe for v in units[:-1]] if bank else units[1:]
        dividends = [v * p for v in earnings]
        terminal = units[-1] * m
        return terminal, dividends, earnings, units[-1]

    def value(rate):
        terminal, divs, _, _ = paths(rate)
        return terminal / (1 + hurdle) ** 5 + sum(
            d / (1 + hurdle) ** i for i, d in enumerate(divs, 1)
        )

    lo, hi = -0.95, 1.0
    implied = None
    if value(lo) <= price <= value(hi):
        for _ in range(60):
            mid = (lo + hi) / 2
            if value(mid) < price:
                lo = mid
            else:
                hi = mid
        implied = hi
    terminal, divs, earnings, end = paths(g)
    wealth = terminal + sum(divs)
    return {
        "terminal_basis": end,
        "terminal_price": terminal,
        "earnings": earnings,
        "dividends": divs,
        "wealth": wealth,
        "cagr": (wealth / price) ** 0.2 - 1,
        "total_return": wealth / price - 1,
        "present_value": value(g),
        "implied_growth": implied,
        "retained_roe_growth": roe * (1 - p) if bank else None,
        "bank_growth_gap": g - roe * (1 - p) if bank else None,
    }


def band(rate, hurdle):
    for spread, label in (
        (0.08, "Highly attractive"),
        (0.03, "Attractive"),
        (0, "Reasonable"),
        (-0.04, "Expensive"),
    ):
        if rate + 1e-12 >= hurdle + spread:
            return label
    return "Excessive"


def sensitivities(price, basis, terminal_multiple, hurdle, *, bank=False):
    """Zero-distribution stress grid. Not estimates of growth or intrinsic value."""
    return [
        {
            "growth": growth,
            "multiple": terminal_multiple * factor,
            **project(
                price,
                basis,
                {
                    "growth": growth,
                    "multiple": terminal_multiple * factor,
                    "payout": 0,
                    "roe": growth,
                },
                hurdle,
                bank,
            ),
        }
        for growth in (0.05, 0.10, 0.15, 0.20)
        for factor in (0.8, 1, 1.2)
    ]


def fund(day, tracking, matched, underlying):
    """Report fund implementation separately from underlying investment merit."""
    result = {"underlying": underlying, "unknown": []}
    for key, limit in (("tracking_error_pct", 7), ("tracking_difference_1y_pct", 45)):
        item = tracking.get(key) or {}
        if (
            tracking.get("sha256")
            and number(item.get("value"))
            and item.get("as_of")
            and 0
            <= (date.fromisoformat(day) - date.fromisoformat(item["as_of"])).days
            <= limit
        ):
            result[key] = item
        else:
            result["unknown"].append(key)
    if (
        matched.get("date")
        and 0
        <= (date.fromisoformat(day) - date.fromisoformat(matched["date"])).days
        <= 5
        and positive(matched.get("close"))
        and positive(matched.get("nav"))
    ):
        result["historical_premium"] = matched["close"] / matched["nav"] - 1
        result["matched_date"] = matched["date"]
    else:
        result["unknown"].append("matched_nav")
    result["tracking_source"] = tracking.get("url")
    return result


def scenarios(
    price,
    basis,
    cases,
    sources,
    day,
    score,
    yield_rate,
    *,
    bank=False,
    cyclical=False,
    uncertain=False,
):
    if not positive(yield_rate) or yield_rate > 0.25:
        raise ValueError("fresh sovereign yield required")
    if not isinstance(cases, dict) or not all(
        cited(cases.get(k), sources, day) for k in CASES
    ):
        raise ValueError("three cited cases required")
    risk = (0.02 if cyclical else 0) + (0.02 if uncertain or score is None else 0)
    quality_spread = (
        0.04
        if score is not None and score >= 80
        else 0.055
        if score is not None and score >= 65
        else 0.07
    )
    hurdle = max(0.12, yield_rate + quality_spread + risk)
    results = {k: project(price, basis, cases[k], hurdle, bank) for k in CASES}
    if (
        not results["bear"]["wealth"]
        < results["base"]["wealth"]
        < results["bull"]["wealth"]
    ):
        raise ValueError("cases not ordered by shareholder outcome")
    base = results["base"]
    return {
        "hurdle": hurdle,
        "cases": results,
        "inputs": cases,
        "band": band(base["cagr"], hurdle),
        "bear_loss": results["bear"]["total_return"] < 0,
        "bank_inconsistent": bank
        and any(abs(r["bank_growth_gap"]) > 0.02 for r in results.values()),
        "base_margin": 1 - price / base["present_value"],
    }


def decision(model, score, *, blocked, technical, reviewed, valuation_hold=False):
    """Only shadow labels. `technical` must come from the verified rule engine."""
    if blocked:
        return "Risk hold"
    if not model or score is None:
        return "Evidence incomplete"
    if model["bank_inconsistent"]:
        return "Review bank capital assumptions"
    if model["band"] == "Excessive":
        return "Valuation hold"
    if model["band"] == "Expensive" or valuation_hold:
        return "Valuation warning"
    if score < 80 or model["bear_loss"] or model["base_margin"] < 0:
        return "Investigate downside and quality"
    if not reviewed:
        return "Verify assumptions"
    if technical != "confirmed":
        return "Await confirmation"
    return "Entry consideration"


def replay(series, breaks=(), horizon=1):
    """Expanding-window monthly multiple persistence benchmark, not a strategy return."""
    if type(horizon) is not int or horizon < 1:
        raise ValueError("positive month horizon required")

    def month(row):
        d = date.fromisoformat(row["day"])
        return d.year * 12 + d.month

    rows = sorted(series, key=month)
    if len({month(r) for r in rows}) != len(rows):
        raise ValueError("duplicate month")
    outcomes = []
    for i, start in enumerate(rows):
        if i < 2 or i + horizon >= len(rows):
            continue
        end = rows[i + horizon]
        if month(end) - month(start) != horizon or any(
            start["day"] < d <= end["day"] for d in breaks
        ):
            continue
        predicted = median(r["multiple"] for r in rows[:i]) * start["basis"]
        outcomes.append(
            {
                "start": start["day"],
                "end": end["day"],
                "forecast": predicted,
                "price_return": end["close"] / start["close"] - 1,
                "error": predicted / end["close"] - 1,
            }
        )
    return outcomes


def calibration(forecasts, actuals, breaks=()):
    """Score only matured five-year forecasts against supplied total cash wealth."""
    errors = []
    for r in forecasts:
        day = date.fromisoformat(r["day"])
        final = actuals.get(r["day"])
        if (
            not final
            or not positive(final.get("wealth"))
            or not positive(r.get("price"))
        ):
            continue
        end = date.fromisoformat(final["day"])
        if not 1825 <= (end - day).days <= 1832 or any(
            r["day"] < d <= final["day"] for d in breaks
        ):
            continue
        realised = (final["wealth"] / r["price"]) ** 0.2 - 1
        cases = r["model"]["cases"]
        errors.append(
            (
                cases["base"]["cagr"] - realised,
                cases["bear"]["cagr"] <= realised <= cases["bull"]["cagr"],
            )
        )
    return {
        "mature": len(errors),
        "median_bias": median(e for e, _ in errors) if errors else None,
        "coverage": sum(hit for _, hit in errors) / len(errors) if errors else None,
    }
