# Indian equity and ETF research roadmap

Planning baseline: 14 December 2026. **Phase 8 is collecting forward evidence.**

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
at 19:00 with retries at 20:00 and 22:00. Run up to four research sessions concurrently, with 30 minutes per
instrument and no explicit token cap. Use a single writer for validated updates.

## Phase 2 — Structured financials and comparable valuations

Implemented in [financials.py](../india/financials.py): NSE integrated filings,
original XML, context and unit checks, dated revisions, separate accounting
scopes, vendor discrepancy flags and six monthly valuation observations where
available. Use only filings published by each session's close. Per-share
comparisons are withheld for unresolved corporate actions. The Nifty 500 and
Nifty Bank comparisons cover the available research subset; medians require
three comparable peers. Consensus history starts at first collection.

The companion deployment extracts transcript excerpts. Its Firecrawl MCP
handoff imports dated public extracts via `python3 -m india.articles`, using a
JSON array of `symbol`, `url`, `published` and `excerpt` records on stdin.
The provider also extracts dated public publisher text and reconciles aligned
cash-flow periods. [BSE file comparison](india-data.md) requires separately
verified XML; automatic collection and comprehensive news remain open.

- [x] Verify BSE equity announcement identities and match identical
      dual-listed PDF attachments without double-counting issuer evidence.
- [ ] Ingest NSE/BSE XBRL financial statements. Store issuer, ISIN, fiscal
      period, publication time, currency, units, consolidated/standalone scope,
      restatements and source links. Preserve originals for reconciliation.
- [x] Check reported EPS, share counts, debt, cash and cash flows against
      filings. Flag discrepancies rather than silently selecting a vendor value.
- [x] Build [historical valuation series](india-data.md#historical-results-and-independent-snapshots) using the financials available **at
  each observation date**. Adjust consistently for corporate actions. Use
      sector-appropriate measures (e.g. P/B versus ROE for banks, not PEG).
- [x] Build peer groups from NSE industry classifications. Standardise
      comparison periods, definitions and minimum coverage. Report excluded peers.
- [x] Match dated EPS estimates by fiscal end, provider and currency, keeping
      analyst counts and rolling estimates separate.
- [x] Screen full call transcripts, including issuer PDFs linked from exchange
      notices. Retain the source hashes and page references for commentary.
- [x] Discover dated publisher headlines through news sitemaps and retain
      index hashes separately from article text.
- [ ] Establish sustained full-text financial news and transcript coverage
      across issuers. Track missing, inaccessible and headline-only sources.

**Acceptance:** trace figures back to a dated filing, reproduce a historical
multiple without future information, and show why conflicting or incomplete
data cannot support a conclusion. Start with bank capital ratios, conflicting
EPS figures and standalone versus consolidated debt.

## Phase 3 — Deterministic monitoring and recovery

[monitor.py](../india/monitor.py) supplies the reusable rule evaluator and
calendar helpers. The deployment keeps instrument rules, alert history and
holdings private. Untranslated conditions require manual review. Only pauses
explicitly attributed to missing evidence can recover automatically. Disclosure
screening covers titles, readable NSE attachments and upcoming capital actions.
It cannot establish the absence of material events. Special sessions require
an operator-supplied NSE circular and hours.

- [x] Encode each tranche's conditions as typed rules: zone touch, reclaim,
      consecutive closes, volume, indicators, NAV limits and fundamental gates.
      Treat unsupported conditions as pending manual verification.
- [x] Separate **zone reached**, **confirmation pending**, **confirmed** and
      **invalidated**. An intraday touch never confirms a daily or weekly rule.
      Use the NSE trading calendar for holidays and shortened weeks.
- [x] Retry missing official closes with a bounded schedule. When only traded
      volume differs, discard the provisional recommendation and rerun research
      with the NSE EQ Bhavcopy quantity. Require an exact share count in the new
      answer. Keep prior levels on a price, date or portfolio mismatch, missing
      evidence or failed validation. Archive both reviews.
- [x] Distinguish missing evidence from adverse events and invalidations.
      Reassess evidence-only pauses when fresh data arrives. Never automatically
      clear a material thesis break, manual pause or invalidation.
- [x] Scan announcements after hours and on non-trading days. Deduplicate
      disclosures and pause affected entries on material changes.
- [x] Handle gaps through zones, preserve per-tranche history, and re-arm only
      on exit and re-entry or a relevant strategy revision. Never chase a rally
      or move levels to manufacture a trigger.

**Acceptance:** replay a holiday week, missing close, late filing, overnight
gap, duplicate tick and restored feed. Verify alert wording, pause recovery
and deduplication. No unverified confirmation or automated order is allowed.

## Phase 4 — Ownership and corporate activity

- [x] Archive NSE shareholding XBRL, compare adjacent quarters, separate
      institutional categories and reconcile promoter pledges.
- [x] Collect dated insider filings and session-specific bulk and block deals.
      Report unknown coverage and keep instruments and transaction modes distinct.
- [x] Identify dividends, splits, bonuses, rights and demergers. Adjust simple
      share ratios at historical observation dates and withhold ambiguous cases.
- [x] Archive dated bulk/block CSV exports and compare separately acquired
      ownership XML by issuer, scrip code, publication cutoff and quarter.
- [x] Verify reviewed demerger documents and four continuing-operations
      quarters before restoring a comparable earnings basis.
- [x] Reconcile listing-event share counts and cross-check empty action
      feeds against the NSE market exports. Keep issuance review separate.
- [ ] Obtain independent BSE ownership coverage and resolve remaining
      complex corporate actions with verified entitlement and allocation records.

## Phase 5 — Sector providers

- [x] Screen ten company sectors for dated operating evidence. Separate PDF
      leads from structured banking ratios and flag contradictory candidates.
- [x] Collect quarterly and annual bank ratio changes, monthly TRAI broadband
      counts, World Bank input benchmarks and issuer ETF tracking and AUM.
- [x] Screen recent NSE orders, sales, commissioning and regulatory disclosures
      including the current pharma index basket. See [data contracts](india-data.md#sector-research).
- [x] Parse PPAC nomination production and Indian basket prices, and screen
      openFDA enforcement records by report date and recalling-firm country.
- [x] Reconcile VAHAN monthly registrations to maker totals, screen CERC
      transmission orders by posting date, compare exact FDA legal names
      with dated constituents and separate AMFI flow categories.
- [x] Reconcile domestic wholesale price and core production indices with
      dated government releases. Distinguish provisional and final months.
- [ ] Extend independent coverage: SIAM, FDA subsidiary mapping, domestic
      grade-specific rupee prices, ETF creations/redemptions and the outstanding metrics
      in the target table below. Audit coverage before promoting any signal.

## Phase 6 — Macro and market conditions

- [x] Parse MoSPI CPI and food inflation with publication and embargo checks,
      MPC decisions, RBI policy rates, exchange rates and government yields.
      Weekly history uses the RBI National Summary Data Page.
- [x] Separate provisional NSE cash activity from NSDL custodian reporting.
      Check session dates, reporting scope, signs and arithmetic.
- [x] Report Nifty breadth, India VIX and sector rotation over 5, 20 and
      60 sessions. Retain the source dates and record missing inputs.
- [x] Archive RBI Handbook table 40 changes separately from daily rates.
- [x] Compare shared dates across the 2021–2026 Handbook releases.
- [x] Check dated MPC resolutions from October 2016 against the Handbook
      and compare announced changes to preceding archived decisions.
- [ ] Extend the short RBI history with long-run DBIE series and verify
      point-in-time revisions before using it in historical simulations.

## Phase 7 — Portfolio risk

- [x] Measure current exposures from actual quantities, average costs and NSE
      closes. Report concentration, 20/60-session correlations, Nifty 50 beta,
      volatility, drawdowns, relative performance and variance contributions.
- [x] Compare watchlist names with existing holdings and shared economic
      drivers. Run separate market and sector shocks without suggesting sizes.
- [x] Compare the [combined context](india-data.md#market-and-portfolio-context)
      against the archived baseline. Reconcile exceptional sessions with
      exchange files when omitted from vendor histories.
- [x] Exercise closed sessions, missing closes, stale snapshots and recovery
      in isolation. Record missing observations separately from silent checks.
- [x] Audit completed intraday windows separately from settled closes,
      including sessions with exceptional opening and closing times.
- [ ] Verify live feed continuity across market holidays and session expiry.

## Phase 8 — Performance evaluation

- [x] Record point-in-time observations and verify rule transitions, official
      prices and volumes. Separate live decisions from hypothetical replays.
- [x] Measure forward price returns, adverse excursions, drawdowns and
      benchmark excess by sector, strategy version, event and horizon. Report
      unconfirmed rises and negative outcomes as [diagnostics](india-data.md#signal-evaluation).
- [x] Match live review IDs to unique scheduler outputs and delivery records.
- [ ] Accumulate mature live cohorts. Validate observations against delivery
      records before reporting notification reliability. Do not infer strategy
      effectiveness from simulations or missing historical alerts.

## Phases 9–14 — Quality at a reasonable price

The [QARP model](qarp.md) runs in shadow mode. Implementation and
empirical validation have separate milestones.

- [x] **9. Business quality:** sector-specific research questions, seven
      weighted factors, evidence keys and explicit coverage gaps.
- [x] **10. Historical context:** prior-month valuation bands, comparable
      EPS or book value and dated disclosures.
- [x] **11. Five-year scenarios:** earnings, book value, distributions,
      multiple sensitivity and sector valuation cross-checks.
- [x] **12. Reverse valuation:** solve for growth at a stated required
      return and compare with operating constraints.
- [x] **13. Shadow alerts:** separate quality, risk, valuation and technical
      gates. Archive previews without sending them to investors.
- [x] **14. Evaluation tools:** walk-forward monthly baseline and mature
      five-year forecast error and interval coverage.
- [x] Reconstruct longer valuation histories and overlapping five-year gross
      outcomes where the original closes and cash entitlements are available.
- [x] Extend bank P/B histories and compare paired monthly errors against
      same-date peers and unchanged prices. Keep retrospective results separate.
- [x] Compare 1-, 3-, 6- and 12-month errors with per-issuer non-overlapping
      samples and explicit counts of issuers and starting dates.
- [ ] Reconcile outstanding share-basis changes,
      validate sector assumptions and measure out-of-sample calibration
      before considering any change to live alerts.

## Long-term ownership monitoring

- [x] Preserve a holding-specific research baseline and compare dated
      developments, expected duration, recovery evidence and continuing risks.
- [x] Separate [ownership states](india-data.md#long-term-ownership) from
      technical entry conditions. Require independent structural evidence
      for exit reviews and retain unresolved findings.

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
