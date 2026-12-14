# Indian research data and rule contracts

These Python modules use the standard library and local files. Run the tests
from the repository root with `python3 -m unittest discover -s india -t .`.
Keep `SANKHYA_DATA` outside the repository. The CLI build is needed for the
optional Yahoo consensus bridge.

## Historical results and independent snapshots

Run `python3 -m india.history SYMBOL YYYY-MM-01` for completed months starting
in 2016 or later. Add `--bank` to require P/B for the five-year diagnostic.
The output under `SANKHYA_DATA/legacy/SYMBOL` lists source URLs, checksums,
excluded accessions, missing months and the observed exchange dates. A missing
last-day file can move the sample back up to six days. The information cutoff
is midnight IST before the session, so same-day publications are excluded.

Legacy EPS and face value come from NSE non-cumulative consolidated result
details matched to the dated quarterly index. `OneD` is a cross-check; `FourD`
is never substituted. Where the XML lacks a declared quarter, require both
result accession fields and flag `xml_context_missing`. Retain the index ISIN
when a contemporaneous EQ file supplies an updated security identifier.
For banks, pair `OneD` paid-up equity capital with `OneI` reserves only
when both contexts identify the same issuer, are unsegmented and cover the
same closing date. Retain XML and result hashes. Missing equity limits P/B
history; never infer book value from EPS.

`actions.continuing_basis` requires a reviewed event, hashed allotment and
cost documents and four reviewed consolidated quarters entirely after the
scheme took effect. Discontinued EPS must be zero. Only the matched event
is cleared. Tax allocations never scale EPS; a loss still precludes P/E.
Five-year outcomes use gross cash held without reinvestment, exclude ambiguous
entitlements, and overlap within the current universe. They cannot establish
out-of-sample forecast accuracy or account returns.

`financial_checks` reports numerical differences exceeding 5% or the absolute
rounding floor (whichever is larger). A match does not establish identical
accounting definitions. Operating cash flow requires a reconstructed trailing
period. Fixed fiscal EPS changes can reflect changing analyst coverage.

For `ownership.bse_checks`, archive a `.xml` and its matching `.json` under
`bse-patterns/SYMBOL/`. Metadata uses `symbol`, `isin`, `date`, `broadcastDate`,
optional `revisionDate`, `pr_and_prgrp`, `xbrl` (BSE URL) and `sha256`.
The XML must independently identify the issuer, quarter and BSE scrip code.
An empty comparison means unknown coverage.

`india.listings.listing` checks the current NSE equity master for a unique
symbol/ISIN pair and fully paid face value. `listing_pattern` matches the
listing date, report date and broadcast cutoff independently. It requires
listing-day contexts, consistent NSE-symbol or BSE-scrip identifiers, and
promoter plus public shares equal to total shares. The explicit total fixes
the percentage scale (1 or 100). Keep these baselines out of quarterly
ownership changes and pledge snapshots.

For an empty issuer action response, `action_screen` takes a map of calendar
year to raw `(JSON, CSV)` bytes from `action_urls`. It compares the market
exports including duplicate counts and checks date coverage before screening
by symbol and ISIN. Both exports come from NSE. A zero-match screen cannot
rule out issuance, pre-listing changes or omissions from both formats. It does
not authorise a historical valuation or substitute for four comparable quarters.

For corporate announcements, `ownership.announcement_identity` binds a
BSE attachment to the scrip code, symbol, ISIN and period in an already
verified ownership XML available when the announcement was posted.
`announcement_match` additionally requires same-day, byte-identical BSE
and NSE PDFs by the cutoff. Count them as **one** disclosure, not two
independent financial or shareholding filings. Other scrips of the same
issuer can include debt securities; keep them separate.

`india.supplements` reads the exchange CSV export rather than the capped
JSON preview. Missing trades do not prove absence. PPAC workbooks cover
completed months only. Indian basket prices are not producer realisations;
the production series covers nomination blocks only. The FDA country filter
identifies recalling firms, not manufacturing sites or listed parents.
`match_recalls` uses legal names from a dated EQ constituent list. A missing
match says nothing about subsidiaries, distributors or production sites.

`rate_vintage` checks each RBI annual index against its dated policy table.
`rate_revisions` compares overlapping windows after the release day. Historical
downloads cannot prove what was available when a policy change took effect.
Keep original-vintage simulations disabled.

`india.policy` matches fiscal-year [RBI archives](https://www.rbi.org.in/scripts/Annualpolicy.aspx)
to individual resolution dates, including directly linked special meetings.
It separates the announced policy rate from the previous rate and corridor.
Day-only decisions are eligible from the next day. The Handbook comparison
stops at publication, and reports conflicts separately from later meetings.
These are retrospective downloads, not a complete DBIE revision history.

`india.domestic` uses the Office of the Economic Adviser's
[WPI](https://eaindustry.nic.in/download_data_2223.asp) and
[core industries](https://eaindustry.nic.in/ici_download_data.asp) workbooks.
Both are national indices (2022–23 = 100). Check the IST release embargo,
provisional month and final month separately for each. Match WPI item codes
and labels, and reconcile the latest two headline levels with the release.
For core output, reconcile all sector and overall levels used in current,
month-on-month and year-on-year comparisons with the PDF table. Record
workbook and release hashes. Neither index measures issuer-specific costs,
rupee spot prices or sales volumes.

`registrations` checks one VAHAN maker and the sum of calendar months
against its dashboard total before removing the unfinished month. These
are revisable active registrations, not wholesale shipments. For CERC use
the **posting** date for availability; verify the PDF before interpreting
an order. A petition title does not establish an approved tariff.
`fund_flows` takes decoded AMFI worksheet rows in INR crore and reconciles
subscriptions less redemptions to net flows. Gold ETF, Equity ETF and
Other ETFs are different categories, never individual fund flows.

`articles.news_index` reads dated English news sitemap entries from the
publisher's own HTTPS host. It checks publication time rather than the
last modification date and records the index digest. A sitemap entry is
only a headline until independently matched to a publisher article.

`articles.transcript` screens issuer identity, publication window, length
and page markers. The collector verifies PDF bytes and stores the exchange
notice and attachment hashes. For a linked transcript, pass a trusted
`issuer_host` to `sectors.operating_report` and the collector's `verification`
record on the document. The report checks source, issuer and extracted
text digest. Call excerpts can include questions and forecasts.

## Filing and ownership identity

```python
from datetime import datetime
from india import financials, ownership

now = datetime.now(financials.IST)
day = now.date().isoformat()
records, errors = financials.filings("SBIN", day)
rows = financials.asof(records, now, "Consolidated")
if rows:
    report = ownership.collect("SBIN", day, rows[0]["isin"])
    print(report["qoq_percentage_points"], report["unknown"])
```

`ownership/YYYY-MM-DD/SYMBOL/report.json` links the source feeds. The
`patterns/` and `pit/` directories retain XML. The shareholding index can list
an obsolete ISIN after a split. The XML must match the requested symbol, the
financial filing's ISIN and the reporting date. Only same-period category
contexts count. Index identifiers remain visible for comparison. Missing
quarters do not produce quarter-on-quarter changes.

Domestic and foreign institutions are categories, not flows. Mutual funds
and portfolio investor categories overlap their parent groups. Do not sum
them. The percentage of promoter shares pledged uses promoter holdings as
denominator. All-holder pledges use issued shares. A missing fact is not zero.
An exercise of employee options is not an open-market purchase.

Large deals are session snapshots, not a complete historical list. An empty
or stale feed cannot establish that no trades took place. An action's ex-date
is not its publication date. Do not use a current snapshot to reconstruct
historical investor knowledge.

## Financial comparisons

Use original exchange closes, not already split-adjusted historical prices.
For simple bonuses and face-value splits, pre-event shares are multiplied
and EPS divided by the same factor. An ambiguous publication date, rights
issue, merger or demerger can prevent comparison. No cost basis is rewritten.
Operating cash flow uses a reported year or current YTD plus prior year minus
the corresponding prior YTD. Rolling analyst snapshots can span a forecast
rollover. They are not necessarily revisions to the same fiscal year.

Independent BSE comparison is file-based. Place a verified pair under
`bse/SYMBOL/` with matching basenames: `.xml` (original compatible XBRL)
and `.json` (metadata: `symbol`, `qe_Date` as `30-Sep-2026`, `consolidated`
as `Standalone` or `Consolidated`, `broadcast_Date` as `01-Nov-2026 15:45:00`
IST, optional `revised_Date`, `xbrl` as the original BSE HTTPS URL, and
`sha256` of the XML). Matching scope, period, ISIN and publication cutoff
are required. The checksum detects local changes; verify provenance separately.
An empty `bse_checks` means no independent comparison.

## Sector research

The deployment builds `sector_report` at research time. The Python parsers
accept supplied files; network access, PDF conversion, caching and delivery
are companion responsibilities. These reports do not set entry conditions.

| Input                      | Observation and cutoff                                                                                                                                                                   |
| -------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `sectors.operating_report` | Quarterly filing no older than 150 days from period end. NSE attachments at most 110 days old and published by the timezone-aware cutoff.                                                |
| `sectors.bank_changes`     | Standalone CET-1 and gross/net NPA changes in percentage points, matching issuer, ISIN, period spacing and publication cutoff.                                                           |
| `sectors.event_report`     | Up to three matching attachments per issuer over 30 days (45 for autos). Unread or skipped attachments remain explicit.                                                                  |
| `sectors.broadband`        | Monthly [TRAI](https://www.trai.gov.in/release-publication/reports/telecom-subscriptions-reports) wired and wireless broadband counts, up to 75 days from month end and 45 from listing. |
| `commodities.parse`        | Monthly [World Bank Pink Sheet](https://www.worldbank.org/en/research/commodity-markets), adjacent monthly averages, up to 62 days from period end and 45 from release.                  |
| `fund_tracking.tracking`   | Nippon India daily tracking error (7 days) and monthly one-year tracking difference (45 days). Match the full scheme name and percentage cell format.                                    |
| `fund_tracking.fund_size`  | Issuer month-end AUM in INR crore (62 days). Separate from average AUM, NAV and trading volume.                                                                                          |

```python
from india import sectors

# filing is the latest eligible standalone bank record from financials.asof.
# Each document has symbol, NSE archive URL, at (IST), and kind:
# release, presentation, transcript or results. Text uses "PAGE 1 ..." markers.
report = sectors.operating_report(symbol, "Banking", cutoff, filing, documents)
changes = sectors.bank_changes(records, cutoff, filing)
```

`reported` contains structured facts. `candidates` retain the number, unit,
page and an index into `sources`; `passages` are keyword matches only.
Check actuals versus guidance, segment, table headings and quarter versus
year-to-date before use. `unknown` in a company report means no matching
passage, not a zero value. An empty screen does not prove event absence.
Global benchmarks are not issuer realisations or Indian procurement prices.
The pharma screen uses today's constituents and exchange disclosures, not
historical membership or a regulator's independent finding. If a fund file
only gives an observation date, use first collection as the earliest known
availability; never backdate it in a replay.

## Market and portfolio context

`india.macro` parses supplied public documents. The companion deployment
collects one snapshot per run, archives inputs privately and supplies each
worker with the common market data and its instrument's risk diagnostics.
Use timezone-aware IST timestamps. For backtests, require the actual archive
time as well as the publication cutoff; current web pages are not vintage data.

| Source                | Interpretation                                                                                                                                                                                                                                             |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| MoSPI latest releases | All-India CPI YoY, base year, prior and food YoY where verified. Wait for both PDF embargo and listing creation. Reject periods older than 62 days.                                                                                                        |
| RBI and MPC           | Current snapshot, dated resolutions, separately dated FX and security-specific yields. Reject stale pages and observations; the named bonds are not constant maturities.                                                                                   |
| RBI NSDP              | Five weekly repo and FBIL 10-year par yield observations. Validate seven-day spacing and omit the year-ago comparator. Release age limit: 14 days.                                                                                                         |
| NSE and NSDL          | Provisional NSE cash-market FII/FPI and DII net amounts require the requested trading date. Parse the NSDL equity table from Firecrawl markdown for the reporting date. Custodian reports can cover earlier trades. Never add these series together.       |
| NSE index files       | Session-dated price indices, 5/20/60-session return differences in percentage points, India VIX and separate government bond index returns. An index return is not a change in yield. Snapshot breadth requires complete advance/decline/unchanged counts. |

`india.risk.analyse(snapshot, universe, closes, prices, indices, sessions)`
accepts a private `snapshot` with `as_of` and `holdings` keyed by symbol
(`quantity`, `average`, `sector`). Map every monitored symbol in `universe`
to a `(sector, benchmark)` pair; use `None` for an unavailable benchmark.
`closes` maps symbols to verified exchange prices. `prices` and `indices`
map identifiers to ISO-date/value pairs. Supply ordered exchange sessions,
including the initial close needed for the first return.

- Use quantities and latest verified closes for observed portfolio shares.
  Cost is used for unrealised P&L. Watchlist names have no assumed allocation.
  Effective position count is the reciprocal of the sum of squared shares.
- Return windows use aligned adjusted instrument prices versus NSE price
  indices. This comparison can include dividend effects. Missing observations
  suppress that window; a missing holding never redistributes its exposure.
- The basket holds today's exposures constant across daily returns. It is
  a historical risk estimate, not the account's realised return. Volatility
  uses 252 sessions a year. Beta is covariance divided by benchmark variance.
  Each variance contribution is observed share times covariance with the
  basket divided by basket variance. Contributions can be negative.
- A hypothetical 5% Nifty decline uses estimated basket beta. A separate
  10% sector decline holds other sectors flat. Do not combine the scenarios.
  Qualitative shared drivers flag possible overlap, not directional forecasts.

## Long-term ownership

`india.thesis.assess` evaluates a held instrument against a fixed rationale
and its principal risks. The companion uses a five-year or longer horizon.
A research baseline is not a reconstruction of the investor's purchase
decision. A changed baseline needs a new record. Watchlist names have no
ownership state.

| State       | Interpretation                                                                                                                      |
| ----------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| Accumulate  | Intact case, attractive valuation, verified close in a reviewed zone and no existing block. Tranche confirmation is still required. |
| Hold        | Intact case without an accumulation setup. An expensive valuation suspends additions.                                               |
| Caution     | Uncertain impact or incomplete evidence. Existing safeguards and manual review conditions still apply.                              |
| Reassess    | Adverse research, material disclosure or possible deterioration. Suspend additions until fresh evidence supports recovery.          |
| Exit review | A separately reviewed structural break requires an ownership decision. Keep additions blocked until explicitly resolved.            |

Supply a dated `sources` map of archive keys to `date` and `url`. Proposals
include `condition`, `duration`, `valuation`, `change`, `consequence`,
`recovery` and `refs` (archive keys). References establish provenance, not
the truth of model commentary. Future, missing or older-than-150-day
references cannot support an intact classification. Use stricter upstream
freshness checks for short-lived observations such as ETF tracking data.
Repeated daily opinions on the same evidence cannot clear Reassess.

Only a separate trusted `review` can establish a structural break. Supply
`symbol`, `reviewed_on` (session), `date` (evidence date), `url`, `driver`
(`governance`, `solvency`, `franchise`, `fund_mandate` or `earning_power`),
`finding` (`structural_break` or `resolved`), `change`, `consequence` and
`recovery`. A resolution must match the original driver and have current,
intact research. Never source this object from model output. A price
invalidation can stop additions but cannot by itself open an exit review.
`summary` explains the rationale, change, continuing risk and recovery test
on escalation. Reports are for review only; no order is generated.

## Signal evaluation

`india.evaluation.record` captures the inputs used by the monitor, pre- and
post-decision state, IST timestamps, evaluated rule, applicable limits,
benchmark, event and notification intent. A content hash detects changes;
it is not a signature or evidence of Telegram delivery. Keep journals private.
Store one row per evaluated tranche, including non-triggering checks. Pauses,
feed failures and whole-instrument invalidations belong in the companion
coverage log; do not generate observations for skipped checks.

```python
from india.evaluation import evaluate

report = evaluate(
    observations, sessions, prices, indices, benchmarks, breaks,
    mode="live", volumes=volumes, horizons=(1, 5, 20, 60),
)
```

Supply a complete ordered ISO session calendar including verified special
sessions. Price and volume maps are keyed by symbol then session. Index
levels are keyed by index name then session. `breaks` maps each symbol to
dates with a change of price basis. `benchmarks` supplies legacy mappings;
new records freeze the benchmark with the rule. Use one cohort per call.

The evaluator checks each saved transition against the recorded rule. A
different monitor engine requires its archived version. Official decisions
are checked against supplied closes and volumes. Identical records count
once. A visit can have both a touch and a confirmation, so event classes
are not additive. A gap or invalidation is not a confirmed opportunity.

`evaluation.checkpoints` takes intraday batch summaries with `checked_at`,
`expected`, `missing`, `unavailable` and `stale` fields. Only closed
15-minute intervals between session open and close are scored. A missing
journal is not proof the scheduler failed. Separate incomplete batches,
stale holdings and ambiguous duplicate runs from complete checks. Official
close verification never fills a missing intraday interval.

`evaluation.handoff` accepts only replay-verified live notification intents.
Supply scheduler outputs restricted to the matching job and observation
interval, joined to receipts by execution ID. Missing, duplicated or
conflicting evidence is unverified. A delivered status records scheduler
handoff, not a Telegram read receipt or an investment outcome.

Outcomes start at the session close even for an intraday observation. They
measure unadjusted price changes, not executable fills, dividends, fees or
account returns. Adverse excursion is measured from the reference close;
drawdown is measured from each running peak. Unfinished horizons, missing
prices and reference-price discontinuities are excluded from return samples.
Missing benchmark coverage suppresses the relevant comparison only.

A negative forward return after confirmation is a false-positive proxy.
A positive move after a touch with no confirmation is a missed-opportunity
proxy only with uninterrupted eligible close checks for that rule version.
Neither establishes a trading error. Overlapping windows are dependent.
The deployment scores live journals privately after verification. Simulations
use today's selected rules on older bars, not historical investment decisions.
Never use their results to manufacture confirmations or revise live levels.

## Confirmation and recovery

`reviewed_rule` parses explicit predicates. `binding_key` binds a reviewed
rule to symbol, tranche ID, bounds and exact condition text. Do not trust
model-produced predicates without review. Keep unknown text manual. Pass
`official=True` only for the corresponding exchange session. Call
`should_notify` after `step` and persist both the state and the event log.
An invalidated rule stays blocked until reviewed. A missing external gate
cannot confirm.

For exceptional trading hours supply a local `special-sessions.json` map
keyed by ISO date. Each entry requires `open` and `close` as IST `HH:MM`
and `source` as an NSE circular HTTPS URL. Check the circular before
configuring the schedule; the code checks URL format, not circular contents.
The deployment uses a supplemental clock for those dates. Split sessions
and trading across midnight are unsupported.
