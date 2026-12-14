// Copyright 2026 Tauric Research
// SPDX-License-Identifier: Apache-2.0
/**
 * NSE's list of listed equities, as an instrument source: symbol, company name and ISIN. It serves
 * search only — prices come from whichever provider quotes the key (XNSE:SYMBOL). The list is public
 * (nsearchives.nseindia.com) and cached for a day; a failed refresh keeps the last copy, and a search
 * with no copy says so rather than guessing a symbol.
 */
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import type { DataProvider, InstrumentMatch } from "../capabilities.js";
import { DataError } from "../errors.js";

const NAME = "NSE";
const LIST_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv";
const CACHE_DIR = join(homedir(), ".cache", "tradingagents");
const CACHE_FILE = join(CACHE_DIR, "nse-equity-list.csv");
const MAX_AGE_MS = 24 * 60 * 60 * 1000;
/** How long a failed refresh is remembered before asking again. */
const RETRY_MS = 10 * 60 * 1000;

type Row = { symbol: string; name: string; isin: string | null };

let rows: Row[] | undefined;
let fetchedAt = 0;
let failedAt = 0;

/** The CSV's fields, quotes included (company names may hold commas). */
function fields(line: string): string[] {
  const out: string[] = [];
  let value = "";
  let quoted = false;
  for (const char of line) {
    if (char === '"') quoted = !quoted;
    else if (char === "," && !quoted) {
      out.push(value);
      value = "";
    } else value += char;
  }
  out.push(value);
  return out;
}

function parse(csv: string): Row[] {
  const lines = csv.split(/\r?\n/).filter(Boolean);
  const header = fields(lines[0] as string).map((one) => one.trim().toUpperCase());
  const at = (name: string) => header.indexOf(name);
  const symbolAt = at("SYMBOL");
  const nameAt = at("NAME OF COMPANY");
  const isinAt = at("ISIN NUMBER");
  if (symbolAt < 0 || nameAt < 0) return [];
  return lines.slice(1).flatMap((line) => {
    const parts = fields(line);
    const symbol = (parts[symbolAt] ?? "").trim().toUpperCase();
    const company = (parts[nameAt] ?? "").trim();
    if (!symbol || !company) return [];
    return [{ symbol, name: company, isin: (parts[isinAt] ?? "").trim() || null }];
  });
}

async function load(): Promise<Row[]> {
  if (rows && Date.now() - fetchedAt < MAX_AGE_MS) return rows;
  if (Date.now() - failedAt < RETRY_MS && rows) return rows;
  const fresh = async (): Promise<Row[]> => {
    const response = await fetch(LIST_URL, {
      headers: { "User-Agent": "Mozilla/5.0 (tradingagents)" },
      signal: AbortSignal.timeout(20_000),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const csv = await response.text();
    const parsed = parse(csv);
    if (!parsed.length) throw new Error("the list was empty");
    return parsed;
  };
  try {
    const parsed = await fresh();
    rows = parsed;
    fetchedAt = Date.now();
    await mkdir(CACHE_DIR, { recursive: true });
    await writeFile(CACHE_FILE, JSON.stringify({ fetchedAt, rows: parsed }));
    return parsed;
  } catch (error) {
    failedAt = Date.now();
    if (rows) return rows;
    try {
      const cached = JSON.parse(await readFile(CACHE_FILE, "utf8")) as { fetchedAt: number; rows: Row[] };
      if (cached.rows?.length) {
        rows = cached.rows;
        fetchedAt = cached.fetchedAt;
        return rows;
      }
    } catch {
      // no cache either: the search says the list is unavailable
    }
    throw new DataError("unavailable", `the NSE list could not be read (${String(error)})`, { source: NAME });
  }
}

const norm = (text: string) =>
  text
    .toUpperCase()
    .replace(/[^A-Z0-9&.-]+/g, " ")
    .trim();

function score(row: Row, query: string): number | null {
  const symbol = row.symbol;
  const name = norm(row.name);
  if (symbol === query) return 0;
  if (symbol.startsWith(query)) return 1;
  const words = query.split(" ").filter(Boolean);
  if (words.length && words.every((word) => name.includes(word))) return 2;
  if (name.includes(query)) return 3;
  return null;
}

export function nseProvider(): DataProvider {
  return {
    name: NAME,
    capabilities: {
      instruments: {
        search: async (query: string, kind: string | undefined): Promise<InstrumentMatch[]> => {
          if (kind !== undefined && kind !== "security") return [];
          const text = norm(query);
          if (text.length < 2) return [];
          const list = await load();
          const found: { row: Row; rank: number }[] = [];
          for (const row of list) {
            const rank = score(row, text);
            if (rank !== null) found.push({ row, rank });
          }
          return found
            .sort((a, b) => a.rank - b.rank || a.row.symbol.localeCompare(b.row.symbol))
            .slice(0, 8)
            .map(({ row }) => ({
              key: `XNSE:${row.symbol}`,
              name: row.name,
              type: "stock",
              listing_state: "listed",
              isin: row.isin,
              serves: ["quotes", "priceHistory", "technicals"],
            }));
        },
      },
    },
  };
}
