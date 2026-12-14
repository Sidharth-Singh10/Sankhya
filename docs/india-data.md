# Indian research data and rule contracts

These Python modules use the standard library and local files. Run the tests
from the repository root with `python3 -m unittest discover -s india -t .`.
Keep `SANKHYA_DATA` outside the repository. The CLI build is needed for the
optional Yahoo consensus bridge.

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
