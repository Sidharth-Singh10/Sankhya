"""Deterministic entry review. No execution APIs or model calls."""

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

from .financials import ROOT, cached

HOLIDAYS = "https://www.nseindia.com/api/holiday-master?type=trading"


def calendar(day):
    rows = json.loads(cached(HOLIDAYS, ROOT / "calendar" / f"{day}.json"))["CM"]
    dates = {datetime.strptime(row["tradingDate"], "%d-%b-%Y").date() for row in rows}
    if not any(d.year == day.year for d in dates):
        raise ValueError("NSE trading calendar unavailable for year")
    return dates


def last_session(day, holidays, monthly=False):
    if holidays is None or day.weekday() > 4 or day in holidays:
        return False
    next_day = day + timedelta(days=1)
    while next_day.weekday() > 4 or next_day in holidays:
        next_day += timedelta(days=1)
    return (
        next_day.month != day.month
        if monthly
        else next_day.isocalendar()[:2] != day.isocalendar()[:2]
    )


def previous_session(day, holidays):
    if holidays is None:
        return None
    d = day - timedelta(days=1)
    while d.weekday() > 4 or d in holidays:
        d -= timedelta(days=1)
    return d.isoformat() if d.year == day.year else None


class Event(str, Enum):
    WATCH = "watching"
    PENDING = "zone reached · confirmation pending"
    CONFIRMED = "confirmed"
    GAP = "gap through zone · review only"
    INVALID = "invalidated"


@dataclass(frozen=True)
class Rule:
    close_in_zone: bool = False
    weekly_sma: bool = False
    reclaim: float | None = None
    min_volume: int = 0
    relative_volume: str = ""
    consecutive: int = 1
    floor: float | None = None
    rsi_max: float | None = None
    rsi_min: float | None = None
    rsi_recovery: bool = False
    positive_macd: bool = False
    nav_limit: float | None = None
    manual: bool = False
    setup_close: bool = False
    require_gate: str | None = None


def macd_positive(closes):
    def ema(values, n):
        result = [sum(values[:n]) / n]
        for value in values[n:]:
            result.append(result[-1] + (value - result[-1]) * 2 / (n + 1))
        return result

    if len(closes) < 34:
        return False
    line = [a - b for a, b in zip(ema(closes, 12)[14:], ema(closes, 26))]
    return line[-1] > ema(line, 9)[-1]


def step(
    entry,
    rule,
    zone,
    price,
    day,
    *,
    official=False,
    weekly=False,
    previous=None,
    volume=None,
    mean=None,
    sma50=None,
    rsi=None,
    prior_rsi=None,
    macd=False,
    nav=None,
    opening=None,
    prior_close=None,
    session_high=None,
    session_low=None,
    gates=None,
):
    low, high = zone
    if not (math.isfinite(price) and 0 < low < high):
        return Event.WATCH
    inside = low <= price <= high
    if entry.get("triggered_at"):
        if not inside and (entry["triggered_at"] != day or not official):
            entry.clear()
        return Event.WATCH
    if (
        opening is not None
        and prior_close is not None
        and prior_close > high
        and opening < low
        and price < low
        and entry.get("gap") != day
    ):
        entry.clear()
        entry["gap"] = day
        return Event.GAP
    touched = inside or (
        official
        and rule.reclaim is not None
        and not rule.setup_close
        and session_high is not None
        and session_low is not None
        and session_low <= high
        and session_high >= low
    )
    if price < low and official:
        if entry.get("gap") == day:
            return Event.WATCH
        entry.clear()
        return Event.WATCH
    if touched:
        entry["touch"] = day
    if not entry.get("touch"):
        return Event.WATCH
    if not inside and not rule.reclaim:
        if not official and rule.consecutive > 1:
            return Event.WATCH
        entry.clear()
        return Event.WATCH
    if (
        rule.reclaim
        and price > high
        and entry["touch"] not in (day, previous)
        and official
    ):
        entry.clear()
        return Event.WATCH
    needs_close = rule != Rule()
    ready = not needs_close and inside
    if official and needs_close:
        volume_ok = not rule.relative_volume or (
            mean
            and volume
            and (volume >= mean if rule.relative_volume == "above" else volume < mean)
        )
        if rule.setup_close and inside and volume_ok:
            entry["setup"] = day
        if entry.get("last_day") != day:
            count = (
                entry.get("count", 0)
                if previous and entry.get("last_day") == previous
                else 0
            )
            entry.update(
                last_day=day,
                count=count + 1 if rule.floor is None or price >= rule.floor else 0,
            )
        ready = all(
            (
                not rule.manual,
                rule.require_gate is None
                or (gates or {}).get(rule.require_gate) is True,
                not rule.close_in_zone or inside,
                not rule.weekly_sma
                or (weekly and sma50 is not None and price >= sma50),
                rule.reclaim is None or price > rule.reclaim,
                not rule.min_volume or (volume and volume >= rule.min_volume),
                (entry.get("setup", "") and entry["setup"] < day)
                if rule.setup_close
                else volume_ok,
                entry["count"] >= rule.consecutive,
                rule.rsi_max is None or (rsi is not None and rsi < rule.rsi_max),
                rule.rsi_min is None or (rsi is not None and rsi > rule.rsi_min),
                not rule.rsi_recovery
                or (
                    prior_rsi is not None
                    and rsi is not None
                    and prior_rsi < 35
                    and rsi > prior_rsi
                ),
                not rule.positive_macd or macd,
                rule.nav_limit is None
                or (
                    nav
                    and nav.get("date") == day
                    and nav.get("value", 0) > 0
                    and abs(price / nav["value"] - 1) <= rule.nav_limit + 1e-10
                ),
            )
        )
    if ready:
        entry.update(triggered_at=day, armed=False)
        return Event.CONFIRMED
    if rule.setup_close and not entry.get("setup"):
        return Event.WATCH
    if not entry.get("notified") and touched:
        entry["notified"] = day
        return Event.PENDING
    return Event.WATCH


def should_notify(entry, rule, event):
    """Deliver one review per visit. Machine checks wait for confirmation."""
    if event == Event.GAP:
        return True
    if event == Event.WATCH or entry.get("sent"):
        return False
    if event == Event.PENDING and not (rule.manual or rule.require_gate):
        return False
    entry["sent"] = True
    return True


def recoverable(stock, new_reason, fresh):
    return (
        stock.get("review_reason") == "missing"
        and new_reason == "clear"
        and fresh
        and not any(
            stock.get(k) for k in ("invalidated", "manual_pause", "event_pause")
        )
    )


VOLUME_MISMATCH = "volume mismatch"


def verify_staged(saved, official):
    """Only a volume-only discrepancy permits fresh research; never reuse that answer."""
    if (
        not official
        or type(official.get("volume")) is not int
        or official["volume"] <= 0
    ):
        return "missing official volume"
    if not saved.get("day") or saved["day"] != official.get("date"):
        return "session mismatch"
    close = official.get("close")
    if (
        not isinstance(close, (int, float))
        or not math.isfinite(close)
        or close <= 0
        or saved.get("close") != close
    ):
        return "close mismatch"
    if type(saved.get("volume")) is not int or saved["volume"] <= 0:
        return "missing staged volume"
    if saved["volume"] != official["volume"]:
        return VOLUME_MISMATCH
    return None


def verify_answer_volume(proposal, official_volume):
    """Reject missing, rounded, string or provisional quantities in official reviews."""
    quantity = proposal.get("session_volume")
    return type(quantity) is int and quantity > 0 and quantity == official_volume


MATERIAL = re.compile(
    r"\b(?:default(?:ed)?|insolvency|fraud|qualified opinion|resignation of (?:statutory )?auditor|"
    r"credit rating downgrade|downgraded|forensic audit|regulatory action|suspension of trading|"
    r"qualified institutions? placement|QIP|winding up|restatement of financial)\b",
    re.IGNORECASE,
)


def disclosure_events(state, symbol, rows):
    seen = state.setdefault("seen", {})
    events = []
    for row in sorted(rows, key=lambda r: r["at"]):
        text = " ".join((row.get("type", "") + " " + row.get("title", "")).split())
        key = hashlib.sha256(
            f"{symbol}|{row['at'][:10]}|{row.get('url') or text.casefold()}".encode()
        ).hexdigest()
        if key in seen:
            continue
        seen[key] = row["at"]
        if MATERIAL.search(text):
            state.setdefault("pauses", {})[symbol] = {
                "at": row["at"],
                "title": text[:240],
                "url": row.get("url"),
            }
            events.append(
                f"{symbol} · potential material disclosure · review required: {text[:180]}"
            )
    return events
