"""Join native archive research, Indian financial checks and pullback monitoring."""

import hashlib
import json
import math
from copy import deepcopy
from datetime import date

from . import actions, monitor, native, ownership, qarp
from . import committee as c
from .committee_archive import freeze


def verify_financials(report, packet):
    """Rebuild the quality score, hurdle and cash paths rather than trusting labels."""
    day = packet["day"]
    quality = report.get("quality")
    if (
        quality
        and qarp.quality(quality["factors"], report.get("references", {}), day)
        != quality
    ):
        raise ValueError("quality score or citations changed")
    score = quality.get("score") if quality else None
    model = report.get("model")
    if not model:
        return score, None
    history = report["history"]
    point = history["observations"][-1]
    filing = packet["sources"]["filing"]["data"]
    if (
        point["day"] != day
        or point["close"] != report["price"]
        or point["source"] != report["exchange"]
        or filing["sha256"] not in point["filings"]
        or not 0
        <= (date.fromisoformat(day) - date.fromisoformat(filing["period"])).days
        <= 150
        or not 0
        <= (
            date.fromisoformat(day) - date.fromisoformat(report["sovereign"]["as_of"])
        ).days
        <= 7
    ):
        raise ValueError("unmatched valuation basis")
    sector = report["sector"]
    checks = report["sector_checks"]
    recalculated = qarp.sector_checks(
        sector,
        {k: v["evidence"] for k, v in checks.items() if "evidence" in v},
        report["references"],
        day,
    )
    if any(
        "per_share" in row and recalculated.get(method) != row
        for method, row in checks.items()
    ):
        raise ValueError("unreconciled sector valuation")
    rebuilt = qarp.scenarios(
        report["price"],
        point["basis"],
        model["inputs"],
        report["references"],
        day,
        score,
        report["sovereign"]["rate"],
        bank=sector == "Banking",
        cyclical=sector in ("Metals", "Oil & Gas", "Cement", "Automotive / EV"),
        uncertain=report["ownership"] in ("Caution", "Reassess", "Exit review")
        or report["risk_hold"]
        or not history["long_history"],
    )
    if rebuilt != model or qarp.reasonable_range(rebuilt) != report["hurdle_prices"]:
        raise ValueError("unreconciled valuation")
    return score, rebuilt


def supports(bars, day, holidays, close):
    """Two separate swing lows on the same share basis. Exclude the observation bar."""
    if len(bars) != 60:
        raise ValueError("60 prior sessions required")
    cursor = date.fromisoformat(day)
    for bar in reversed(bars):
        if (
            bar["date"] != monitor.previous_session(cursor, holidays)
            or not all(
                qarp.positive(bar[k]) for k in ("low", "high", "close", "volume")
            )
            or not bar["low"] <= bar["close"] <= bar["high"]
        ):
            raise ValueError("missing or inconsistent trading session")
        cursor = date.fromisoformat(bar["date"])
    lows = [b["low"] for b in bars]
    pivots = [i for i in range(2, len(bars) - 2) if lows[i] == min(lows[i - 2 : i + 3])]
    shelves = []
    for i in reversed(pivots):
        for j in reversed(pivots):
            if j > i - 5:
                continue
            low, high = sorted((lows[i], lows[j]))
            if not 0.7 * close <= low < high < close or high > low * 1.015:
                continue
            if min(b["close"] for b in bars[i:]) < low:
                continue
            if any(not (high < x["zone"][0] or low > x["zone"][1]) for x in shelves):
                continue
            shelves.append(
                {"zone": [low, high], "tests": [bars[j]["date"], bars[i]["date"]]}
            )
            break
    return sorted(shelves, key=lambda x: x["zone"][1], reverse=True)[:3]


def restrictions(stock, invalidated):
    ownership = stock.get("ownership_report") or {}
    reasons = [
        k
        for k in (
            "paused",
            "manual_pause",
            "event_pause",
            "pause_note",
            "caution_review",
        )
        if stock.get(k)
    ]
    if stock.get("review_reason") != "clear":
        reasons.append("research not cleared")
    if invalidated:
        reasons.append("invalidation")
    if stock["held"] and (
        ownership.get("state") not in ("Hold", "Accumulate")
        or ownership.get("block_additions")
        or ownership.get("valuation_block")
    ):
        reasons.append("ownership restriction")
    return reasons


def strategy_key(stock):
    # Quotes and context text refresh at every portfolio snapshot. Positions
    # are checked separately; a strategy revision always requires new review.
    return c.digest(
        {k: v for k, v in stock.items() if k not in ("context", "snapshot")}
    )


def build(
    directory,
    report_bytes,
    evidence_bytes,
    exchange_bytes,
    stock,
    bars,
    holidays,
    *,
    invalidated,
    action_bytes,
    portfolio,
):
    """Build only from a successfully audited native run and the exact source archives."""
    research = native.audit(directory)
    report = json.loads(report_bytes)
    symbol = stock["ticker"]
    day = report["day"]
    packet = freeze(report_bytes, evidence_bytes, exchange_bytes, symbol, day)
    if (
        research["packet"] != c.digest(packet)
        or stock["snapshot"] != report["snapshot"]
        or stock["held"] != packet["held"]
        or stock["sector"] != report["sector"]
        or stock.get("exchange", "NSE") != "NSE"
        or (
            stock["held"]
            and (stock.get("ownership_report") or {}).get("state")
            != report["ownership"]
        )
    ):
        raise ValueError("research, security or portfolio mismatch")
    score, model = verify_financials(report, packet)
    position = packet["sources"]["exposure"]["data"]["position"]
    if (symbol in portfolio) != stock["held"] or (
        stock["held"]
        and any(position[k] != portfolio[symbol][k] for k in ("quantity", "average"))
    ):
        raise ValueError("unmatched holding")
    chair = research["chair"]
    reasons = restrictions(stock, invalidated)
    if (
        stock.get("researched") != day
        or stock.get("research_close") != report["price"]
        or stock.get("research_volume") != report["volume"]
    ):
        reasons.append("unmatched strategy close or volume")
    if research["blocked"]:
        reasons.append("research restriction")
    reasons.extend(research["gaps"])
    if research["discovery"] == "insufficient" or chair["valuation"] == "unknown":
        reasons.append("incomplete thesis")
    if chair["business"] != "intact" or (
        stock["held"] and chair["ownership"] != "intact"
    ):
        reasons.append("business review")
    if score is None or score < 80:
        reasons.append("quality below threshold or incomplete")
    if not model or model["bank_inconsistent"] or report.get("multiple_sensitive"):
        reasons.append("valuation assumptions require review")
    if set(research["triggers"]) & {"financial discrepancy", "structural", "conflict"}:
        reasons.append("unresolved challenge")
    close = report["price"]
    breaks = []
    if model:
        if hashlib.sha256(action_bytes).hexdigest() != report.get("actions_sha256"):
            raise ValueError("unmatched action archive")
        rows = json.loads(action_bytes)
        if not rows or any(r["symbol"] != symbol for r in rows):
            raise ValueError("unmatched action issuer")
        breaks = sorted(
            {
                str(ownership.trading_date(r["exDate"]))
                for r in rows
                if actions.classify(r["subject"])[0] not in ("meeting", "dividend")
            }
        )
        if breaks != report["action_breaks"]:
            raise ValueError("changed share basis")
    if model and bars and not any(bars[0]["date"] <= d <= day for d in breaks):
        shelves = supports(bars, day, holidays, close)
    else:
        shelves = []
        reasons.append("missing or discontinuous share basis")
    # Require the hurdle under the base case and no nominal loss under the bear case.
    ceiling = None
    if model:
        ceiling = (
            math.floor(
                100
                * min(
                    qarp.reasonable_range(model)["base"],
                    model["cases"]["bear"]["wealth"],
                    stock.get("no_buy_above") or close,
                    close,
                )
            )
            / 100
        )
    zones = []
    inv = stock.get("invalidation")
    for tr in stock["zone_tranches"]:
        low, high = tr["zone"]
        supported = [x for x in shelves if low <= x["zone"][0] and x["zone"][1] <= high]
        if (
            not supported
            or not inv
            or not ceiling
            or not inv["close_below"] < low < high <= ceiling
            or high >= close
            or not tr.get("confirm")
            or (stock.get("no_trade") and high >= stock["no_trade"][0])
        ):
            continue
        zones.append(
            {
                "binding": monitor.binding_key(symbol, tr),
                "tranche": tr,
                "support": supported,
            }
        )
    # Initial levels are proposals only. Never move a bound or reuse a condition on a new range.
    proposals = []
    if not stock["zone_tranches"] and not reasons and ceiling:
        for row in shelves:
            low, high = row["zone"]
            if high > ceiling or (
                stock.get("no_trade") and high >= stock["no_trade"][0]
            ):
                continue
            proposals.append(
                {
                    "id": f"T{len(proposals) + 1}",
                    **row,
                    "basis": "Separate NSE swing lows on " + " and ".join(row["tests"]),
                    "confirm": "Manual review: official daily close inside zone above session open; recheck thesis.",
                }
            )
        if proposals and not inv:
            floor = min(b["low"] for b in bars)
            if 0.5 * close <= floor < proposals[-1]["zone"][0]:
                inv = {
                    "close_below": floor,
                    "text": f"Official daily close below ₹{floor:g}: pause and review",
                }
        if not inv or (proposals and inv["close_below"] >= proposals[-1]["zone"][0]):
            proposals = []
    if not zones and not proposals:
        reasons.append("no qualifying pullback zone")
    return {
        "mode": "shadow",
        "symbol": symbol,
        "day": day,
        "report_sha256": hashlib.sha256(report_bytes).hexdigest(),
        "research": c.digest(research),
        "strategy": strategy_key(stock),
        "history": c.digest(bars),
        "share_basis_breaks": breaks,
        "portfolio": c.digest(portfolio),
        "ownership": report["ownership"] if stock["held"] else "not_held",
        "exposure": packet["sources"]["exposure"]["data"],
        "thesis": chair,
        "quality": score,
        "valuation": model["band"] if model else "unknown",
        "assumptions": report.get("input_sha256"),
        "sector_ceiling": max(
            (
                row["per_share"]
                for row in report.get("sector_checks", {}).values()
                if qarp.positive(row.get("per_share"))
            ),
            default=None,
        ),
        "ceiling": ceiling,
        "supports": shelves,
        "invalidation": inv,
        "restrictions": reasons,
        "decision": "wait" if reasons else "review pullback",
        "zones": [] if reasons else zones,
        "proposals": proposals,
    }


def handoff(plan, stock, portfolio, session, holidays, *, invalidated, approved_sha256):
    """One-session, exact-plan handoff. Preserve invalidations even when entries pause."""
    candidate = deepcopy(stock)
    candidate.update(zone_tranches=[], breakout_tranches=[])
    if (
        approved_sha256 != c.digest(plan)
        or plan["symbol"] != stock["ticker"]
        or plan["strategy"] != strategy_key(stock)
        or plan["portfolio"] != c.digest(portfolio)
        or stock["snapshot"][:10] != session.isoformat()
        or not monitor.trading_day(session, holidays)
        or monitor.previous_session(session, holidays) != plan["day"]
        or session.isoformat() in plan["share_basis_breaks"]
    ):
        raise ValueError("stale or unreviewed handoff")
    if (
        restrictions(stock, invalidated)
        or plan["restrictions"]
        or plan["decision"] != "review pullback"
        or not qarp.positive(plan["sector_ceiling"])
    ):
        return candidate
    selected = {r["binding"] for r in plan["zones"]}
    kept = [
        t
        for t in stock["zone_tranches"]
        if monitor.binding_key(stock["ticker"], t) in selected
    ]
    if len(kept) != len(selected) or (stock["zone_tranches"] and plan["proposals"]):
        raise ValueError("unmatched confirmation binding")
    candidate["zone_tranches"] = deepcopy(kept or plan["proposals"])
    candidate["no_buy_above"] = min(plan["ceiling"], plan["sector_ceiling"])
    candidate["zone_tranches"] = [
        t
        for t in candidate["zone_tranches"]
        if t["zone"][1] <= candidate["no_buy_above"]
    ]
    candidate["invalidation"] = deepcopy(plan["invalidation"])
    if candidate["zone_tranches"] and not candidate["invalidation"]:
        raise ValueError("no invalidation")
    candidate["summary"] = (
        f"5y review {plan['day']} · quality {plan['quality']:g}/100 · "
        f"{plan['valuation']} · {plan['thesis']['finding']}"
    )
    return candidate
