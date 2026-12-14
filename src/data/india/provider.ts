// Copyright 2026 Tauric Research
// SPDX-License-Identifier: Apache-2.0
/**
 * India's macro series: the RBI's current policy rates (read from its public home page) and consumer
 * prices (IMF IFS, monthly, through DBnomics). Rates are a snapshot with no publication date on the
 * page, so they are labelled as current and carry the page as evidence; inflation carries its own
 * period, and its lag is whatever the IMF's last release is. Nothing here is interpolated or dated
 * forward: a value that is not published is not answered.
 */
import type { DataProvider, SeriesMeta, SeriesObservations } from "../capabilities.js";
import { DataError } from "../errors.js";

const NAME = "India (RBI, IMF)";
const RBI_URL = "https://www.rbi.org.in/";
const DBNOMICS = "https://api.db.nomics.world/v22/series/IMF/IFS/M.IN.PCPI_IX?observations=1";
const TIMEOUT = 20_000;

const CPI: SeriesMeta = {
  key: "in.prices.cpi",
  name: "India consumer price index (all items, index)",
  shape: "line",
  frequency: "monthly",
  seasonal_adjustment: "not seasonally adjusted",
  unit: { kind: "index" },
  as_published: { unit: "index", frequency: "monthly", seasonal_adjustment: "not seasonally adjusted" },
};

/** The rates on the RBI's page, as its table names them. */
const RATES: { key: string; name: string; label: string }[] = [
  { key: "in.rates.repo", name: "RBI policy repo rate", label: "Policy Repo Rate" },
  {
    key: "in.rates.sdf",
    name: "RBI standing deposit facility rate",
    label: "Standing Deposit Facility Rate",
  },
  {
    key: "in.rates.msf",
    name: "RBI marginal standing facility rate",
    label: "Marginal Standing Facility Rate",
  },
  { key: "in.rates.bank", name: "RBI bank rate", label: "Bank Rate" },
  { key: "in.rates.crr", name: "RBI cash reserve ratio", label: "Cash Reserve Ratio" },
  { key: "in.rates.slr", name: "RBI statutory liquidity ratio", label: "Statutory Liquidity Ratio" },
];

const CATALOG: SeriesMeta[] = [
  ...RATES.map((rate) => ({
    key: rate.key,
    name: rate.name,
    shape: "line",
    frequency: "current",
    unit: { kind: "percent" },
    as_published: { unit: "percent", frequency: "current" },
  })),
  CPI,
];

const bare = (key: string) => key.replace(/^series:/, "");

async function textOf(url: string): Promise<string> {
  const response = await fetch(url, {
    headers: { "User-Agent": "Mozilla/5.0 (tradingagents)" },
    signal: AbortSignal.timeout(TIMEOUT),
  });
  if (!response.ok)
    throw new DataError("unavailable", `${NAME}: HTTP ${response.status} from ${url}`, { source: NAME });
  return response.text();
}

/** The RBI page as words: tags and entities flattened, so its table reads as lines. */
function flatten(html: string): string {
  return html
    .replace(/<script[\s\S]*?<\/script>/gi, " ")
    .replace(/<style[\s\S]*?<\/style>/gi, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;?/gi, " ")
    .replace(/&amp;/gi, "&")
    .replace(/&#8217;|&rsquo;/gi, "'")
    .replace(/\s+/g, " ");
}

function ratesFrom(page: string): Record<string, number> {
  const flat = flatten(page);
  const out: Record<string, number> = {};
  for (const rate of RATES) {
    const escaped = rate.label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const match = new RegExp(`${escaped}\\s*:?\\s*([0-9]+(?:\\.[0-9]+)?)\\s*%`, "i").exec(flat);
    if (match) out[rate.key] = Number(match[1]);
  }
  return out;
}

async function cpi(end: string | undefined, limit: number): Promise<SeriesObservations> {
  const answer = (await textOf(DBNOMICS).then(JSON.parse)) as {
    series?: { docs?: { period?: string[]; value?: (number | null)[] }[] };
  };
  const doc = answer.series?.docs?.[0];
  if (!doc?.period || !doc.value) {
    throw new DataError("unavailable", `${NAME}: the IMF series came back empty`, { source: NAME });
  }
  const eligible = doc.period
    .map((period, i) => ({ period, value: doc.value?.[i] ?? null }))
    .filter((row) => row.value !== null && (!end || `${row.period}-01` <= end));
  const rows = eligible.slice(-limit);
  const earlier = eligible.at(-limit - 1);
  return {
    series: CPI,
    coverage: { earlier_end: earlier ? `${earlier.period}-01` : null },
    observations: rows.map((row) => ({
      value: row.value,
      status: "as published",
      known_from: null,
      evidence: "IMF International Financial Statistics via DBnomics",
      period: { kind: "month", start: `${row.period}-01`, label: row.period },
    })),
  };
}

export function indiaMacroProvider(): DataProvider {
  return {
    name: NAME,
    capabilities: {
      macroSeries: {
        search: async (query: string, _call?: { signal?: AbortSignal }): Promise<SeriesMeta[]> => {
          const words = query
            .toLowerCase()
            .split(/[^a-z0-9]+/)
            .filter(Boolean);
          if (!words.length) return [];
          return CATALOG.filter((series) => {
            const haystack = `india ${series.key} ${series.name}`.toLowerCase();
            return words.every((word) => haystack.includes(word));
          });
        },
        observations: async (key: string, query: { limit: number; end?: string }) => {
          const id = bare(key);
          if (id === CPI.key) return cpi(query.end, query.limit);
          const rate = RATES.find((one) => one.key === id);
          if (!rate) {
            // Not one of ours: the source after this one is asked.
            throw new DataError("unsupported", `${NAME} has no series ${key}`, { source: NAME });
          }
          const values = ratesFrom(await textOf(RBI_URL));
          const value = values[id];
          if (value === undefined) {
            throw new DataError("no_data", `${NAME}: ${rate.label} is not on the RBI page today`, {
              source: NAME,
            });
          }
          const today = new Date().toISOString().slice(0, 10);
          return {
            series: CATALOG.find((one) => one.key === id) as SeriesMeta,
            observations: [
              {
                value,
                status: "current, as published (the page carries no date)",
                known_from: null,
                evidence: RBI_URL,
                period: { kind: "day", start: today, label: "current" },
              },
            ],
          };
        },
      },
    },
  };
}
