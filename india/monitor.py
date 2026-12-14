"""Deterministic entry review. No execution APIs or model calls."""

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum

from .financials import ROOT, cached

HOLIDAYS = "https://www.nseindia.com/api/holiday-master?type=trading"


class Calendar(set):
    """Regular holidays plus explicitly sourced exceptions (including weekends)."""

    def __init__(self, holidays, sessions):
        super().__init__(holidays)
        self.sessions = {}
        for day, row in sessions.items():
            if not re.fullmatch(
                r"https://(?:nsearchives|archives|www)\.nseindia\.(?:com|in)/\S+",
                row["source"],
            ):
                raise ValueError("NSE circular required")
            opening, closing = map(time.fromisoformat, (row["open"], row["close"]))
            if not time(0) <= opening < closing <= time(23, 0):
                raise ValueError("invalid special session")
            d = date.fromisoformat(day)
            self.discard(d)
            self.sessions[d] = (opening, closing)


def trading_day(day, holidays):
    return holidays is not None and (
        day in getattr(holidays, "sessions", {})
        or (day.weekday() < 5 and day not in holidays)
    )


def calendar(day):
    rows = json.loads(cached(HOLIDAYS, ROOT / "calendar" / f"{day}.json"))["CM"]
    dates = {datetime.strptime(row["tradingDate"], "%d-%b-%Y").date() for row in rows}
    if not any(d.year == day.year for d in dates):
        raise ValueError("NSE trading calendar unavailable for year")
    path = ROOT / "special-sessions.json"
    return Calendar(dates, json.loads(path.read_bytes()) if path.exists() else {})


def last_session(day, holidays, monthly=False):
    if not trading_day(day, holidays):
        return False
    next_day = day + timedelta(days=1)
    while not trading_day(next_day, holidays):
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
    while not trading_day(d, holidays):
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
    max_volume: int | None = None
    daily_sma: bool = False
    ema10_reclaim: bool = False
    prior_below: float | None = None
    rising_macd: bool = False
    invalidate_below: float | None = None
    invalidate_volume: int | None = None
    low_in_zone: bool = False
    next_session: bool = False
    green_close: bool = False
    rsi_floor: float | None = None
    consecutive_reclaim: bool = False


def reviewed_rule(spec):
    """Parse a previously reviewed specification. Unknown keys never downgrade to a touch."""
    if not isinstance(spec, dict) or not spec:
        raise ValueError("empty rule")
    for key, v in spec.items():
        if key not in Rule.__dataclass_fields__:
            raise ValueError("unknown predicate")
        if key == "relative_volume":
            valid = v in ("above", "below", "at_most")
        elif key == "require_gate":
            valid = isinstance(v, str) and bool(re.fullmatch("[a-z][a-z0-9_]{0,60}", v))
        elif key in ("min_volume", "max_volume", "consecutive", "invalidate_volume"):
            valid = type(v) is int and v > 0
        elif isinstance(getattr(Rule, key), bool):
            valid = v is True
        else:
            valid = type(v) in (float, int) and math.isfinite(v) and v > 0
        if not valid:
            raise ValueError(f"invalid {key}")
    rule = Rule(**spec)
    if (
        rule == Rule()
        or (rule.invalidate_volume and not rule.invalidate_below)
        or (rule.setup_close and not rule.reclaim)
        or (rule.next_session and not rule.low_in_zone)
        or (rule.consecutive_reclaim and (not rule.reclaim or rule.consecutive < 2))
    ):
        raise ValueError("incomplete condition")
    if (rule.nav_limit or 0) > 1 or max(
        rule.rsi_min or 0, rule.rsi_max or 0, rule.rsi_floor or 0
    ) > 100:
        raise ValueError("invalid indicator threshold")
    return rule


def binding_key(symbol, tranche):
    identity = [symbol, tranche["id"], tranche["zone"], tranche["confirm"]]
    return hashlib.sha256(
        json.dumps(identity, separators=(",", ":")).encode()
    ).hexdigest()


def ema(values, n):
    if len(values) < n:
        return []
    result = [sum(values[:n]) / n]
    for value in values[n:]:
        result.append(result[-1] + (value - result[-1]) * 2 / (n + 1))
    return result


def histogram(closes):
    if len(closes) < 34:
        return None
    line = [a - b for a, b in zip(ema(closes, 12)[14:], ema(closes, 26))]
    return line[-1] - ema(line, 9)[-1]


def macd_positive(closes):
    return (histogram(closes) or 0) > 0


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
    ema10=None,
    hist=None,
    prior_hist=None,
):
    low, high = zone
    if not (math.isfinite(price) and 0 < low < high):
        return Event.WATCH
    inside = low <= price <= high

    def reset_visit():
        gap = entry.get("gap")
        entry.clear()
        if gap == day:
            entry["gap"] = day

    if entry.get("invalidated"):
        return Event.WATCH
    if (
        official
        and rule.invalidate_below is not None
        and price < rule.invalidate_below
        and (
            rule.invalidate_volume is None
            or (volume and volume > rule.invalidate_volume)
        )
    ):
        entry["invalidated"] = day
        return Event.INVALID
    if entry.get("triggered_at"):
        if not inside and (entry["triggered_at"] != day or not official):
            reset_visit()
        return Event.WATCH
    if (
        opening is not None
        and prior_close is not None
        and prior_close > high
        and 0 < opening < low
        and price < low
        and entry.get("gap") != day
    ):
        entry.clear()
        entry["gap"] = day
        return Event.GAP
    if rule.low_in_zone:
        # A sampled quote cannot establish a session low. A following-session
        # test uses the previous official low even if today's low also qualifies.
        if not official or entry.get("low_checked") == day:
            return Event.WATCH
        entry["low_checked"] = day
        tagged = session_low is not None and low <= session_low <= high
        eligible = (
            bool(previous and entry.get("low_day") == previous)
            if rule.next_session
            else tagged
        )
        if tagged:
            entry["low_day"] = day
        if not eligible:
            return Event.WATCH
        entry["touch"] = day
    touched = inside or (
        official
        and (rule.reclaim is not None or rule.ema10_reclaim)
        and not rule.setup_close
        and session_high is not None
        and session_low is not None
        and session_low <= high
        and session_high >= low
    )
    if price < low and official:
        reset_visit()
        return Event.WATCH
    if touched:
        entry["touch"] = day
    if not entry.get("touch"):
        return Event.WATCH
    if not inside and not (rule.reclaim or rule.ema10_reclaim or rule.low_in_zone):
        if not official and rule.consecutive > 1:
            return Event.WATCH
        reset_visit()
        return Event.WATCH
    if (
        (rule.reclaim or rule.ema10_reclaim)
        and price > high
        and entry["touch"] not in (day, previous)
        and not (
            rule.consecutive_reclaim
            and entry.get("count")
            and entry.get("last_day") in (day, previous)
        )
        and official
    ):
        reset_visit()
        return Event.WATCH
    needs_close = rule != Rule()
    ready = not needs_close and inside
    if official and needs_close:
        volume_ok = not rule.relative_volume or (
            mean
            and volume
            and (
                volume >= mean
                if rule.relative_volume == "above"
                else volume <= mean
                if rule.relative_volume == "at_most"
                else volume < mean
            )
        )
        if rule.setup_close and inside and volume_ok:
            entry["setup"] = day
        if rule.prior_below is not None and price < rule.prior_below and inside:
            entry["breakdown"] = day
        if entry.get("last_day") != day:
            count = (
                entry.get("count", 0)
                if previous and entry.get("last_day") == previous
                else 0
            )
            qualifies = rule.floor is None or price >= rule.floor
            if rule.consecutive_reclaim:
                qualifies = qualifies and price > rule.reclaim and bool(volume_ok)
            entry.update(
                last_day=day,
                count=count + 1 if qualifies else 0,
            )
        ready = all(
            (
                not rule.manual,
                not rule.green_close or (opening is not None and 0 < opening < price),
                rule.rsi_floor is None or (rsi is not None and rsi >= rule.rsi_floor),
                rule.require_gate is None
                or (gates or {}).get(rule.require_gate) is True,
                not rule.close_in_zone or inside,
                not rule.weekly_sma
                or (weekly and sma50 is not None and price >= sma50),
                rule.reclaim is None or price > rule.reclaim,
                not rule.min_volume or (volume and volume >= rule.min_volume),
                rule.max_volume is None or (volume and 0 < volume < rule.max_volume),
                not rule.daily_sma or (sma50 is not None and price >= sma50),
                not rule.ema10_reclaim or (ema10 is not None and price > ema10),
                rule.prior_below is None
                or (previous and entry.get("breakdown") == previous),
                not rule.rising_macd
                or (
                    hist is not None
                    and prior_hist is not None
                    and prior_hist < hist <= 0
                ),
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


def should_notify(entry, rule, event, *, automated_gate=False):
    """Deliver one review per visit. Machine checks wait for confirmation."""
    if event in (Event.GAP, Event.INVALID):
        return True
    if event == Event.WATCH or entry.get("sent"):
        return False
    if event == Event.PENDING and not (
        rule.manual or (rule.require_gate and not automated_gate)
    ):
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
    r"qualified institutions? placement|QIP|winding up|restatement of financial|demerger|"
    r"rights issue|preferential allotment|stock split|bonus issue|creation of encumbrance|"
    r"invocation of pledge|material weakness|going concern uncertainty|adverse opinion|capital action review)\b",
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
        match = MATERIAL.search(text) or MATERIAL.search(row.get("excerpt", ""))
        if match and not MATERIAL.search(text):
            text = f"{match.group()} in filing: {text}"
            key += ":attachment"
        if key in seen:
            continue
        seen[key] = row["at"]
        if match:
            state.setdefault("pauses", {})[symbol] = {
                "at": row["at"],
                "title": text[:240],
                "url": row.get("url"),
            }
            events.append(
                f"{symbol} · potential material disclosure · review required: {text[:180]}"
            )
    return events
