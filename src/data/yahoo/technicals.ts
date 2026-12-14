// Copyright 2026 Tauric Research
// SPDX-License-Identifier: Apache-2.0
/**
 * The technicals capability, computed from daily bars: the same indicators and conventions the
 * technicals tool documents (RSI 14 Wilder, MACD 12/26/9, Bollinger 20/2, ATR 14 and 5, the KDJ
 * stochastic over 9 sessions, CCI 14, ADX 14, a 75-session z-score, MFI 14, VWMA 20 and PVO 12/26).
 * A value is null until its warm-up is met, and null where the formula is undefined.
 */
import type { DailyBars, TechnicalsAnswer } from "../capabilities.js";

type Values = (number | null)[];

const closeOf = (bar: { close?: number | null }) => bar.close ?? null;
const round = (value: number | null | undefined, digits = 4) =>
  value === null || value === undefined || !Number.isFinite(value)
    ? null
    : Math.round(value * 10 ** digits) / 10 ** digits;

function sma(values: readonly number[], n: number): Values {
  const out: Values = values.map(() => null);
  let total = 0;
  values.forEach((value, i) => {
    total += value;
    if (i >= n) total -= values[i - n] as number;
    if (i >= n - 1) out[i] = total / n;
  });
  return out;
}

function ema(values: readonly number[], n: number): Values {
  const out: Values = values.map(() => null);
  if (values.length < n) return out;
  let level = 0;
  for (let i = 0; i < n; i++) level += values[i] as number;
  level /= n;
  out[n - 1] = level;
  const alpha = 2 / (n + 1);
  for (let i = n; i < values.length; i++) {
    level = alpha * (values[i] as number) + (1 - alpha) * level;
    out[i] = level;
  }
  return out;
}

function rsi(values: readonly number[], n = 14): Values {
  const out: Values = values.map(() => null);
  if (values.length < n + 1) return out;
  let gain = 0;
  let loss = 0;
  for (let i = 1; i <= n; i++) {
    const change = (values[i] as number) - (values[i - 1] as number);
    if (change >= 0) gain += change;
    else loss -= change;
  }
  gain /= n;
  loss /= n;
  out[n] = loss === 0 ? 100 : 100 - 100 / (1 + gain / loss);
  for (let i = n + 1; i < values.length; i++) {
    const change = (values[i] as number) - (values[i - 1] as number);
    gain = (gain * (n - 1) + Math.max(change, 0)) / n;
    loss = (loss * (n - 1) + Math.max(-change, 0)) / n;
    out[i] = loss === 0 ? 100 : 100 - 100 / (1 + gain / loss);
  }
  return out;
}

function macd(values: readonly number[]) {
  const fast = ema(values, 12);
  const slow = ema(values, 26);
  const line = values.map((_, i) =>
    fast[i] === null || slow[i] === null ? null : (fast[i] as number) - (slow[i] as number),
  );
  // The signal's EMA starts at the line's first value, as TA-Lib does.
  const start = line.findIndex((value) => value !== null);
  const signal: Values = values.map(() => null);
  if (start >= 0) {
    let level = line[start] as number;
    signal[start] = level;
    const alpha = 2 / 10;
    for (let i = start + 1; i < values.length; i++) {
      level = alpha * (line[i] as number) + (1 - alpha) * level;
      signal[i] = level;
    }
  }
  return {
    line,
    signal,
    histogram: line.map((v, i) => (v === null || signal[i] === null ? null : v - (signal[i] as number))),
  };
}

function bollinger(values: readonly number[], n = 20) {
  const middle = sma(values, n);
  const upper: Values = values.map(() => null);
  const lower: Values = values.map(() => null);
  values.forEach((_, i) => {
    if (i < n - 1) return;
    const mean = middle[i] as number;
    let variance = 0;
    for (let j = i - n + 1; j <= i; j++) variance += ((values[j] as number) - mean) ** 2;
    const deviation = Math.sqrt(variance / n);
    upper[i] = mean + 2 * deviation;
    lower[i] = mean - 2 * deviation;
  });
  return { middle, upper, lower };
}

function trueRanges(bars: readonly DailyBars["bars"][number][]): number[] {
  return bars.map((bar, i) => {
    const high = bar.high ?? closeOf(bar) ?? 0;
    const low = bar.low ?? closeOf(bar) ?? 0;
    if (i === 0) return high - low;
    const prev = closeOf(bars[i - 1] as DailyBars["bars"][number]) ?? high;
    return Math.max(high - low, Math.abs(high - prev), Math.abs(low - prev));
  });
}

function wilder(values: readonly number[], n: number): Values {
  const out: Values = values.map(() => null);
  if (values.length < n) return out;
  let level = 0;
  for (let i = 0; i < n; i++) level += values[i] as number;
  level /= n;
  out[n - 1] = level;
  for (let i = n; i < values.length; i++) {
    level = (level * (n - 1) + (values[i] as number)) / n;
    out[i] = level;
  }
  return out;
}

function stochastic(bars: readonly DailyBars["bars"][number][], n = 9) {
  const k: Values = bars.map(() => null);
  const d: Values = bars.map(() => null);
  let prevK = 50;
  let prevD = 50;
  bars.forEach((bar, i) => {
    if (i < n - 1) return;
    let highest = -Infinity;
    let lowest = Infinity;
    for (let j = i - n + 1; j <= i; j++) {
      highest = Math.max(
        highest,
        (bars[j] as DailyBars["bars"][number]).high ?? closeOf(bars[j] as DailyBars["bars"][number]) ?? 0,
      );
      lowest = Math.min(
        lowest,
        (bars[j] as DailyBars["bars"][number]).low ?? closeOf(bars[j] as DailyBars["bars"][number]) ?? 0,
      );
    }
    const close = closeOf(bar) ?? 0;
    const rsv = highest === lowest ? 50 : ((close - lowest) / (highest - lowest)) * 100;
    prevK = (2 / 3) * prevK + (1 / 3) * rsv;
    prevD = (2 / 3) * prevD + (1 / 3) * prevK;
    k[i] = prevK;
    d[i] = prevD;
  });
  return { k, d };
}

function cci(bars: readonly DailyBars["bars"][number][], n = 14): Values {
  const typical = bars.map((bar) => {
    const high = bar.high ?? closeOf(bar) ?? 0;
    const low = bar.low ?? closeOf(bar) ?? 0;
    return (high + low + (closeOf(bar) ?? 0)) / 3;
  });
  const average = sma(typical, n);
  return typical.map((value, i) => {
    if (i < n - 1) return null;
    let deviation = 0;
    for (let j = i - n + 1; j <= i; j++)
      deviation += Math.abs((typical[j] as number) - (average[i] as number));
    deviation /= n;
    return deviation === 0 ? 0 : (value - (average[i] as number)) / (0.015 * deviation);
  });
}

function adx(bars: readonly DailyBars["bars"][number][], n = 14) {
  const plus: number[] = [];
  const minus: number[] = [];
  const ranges = trueRanges(bars);
  bars.forEach((bar, i) => {
    if (i === 0) {
      plus.push(0);
      minus.push(0);
      return;
    }
    const prev = bars[i - 1] as DailyBars["bars"][number];
    const up = (bar.high ?? closeOf(bar) ?? 0) - (prev.high ?? closeOf(prev) ?? 0);
    const down = (prev.low ?? closeOf(prev) ?? 0) - (bar.low ?? closeOf(bar) ?? 0);
    plus.push(up > down && up > 0 ? up : 0);
    minus.push(down > up && down > 0 ? down : 0);
  });
  const smoothRange = wilder(ranges, n);
  const smoothPlus = wilder(plus, n);
  const smoothMinus = wilder(minus, n);
  const diPlus = smoothPlus.map((value, i) =>
    value === null || smoothRange[i] === null || smoothRange[i] === 0
      ? null
      : (100 * value) / (smoothRange[i] as number),
  );
  const diMinus = smoothMinus.map((value, i) =>
    value === null || smoothRange[i] === null || smoothRange[i] === 0
      ? null
      : (100 * value) / (smoothRange[i] as number),
  );
  const dx = diPlus.map((value, i) => {
    const other = diMinus[i];
    if (value === null || value === undefined || other === null || other === undefined) return null;
    const sum = value + other;
    return sum === 0 ? 0 : (100 * Math.abs(value - other)) / sum;
  });
  const start = dx.findIndex((value) => value !== null);
  const average: Values = dx.map(() => null);
  if (start >= 0 && dx.length - start >= n) {
    const seed = dx.slice(start, start + n).reduce<number>((sum, value) => sum + (value ?? 0), 0) / n;
    average[start + n - 1] = seed;
    let level = seed;
    for (let i = start + n; i < dx.length; i++) {
      level = (level * (n - 1) + (dx[i] as number)) / n;
      average[i] = level;
    }
  }
  return { plus: diPlus, minus: diMinus, average };
}

function mfi(bars: readonly DailyBars["bars"][number][], n = 14): Values {
  const positive: number[] = [0];
  const negative: number[] = [0];
  for (let i = 1; i < bars.length; i++) {
    const flow =
      ((bars[i] as DailyBars["bars"][number]).volume ?? 0) *
      (closeOf(bars[i] as DailyBars["bars"][number]) ?? 0);
    const change =
      (closeOf(bars[i] as DailyBars["bars"][number]) ?? 0) -
      (closeOf(bars[i - 1] as DailyBars["bars"][number]) ?? 0);
    positive.push(change > 0 ? flow : 0);
    negative.push(change < 0 ? flow : 0);
  }
  const out: Values = bars.map(() => null);
  for (let i = n; i < bars.length; i++) {
    let inflow = 0;
    let outflow = 0;
    for (let j = i - n + 1; j <= i; j++) {
      inflow += positive[j] as number;
      outflow += negative[j] as number;
    }
    out[i] = outflow === 0 ? 100 : 100 - 100 / (1 + inflow / outflow);
  }
  return out;
}

function vwma(bars: readonly DailyBars["bars"][number][], n = 20): Values {
  const out: Values = bars.map(() => null);
  for (let i = n - 1; i < bars.length; i++) {
    let totalVolume = 0;
    let totalValue = 0;
    for (let j = i - n + 1; j <= i; j++) {
      const bar = bars[j] as DailyBars["bars"][number];
      const volume = bar.volume ?? 0;
      totalVolume += volume;
      totalValue += volume * (closeOf(bar) ?? 0);
    }
    out[i] = totalVolume === 0 ? null : totalValue / totalVolume;
  }
  return out;
}

function pvo(bars: readonly DailyBars["bars"][number][]): Values {
  const volumes = bars.map((bar) => bar.volume ?? 0);
  const fast = ema(volumes, 12);
  const slow = ema(volumes, 26);
  return fast.map((value, i) =>
    value === null || slow[i] === null || (slow[i] as number) === 0
      ? null
      : (100 * (value - (slow[i] as number))) / (slow[i] as number),
  );
}

/** The indicators of a daily bar series, as the technicals tool states them. */
export function technicalsOf(bars: DailyBars): TechnicalsAnswer {
  const rows = bars.bars;
  const dates = rows.map((bar) => bar.date);
  const closes = rows.map((bar) => closeOf(bar)).filter((value): value is number => value !== null);
  if (closes.length < 2) {
    return { instrument: bars.instrument ?? null, history_rows: closes.length, rows_needed: 2 };
  }
  const withVolume = rows.some((bar) => (bar.volume ?? 0) > 0);
  const { line, signal, histogram } = macd(closes);
  const bands = bollinger(closes);
  const trend = adx(rows);
  const stoch = stochastic(rows);
  const ranges = trueRanges(rows);
  const sma50 = sma(closes, 50);
  const sma200 = sma(closes, 200);
  const lastClose = closes.at(-1) as number;
  const at = <T>(values: readonly T[]) => values[values.length - 1];
  const s50 = at(sma50);
  const s200 = at(sma200);
  const zWindow = closes.slice(-75);
  const zMean = zWindow.reduce((sum, value) => sum + value, 0) / zWindow.length;
  const zDeviation = Math.sqrt(
    zWindow.reduce((sum, value) => sum + (value - zMean) ** 2, 0) / zWindow.length,
  );
  const relation = (a: number | null | undefined, b: number | null | undefined) =>
    a === null || a === undefined || b === null || b === undefined
      ? null
      : a > b
        ? "above"
        : a < b
          ? "below"
          : "at";
  return {
    instrument: bars.instrument ?? null,
    through: bars.coverage.through,
    last_value: { value: round(lastClose), date: bars.coverage.through },
    window: {
      bars: rows.length,
      missing: [],
      settled_through: dates.at(-1) ?? null,
    },
    price_basis: bars.price_basis,
    volume_available: withVolume,
    history_rows: closes.length,
    rows_needed: 200,
    rsi: round(at(rsi(closes, 14))),
    macd: round(at(line)),
    macd_signal: round(at(signal)),
    macd_histogram: round(at(histogram)),
    sma_50: round(s50),
    sma_200: round(s200),
    ema_10: round(at(ema(closes, 10))),
    ema_50: round(at(ema(closes, 50))),
    bb_upper: round(at(bands.upper)),
    bb_middle: round(at(bands.middle)),
    bb_lower: round(at(bands.lower)),
    atr: round(at(wilder(ranges, 14))),
    atr_5: round(at(wilder(ranges, 5))),
    stochastic_k: round(at(stoch.k)),
    stochastic_d: round(at(stoch.d)),
    cci: round(at(cci(rows, 14))),
    adx: round(at(trend.average)),
    z_score_75: round(zDeviation === 0 ? 0 : (lastClose - zMean) / zDeviation),
    roc: round(
      closes.length < 2
        ? null
        : ((lastClose - (closes[closes.length - 2] as number)) / (closes[closes.length - 2] as number)) * 100,
    ),
    mfi: withVolume ? round(at(mfi(rows, 14))) : null,
    vwma: withVolume ? round(at(vwma(rows, 20))) : null,
    pvo: withVolume ? round(at(pvo(rows))) : null,
    price_vs_sma50: relation(lastClose, s50),
    price_vs_sma200: relation(lastClose, s200),
    sma50_vs_sma200: relation(s50, s200),
    ...(bars.coverage.complete === false && bars.coverage.complete_reason
      ? { field_states: { history: { reason: bars.coverage.complete_reason } } }
      : {}),
  };
}
