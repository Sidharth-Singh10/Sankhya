// Copyright 2026 Tauric Research
// SPDX-License-Identifier: Apache-2.0
/**
 * Yahoo as a provider: quotes and daily price history only. Yahoo has no knowledge time for
 * statements, news or profiles (they are restated in place), so it offers none of those.
 *
 * Listings: a bare ticker is a US listing (share classes spelled the Yahoo way, BRK.B as BRK-B);
 * MIC:SYMBOL maps through a small table, and the listing Yahoo resolves must be on that venue, or
 * Yahoo is said not to cover it. Prices are adjusted for splits and dividends by Yahoo's adjusted
 * close; a bar without one is left out, never shown unadjusted. An unfinished session is never
 * returned, and a session is final once a later one has a bar.
 */

import YahooFinance from "yahoo-finance2";
import { addDays, errorText } from "../../contracts/index.js";
import { REQUEST_MS } from "../../contracts/limits.js";
import type {
  Call,
  DailyBar,
  DailyBars,
  DataProvider,
  Instrument,
  InstrumentMatch,
  Quote,
} from "../capabilities.js";
import { DataError } from "../errors.js";
import { isInstrumentKey, parseInstrument } from "../instrument-key.js";
import { searchSeries, seriesOf } from "./series.js";
import { technicalsOf } from "./technicals.js";

const NAME = "Yahoo";

/** The venues of US listings, as Yahoo names them. */
const US = ["NMS", "NGM", "NCM", "NAS", "NYQ", "PCX", "BTS", "ASE"];

/** How people name a venue, and the MIC the key is written with. */
const VENUE_ALIASES: Readonly<Record<string, string>> = {
  NSE: "XNSE",
  BSE: "XBOM",
  NYSE: "XNYS",
  NASDAQ: "XNAS",
  AMEX: "XASE",
  LSE: "XLON",
  HKEX: "XHKG",
  JPX: "XTKS",
  TSX: "XTSE",
  ASX: "XASX",
  XETRA: "XETR",
};

/** Yahoo's symbol suffix for a venue, so a symbol spelled its way ("VBL.NS") is read too. */
const SUFFIX_OF_MIC: Readonly<Record<string, string>> = {
  XNSE: ".NS",
  XBOM: ".BO",
  XLON: ".L",
  XHKG: ".HK",
  XTKS: ".T",
  XTSE: ".TO",
  XETR: ".DE",
  XPAR: ".PA",
  XASX: ".AX",
};

/** MIC -> how Yahoo spells a symbol there, and the venues it reports for it. */
const VENUES: Record<string, { spell: (symbol: string) => string; venues: readonly string[] }> = {
  XNAS: { spell: us, venues: ["NMS", "NGM", "NCM", "NAS"] },
  XNYS: { spell: us, venues: ["NYQ"] },
  ARCX: { spell: us, venues: ["PCX"] },
  BATS: { spell: us, venues: ["BTS"] },
  XASE: { spell: us, venues: ["ASE"] },
  // Hong Kong codes are four digits, with their leading zeros.
  XHKG: { spell: (s) => `${/^\d+$/.test(s) ? s.padStart(4, "0") : s}.HK`, venues: ["HKG"] },
  XLON: { spell: (s) => `${s.replaceAll(".", "-")}.L`, venues: ["LSE"] },
  XTKS: { spell: (s) => `${s}.T`, venues: ["JPX"] },
  XTSE: { spell: (s) => `${s.replaceAll(".", "-")}.TO`, venues: ["TOR"] },
  XNSE: { spell: (s) => `${s}.NS`, venues: ["NSI"] },
  XBOM: { spell: (s) => `${s}.BO`, venues: ["BSE"] },
  XETR: { spell: (s) => `${s}.DE`, venues: ["GER"] },
  XPAR: { spell: (s) => `${s}.PA`, venues: ["PAR"] },
  XASX: { spell: (s) => `${s}.AX`, venues: ["ASX"] },
};

function us(symbol: string): string {
  return symbol.replaceAll(".", "-");
}

/** The MIC a Yahoo exchange code belongs to, from the venues the symbol table spells. */
const MIC_OF_VENUE: Readonly<Record<string, string>> = Object.fromEntries(
  Object.entries(VENUES).flatMap(([mic, venue]) => venue.venues.map((code) => [code, mic])),
);

/** The calls of yahoo-finance2 this provider uses, in the shapes it reads. */
export type YahooClient = {
  quote(symbol: string, options?: unknown, module?: { fetchOptions?: RequestInit }): Promise<YahooQuote>;
  chart(
    symbol: string,
    options: { period1: string; period2: string; interval: "1d" | "15m" | "60m" },
    module?: { fetchOptions?: RequestInit },
  ): Promise<YahooChart>;
  search(
    query: string,
    options: { quotesCount: number; newsCount: number },
    module?: { fetchOptions?: RequestInit },
  ): Promise<YahooSearch>;
  quoteSummary(
    symbol: string,
    options: { modules: string[] },
    module?: { fetchOptions?: RequestInit },
  ): Promise<unknown>;
};
type YahooQuote = {
  symbol: string;
  exchange?: string;
  fullExchangeName?: string;
  longName?: string;
  shortName?: string;
  currency?: string;
  quoteType?: string;
  marketState?: string;
  regularMarketPrice?: number;
  regularMarketChange?: number;
  regularMarketChangePercent?: number;
  regularMarketTime?: Date;
  regularMarketPreviousClose?: number;
  regularMarketOpen?: number;
  regularMarketDayHigh?: number;
  regularMarketDayLow?: number;
  regularMarketVolume?: number;
  fiftyTwoWeekLow?: number;
  fiftyTwoWeekHigh?: number;
  marketCap?: number;
  exchangeTimezoneName?: string;
};
type YahooChart = {
  meta: {
    symbol: string;
    currency?: string | null;
    exchangeName?: string;
    fullExchangeName?: string;
    longName?: string;
    shortName?: string;
    exchangeTimezoneName?: string;
    firstTradeDate?: Date | null;
    currentTradingPeriod?: { regular?: { start?: Date; end?: Date } };
    regularMarketPrice?: number;
    regularMarketOpen?: number;
    regularMarketDayHigh?: number;
    regularMarketDayLow?: number;
    regularMarketVolume?: number;
    regularMarketTime?: Date;
  };
  quotes: {
    date: Date;
    open?: number | null;
    high?: number | null;
    low?: number | null;
    close?: number | null;
    volume?: number | null;
    adjclose?: number | null;
  }[];
};
type YahooSearch = {
  quotes?: {
    symbol?: string;
    exchange?: string;
    longname?: string;
    shortname?: string;
    quoteType?: string;
    isYahooFinance?: boolean;
  }[];
};

/** What Yahoo calls a listed kind of instrument, in the words the search results use. */
const SEARCH_TYPES: Readonly<Record<string, string>> = {
  EQUITY: "stock",
  ETF: "etf",
  INDEX: "index",
  MUTUALFUND: "fund",
};

/** How many listings a search asks Yahoo for, its own order of relevance kept. */
const SEARCH_COUNT = 10;

export function yahooProvider(
  options: { client?: YahooClient; fetch?: typeof globalThis.fetch; now?: () => Date } = {},
) {
  const client = options.client ?? defaultClient(options.fetch);
  const now = options.now ?? (() => new Date());
  const daily = async (symbol: string, window: { from: string; to: string }, signal?: AbortSignal) => {
    const listing = listingOf(symbol);
    // A week past `to` shows whether its last session is final (a later one exists).
    const answer = await called(() =>
      client.chart(
        listing.yahoo,
        { period1: window.from, period2: addDays(window.to, 8), interval: "1d" },
        { fetchOptions: signal ? { signal } : {} },
      ),
    );
    if (listing.venues && !listing.venues.includes(answer.meta.exchangeName ?? ""))
      throw elsewhere(symbol, answer.meta.fullExchangeName);
    return bars(answer, window, now());
  };
  // Yahoo keeps about 60 days of 15-minute bars; older asks are clamped to that.
  const intraday = async (
    symbol: string,
    query: { interval: "15m" | "1h"; start: string; end?: string },
    signal?: AbortSignal,
  ) => {
    const listing = listingOf(symbol);
    const clock = now();
    const last = query.end ? new Date(`${query.end}T23:59:59Z`) : clock;
    const asked = new Date(`${query.start.length <= 10 ? `${query.start}T00:00:00Z` : query.start}`);
    const floor = new Date(last.getTime() - 59 * 24 * 60 * 60 * 1000);
    const from = asked < floor ? floor : asked;
    const answer = await called(() =>
      client.chart(
        listing.yahoo,
        {
          period1: from.toISOString(),
          period2: new Date(last.getTime() + 24 * 60 * 60 * 1000).toISOString(),
          interval: query.interval === "1h" ? "60m" : "15m",
        },
        { fetchOptions: signal ? { signal } : {} },
      ),
    );
    if (listing.venues && !listing.venues.includes(answer.meta.exchangeName ?? ""))
      throw elsewhere(symbol, answer.meta.fullExchangeName);
    const zone = answer.meta.exchangeTimezoneName;
    const sessionEnd = answer.meta.currentTradingPeriod?.regular?.end;
    const today = localDate(clock, zone);
    const all = answer.quotes
      .filter((row) => Number.isFinite(row.close as number) && row.close !== null)
      .map((row) => {
        const date = localDate(row.date, zone);
        const under = date === today && (!sessionEnd || clock < sessionEnd);
        return {
          start: row.date.toISOString(),
          date,
          open: row.open ?? null,
          high: row.high ?? null,
          low: row.low ?? null,
          close: row.close as number,
          volume: row.volume ?? null,
          revision: under ? ("provisional" as const) : ("final" as const),
        };
      });
    const kept = all.filter(
      (bar) => bar.date >= query.start.slice(0, 10) && (!query.end || bar.date <= query.end),
    );
    return {
      instrument: instrumentOf(answer.meta),
      price_basis: "as traded",
      bars: kept,
      missing_sessions: 0,
      incomplete_because:
        asked < floor ? "Yahoo keeps about 60 days of intraday bars; the window was clamped" : null,
      history_from: from.toISOString().slice(0, 10),
      earlier_end: null,
    };
  };
  const single = async (symbol: string, call?: Call): Promise<Quote> => {
    const listing = listingOf(symbol);
    const answer = await called(() =>
      client.quote(listing.yahoo, {}, { fetchOptions: call?.signal ? { signal: call.signal } : {} }),
    );
    // An empty answer is how Yahoo says it has no such listing.
    if (!answer) throw new DataError("no_data", `Yahoo has no quote for ${symbol}`, { source: NAME });
    if (listing.venues && !listing.venues.includes(answer.exchange ?? ""))
      throw elsewhere(symbol, answer.fullExchangeName);
    return quote(answer);
  };
  // Securities only: the kinds listed on an exchange, which are what Yahoo's search returns.
  const search = async (query: string, kind: string | undefined, call?: Call): Promise<InstrumentMatch[]> => {
    if (kind !== undefined && kind !== "security") return [];
    const answer = await called(() =>
      client.search(
        query,
        { quotesCount: SEARCH_COUNT, newsCount: 0 },
        { fetchOptions: call?.signal ? { signal: call.signal } : {} },
      ),
    );
    const found = (answer.quotes ?? []).flatMap((one) => {
      const match = matchOf(one);
      return match ? [match] : [];
    });
    const series = searchSeries(query).map(({ id, series: one }) => ({
      key: `series:${id}`,
      name: one.name,
      type: one.kind,
      listing_state: "listed",
      serves: ["quotes", "priceHistory", "technicals"] as InstrumentMatch["serves"],
    }));
    // Yahoo's search does not read a venue in the query; its symbols do, so ask the listing directly.
    const securities = found.length ? found : await askedByVenue(query, call);
    return [...securities, ...series];
  };
  const askedByVenue = async (query: string, call?: Call): Promise<InstrumentMatch[]> => {
    const words = query.split(/[\s,;()]+/).filter(Boolean);
    const venue = words
      .map((word) => VENUE_ALIASES[word.toUpperCase()])
      .find((mic): mic is string => Boolean(mic));
    const ticker = words.find(
      (word) => /^[A-Za-z0-9][A-Za-z0-9.&-]{0,14}$/.test(word) && !VENUE_ALIASES[word.toUpperCase()],
    );
    const suffix = Object.entries(SUFFIX_OF_MIC).find(([, one]) => ticker?.toUpperCase().endsWith(one));
    const mic = venue ?? suffix?.[0];
    const code = ticker && suffix ? ticker.slice(0, -suffix[1].length) : ticker;
    if (!mic || !code) return [];
    const key = `${mic}:${code.toUpperCase()}`;
    if (!isInstrumentKey(key)) return [];
    let answer: YahooQuote | undefined;
    try {
      const listing = listingOf(key);
      answer = await client.quote(
        listing.yahoo,
        {},
        { fetchOptions: call?.signal ? { signal: call.signal } : {} },
      );
      if (!answer || (listing.venues && !listing.venues.includes(answer.exchange ?? ""))) return [];
    } catch {
      // A venue the source could not answer for is no find here; the call itself was fine.
      return [];
    }
    return [
      {
        key,
        name: answer.longName ?? answer.shortName ?? null,
        type: (answer.quoteType && SEARCH_TYPES[answer.quoteType]) ?? "stock",
        listing_state: "listed",
        serves: ["quotes", "priceHistory"],
      },
    ];
  };
  const summaryOf = async (
    instrument: string,
    modules: string[],
    call?: Call,
  ): Promise<Record<string, unknown>> => {
    const listing = listingOf(instrument);
    const raw = await called(() =>
      client.quoteSummary(
        listing.yahoo,
        { modules },
        { fetchOptions: call?.signal ? { signal: call.signal } : {} },
      ),
    );
    const holder = raw as { quoteSummary?: { result?: unknown[] } } | undefined;
    const result = holder?.quoteSummary?.result?.[0] ?? holder;
    if (!result || typeof result !== "object") {
      throw new DataError("no_data", `Yahoo has no ${modules.join(", ")} for ${instrument}`, {
        source: NAME,
      });
    }
    return result as Record<string, unknown>;
  };
  const number = (value: unknown): number | null => (typeof value === "number" ? value : null);
  const analyst = async (instrument: string, call?: Call) => {
    const result = await summaryOf(
      instrument,
      [
        "financialData",
        "recommendationTrend",
        "price",
        "defaultKeyStatistics",
        "summaryDetail",
        "earningsTrend",
      ],
      call,
    );
    const data = (result.financialData ?? {}) as Record<string, unknown>;
    const price = (result.price ?? {}) as Record<string, unknown>;
    const stats = (result.defaultKeyStatistics ?? {}) as Record<string, unknown>;
    const detail = (result.summaryDetail ?? {}) as Record<string, unknown>;
    const trendRows = ((result.recommendationTrend as { trend?: Record<string, unknown>[] } | undefined)
      ?.trend ?? []) as Record<string, unknown>[];
    const trend = trendRows[0] ?? {};
    const estimates = ((result.earningsTrend as { trend?: Record<string, unknown>[] } | undefined)?.trend ??
      []) as Record<string, unknown>[];
    const period = (name: string) => estimates.find((one) => one.period === name);
    const fiscalEnd = (name: string) => {
      const end = period(name)?.endDate;
      if (end instanceof Date && Number.isFinite(end.getTime())) return end.toISOString().slice(0, 10);
      return typeof end === "string" && /^\d{4}-\d{2}-\d{2}$/.test(end) ? end : null;
    };
    const percent = (value: unknown): number | null => {
      if (typeof value !== "number" || !Number.isFinite(value)) return null;
      return Math.round((Math.abs(value) < 5 ? value * 100 : value) * 100) / 100;
    };
    return {
      recommendation: data.recommendationKey ?? null,
      analysts: number(data.numberOfAnalystOpinions),
      target_mean_price: number(data.targetMeanPrice),
      target_high_price: number(data.targetHighPrice),
      target_low_price: number(data.targetLowPrice),
      target_median_price: number(data.targetMedianPrice),
      rating_distribution: {
        strong_buy: number(trend.strongBuy),
        buy: number(trend.buy),
        hold: number(trend.hold),
        sell: number(trend.sell),
        strong_sell: number(trend.strongSell),
      },
      trailing_pe: number(detail.trailingPE),
      forward_pe: number(detail.forwardPE),
      trailing_eps: number(stats.trailingEps),
      forward_eps: number(stats.forwardEps),
      dividend_yield_pct: percent(detail.dividendYield),
      market_cap: number(price.marketCap),
      enterprise_value: number(stats.enterpriseValue),
      ebitda: number(data.ebitda),
      total_debt: number(data.totalDebt),
      total_cash: number(data.totalCash),
      free_cashflow: number(data.freeCashflow),
      operating_cashflow: number(data.operatingCashflow),
      total_revenue: number(data.totalRevenue),
      profit_margin_pct: percent(data.profitMargins),
      return_on_equity_pct: percent(data.returnOnEquity),
      book_value_per_share: number(stats.bookValue),
      price_to_book: number(stats.priceToBook),
      shares_outstanding: number(stats.sharesOutstanding),
      eps_growth_pct: {
        current_year: percent(period("0y")?.growth),
        next_year: percent(period("+1y")?.growth),
        long_term_5y: percent(period("+5y")?.growth),
      },
      eps_estimate: {
        current_year: number((period("0y")?.earningsEstimate as { avg?: unknown } | undefined)?.avg),
        next_year: number((period("+1y")?.earningsEstimate as { avg?: unknown } | undefined)?.avg),
      },
      eps_fiscal_end: { current_year: fiscalEnd("0y"), next_year: fiscalEnd("+1y") },
      eps_analysts: {
        current_year: number(
          (period("0y")?.earningsEstimate as { numberOfAnalysts?: unknown })?.numberOfAnalysts,
        ),
        next_year: number(
          (period("+1y")?.earningsEstimate as { numberOfAnalysts?: unknown })?.numberOfAnalysts,
        ),
      },
      currency: price.currency ?? null,
      as_of: new Date().toISOString(),
    };
  };
  const calendar = async (instrument: string, call?: Call) => {
    const result = await summaryOf(instrument, ["calendarEvents"], call);
    const events = (result.calendarEvents ?? {}) as Record<string, unknown>;
    const day = (value: unknown): string | null => {
      if (typeof value !== "string" && !(value instanceof Date)) return null;
      return new Date(value as string | Date).toISOString().slice(0, 10);
    };
    const dates = (events.earningsDate ?? []) as unknown[];
    const earnings = (events.earnings ?? {}) as Record<string, unknown>;
    const erDates = (earnings.earningsDate ?? dates) as unknown[];
    const earningsDate = day(erDates[0]);
    return {
      earnings: earningsDate
        ? {
            earnings_date: earningsDate,
            eps_estimate: number(earnings.earningsAverage),
            revenue_estimate: number(earnings.revenueAverage),
            is_estimate:
              typeof earnings.isEarningsDateEstimate === "boolean" ? earnings.isEarningsDateEstimate : null,
          }
        : "no next date announced yet",
      earnings_call_date: day((earnings.earningsCallDate as unknown[] | undefined)?.[0]),
      ex_dividend_date: day(events.exDividendDate),
      dividend_date: day(events.dividendDate),
      as_of: new Date().toISOString(),
    };
  };

  return {
    name: NAME,
    capabilities: {
      quotes: {
        quote: single,
        // One by one: a listing that has no quote is said, and the rest stand.
        many: async (keys, call?) => {
          const answers = await Promise.allSettled(keys.map((key) => single(key, call)));
          // None answered: the source's own failure is the answer, as for one quote.
          const first = answers[0];
          if (first?.status === "rejected" && answers.every((answer) => answer.status === "rejected")) {
            throw first.reason;
          }
          return {
            quotes: answers.flatMap((answer, i) =>
              answer.status === "fulfilled" ? [{ instrument: keys[i] as string, quote: answer.value }] : [],
            ),
            errors: answers.flatMap((answer, i) =>
              answer.status === "rejected"
                ? [
                    {
                      instrument: keys[i] as string,
                      message: errorText(answer.reason),
                      ...(answer.reason instanceof DataError ? { kind: answer.reason.kind } : {}),
                    },
                  ]
                : [],
            ),
          };
        },
      },
      priceHistory: {
        daily: (symbol, window, call?) => daily(symbol, window, call?.signal),
        intraday: (symbol, query, call?) => intraday(symbol, query, call?.signal),
        // Both listings from Yahoo, or neither.
        dailyPair: async ([first, second], window, call?) => [
          await daily(first, window, call?.signal),
          await daily(second, window, call?.signal),
        ],
      },
      technicals: {
        latest: async (instrument, call?) => {
          const to = new Date().toISOString().slice(0, 10);
          return technicalsOf(await daily(instrument, { from: addDays(to, -400), to }, call?.signal));
        },
      },
      profiles: {
        analyst: (instrument, call?) => analyst(instrument, call),
        calendar: (instrument, call?) => calendar(instrument, call),
      },
      instruments: { search },
    },
  } satisfies DataProvider;
}

function defaultClient(fetchImpl: typeof globalThis.fetch = fetch): YahooClient {
  const silent = { info() {}, warn() {}, error() {}, debug() {}, dir() {} };
  return new YahooFinance({
    suppressNotices: ["yahooSurvey", "ripHistorical"],
    logger: silent,
    fetch: answeredOrThrown(fetchImpl),
  } as never) as unknown as YahooClient;
}

/**
 * Every request to Yahoo ends within its time (the answer's body included), and Yahoo's API answers
 * that are not OK become errors carrying their status before the library reads them; the library
 * would otherwise print the request to the terminal.
 */
export function answeredOrThrown(
  fetchImpl: typeof globalThis.fetch,
  timeoutMs: number = REQUEST_MS.yahoo,
): typeof globalThis.fetch {
  // A wrapper lacks the `preconnect` that Bun's fetch type adds, so it is asserted to the fetch type.
  return (async (input, init) => {
    const deadline = AbortSignal.timeout(timeoutMs);
    const signal = init?.signal ? AbortSignal.any([init.signal, deadline]) : deadline;
    const response = await fetchImpl(input, { ...init, signal });
    const url = new URL(input instanceof Request ? input.url : String(input));
    if (!response.ok && /^query\d\.finance\.yahoo\.com$/.test(url.hostname)) {
      throw Object.assign(new Error(`HTTP ${response.status}`), { code: response.status });
    }
    return response;
  }) as typeof globalThis.fetch;
}

/** How Yahoo spells `symbol`, and the venues its listing may be on (none when a series has no venue). */
function listingOf(key: string): { yahoo: string; venues: readonly string[] | null } {
  const { kind, id: symbol } = parseInstrument(key);
  // Indices, currencies and commodity futures are quoted by Yahoo under symbols of their own.
  if (kind === "series") {
    const series = seriesOf(symbol);
    if (!series) {
      throw new DataError("unsupported", `Yahoo has no series ${key}`, { source: NAME });
    }
    return { yahoo: series.symbol, venues: null };
  }
  if (kind === "fx") {
    // A pair is quoted as <BASE><QUOTE>=X, six letters only.
    if (!/^[A-Z]{6}$/.test(symbol)) {
      throw new DataError("unsupported", `Yahoo has no pair ${key}`, { source: NAME });
    }
    return { yahoo: `${symbol}=X`, venues: null };
  }
  if (kind !== "security") {
    throw new DataError("unsupported", `Yahoo serves listed securities only, not ${key}`, { source: NAME });
  }
  const [mic, code] = symbol.includes(":") ? (symbol.split(":", 2) as [string, string]) : [undefined, symbol];
  if (mic) {
    // "NSE:VBL", "XNSE:VBL" and a MIC alike are read.
    const resolved = VENUE_ALIASES[mic.toUpperCase()] ?? mic.toUpperCase();
    const venue = VENUES[resolved];
    if (!venue) {
      throw new DataError("unsupported", `Yahoo has no symbol for ${symbol}`, { source: NAME });
    }
    return { yahoo: venue.spell(code), venues: venue.venues };
  }
  // A symbol spelled the way Yahoo spells it ("VBL.NS", "VOD.L") names its venue itself.
  const spelled = Object.entries(SUFFIX_OF_MIC).find(([, one]) => symbol.toUpperCase().endsWith(one));
  if (spelled) {
    const venue = VENUES[spelled[0]];
    if (venue) return { yahoo: symbol.toUpperCase(), venues: venue.venues };
  }
  return { yahoo: us(symbol), venues: US };
}

/** A search result as the listing it names, or none when it is not a security Yahoo can be asked for. */
function matchOf(quote: NonNullable<YahooSearch["quotes"]>[number]): InstrumentMatch | null {
  const symbol = quote.symbol;
  const type = quote.quoteType ? SEARCH_TYPES[quote.quoteType] : undefined;
  const mic = quote.exchange ? MIC_OF_VENUE[quote.exchange] : undefined;
  if (!symbol || quote.isYahooFinance === false || !type || !mic) return null;
  const suffix = SUFFIX_OF_MIC[mic];
  const code = suffix && symbol.toUpperCase().endsWith(suffix) ? symbol.slice(0, -suffix.length) : symbol;
  const key = `${mic}:${code.toUpperCase()}`;
  if (!code || !isInstrumentKey(key)) return null;
  return {
    key,
    name: quote.longname ?? quote.shortname ?? null,
    type,
    listing_state: "listed",
    serves: ["quotes", "priceHistory"],
  };
}

function elsewhere(symbol: string, venue: string | undefined): DataError {
  return new DataError("unsupported", `Yahoo's ${symbol} is a listing on ${venue ?? "another venue"}`, {
    source: NAME,
  });
}

/** A yahoo-finance2 failure as a DataError: unknown symbols are no data; anything else is the source's. */
async function called<T>(work: () => Promise<T>): Promise<T> {
  try {
    return await work();
  } catch (cause) {
    const error = cause as { name?: string; message?: string; code?: number | string };
    const text = String(error?.message ?? cause);
    const status = typeof error?.code === "number" ? error.code : undefined;
    // The HTTP status decides when there is one; the text only when there is not.
    if (status === 429 || (status === undefined && /too many requests/i.test(text))) {
      throw new DataError("rate_limited", "Yahoo is limiting requests", { source: NAME });
    }
    if (status === 404 || (status === undefined && /no data found|delisted|invalid symbol/i.test(text))) {
      throw new DataError("no_data", `Yahoo: ${text}`, { source: NAME });
    }
    const what = error?.name === "AbortError" ? "the request was cancelled" : text;
    throw new DataError("unavailable", `Yahoo could not be read (${what})`, { source: NAME });
  }
}

/** Currencies Yahoo quotes in a minor unit, and the major unit with its scale. */
const MINOR: Record<string, { currency: string; scale: number }> = {
  GBp: { currency: "GBP", scale: 0.01 },
  GBX: { currency: "GBP", scale: 0.01 },
  ZAc: { currency: "ZAR", scale: 0.01 },
  ILA: { currency: "ILS", scale: 0.01 },
};

function instrumentOf(raw: {
  symbol: string;
  longName?: string | undefined;
  shortName?: string | undefined;
  fullExchangeName?: string | undefined;
  currency?: string | null | undefined;
}): Instrument {
  const minor = raw.currency ? MINOR[raw.currency] : undefined;
  return {
    key: raw.symbol,
    name: raw.longName ?? raw.shortName ?? raw.symbol,
    venue: raw.fullExchangeName ?? null,
    currency: minor?.currency ?? raw.currency ?? null,
    ...(minor ? { price_scale: minor.scale } : {}),
  };
}

function quote(raw: YahooQuote): Quote {
  const date = raw.regularMarketTime ? localDate(raw.regularMarketTime, raw.exchangeTimezoneName) : null;
  return {
    instrument: instrumentOf(raw),
    quote_kind: raw.marketState === "REGULAR" ? "last" : "last_close",
    price: raw.regularMarketPrice ?? null,
    price_basis: "as traded",
    price_time: raw.regularMarketTime?.toISOString() ?? null,
    session_date: date,
    market_state: raw.marketState?.toLowerCase() ?? null,
    previous_close: raw.regularMarketPreviousClose ?? null,
    change: raw.regularMarketChange ?? null,
    change_percent: raw.regularMarketChangePercent ?? null,
    day: {
      open: raw.regularMarketOpen ?? null,
      high: raw.regularMarketDayHigh ?? null,
      low: raw.regularMarketDayLow ?? null,
      volume: raw.regularMarketVolume ?? null,
    },
    range_52w: { low: raw.fiftyTwoWeekLow ?? null, high: raw.fiftyTwoWeekHigh ?? null },
    market_cap: raw.marketCap ?? null,
  };
}

function bars(answer: YahooChart, { from, to }: { from: string; to: string }, now: Date): DailyBars {
  const zone = answer.meta.exchangeTimezoneName;
  const sessionEnd = answer.meta.currentTradingPeriod?.regular?.end;
  const today = localDate(now, zone);
  const all = answer.quotes
    .map((row) => ({ row, date: localDate(row.date, zone) }))
    // The session under way is not a daily bar yet.
    .filter(({ date }) => !(date === today && (!sessionEnd || now < sessionEnd)));
  const latest = all.at(-1)?.date;
  let left = 0;
  const shown: DailyBar[] = [];
  for (const { row, date } of all) {
    if (date < from || date > to) continue;
    const { close, adjclose } = row;
    if (!Number.isFinite(close) || !Number.isFinite(adjclose) || close === 0) {
      left++;
      continue;
    }
    const factor = (adjclose as number) / (close as number);
    const scaled = (value: number | null | undefined) =>
      typeof value === "number" && Number.isFinite(value) ? value * factor : null;
    shown.push({
      date,
      open: scaled(row.open),
      high: scaled(row.high),
      low: scaled(row.low),
      close: adjclose as number,
      volume: row.volume ?? null,
      // Yahoo does not say when a bar is final; one with a later completed session after it is taken as final.
      revision: latest !== undefined && date < latest ? "final" : "provisional",
    });
  }
  const first = answer.meta.firstTradeDate ? localDate(answer.meta.firstTradeDate, zone) : undefined;
  // A last trade is not a published daily bar. Leave missing sessions visible in coverage.
  return {
    instrument: instrumentOf(answer.meta),
    price_basis: "split_dividend_adjusted",
    bars: shown,
    coverage: {
      from: shown[0]?.date ?? null,
      through: shown.at(-1)?.date ?? null,
      // Yahoo does not say whether every session is accounted for.
      complete: null,
      missing_sessions: left,
    },
    earlier_end: first !== undefined && first < from ? addDays(from, -1) : null,
  };
}

/** The date of `instant` at the exchange (UTC when the zone is unknown). */
function localDate(instant: Date, zone: string | undefined): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: zone ?? "UTC" }).format(instant);
}
