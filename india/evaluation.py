"""Replay captured monitor decisions and measure later close-to-close outcomes."""

import hashlib
import json
import statistics
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path

from . import monitor
from .financials import IST
from .risk import returns

ENGINE = hashlib.sha256(Path(monitor.__file__).read_bytes()).hexdigest()


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def decision(entry, rule, zone, price, day, inputs, automated_gate):
    event = monitor.step(entry, rule, zone, price, day, **inputs)
    notify = monitor.should_notify(entry, rule, event, automated_gate=automated_gate)
    return event, notify


def breakout(entry, trigger, price, at, volume, reset_below):
    if entry.get("triggered_at"):
        if price < reset_below:
            entry.update(triggered_at=None, armed=True)
        return False
    if price > trigger["min_close"] and volume >= trigger["min_volume"]:
        entry.update(triggered_at=at.isoformat(timespec="seconds"), armed=False)
        return True
    return False


def record(
    stock,
    tranche,
    rule,
    at,
    price,
    inputs,
    before,
    after,
    event,
    notify,
    automated_gate,
    *,
    mode,
    quote_at,
    benchmark=None,
):
    """Freeze the rule, inputs and both states. Notifications are intents, not receipts."""
    spec = {
        "engine": ENGINE,
        "symbol": stock["ticker"],
        "tranche": tranche["id"],
        "benchmark": benchmark,
        "zone": list(tranche.get("zone", [])),
        "confirm": tranche.get("confirm", ""),
        "rule": asdict(rule)
        if rule is not None
        else {k: tranche[k] for k in ("min_close", "min_volume")},
        "kind": "zone" if rule is not None else "breakout",
        "automated_gate": automated_gate,
        "limits": {
            k: stock.get(k) for k in ("no_trade", "no_buy_above", "invalidation")
        },
    }
    data = {
        "mode": mode,
        "at": at.isoformat(),
        "quote_at": quote_at.isoformat(),
        "sector": stock["sector"],
        "price": price,
        "version": digest(spec),
        "spec": spec,
        "before": before,
        "after": dict(after),
        "inputs": inputs,
        "event": event.value,
        "notify": notify,
    }
    return {**data, "id": digest(data)}


def verify(row):
    """Never re-evaluate observations using a later rule or later gate evidence."""
    spec = row["spec"]
    if (
        row["mode"] not in ("live", "simulation")
        or row["version"] != digest(spec)
        or row["id"] != digest({k: v for k, v in row.items() if k != "id"})
    ):
        raise ValueError("invalid evidence hash or mode")
    at = datetime.fromisoformat(row["at"])
    quote = datetime.fromisoformat(row["quote_at"])
    if (
        not at.tzinfo
        or not quote.tzinfo
        or quote > at
        or (at - quote).total_seconds() > 2700
        or quote.astimezone(IST).date() != at.astimezone(IST).date()
    ):
        raise ValueError("invalid quote timestamp")
    if spec["engine"] != ENGINE:
        raise ValueError("requires archived engine")
    d = at.astimezone(IST).date().isoformat()
    state = dict(row["before"])
    if spec["kind"] == "breakout":
        if not row["inputs"]["official"]:
            raise ValueError("unverified breakout")
        notify = breakout(
            state,
            spec["rule"],
            row["price"],
            at,
            row["inputs"]["volume"],
            (spec["limits"]["no_trade"] or [0])[0],
        )
        event = monitor.Event.CONFIRMED if notify else monitor.Event.WATCH
    elif spec["kind"] == "zone":
        event, notify = decision(
            state,
            monitor.Rule(**spec["rule"]),
            spec["zone"],
            row["price"],
            d,
            row["inputs"],
            spec["automated_gate"],
        )
    else:
        raise ValueError("unknown observation type")
    if state != row["after"] or event.value != row["event"] or notify != row["notify"]:
        raise ValueError("replay mismatch")
    return d


def checkpoints(opening, closing, batches, cutoff):
    """Audit the half-open trading session. Settled closes are separate evidence."""
    if not all(t.tzinfo for t in (opening, closing, cutoff)) or not opening < closing:
        raise ValueError("invalid session window")
    interval = timedelta(minutes=15)
    result = []
    slot = opening
    while slot < closing and min(slot + interval, closing) <= cutoff:
        matches = []
        for batch in batches:
            at = datetime.fromisoformat(batch["checked_at"])
            if slot <= at < min(slot + interval, closing):
                matches.append(batch)
        if not matches:
            status = "missing"
        elif len(matches) > 1:
            status = "ambiguous"
        else:
            batch = matches[0]
            if (
                not batch.get("expected")
                or batch.get("missing")
                or batch.get("unavailable")
            ):
                status = "incomplete"
            elif batch.get("stale"):
                status = "stale_snapshot"
            else:
                status = "covered"
        result.append(
            {"slot": slot.isoformat(), "status": status, "batches": len(matches)}
        )
        slot += interval
    return result


def handoff(row, runs):
    """Reconcile a live notification intent to one job output and its delivery receipt."""
    verify(row)
    if row["mode"] != "live" or not row["notify"]:
        raise ValueError("not a live notification")
    marker = "Review ID: " + row["id"][:24]
    matches = [r for r in runs if marker in r["markers"]]
    if len(matches) != 1:
        return "unverified"
    run = matches[0]
    if (
        run["markers"].count(marker) != 1
        or run["status"] != "completed"
        or run["failure_notice"]
    ):
        return "unverified"
    if run["outcome"] == run["receipt"] == "delivered":
        return "delivered"
    if run["outcome"] == run["receipt"] == "failed":
        return "failed"
    return "unverified"


def outcome(prices, series, dates, breaks):
    """Raw exchange price returns, no execution assumption or dividend income."""
    if any(d in breaks for d in dates[1:]):
        return {"status": "basis_break"}
    moves = returns(prices, dates)
    if moves is None:
        return {"status": "missing_close"}
    gain = (prices[dates[-1]] / prices[dates[0]] - 1) * 100
    peak = prices[dates[0]]
    drawdown = 0
    for d in dates:
        peak = max(peak, prices[d])
        drawdown = min(drawdown, prices[d] / peak - 1)
    result = {
        "status": "mature",
        "end": dates[-1],
        "return_pct": round(gain, 4),
        "max_drawdown_pct": round(100 * drawdown, 4),
        "adverse_pct": round(
            100 * (min(prices[d] for d in dates) / prices[dates[0]] - 1), 4
        ),
        "excess_pp": {},
    }
    for name, levels in series.items():
        if returns(levels, dates) is not None:
            result["excess_pp"][name] = round(
                gain - 100 * (levels[dates[-1]] / levels[dates[0]] - 1), 4
            )
    return result


def evaluate(
    rows,
    sessions,
    prices,
    indices,
    benchmarks,
    breaks,
    *,
    mode,
    horizons=(1, 5, 20, 60),
    volumes=None,
):
    """Evaluate one cohort at a time; missing data never counts as a loss."""
    if (
        mode not in ("live", "simulation")
        or sorted(set(sessions)) != sessions
        or not sessions
    ):
        raise ValueError("invalid cohort or calendar")
    if (
        not horizons
        or any(type(h) is not int or h <= 0 for h in horizons)
        or len(set(horizons)) != len(horizons)
    ):
        raise ValueError("invalid horizons")
    seen = set()
    events = []
    counts = Counter()
    coverage = defaultdict(set)
    confirmed = defaultdict(set)
    groups = defaultdict(list)
    excluded = []
    for row in sorted(rows, key=lambda x: x["at"]):
        if row["mode"] != mode:
            raise ValueError("mixed cohorts")
        try:
            d = verify(row)
        except (ValueError, TypeError, KeyError) as exc:
            excluded.append({"id": row.get("id"), "reason": str(exc)})
            continue
        if row["id"] in seen or d not in sessions:
            continue
        if (
            row["inputs"].get("official")
            and prices.get(row["spec"]["symbol"], {}).get(d) != row["price"]
        ):
            excluded.append(
                {"id": row["id"], "reason": "official close mismatch or unavailable"}
            )
            continue
        if row["inputs"].get("official") and volumes is not None:
            volume = volumes.get(row["spec"]["symbol"], {}).get(d)
            if not volume or volume != row["inputs"].get("volume"):
                excluded.append(
                    {
                        "id": row["id"],
                        "reason": "official volume mismatch or unavailable",
                    }
                )
                continue
        seen.add(row["id"])
        spec = row["spec"]
        version = row["version"]
        s = spec["symbol"]
        kind = monitor.Event(row["event"])
        counts[kind.name] += 1
        gate = spec["rule"].get("require_gate")
        nav = row["inputs"].get("nav") or {}
        if (
            row["inputs"].get("official")
            and not row["after"].get("invalidated")
            and (
                not spec["rule"].get("nav_limit")
                or nav.get("date") == d
                and nav.get("value", 0) > 0
            )
            and (not gate or gate in (row["inputs"].get("gates") or {}))
        ):
            coverage[version].add(d)
        if kind == monitor.Event.CONFIRMED:
            confirmed[version].add(d)
        if row["notify"]:
            counts["notification_intents"] += 1
        classes = []
        if row["after"].get("touch") == d and not row["before"].get("touch"):
            classes.append("touch")
        if kind == monitor.Event.CONFIRMED:
            classes.append("confirmed")
        elif kind == monitor.Event.PENDING:
            classes.append("pending")
        for label in classes:
            events.append(
                {
                    "day": d,
                    "symbol": s,
                    "tranche": spec["tranche"],
                    "sector": row["sector"],
                    "benchmark": spec.get("benchmark", benchmarks.get(s)),
                    "notification_intent": row["notify"],
                    "official": row["inputs"]["official"],
                    "version": version,
                    "class": label,
                    "observation": row["id"],
                    "manual": spec["rule"].get("manual", False)
                    or bool(gate and not spec["automated_gate"]),
                    "outcomes": {},
                }
            )
    for event in events:
        d, s, v = event["day"], event["symbol"], event["version"]
        i = sessions.index(d)
        series = {k: indices.get(k, {}) for k in ("Nifty 50", event["benchmark"]) if k}
        for h in horizons:
            dates = sessions[i : i + h + 1]
            result = (
                {"status": "pending"}
                if len(dates) <= h
                else outcome(prices.get(s, {}), series, dates, breaks.get(s, set()))
            )
            event["outcomes"][str(h)] = result
            if result["status"] == "mature":
                if event["class"] == "confirmed":
                    result["negative_forward_return"] = result["return_pct"] < 0
                if (
                    event["class"] == "touch"
                    and not event["manual"]
                    and set(dates) <= coverage[v]
                    and not confirmed[v].intersection(dates)
                ):
                    result["unconfirmed_rise"] = result["return_pct"] > 0
            groups[(event["sector"], v, event["class"], h)].append(result)
    summary = []
    for (sector, v, label, h), items in sorted(groups.items()):
        ready = [r for r in items if r["status"] == "mature"]
        rec = {
            "sector": sector,
            "version": v,
            "class": label,
            "sessions": h,
            "counts": dict(Counter(r["status"] for r in items)),
        }
        if ready:
            rec["median_return_pct"] = statistics.median(r["return_pct"] for r in ready)
            rec["worst_drawdown_pct"] = min(r["max_drawdown_pct"] for r in ready)
            rec["excess_pp"] = {}
            for name in sorted({k for r in ready for k in r["excess_pp"]}):
                sample = [r["excess_pp"][name] for r in ready if name in r["excess_pp"]]
                rec["excess_pp"][name] = {
                    "n": len(sample),
                    "median": statistics.median(sample),
                }
            for metric in ("negative_forward_return", "unconfirmed_rise"):
                flags = [r[metric] for r in ready if metric in r]
                if flags:
                    rec[metric] = {"count": sum(flags), "eligible": len(flags)}
        summary.append(rec)
    return {
        "mode": mode,
        "through": sessions[-1],
        "verified_observations": len(seen),
        "counts": dict(counts),
        "excluded": excluded,
        "events": events,
        "summary": summary,
    }
