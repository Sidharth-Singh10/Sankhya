import unittest
from datetime import datetime
from math import nan

from . import qarp as q

DAY = "2026-12-14"
REFS = {"report": {"date": "2026-11-03", "url": "https://example.org/results"}}
SOURCE = {"ref": "report", "why": "Recurring contracts in quarterly results"}
BASE = {**SOURCE, "growth": 0.12, "multiple": 20, "payout": 0, "roe": 0.15}
CASES = {"bear": BASE | {"growth": 0.04}, "base": BASE, "bull": BASE | {"growth": 0.2}}


class QualityResearch(unittest.TestCase):
    def test_multiple_citations_require_every_source(self):
        refs = REFS | {"call": {"date": DAY, "url": "https://example.org/call"}}
        item = SOURCE | {"ref": "report, call"}
        self.assertTrue(q.cited(item, refs, DAY))
        for bad in ("report,unknown", "report,", "report,,call"):
            self.assertFalse(q.cited(item | {"ref": bad}, refs, DAY))
        for stamp in ("2026-12-15", "2025-12-01"):
            refs["call"]["date"] = stamp
            self.assertFalse(q.cited(item, refs, DAY))

    def test_comparable_yoy_only(self):
        common = {
            "scope": "Consolidated",
            "symbol": "TEST",
            "isin": "X",
            "sha256": "abc",
            "url": "https://example.org",
        }
        records = [
            common
            | {
                "period": f"{year}-09-30",
                "published": f"{year}-11-01T10:00:00+05:30",
                "metrics": {"eps": eps, "gnpa_pct": gnpa},
            }
            for year, eps, gnpa in ((2025, 2, 2), (2026, 3, 1.5))
        ]
        at = datetime.fromisoformat("2026-12-14T15:30:00+05:30")
        changes = q.trends("TEST", records, at, [])["changes"]
        self.assertAlmostEqual(changes["eps"]["growth"], 0.5)
        self.assertAlmostEqual(changes["gnpa_pct"]["percentage_points"], -0.5)
        event = {"symbol": "TEST", "subject": "Demerger", "exDate": "10-Jan-2026"}
        self.assertIn("gap", q.trends("TEST", records, at, [event]))
        self.assertIn("gap", q.trends("TEST", records[1:], at, []))

    def test_incomplete_is_not_renormalised(self):
        inputs = {k: SOURCE | {"score": 5} for k in q.WEIGHTS}
        self.assertEqual(q.quality(inputs, REFS, DAY)["score"], 100)
        inputs["growth"]["score"] = True
        inputs["balance"]["ref"] = "unknown"
        result = q.quality(inputs, REFS, DAY)
        self.assertIsNone(result["score"])
        self.assertEqual(result["range"], [65, 100])
        self.assertEqual(q.quality(inputs, REFS, "2026-10-01")["factors"], {})

    def test_growth_inversion_and_distribution_timing(self):
        for bank in (True, False):
            case = BASE | {"payout": 0.2, "multiple": 1.5 if bank else 20}
            pv = q.project(100, 10, case, 0.13, bank)["present_value"]
            values = q.project(pv, 10, case, 0.13, bank)
            self.assertAlmostEqual(values["implied_growth"], 0.12)
            self.assertLess(values["cagr"], 0.13)
            self.assertAlmostEqual(values["dividends"][0], 0.30 if bank else 2.24)
        self.assertAlmostEqual(q.project(200, 10, BASE, 0.12)["cagr"], 0.12)
        for v in (0, -1, nan, True):
            with self.assertRaises(ValueError):
                q.project(v, 10, BASE, 0.12)

    def test_scenario_order_and_hurdles(self):
        model = q.scenarios(200, 10, CASES, REFS, DAY, 90, 0.07)
        self.assertEqual(model["band"], "Reasonable")
        self.assertAlmostEqual(q.reasonable_range(model)["base"], 200)
        stressed = q.scenarios(
            200, 10, CASES, REFS, DAY, 70, 0.08, cyclical=True, uncertain=True
        )
        self.assertGreater(stressed["hurdle"], model["hurdle"])
        self.assertLess(q.reasonable_range(stressed)["base"], 200)
        for cases in (
            CASES | {"bear": BASE},
            CASES | {"base": BASE | {"ref": "invented"}},
        ):
            with self.assertRaises(ValueError):
                q.scenarios(200, 10, cases, REFS, DAY, 90, 0.07)

    def test_risk_precedes_valuation_and_confirmation(self):
        model = q.scenarios(190, 10, CASES, REFS, DAY, 90, 0.07)

        def label(**flags):
            options = {"blocked": False, "technical": "confirmed", "reviewed": True}
            return q.decision(model, 90, **(options | flags))

        self.assertEqual(label(), "Entry consideration")
        self.assertEqual(label(technical="touch"), "Await confirmation")
        self.assertEqual(label(reviewed=False), "Verify assumptions")
        self.assertEqual(label(valuation_hold=True), "Valuation warning")
        self.assertEqual(label(valuation_hold=True, blocked=True), "Risk hold")
        model["bear_loss"] = True
        self.assertNotEqual(label(), "Entry consideration")

    def test_sector_math(self):
        self.assertAlmostEqual(
            q.cross_check(
                "justified_pb", book=100, roe=0.17, rate=0.11, perpetual_growth=0.05
            ),
            200,
        )
        self.assertAlmostEqual(
            q.cross_check("fcf", fcf_per_share=[10] * 5, rate=0.1, perpetual_growth=0),
            100,
        )
        for method, inputs in (
            ("capacity", {"capacity": 25, "ev_per_unit": 4}),
            ("segments", {"segment_ev": [70, 30]}),
            ("ev_ebitda", {"normalised_ebitda": 10, "ev_multiple": 10}),
        ):
            self.assertAlmostEqual(
                q.cross_check(method, **inputs, net_claims=20, shares=4), 20
            )
        with self.assertRaises(ValueError):
            q.cross_check("dividend", next_dividend=5, rate=0.1, perpetual_growth=0.1)
        self.assertIn("missing", q.sector_checks("Power", {}, REFS, DAY)["dividend"])

    def test_time_cutoff_and_walk_forward(self):
        def point(month, price):
            day = f"2026-{month:02d}-10"
            return {
                "as_of": day + "T15:30:00+05:30",
                "close": price,
                "pe": price / 10,
                "four_quarter_diluted_eps": 10,
                "price_source": "official",
                "filings": [{"sha256": "abc", "published": day + "T14:00:00+05:30"}],
            }

        points = [point(i, 100 + i) for i in range(1, 7)]
        points[-1]["filings"][0]["published"] = "2026-06-10T16:00:00+05:30"
        rows = q.history(points, DAY)["observations"]
        self.assertEqual(len(rows), 5)
        outcomes = q.replay(rows)
        self.assertAlmostEqual(outcomes[0]["forecast"], 101.5)
        self.assertFalse(q.replay(rows, ["2026-04-04", "2026-05-01"]))
        self.assertFalse(q.replay(rows[:3] + rows[4:]))
        self.assertEqual(len(q.history(points, "2026-02-28")["observations"]), 2)

    def test_calibration_excludes_immature_and_discontinuous_records(self):
        forecasts = [
            {
                "day": DAY,
                "price": 200,
                "model": q.scenarios(200, 10, CASES, REFS, DAY, 90, 0.07),
            }
        ]
        outcomes = {DAY: {"day": "2031-12-15", "wealth": 200 * 1.12**5}}
        result = q.calibration(forecasts, outcomes)
        self.assertAlmostEqual(result["median_bias"], 0)
        self.assertEqual(result["coverage"], 1)
        self.assertEqual(
            q.calibration(forecasts, outcomes, ["2029-01-02"])["mature"], 0
        )
        outcomes[DAY]["day"] = "2027-01-01"
        self.assertIsNone(q.calibration(forecasts, outcomes)["median_bias"])

    def test_etf_uses_matched_dates(self):
        tr = {
            "tracking_error_pct": {"value": 0.1, "as_of": "2026-12-01"},
            "sha256": "a",
        }
        f = q.fund(DAY, tr, {"date": "2026-12-11", "close": 101, "nav": 100}, "index")
        self.assertIn("tracking_error_pct", f["unknown"])
        self.assertAlmostEqual(f["historical_premium"], 0.01)
        self.assertNotIn(
            "historical_premium", q.fund(DAY, tr, {"date": "2026-12-15"}, "index")
        )
