import unittest

from . import qarp as q
from . import qarp_calibration as c


class PeerCalibration(unittest.TestCase):
    def test_quality_directions_and_coverage(self):
        baseline = {"score": 60, "factors": {k: {"score": 3} for k in q.WEIGHTS}}
        peers = {k: {"cet1_pct": 14, "gnpa_pct": 2, "debt_to_book": 0.4} for k in "ABC"}
        own = {"cet1_pct": 16, "gnpa_pct": 1, "debt_to_book": 0.5}
        self.assertGreater(c.score_check(baseline, own, peers, True)["challenger"], 60)
        self.assertLess(c.score_check(baseline, own, peers, False)["challenger"], 60)
        self.assertIsNone(c.score_check(baseline, own, {}, True)["challenger"])
        self.assertIsNone(
            c.score_check(baseline | {"score": None}, own, peers, False)["challenger"]
        )

    def test_required_multiple_matches_projected_wealth(self):
        case = {"growth": 0.12, "multiple": 20, "payout": 0.15, "roe": 0.16}
        for bank in (True, False):
            base = q.project(200, 10, case, 0.13, bank)
            multiple = c.required_multiple(200, base, 0.13)
            updated = q.project(200, 10, case | {"multiple": multiple}, 0.13, bank)
            self.assertAlmostEqual(updated["cagr"], 0.13)
            self.assertGreater(updated["present_value"], 200)

    def test_funding_and_maturity(self):
        case = {"roe": 0.17, "growth": 0.05}
        for years in (0, 5, 10):
            self.assertAlmostEqual(
                c.franchise_multiple(case, 0.11, 0.05, years, True), 2
            )
            self.assertAlmostEqual(
                c.franchise_multiple(case, 0.11, 0.05, years, False), 2 * 1.05 / 0.17
            )
        with self.assertRaises(ValueError):
            c.franchise_multiple(case | {"growth": 0.20}, 0.11, 0.05, 5, False)
        with self.assertRaises(ValueError):
            c.franchise_multiple(case, 0.11, 0.11, 5, False)

    def test_no_score_cliff(self):
        rates = [
            c.challenger_hurdle(x, 0.08, cyclical=False, uncertain=True)
            for x in (64, 65, 66)
        ]
        self.assertAlmostEqual(rates[0] - rates[1], 0.001)
        self.assertAlmostEqual(rates[1] - rates[2], 0.001)

    def test_paired_comparison_uses_start_date(self):
        series = [
            {
                "day": f"2026-0{i}-28",
                "multiple": 10,
                "close": 100,
                "basis": 10,
                "periods": ["Q1"],
            }
            for i in range(1, 5)
        ]
        peers = {
            s: {
                r["day"]: r | {"multiple": 12 if r["day"] == "2026-03-28" else 999}
                for r in series
            }
            for s in "ABC"
        }
        result = c.compare_monthly(series, peers)
        self.assertAlmostEqual(result[0]["same_day_peers"], 0.2)
        peers["A"]["2026-03-28"]["periods"] = ["Q2"]
        self.assertFalse(c.compare_monthly(series, peers))

    def test_longer_pairs_require_contiguous_months_and_unbroken_basis(self):
        history = [
            {
                "day": f"2026-{i:02d}-25",
                "multiple": 10,
                "close": 100,
                "basis": 10,
                "periods": ["Q1"],
            }
            for i in range(1, 10)
        ]
        panel = {s: {r["day"]: r for r in history} for s in "ABC"}
        pairs = c.compare_monthly(history, panel, horizon=3)
        self.assertEqual(len(pairs), 4)
        summary = c.paired_errors({"X": pairs, "Y": pairs})
        self.assertEqual(summary["non_overlapping_by_issuer"]["count"], 4)
        self.assertEqual(summary["distinct_starts"], 4)
        self.assertEqual(summary["issuers"], 2)
        self.assertFalse(
            c.compare_monthly(history, panel, horizon=6, breaks=["2026-07-14"])
        )
        self.assertFalse(c.compare_monthly(history[:5] + history[6:], panel, horizon=6))
        with self.assertRaises(ValueError):
            c.paired_errors({"X": pairs, "Y": c.compare_monthly(history, panel)})
        with self.assertRaises(ValueError):
            c.paired_errors({"X": pairs + pairs})
