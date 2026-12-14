# Sankhya

**Investment research for Indian equities and ETFs, from the terminal.**

Sankhya brings NSE listings, Indian benchmarks and RBI data into the
[TradingAgents](https://github.com/TauricResearch/TradingAgents) research framework.
Ask a question about a company, compare it with a benchmark, or investigate
portfolio risk. Specialist agents gather evidence while TypeScript tools
calculate indicators, returns and risk measures. Sankhya does not place orders.

## Investment philosophy

> **Accumulate selectively, hold patiently, and reconsider ownership when the underlying business deteriorates.**

Sankhya takes a **five-year or longer** view. It asks two separate questions:
is this a good price to add, and does the investment still deserve a place
in the portfolio?

- **Accumulate selectively.** Look for a margin of safety and confirm the
  entry conditions. A price touching a research zone prompts a check.
- **Hold patiently.** An expensive valuation can put additions on hold
  while the case for owning the business remains intact.
- **Reconsider ownership.** Distinguish a temporary earnings setback from
  lasting damage to earning power, financial strength or competitive position.
  An exit review requires independently verified evidence of a structural
  change. A price decline alone is insufficient.

The [ownership framework](docs/india-data.md#long-term-ownership) tracks
five states: **Accumulate**, **Hold**, **Caution**, **Reassess** and
**Exit review**. The investor makes the final decision.

### Quality at a reasonable price

What growth does today's price require, and can the business deliver it?
The [QARP shadow model](docs/qarp.md) compares that implied growth with
five-year bear, base and bull scenarios. It scores business quality separately
from price and shows how a change in the exit multiple affects returns.
Its alert previews are recorded privately for evaluation.

### Structured investment review (experimental)

The [shadow committee](docs/committee.md) tests whether independent specialist
reports, opposing arguments, rebuttals and three risk perspectives improve
research over a single answer on the same archived evidence. It uses the
v1 research engine and keeps discovery, valuation, ownership and timing separate.

## Architecture

The research CLI works on its own. The diagram shows how the optional
Python modules and a private companion deployment extend it for monitoring.

```mermaid
flowchart TD
    Market["Prices, benchmarks and macro data"] --> Tools["TypeScript data tools"]
    Filings["Exchange filings and issuer reports"] --> Evidence["Python evidence and risk modules"]
    Portfolio["Private holdings and watchlist"] --> Jobs["Hermes scheduler"]
    Tools --> CLI["TradingAgents research CLI"]
    Evidence --> CLI
    Jobs --> CLI
    CLI --> Report["On-demand research report"]
    CLI -->|Scheduled review| Review["Verify proposals against official NSE data"]
    Review --> Entry["Entry rules and invalidations"]
    Review -->|Holdings only| Thesis["Long-term ownership assessment"]
    Review --> QARP["Quality and five-year valuation"]
    QARP --> Shadow["Shadow previews and forecast calibration"]
    Entry --> Monitor["Apply safeguards and suppress duplicate alerts"]
    Thesis --> Monitor
    Monitor --> Alerts["Telegram alerts and summaries"]
    Monitor --> Archive["Private decision history"]
    Archive --> Replay["Signal replay and outcome evaluation"]
```

## Run from source

Use Node.js 22 or later, npm and a supported model provider.

```bash
git clone git@github.com:Sidharth-Singh10/Sankhya.git
cd Sankhya
npm ci
npm run build
node dist/cli/main.js
```

Choose a model during the first interactive session. For an existing API key,
local model or OpenAI-compatible gateway, see [Models](docs/models.md) and
[Configuration](docs/configuration.md). Model access and financial data access
are separate: some data tools require a Tauric API key.

The CLI still uses the `tradingagents` command and configuration names for
compatibility. Build this checkout to get Sankhya's changes. The upstream
installer and `@tauric/tradingagents` npm package install Tauric's version.

### Try a research question

```bash
node dist/cli/main.js -p \
  "Compare XNSE:SBIN and XNSE:AXISBANK against series:in.equity_index.nifty_bank over the last year. Use common trading dates, report drawdowns and cite the data window." \
  --limit question.time=10m
```

For a company review, try asking: _Which assumptions about credit costs and
return on equity would justify SBIN's price-to-book multiple? Separate reported
figures from estimates and identify anything you couldn't verify._

In the interactive CLI, `/model` changes the model, `/resume` restores a
session and `/export` saves a report. See the [usage guide](docs/usage.md).

## What this fork adds

| Area                 | Available in this repository                                                                                                            |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| Instrument discovery | Search NSE equities by company or symbol, return ISINs where available, and merge results across providers by instrument key.           |
| Market data          | Yahoo Finance support for venue-qualified listings, daily and intraday bars, analyst estimates and earnings calendars where available.  |
| Benchmarks           | Nifty 50, Nifty Bank, India VIX, Sensex, INR currency pairs and commodity series. See the [series catalogue](src/data/yahoo/series.ts). |
| Technical analysis   | Local calculations from daily bars, including RSI, MACD, ATR, ADX and Bollinger Bands. Insufficient history yields missing values.      |
| Risk                 | Explicit observation windows for return and drawdown calculations.                                                                      |
| Macro                | RBI policy-rate snapshots and monthly Indian CPI from IMF data via DBnomics. Check the last observation date before use.                |
| Model gateways       | Optional custom headers for OpenAI-compatible model requests and discovery.                                                             |

## Current state and limits

**The research CLI runs from source.** The [provider routes](src/data/routes.ts)
show which sources each tool can use. NSE's equity master identifies listings;
it does not supply their prices. A last trade is not a confirmed daily close.
The Yahoo provider leaves missing daily bars missing and marks recent data
provisional. Financial statement, filing, ownership and news coverage varies
by provider and listing.

**Structured filings and alert rules** are available as optional [Python modules](india/).
They run separately from the interactive CLI. From the repository root, use
Python 3.11+ to run `python3 -m unittest discover -s india -t .`. To inspect a
company's latest published standalone filing:

```bash
python3 - <<'PY'
from datetime import datetime
from india.financials import IST, asof, filings

now = datetime.now(IST)
records, issues = filings("SBIN", now.date().isoformat())
print("Coverage issues:", issues)
for row in asof(records, now, "Standalone")[:1]:
    print(row["published"], row["url"], row["metrics"])
PY
```

The local archive defaults to `~/.local/share/sankhya` (`SANKHYA_DATA` overrides
it). `india.financials.report` takes dated, unadjusted daily bars and uses the
built Node.js provider for optional consensus snapshots. `india.monitor.step`
evaluates one rule against caller-supplied observations; the caller must verify
official sessions, enforce pauses and persist state per tranche.

`india.ownership.collect(symbol, day, isin)` builds a current-day evidence
archive from NSE shareholding reports, promoter pledges, insider disclosures,
large deals and corporate actions. Supply the ISIN from a verified financial
filing and an ISO date in IST. Missing or stale sources appear under `unknown`.
Read the [India data guide](docs/india-data.md) before comparing snapshots.

**Portfolio monitoring runs separately.** A companion Hermes deployment uses
the CLI for parallel post-close reviews. It collects exchange disclosures and
PDF excerpts, compares dated ETF prices and NAVs, checks official NSE closing
files and sends Telegram alerts. Those scripts, schedules, broker sessions and
private holdings are outside this repository. Cloning Sankhya gives you the
research engine, not a connected brokerage account or a running monitor.

## Development

| Path                                                                  | Responsibility                                                             |
| --------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| [`src/data/`](src/data/)                                              | Provider adapters, instrument identifiers, routing and market calculations |
| [`src/tools/`](src/tools/)                                            | Research tools and the data they expose to agents                          |
| [`src/engine/`](src/engine/)                                          | Research orchestration and provider registration                           |
| [`src/models/`](src/models/)                                          | Model clients and gateway integrations                                     |
| [`specs/agents/`](specs/agents/) and [`specs/skills/`](specs/skills/) | Specialist roles and reusable research workflows                           |

Run these checks before opening a pull request:

```bash
npm run typecheck
npm run lint
npm run build
node dist/cli/main.js --version
```

When adding a data source, document its identifiers, units, timestamps and
failure modes. Test missing and stale inputs as well as successful responses.
See [Contributing](CONTRIBUTING.md) and [Security](SECURITY.md).

## Roadmap

Work on **financial statements, monitoring and ownership** is underway.
NSE XBRL, publication-time valuations, simple bonus and split adjustments and
dated ownership comparisons are in place. Live BSE coverage, complex corporate
actions and conversion of remaining manual confirmations are still open.

Sector research now combines page-level operating evidence with banking
ratios, TRAI subscriptions, World Bank commodity prices and issuer ETF data.
See the [sector input contracts](docs/india-data.md#sector-research).
The companion research run also uses [Indian macro and risk analytics](docs/india-data.md#market-and-portfolio-context)
to compare a holding or watchlist name with current exposures, market
conditions and sector benchmarks. [Long-term ownership reviews](docs/india-data.md#long-term-ownership)
track the investment case separately from entry alerts. [Signal evaluation](docs/india-data.md#signal-evaluation)
replays captured decisions and measures subsequent price paths. Live
observations and retrospective simulations have separate reports. The
[research roadmap](docs/india-research-roadmap.md) tracks milestones, candidate
sources and acceptance checks for the CLI and companion deployment.

## Credits and license

Sankhya is an independent fork of
[Tauric Research's TradingAgents](https://github.com/TauricResearch/TradingAgents),
based on [version 1.0.2](https://github.com/TauricResearch/TradingAgents/commit/647ae8b).
Credit for the original research framework, specialist agents, tool architecture
and terminal interface belongs to Tauric Research and the upstream contributors.
The original Git history and copyright notices are retained.

Original paper: Yijia Xiao, Edward Sun, Di Luo and Wei Wang,
[_TradingAgents: Multi-Agents LLM Financial Trading Framework_](https://arxiv.org/abs/2412.20138)
(2024).

Licensed under [Apache 2.0](LICENSE). See [third-party licenses](licenses/).
