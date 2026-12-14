"""Independent checks for QARP scores and year-five assumptions, not trade signals."""

from datetime import datetime
from statistics import median

from . import qarp as q

VERSION = "peer-review-2"


def metrics(report, day, bank):
    """Same close, same accounting window. Ratios here never use market price."""
    row = report["monthly_close_valuations"][-1]
    latest = report["latest"]["Consolidated"]
    at = datetime.fromisoformat(row["as_of"])
    if (
        str(at.date()) != day
        or not at.tzinfo
        or len(row["periods"]) != 4
        or row["periods"][0] != latest["period"]
        or len(row["filings"]) != 4
        or row["filings"][0]["sha256"] != latest["sha256"]
        or not q.history([row], day, bank)["observations"]
    ):
        raise ValueError("unmatched point-in-time financials")
    values = {}
    m = latest["metrics"]
    equity = m.get("parent_equity")
    if (
        equity is None
        and q.number(m.get("share_capital"))
        and q.number(m.get("reserves"))
    ):
        equity = m["share_capital"] + m["reserves"]
    shares = m.get("implied_shares")
    eps = row.get("four_quarter_diluted_eps")
    if all(map(q.positive, (eps, equity, shares))) and not row.get("adjustments"):
        values["earnings_on_closing_book"] = eps * shares / equity
    if bank:
        solo = report["latest"].get("Standalone") or {}
        if (
            solo.get("period") == latest["period"]
            and solo.get("isin") == latest["isin"]
            and solo.get("sha256")
            and datetime.fromisoformat(solo["published"]) <= at
        ):
            for key in ("cet1_pct", "gnpa_pct"):
                if q.number(solo["metrics"].get(key)):
                    values[key] = solo["metrics"][key]
    else:
        if q.positive(equity) and q.number(m.get("borrowings")):
            values["debt_to_book"] = m["borrowings"] / equity
        flow = report.get("operating_cashflow_ttm") or {}
        if (
            "earnings_on_closing_book" in values
            and flow.get("end") == latest["period"]
            and q.number(flow.get("value_inr"))
            and flow.get("sources")
            and all(
                datetime.fromisoformat(s["published"]) <= at for s in flow["sources"]
            )
        ):
            values["cash_to_implied_earnings"] = flow["value_inr"] / (eps * shares)
    return values


def score_check(quality, own, peers, bank):
    """Shrink peer-rank evidence toward the analyst rating, capped at one notch."""
    mapping = {
        "returns": ("earnings_on_closing_book", 1),
        "balance": ("cet1_pct", 1) if bank else ("debt_to_book", -1),
        "cash": ("gnpa_pct", -1) if bank else ("cash_to_implied_earnings", 1),
    }
    details = {}
    delta = 0
    for factor, (key, sign) in mapping.items():
        original = quality["factors"].get(factor)
        values = [p[key] for p in peers.values() if q.number(p.get(key))]
        x = own.get(key)
        row = {"metric": key, "count": len(values), "value": x}
        details[factor] = row
        if len(values) < 3 or not q.number(x) or not original:
            row["gap"] = "insufficient matched observations"
            continue
        rank = sum(0.5 if x == v else int(sign * x > sign * v) for v in values) / len(
            values
        )
        old = original["score"]
        shift = (1 + 4 * rank - old) * len(values) / (len(values) + 5)
        adjustment = max(-1, min(1, shift))
        delta += adjustment * q.WEIGHTS[factor] / 5
        row.update(
            median=median(values), rank=rank, original=old, challenger=old + adjustment
        )
    prior = quality["score"]
    return {
        "original": prior,
        "challenger": prior + delta
        if prior is not None and any("rank" in row for row in details.values())
        else None,
        "checks": details,
    }


def required_multiple(price, base, rate):
    """Terminal multiple to meet both discounted-value and cash-held return tests."""
    if (
        not all(map(q.positive, (price, base["terminal_basis"], rate)))
        or len(base["dividends"]) != 5
    ):
        raise ValueError("invalid five-year path")
    if not all(q.number(v) and v >= 0 for v in base["dividends"]):
        raise ValueError("invalid dividends")
    return (
        max(0, price * (1 + rate) ** 5 - sum(base["dividends"]))
        / base["terminal_basis"]
    )


def challenger_hurdle(score, yield_rate, *, cyclical, uncertain):
    """Interpolate spread assumptions instead of cliffs at 65 and 80 points."""
    if not number_score(score) or not q.positive(yield_rate) or yield_rate > 0.25:
        raise ValueError("invalid score or sovereign rate")
    spread = max(0.04, min(0.07, 0.12 - 0.001 * score))
    return max(
        0.12,
        yield_rate + spread + (0.02 if cyclical else 0) + (0.02 if uncertain else 0),
    )


def number_score(score):
    return q.number(score) and 0 <= score <= 100


def franchise_multiple(case, rate, steady, years, bank):
    """Year-five value per unit of earnings or book, assuming retained profits fund growth."""
    roe = case.get("roe")
    growth = case["growth"]
    if not (
        q.positive(roe)
        and 0 <= steady < min(rate, roe)
        and 0 <= growth <= roe
        and type(years) is int
        and 0 <= years <= 30
    ):
        raise ValueError("unsupported reinvestment or terminal growth")
    # At maturity, payout = 1 - g/ROE. For banks ROE is earned on opening book.
    terminal = (roe - steady) / (rate - steady)
    if not bank:
        terminal *= (1 + steady) / roe
    payout = roe - growth if bank else (1 + growth) * (1 - growth / roe)
    for _ in range(years):
        terminal = (payout + (1 + growth) * terminal) / (1 + rate)
    return terminal


def bridge(price, model, bank, peer_multiple=None):
    """Keep projected five-year earnings and distributions fixed across comparisons."""
    base = model["cases"]["base"]
    inputs = model["inputs"]["base"]
    rate = model["hurdle"]
    required = required_multiple(price, base, rate)
    out = {
        "required": required,
        "required_at_12pct": required_multiple(price, base, 0.12),
        "assumed": inputs["multiple"],
        "required_premium_to_peers": required / peer_multiple - 1
        if q.positive(peer_multiple)
        else None,
        "reinvestment_tests": [],
    }
    if not q.positive(inputs.get("roe")):
        out["gap"] = "missing return assumption"
        return out
    out["funding_gap"] = inputs["growth"] - inputs["roe"] * (1 - inputs["payout"])
    for steady in (0.03, 0.05, 0.07):
        for years in (0, 5, 10):
            try:
                multiple = franchise_multiple(inputs, rate, steady, years, bank)
            except ValueError:
                continue
            out["reinvestment_tests"].append(
                {
                    "steady_growth": steady,
                    "extra_years": years,
                    "multiple": multiple,
                    "covers_hurdle": multiple >= required,
                }
            )
    if not out["reinvestment_tests"]:
        out["gap"] = "growth path not supported by assumed returns"
    return out


def compare_monthly(history, peers, *, horizon=1, breaks=()):
    """Paired short-horizon diagnostic. Never use current peer multiples in past months."""
    outcomes = []
    obs = {r["day"]: r for r in history}
    for row in q.replay(history, breaks, horizon):
        start, end = row["start"], row["end"]
        values = {
            symbol: p[start]["multiple"]
            for symbol, p in peers.items()
            if start in p
            and p[start]["periods"] == obs[start]["periods"]
            and q.positive(p[start]["multiple"])
        }
        if len(values) < 3:
            continue
        realised = obs[end]["close"]
        outcomes.append(
            {
                "start": start,
                "end": end,
                "peer_count": len(values),
                "peer_symbols": sorted(values),
                "horizon_months": horizon,
                "own_history": row["error"],
                "same_day_peers": median(values.values())
                * obs[start]["basis"]
                / realised
                - 1,
                "unchanged_price": obs[start]["close"] / realised - 1,
            }
        )
    return outcomes


def paired_errors(by_issuer):
    """Keep the earliest non-overlapping windows per issuer as a separate diagnostic."""
    methods = ("own_history", "same_day_peers", "unchanged_price")
    all_rows = []
    disjoint = []
    for observations in by_issuer.values():
        last_end = None
        seen = set()
        for row in sorted(observations, key=lambda item: item["start"]):
            if (
                row["start"] >= row["end"]
                or row["start"] in seen
                or not all(q.number(row[method]) for method in methods)
            ):
                raise ValueError("invalid window")
            seen.add(row["start"])
            all_rows.append(row)
            if not last_end or row["start"] >= last_end:
                disjoint.append(row)
                last_end = row["end"]
    if len({r["horizon_months"] for r in all_rows}) > 1:
        raise ValueError("mixed forecast horizons")

    def summary(rows):
        return {
            "count": len(rows),
            "median_absolute_error": {
                method: median(abs(row[method]) for row in rows) if rows else None
                for method in methods
            },
        }

    return {
        **summary(all_rows),
        "non_overlapping_by_issuer": summary(disjoint),
        "issuers": sum(bool(rows) for rows in by_issuer.values()),
        "distinct_starts": len({row["start"] for row in all_rows}),
    }
