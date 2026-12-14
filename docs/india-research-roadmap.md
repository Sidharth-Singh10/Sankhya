# Indian equity and ETF research roadmap

Planning baseline: 14 December 2026. **Next: develop phases 2 and 3 together.**

TradingAgents researches and proposes levels. Deterministic code verifies the
evidence, evaluates conditions and sends review alerts. The user decides sector
allocations and position sizes. The system never places orders.

## Current integration

The local Hermes monitor runs the TradingAgents CLI. The scheduler, evidence
collectors and private portfolio state live outside this repository. The checks
below describe this deployment, not capabilities available in a fresh install.

- [x] **Phase 1 — Exchange evidence.** Collect NSE and BSE announcements,
      results PDFs, presentations, press releases and dated news headlines.
      Verify closing prices and volume against the NSE Bhavcopy. Treat an empty
      or failed feed as unknown. PDF excerpts are not structured statements.
- [x] **Phase 1B — ETF evidence.** Match MFAPI NAV history by ISIN and date,
      compare contemporaneous quotes with Nippon India iNAV, and supply US Treasury
      real yields and World Gold Council regional flows. A premium is not tracking
      error; regional flows are not fund creations or redemptions.

Weekday schedule (IST): refresh Kite holdings at 09:05 and 16:05, monitor
every 15 minutes during trading, research at 16:15, and verify staged reviews
at 19:00. Run up to four research sessions concurrently, with 30 minutes per
instrument and no explicit token cap. Use a single writer for validated updates.

## Phase 2 — Structured financials and comparable valuations

- [ ] Ingest NSE/BSE XBRL financial statements. Store issuer, ISIN, fiscal
      period, publication time, currency, units, consolidated/standalone scope,
      restatements and source links. Preserve originals for reconciliation.
- [ ] Check reported EPS, share counts, debt, cash and cash flows against
      filings. Flag discrepancies rather than silently selecting a vendor value.
- [ ] Build historical valuation series using the financials available **at
  each observation date**. Adjust consistently for corporate actions. Use
      sector-appropriate measures (e.g. P/B versus ROE for banks, not PEG).
- [ ] Build peer groups from NSE industry classifications. Standardise
      comparison periods, definitions and minimum coverage. Report excluded peers.
- [ ] Add reliable full-text financial news, earnings-call transcripts and
      dated consensus snapshots for estimate revisions. Separate reported results
      and confirmed events from forecasts and headlines.

**Acceptance:** trace figures back to a dated filing, reproduce a historical
multiple without future information, and show why conflicting or incomplete
data cannot support a conclusion. Start with bank capital ratios, conflicting
EPS figures and standalone versus consolidated debt.

## Phase 3 — Deterministic monitoring and recovery

- [ ] Encode each tranche's conditions as typed rules: zone touch, reclaim,
      consecutive closes, volume, indicators, NAV limits and fundamental gates.
      Treat unsupported conditions as pending manual verification.
- [ ] Separate **zone reached**, **confirmation pending**, **confirmed** and
      **invalidated**. An intraday touch never confirms a daily or weekly rule.
      Use the NSE trading calendar for holidays and shortened weeks.
- [ ] Retry missing official closes with a bounded schedule. Reconcile price
      and volume before applying proposals. On stale, conflicting or missing data,
      retain prior levels and report exactly what remains unverified.
- [ ] Distinguish missing evidence from adverse events and invalidations.
      Reassess evidence-only pauses when fresh data arrives. Never automatically
      clear a material thesis break, manual pause or invalidation.
- [ ] Scan announcements after hours and on non-trading days. Deduplicate
      disclosures and pause affected entries on material changes.
- [ ] Handle gaps through zones, preserve per-tranche history, and re-arm only
      on exit and re-entry or a relevant strategy revision. Never chase a rally
      or move levels to manufacture a trigger.

**Acceptance:** replay a holiday week, missing close, late filing, overnight
gap, duplicate tick and restored feed. Verify alert wording, pause recovery
and deduplication. No unverified confirmation or automated order is allowed.

## Remaining phases

- [ ] **4 — Ownership and corporate activity.** Add NSE/BSE shareholding,
      promoter pledges, insider disclosures, bulk/block deals, dividends, splits,
      bonuses, rights and demergers. Reconcile price and per-share histories.
- [ ] **5 — Sector providers.** Implement the sector inputs below, with
      publication dates, update frequencies and freshness limits for each series.
- [ ] **6 — Macro and market conditions.** Add MoSPI CPI, RBI DBIE policy-rate
      and bond-yield history, NSE/NSDL institutional flows, market breadth,
      sector rotation and relative strength. Flag stale macro releases.
- [ ] **7 — Portfolio risk.** Standardise rolling correlations, Nifty 50 beta,
      sector-relative performance, drawdowns, stress scenarios, risk contributions
      and overlapping economic exposures. Assess diversification from a prospective
      addition without suggesting position sizes.
- [ ] **8 — Performance evaluation.** Replay historical alerts using
      point-in-time evidence. Separate touches from confirmed opportunities.
      Measure forward returns, drawdowns, missed signals, false positives and
      benchmark-relative performance by sector, horizon and strategy version.

### Sector inputs for phase 5

| Sector          | Evidence to collect                                                                  | Candidate sources                           |
| --------------- | ------------------------------------------------------------------------------------ | ------------------------------------------- |
| Banking         | NIM, GNPA/NNPA, slippages, CASA, credit cost, CET-1                                  | Bank filings, Pillar 3 disclosures, RBI     |
| Telecom         | Subscribers, ARPU, churn, tariffs, spectrum liabilities                              | TRAI, operator reports                      |
| Automobile / EV | Registrations, market share, sales, inventory, ASP, segment margins                  | VAHAN, SIAM, company releases               |
| Defence         | Order inflows, backlog, execution schedules, procurement                             | Exchange announcements, government releases |
| Healthcare      | Occupancy, ARPOB, bed capacity, expansion economics                                  | Hospital presentations and filings          |
| Oil and gas     | Crude prices, production, realisations, levies                                       | PPAC, company reports                       |
| Power           | Tariff orders, commissioning, regulated equity                                       | CERC, project filings                       |
| Cement          | Regional prices, utilisation, EBITDA per tonne                                       | Company disclosures, industry data          |
| Steel           | Spreads, coking coal, iron ore prices, Chinese exports                               | Commodity and trade statistics              |
| Beverages       | Volumes, realisation per case, sugar and PET costs                                   | Results, commodity series                   |
| Gold ETFs       | Fund creations/redemptions, AUM, benchmark tracking error                            | Fund houses, AMFI, benchmark providers      |
| Pharma / ETFs   | Regulatory observations, approvals, US generic pricing, constituents, tracking error | US FDA, issuers, index providers            |

## Rollout check

Repeat the portfolio-wide review with the upgraded evidence pipeline. Compare
against the archived first run by instrument: source coverage, data age,
unresolved contradictions, reason for each pause, and any proposed level
changes. Audit the results before enabling new automatic confirmations.
