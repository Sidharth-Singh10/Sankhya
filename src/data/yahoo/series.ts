// Copyright 2026 Tauric Research
// SPDX-License-Identifier: Apache-2.0
/**
 * Market series Yahoo quotes by a symbol of its own: indices, currencies and the commodity futures
 * people watch as prices. They are keyed as series (`series:in.equity_index.nifty_50`) so the price
 * tools read them the same way as any other series; a key not listed here is another source's.
 */

export type YahooSeries = {
  /** The symbol Yahoo serves it by. */
  symbol: string;
  /** What it is, as the data tools name it. */
  name: string;
  /** "index", "currency" or "future". */
  kind: string;
};

export const SERIES: Readonly<Record<string, YahooSeries>> = {
  // India
  "in.equity_index.nifty_50": { symbol: "^NSEI", name: "Nifty 50", kind: "index" },
  "in.equity_index.nifty_bank": { symbol: "^NSEBANK", name: "Nifty Bank", kind: "index" },
  "in.equity_index.nifty_midcap_50": { symbol: "^NSEMDCP50", name: "Nifty Midcap 50", kind: "index" },
  "in.equity_index.sensex": { symbol: "^BSESN", name: "BSE Sensex", kind: "index" },
  "in.equity_index.india_vix": { symbol: "^INDIAVIX", name: "India VIX", kind: "index" },
  // Currencies
  "fx.usd_inr": { symbol: "INR=X", name: "USD/INR", kind: "currency" },
  "fx.eur_inr": { symbol: "EURINR=X", name: "EUR/INR", kind: "currency" },
  "fx.gbp_inr": { symbol: "GBPINR=X", name: "GBP/INR", kind: "currency" },
  "fx.jpy_inr": { symbol: "JPYINR=X", name: "JPY/INR", kind: "currency" },
  "fx.eur_usd": { symbol: "EURUSD=X", name: "EUR/USD", kind: "currency" },
  "fx.usd_jpy": { symbol: "JPY=X", name: "USD/JPY", kind: "currency" },
  "fx.dxy": { symbol: "DX-Y.NYB", name: "US Dollar Index", kind: "index" },
  // Energy and metals
  "energy.brent_crude": { symbol: "BZ=F", name: "Brent crude", kind: "future" },
  "energy.wti_crude": { symbol: "CL=F", name: "WTI crude", kind: "future" },
  "energy.natural_gas": { symbol: "NG=F", name: "Natural gas", kind: "future" },
  "metals.gold": { symbol: "GC=F", name: "Gold", kind: "future" },
  "metals.silver": { symbol: "SI=F", name: "Silver", kind: "future" },
  "metals.copper": { symbol: "HG=F", name: "Copper", kind: "future" },
  "metals.aluminium": { symbol: "ALI=F", name: "Aluminium", kind: "future" },
  // Agriculture
  "agriculture.sugar_no11": { symbol: "SB=F", name: "Sugar No. 11", kind: "future" },
  "agriculture.corn": { symbol: "ZC=F", name: "Corn", kind: "future" },
  "agriculture.wheat": { symbol: "ZW=F", name: "Wheat", kind: "future" },
  // The US, for comparison
  "us.equity_index.sp500": { symbol: "^GSPC", name: "S&P 500", kind: "index" },
  "us.equity_index.nasdaq_100": { symbol: "^NDX", name: "Nasdaq 100", kind: "index" },
  "us.equity_index.dow_jones": { symbol: "^DJI", name: "Dow Jones Industrial Average", kind: "index" },
  "us.equity_index.russell_2000": { symbol: "^RUT", name: "Russell 2000", kind: "index" },
  "us.equity_index.vix": { symbol: "^VIX", name: "VIX", kind: "index" },
};

/** What a series key names, or undefined when Yahoo does not serve it. */
export function seriesOf(id: string): YahooSeries | undefined {
  return SERIES[id.toLowerCase()];
}

/** The series whose name a query names, best (whole-name) matches first. */
export function searchSeries(query: string, limit = 5): { id: string; series: YahooSeries }[] {
  const text = query.toLowerCase().replace(/\s+/g, " ").trim();
  if (text.length < 3) return [];
  const words = text.split(" ").filter(Boolean);
  return Object.entries(SERIES)
    .map(([id, series]) => {
      const name = series.name.toLowerCase();
      const rank =
        name === text ? 0 : name.startsWith(text) ? 1 : words.every((w) => name.includes(w)) ? 2 : null;
      return rank === null ? null : { id, series, rank };
    })
    .flatMap((one) => (one ? [one] : []))
    .sort((a, b) => a.rank - b.rank)
    .slice(0, limit)
    .map(({ id, series }) => ({ id, series }));
}
