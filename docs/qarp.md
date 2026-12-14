# Quality at a reasonable price

`india.qarp` is a standard-library research module. The private companion
uses it after the close. It cannot change an entry rule, send a notification
or place an order. The repository contains no portfolio, broker session
or instrument-specific assumptions.

## What growth is priced in?

Run this fictional example from the repository root:

```python
from india.qarp import project

case = {"growth": 0.15, "multiple": 25, "payout": 0.20}
result = project(price=300, basis=10, case=case, hurdle=0.12)
for field in ("terminal_price", "dividends", "cagr", "present_value", "implied_growth"):
    print(field, result[field])
```

`basis` is trailing diluted EPS. Use the same share basis and currency as
the observed price. `growth`, `payout`, `roe` and `hurdle` are decimal
fractions. For banks use `bank=True`, starting book value per share,
book growth, ROE on opening book and a terminal P/B multiple. A gap of
more than two percentage points between book growth and retained ROE
requires a capital review.

`project` compounds the basis for five years. Terminal price equals the
last basis times the scenario multiple. Dividends are held in cash. CAGR
uses terminal wealth including cash and excludes taxes, costs and fills.
Present value discounts each distribution in its payment year and the
terminal price in year five. `implied_growth` solves for the growth rate
that makes present value equal today's price, holding the multiple, payout,
ROE and hurdle fixed. Outside the search range of −95% to +100% it is
unknown. This is a conditional calculation, not a consensus forecast.

`reasonable_range` gives the lower of discounted value and the price
consistent with the cash-held return hurdle, separately for each case.
These are assumption sensitivities, never automatic revisions to price zones.

## Evidence and sector differences

`quality` takes integer assessments from 0 to 5 with `why` and `ref` for
each factor. The key must resolve to a supplied HTTPS source dated no more
than 150 days earlier. A link validates provenance, not the interpretation.
Scores are provisional. Missing factors produce a range, never a redistributed
score. Research weights are moat 20, growth 20, returns 15, balance sheet
15, cash generation 10, management 10 and predictability 10.

`history` uses publication-time valuations from `india.financials`, skips
excluded bases and compares the current observation with prior months only.
Fewer than 36 prior observations are labelled short history. Compare
trailing results, forward estimates and management targets separately.
One year of analyst EPS growth is not a five-year growth assumption.

`sector_checks` accepts independently sourced consolidated INR inputs.
Each check needs `scope`, `currency`, `inputs`, `why` and `ref`. Monetary
units must match the share count. Missing inputs remain visible.

| Sector                          | Drivers and cross-check                                                                                                |
| ------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| Banking                         | Deposit franchise, credit costs and CET1; justified P/B from sustainable ROE, cost of equity and long-run growth.      |
| Healthcare                      | Occupancy, mature-bed economics and pricing; EV/bed, normalised EV/EBITDA or discounted equity cash flow.              |
| Defence and consumer franchises | Order conversion or volume and distribution durability; five annual cash flows to equity plus terminal value.          |
| Cement and metals               | Capacity and replacement cost or normalised EBITDA through a cycle.                                                    |
| Oil and gas                     | Production, reserves and commodity sensitivity; normalised operating earnings or equity cash flows.                    |
| Power                           | Regulated returns and collections; dividend discount or equity cash flows.                                             |
| Automotive and telecom          | Segment enterprise values or normalised EBITDA; include leases and other relevant claims in the equity bridge.         |
| ETFs                            | Underlying exposure, role, liquidity, issuer tracking error and difference, dated NAV comparison. No issuer EPS model. |

`cross_check` uses `net_claims` to bridge enterprise values to equity.
Do not double count claims already reflected in segment values. `fcf`
expects per-share cash flows **to equity**, not operating cash flow. The
discount rate must exceed perpetual growth. A cross-check cannot reconcile
an unknown corporate action.

## Shadow policy

`scenarios` requires three cited cases ordered by ending wealth. The
experimental annual hurdle is the larger of 12% and a dated government
bond yield plus 4 percentage points for quality ≥80, 5.5 for ≥65, or 7
otherwise. Add two points to the yield-based rate for cyclicality and
two for uncertainty or incomplete quality. These are research hypotheses.

At a 12% hurdle the boundaries are 8%, 12%, 15% and 20% for expensive,
reasonable, attractive and highly attractive. Below 8% is excessive.
The boundaries shift with the hurdle. `decision` gives precedence to
fundamental holds. A potential entry needs strong complete quality,
reviewed assumptions, acceptable downside and a verified technical
confirmation. `preview` produces text only. Existing restrictions still
govern actual alerts.

## Evaluation

### Peer and terminal-value checks

`india.qarp_calibration` preserves the original analyst score and runs a
second calculation in parallel. Require at least three other issuers per
metric with matching filing periods and exchange dates. Compare trailing
diluted EPS to closing book per share (a proxy, not average-equity ROE),
borrowings to book and trailing operating cash flow to implied earnings.
For banks substitute standalone CET1 and gross NPA for leverage and cash
conversion. Lower leverage and lower gross NPA rank higher. Do not rank
moat, management, predictable earnings or sustainable growth from a
single quarter.

The peer percentile `p` maps to `1 + 4p` on a five-point scale. With `n`
peers, apply `n/(n+5)` of the difference from the original assessment,
limited to one point per factor. With no comparable factors, leave the
challenger absent. The alternative spread falls continuously from seven
points at a score of 50 to four at 80. The prior strength, cap and spread
are experimental choices, not fitted coefficients.

`required_multiple` solves for the year-five P/E or P/B needed to earn
the hurdle on the original business path with dividends retained as cash.
Compare it with both the assumed multiple and the current peer median.
`franchise_multiple` tests whether growth funded through retained earnings
could justify that valuation: continue base growth for zero, five or ten
extra years, then transition to 3%, 5% or 7% perpetual growth at constant
ROE. This stylised model assumes payout adjusts to fund growth. It cannot
price growth requiring external capital. A funding gap is a review flag.

For completed monthly pairs, `compare_monthly` compares the original
history benchmark with unchanged price and a same-date peer multiple,
each using only information at the starting close. The peer universe
is selected retrospectively; selection bias and short histories preclude
using this diagnostic to set five-year multiples.

The shadow report uses 1-, 3-, 6- and 12-month horizons. Each start
requires three peers on the same exchange date with the same reporting
periods. Exclude windows with missing months or share-basis breaks.
`paired_errors` reports median absolute price errors for each method
on the same windows, distinct starting dates and issuer counts. A second
summary keeps the earliest available window per issuer and then the next
starting at or after its end. These windows can still share market shocks.
An empty sample has no estimated error.

### Outcome tracking

`replay` predicts a future monthly close using the starting basis and
the median of earlier multiples, with at least two prior observations.
It rejects gaps and flagged discontinuities. The comparison is a simple
price-only benchmark on the available universe, subject to selection
bias. It cannot validate the five-year model.

`calibration` works on one instrument at a time. Pair dated, frozen
forecasts with separately verified ending wealth on the same share basis
including cash dividends. Only observations 1,825–1,832 days later qualify.
Positive median bias means the base case overestimated returns. Coverage
measures how often actual returns fell between bear and bull. Overlapping
observations are correlated. No mature observations means no estimate
and no automatic tuning of live policy.
