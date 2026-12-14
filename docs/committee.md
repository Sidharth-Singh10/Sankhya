# Native specialist research (shadow)

The default shadow pilot uses `india.native`. After `npm run build`, verify
the three private archives locally, then add `--run` to request research:

```sh
python3 -m india.native "$SYMBOL" "$DAY" "$REPORT" "$EVIDENCE" "$BHAV"
python3 -m india.native "$SYMBOL" "$DAY" "$REPORT" "$EVIDENCE" "$BHAV" --run
```

Sankhya selects and verifies the Indian evidence before delegation. Each
v1.0.3 `run_agent` invocation gets the complete packet from an in-memory
evidence store. Four isolated sessions use the built-in Equity Research,
Macro Strategy, Quant Research and Risk Analysis definitions in parallel.
The orchestrator fixes the roster; no model chooses which specialists to
skip. For historical replay the live data and compute tools are unavailable.
The built-in main prompt synthesizes their reports in a fresh session.

A restriction, structured financial discrepancy, base present value at or
above the close, or a specialist flag for potential value, conflict or
structural risk adds one fresh risk challenge before synthesis. Five or six
sessions share a 30-minute instrument deadline. A flag is a request to
investigate, not a change to an ownership state. Missing evidence overrides
discovery; restrictions and timing come only from the verified packet.
`india.native.audit(Path(directory))` replays each request and checks the
result, route, unique sessions, escalation path and evidence references.
It cannot establish that prose correctly interprets the cited facts.
Keep results private and review manually. No live alert or order writer is
connected to the research process.

## Investment and monitoring handoff

`india.investment.build` joins a completed, audited native session with
the exact QARP, evidence, NSE close, corporate action and portfolio inputs.
It recomputes cited quality weights, sector valuations, the hurdle and
three five-year scenarios. Ownership is read from the reviewed thesis;
watchlist names remain `not_held`. A wait decision is not an exit signal.

The experimental support rule looks for two five-bar swing lows at least
five sessions apart, within 1.5% of each other, in the preceding 60
official sessions. The observation bar is excluded. No subsequent close
after the second test may break the lower bound. Keep at most three
non-overlapping pullbacks within 30% below the close. A technical support
is not a buying zone. The entire range must meet the base return hurdle
and avoid nominal loss in the bear scenario. These parameters are
uncalibrated research assumptions. A quality score below 80, missing or
conflicting evidence, restrictions and unresolved thesis issues block
entries. Existing ranges and confirmation bindings cannot be rewritten.
Initial proposals require a lower invalidation and manual review.

`investment.handoff` requires an exact manually reviewed plan hash, a
fresh unchanged portfolio, unchanged strategy, sector valuation support
and the next verified exchange session. The private adapter also binds
the reviewed financial assumptions and rejects replays. The existing
monitor evaluates authorized tranches, keeps invalidations active and
formats review messages for Hermes. Use the existing delivery path, not
a second scheduler. A simulated message is not a delivery receipt.
ETFs and BSE-only instruments retain their dedicated monitoring paths.

## Optional benchmark: paired research review

This opt-in experiment adapts the debate in [Xiao et al.](https://arxiv.org/abs/2412.20138)
and the [legacy TradingAgents graph](https://github.com/TauricResearch/TradingAgents/blob/9fa1196fffbcfd9de5146d2dd2869df84ab99838/tradingagents/graph/setup.py)
to a five-year investment horizon. It uses fresh v1 CLI sessions instead of
importing a second agent runtime. It does not reproduce the paper's trading
experiment or establish performance in Indian markets.

### What runs in the benchmark

1. A single-pass control and six specialists independently see one frozen
   packet: fundamentals, valuation, industry, governance and disclosures,
   macro, and technical timing. The control is never passed to the committee.
2. Bull and bear independently read the six reports. Each then sees both
   openings, answers the other side and identifies a falsifier.
3. A research manager adjudicates the conflict. A thesis writer translates
   it into a testable investment case, replacing the legacy trading proposal.
4. Opportunity, downside and neutral reviewers independently challenge this
   proposal. A chair reads the complete debate and resolves disagreement.

Each role is a separate invocation of the same model, not an independent
data source or a different model. Up to four run concurrently, within one
30-minute wall-clock budget per instrument. No explicit token cap is added.
Invalid structured responses get one correction attempt. A failed stage
cannot produce a completed review. Tool use, extra agents or unexpected
models invalidate a session. Roles use a temporary configuration directory
without previous investment memories. The prompt requires no tools; checking
the event log is a detection measure, not a sandbox.

## Inputs and run

Build the v1 CLI as in the README. Use Python 3.11+ and a local CLI configuration
with sync off, the OpenCode HTTPS endpoint and a matching stored model key.
`--run` sends the packet, including any portfolio data in it, to that endpoint
using `openai-compatible/deepseek-v4.1-flash`. Keep inputs and transcripts private.

`india.committee_archive.freeze(report_bytes, evidence_bytes, exchange_bytes,
symbol, day)` takes the original QARP equity report, its exact referenced
evidence bytes and the NSE full security CSV. The caller selects the files.
The adapter checks the evidence digest, symbol, date, close, traded quantity,
portfolio snapshot and scope. It includes reviewed disclosures, filing,
sector, ownership, macro, actual exposure, limitations and available five-year
cash flows. It omits the prior rating. A missing journal cannot prove
confirmation, so archive timing defaults to `unknown`. Do not substitute
this EQ adapter for ETFs, BSE-only listings or other series.

The default packet version (2) binds sector ratios and their changes to
the exact dated filing and scope. Standalone banking ratios are not
consolidated ratios. Where the archive provides an aligned four-quarter
valuation, its provenance travels with the latest quarter. Use `version=1`
only to reconstruct a previous experiment. Changing a packet starts a new
comparison, even on the same research date.

### Recovering missing evidence

`india.filing_coverage` is a separate, opt-in acquisition path. Use a new
private cache for each observation vintage. The archive is not an immutable
record of what was published at an earlier date.

```python
from datetime import date, datetime, timedelta
from pathlib import Path
from india import filing_coverage as coverage
from india.financials import IST

# Supply the dated constituent map {symbol: ISIN} for equities only.
def recover_quarter(identities, period: date, cutoff: datetime, cache: Path):
    start = period + timedelta(days=1)
    index = []
    while start <= cutoff.astimezone(IST).date():
        end = min(start + timedelta(days=89), cutoff.astimezone(IST).date())
        index.extend(coverage.window(start, end, cache))
        start = end + timedelta(days=1)
    filings = coverage.recover(index, identities, period, cutoff, cache)
    notices, gaps = coverage.announcements(period + timedelta(days=1),
                                            cutoff, cache, identities)
    return filings, notices, gaps
```

In a multi-quarter replay use the same non-overlapping publication windows
for all periods. Each window must reconcile page numbers, returned row counts
and accessions. Do not retry a denied request by silently changing identities.
Keep symbol-only announcement leads out of verified issuer evidence. An
empty feed does not establish that no events occurred. A standalone-only
report cannot fill a consolidated quarter. Preserve failed accessions and
consult signed PDFs when an issuer identifier conflicts. Use `attachment`
to fingerprint eligible exchange or known issuer PDFs for manual review;
identical hashes are one document. `corroborate` compares independently
archived BSE XML only for the same instrument, period and scope.

Run `financials.valuation` only after share-basis checks on the dated action
exports. `listings.action_screen(..., since=...)` can restrict the audit to
a declared time window, not a reconstruction since listing. A zero diluted
EPS alongside nonzero basic EPS blocks P/E until reconciled. A price/book
ratio may remain available; that does not make earnings comparable.

Write the returned dict using `json.dumps` outside the checkout. See
`india/test_committee.py` for a synthetic packet.

```sh
python3 -m india.committee /private/packet.json
python3 -m india.committee /private/packet.json --run
```

The first command validates and prints the packet fingerprint. The second
writes an isolated run under `~/.local/share/sankhya/committee/`. Call
`india.committee.audit(run_directory)` with a `Path` to recheck the session
identities and accepted report lineage. Inspect failed attempts separately
when calculating costs. Hashes provide consistency, not a signature.

## Interpretation and evaluation

The control is a matched single-pass prompt, not the full scheduled workflow.
Historical scheduled outcomes are contextual comparisons only. Archive prices
and timestamps are historical; model knowledge is not rolled back. Prior
scenarios are assumptions shared by both arms. Python recomputes discounted
terminal value and five cash distributions; it cannot validate an assumed
growth rate or guarantee every claim follows from a cited key.

`complete.json` preserves the two raw assessments. Use `baseline_discovery`
and `chair_discovery` for comparisons: missing filing, scenarios, disclosures,
or a stale filing force insufficient evidence. A blocked security may still
warrant research. Neither output authorizes an addition. Timing is supplied
separately. An unowned security must return `not_held`. There is no live
ownership transition, exit decision, notification, scheduling or order path.

Before any promotion, manually compare blinded outputs for correct citations,
omitted material evidence, numeric errors, treatment of opposing evidence,
repeatability and cost. Include strong, adverse and incomplete cases, with
both in-band and out-of-band observations. Record exclusions and retries.
Do not tune against the number of positive labels. Use point-in-time forward
benchmark-relative returns and drawdowns as they mature; a short pilot cannot
establish a five-year advantage. Keep the existing workflow as the reference
until evidence justifies a separate promotion decision.
