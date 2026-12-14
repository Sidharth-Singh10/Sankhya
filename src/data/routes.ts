// Copyright 2026 Tauric Research
// SPDX-License-Identifier: Apache-2.0
/**
 * The one place that says which providers serve each capability, in order: Tauric first, then Yahoo
 * where Yahoo serves it (quotes and daily price history); prediction-market odds come from Polymarket.
 * A provider that is not configured, or does not implement the method asked, is skipped.
 */
import type { Capability } from "./capabilities.js";

export type ProviderName = "tauric" | "yahoo" | "polymarket" | "nse" | "india";

export const ROUTES: { readonly [Name in Capability]: readonly ProviderName[] } = {
  quotes: ["tauric", "yahoo"],
  priceHistory: ["tauric", "yahoo"],
  statements: ["tauric"],
  filings: ["tauric"],
  news: ["tauric"],
  // Yahoo carries the consensus and the calendar for listings outside the US too; the profile itself
  // stays with Tauric, which is the only source that has one.
  profiles: ["yahoo", "tauric"],
  ownership: ["tauric"],
  corporateActions: ["tauric"],
  // Computed from daily bars, so it needs no key and covers every venue the price tools reach.
  technicals: ["yahoo", "tauric"],
  macroSeries: ["india", "tauric"],
  // NSE's symbol list names every Indian listing, with its ISIN; Yahoo quotes and searches the rest.
  instruments: ["nse", "tauric", "yahoo"],
  syntheses: ["tauric"],
  crossSections: ["tauric"],
  markets: ["tauric"],
  predictionMarkets: ["polymarket"],
};
