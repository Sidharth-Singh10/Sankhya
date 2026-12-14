"""Historical exposure diagnostics for an existing long-only portfolio."""

import math
import statistics as stats
from collections import defaultdict
from itertools import pairwise

# Qualitative research prompts. A shared driver need not have the same sign.
DRIVERS = {
    "credit conditions": {"Banking", "Automotive / EV", "Cement", "Telecom", "Power"},
    "construction and infrastructure demand": {"Cement", "Metals", "Power"},
    "energy and fuel costs": {"Cement", "Metals", "Oil & Gas", "Automotive / EV"},
    "public capital spending": {"Defence", "Power", "Cement", "Metals"},
    "household discretionary demand": {"Automotive / EV", "Beverages"},
    "real yields": {"Gold", "Banking"},
}


def returns(prices, sessions):
    """Exact common sessions only: do not bridge missing prices or forward-fill."""
    values = [prices.get(d) for d in sessions]
    if not all(v is not None and math.isfinite(v) and v > 0 for v in values):
        return None
    return [b / a - 1 for a, b in pairwise(values)]


def correlation(x, y):
    if not stats.variance(x) or not stats.variance(y):
        return None
    return round(stats.correlation(x, y), 4)


def beta(x, y):
    variance = stats.variance(y)
    return stats.covariance(x, y) / variance if variance else None


def performance(changes):
    wealth = peak = 1
    worst = 0
    for r in changes:
        wealth *= 1 + r
        peak = max(peak, wealth)
        worst = min(worst, wealth / peak - 1)
    return {
        "return_pct": round((wealth - 1) * 100, 3),
        "max_drawdown_pct": round(worst * 100, 3),
        "annualised_volatility_pct": round(
            stats.stdev(changes) * math.sqrt(252) * 100, 3
        ),
    }


def exposure(snapshot, closes):
    """Value all holdings or none. Never redistribute a missing holding."""
    positions = {}
    by_sector = defaultdict(float)
    for symbol, h in snapshot["holdings"].items():
        qty, avg, price = h["quantity"], h["average"], closes.get(symbol)
        if (
            not all(v is not None and math.isfinite(v) for v in (qty, avg, price))
            or qty <= 0
            or price <= 0
            or avg < 0
        ):
            raise ValueError(f"unverified position or close: {symbol}")
        value = price * qty
        by_sector[h["sector"]] += value
        positions[symbol] = {
            "sector": h["sector"],
            "quantity": qty,
            "average": avg,
            "close": price,
            "value_inr": value,
            "unrealised_inr": round(qty * (price - avg), 2) if avg else None,
        }
    total = sum(by_sector.values())
    if not total or not math.isfinite(total):
        raise ValueError("invalid portfolio")
    weights = {s: h["value_inr"] / total for s, h in positions.items()}
    for s, h in positions.items():
        h["value_inr"] = round(h["value_inr"], 2)
        h["share_pct"] = round(100 * weights[s], 3)
    return weights, {
        "snapshot": snapshot["as_of"],
        "market_value_inr": round(total, 2),
        "positions": positions,
        "sector_pct": {s: round(v / total * 100, 3) for s, v in by_sector.items()},
        "effective_positions": round(1 / sum(w * w for w in weights.values()), 2),
    }


def analyse(snapshot, universe, closes, prices, indices, sessions):
    """universe maps held and prospective symbols to (sector, benchmark name)."""
    if len(sessions) < 21 or sorted(set(sessions)) != sessions:
        raise ValueError("ordered exchange sessions required")
    weights, book = exposure(snapshot, closes)
    if not weights.keys() <= universe.keys():
        raise ValueError("incomplete universe")
    if any(universe[s][0] != p["sector"] for s, p in book["positions"].items()):
        raise ValueError("sector mapping mismatch")
    book.update(
        through=sessions[-1],
        windows={},
        sector_stress_inr={
            sector: round(
                -0.1
                * sum(
                    h["value_inr"]
                    for h in book["positions"].values()
                    if h["sector"] == sector
                ),
                2,
            )
            for sector in book["sector_pct"]
        },
    )
    book["method"] = (
        "Current close exposures held constant over aligned daily returns, not realised performance. Stress: each sector separately -10%, others flat. Market shock: Nifty 50 -5% times historical beta. Scenarios are not forecasts."
    )
    instruments = {}
    for symbol, (sector, benchmark) in universe.items():
        instruments[symbol] = {
            "held": symbol in weights,
            "sector": sector,
            "benchmark": benchmark,
            "existing_sector_pct": book["sector_pct"].get(sector, 0),
            "same_sector_holdings": [
                s
                for s, p in book["positions"].items()
                if p["sector"] == sector and s != symbol
            ],
            "shared_driver_leads_not_directional": {
                driver: peers
                for driver, sectors in DRIVERS.items()
                if sector in sectors
                and (
                    peers := [
                        s
                        for s, p in book["positions"].items()
                        if s != symbol and p["sector"] in sectors
                    ]
                )
            },
            "windows": {},
        }
    for count in (20, 60):
        key = str(count)
        dates = sessions[-count - 1 :]
        if len(dates) != count + 1:
            continue
        market = returns(indices.get("Nifty 50", {}), dates)
        changes = {s: returns(prices.get(s, {}), dates) for s in universe}
        missing = [s for s in weights if changes[s] is None]
        aggregate = {
            "from": dates[0],
            "observations": count,
            "missing_holdings": missing,
        }
        book["windows"][key] = aggregate
        basket = None
        if not missing:
            basket = [
                sum(weights[s] * changes[s][i] for s in weights) for i in range(count)
            ]
            worst = min(range(count), key=basket.__getitem__)
            market_beta = beta(basket, market) if market else None
            aggregate.update(
                performance(basket),
                worst_session=dates[worst + 1],
                worst_return_pct=round(100 * basket[worst], 3),
                nifty_beta=round(market_beta, 4) if market_beta is not None else None,
                market_shock_inr=round(
                    -0.05 * market_beta * book["market_value_inr"], 2
                )
                if market_beta is not None
                else None,
            )
        for s, change in changes.items():
            rec = instruments[s]["windows"]
            if change is None:
                rec[key] = {"unknown": "insufficient aligned history"}
                continue
            result = rec[key] = performance(change)
            b = beta(change, market) if market else None
            result["nifty_beta"] = round(b, 4) if b is not None else None
            bench = returns(indices.get(universe[s][1], {}), dates)
            if bench:
                result["sector_excess_pp"] = round(
                    result["return_pct"] - performance(bench)["return_pct"], 3
                )
                result["sector_correlation"] = correlation(change, bench)
            peers = {
                k: correlation(change, changes[k])
                for k in weights
                if k != s and changes[k]
            }
            result["held_correlations"] = dict(
                sorted(peers.items(), key=lambda x: abs(x[1] or 0), reverse=True)
            )
            if basket and stats.variance(basket):
                result["basket_correlation"] = correlation(change, basket)
                if s in weights:
                    result["variance_contribution_pct"] = round(
                        100 * weights[s] * beta(change, basket), 4
                    )
    return {"portfolio": book, "instruments": instruments}
