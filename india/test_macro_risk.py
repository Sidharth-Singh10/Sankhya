import unittest
from datetime import date, datetime, timedelta

from . import macro, risk
from .financials import IST

DAY = date(2026, 12, 14)


class MacroTests(unittest.TestCase):
    def test_release_embargo_and_revision_basis(self):
        listing = {
            "latestReleasesData": [
                {
                    "title": "CPI",
                    "published_date": str(DAY),
                    "created_at": "2026-12-14T09:00:00Z",
                    "file_one": {"path": "uploads/latestReleases/cpi.pdf"},
                }
            ]
        }
        page = (
            "Release embargoed till 4:00 PM of 14th December, 2026. "
            "All India Consumer Price Index (CPI) with base year 2024 for the month of November, 2026 over November, 2025 is 5.12% (Provisional). "
            "Rural Urban Combined Rural Urban Combined Inflation (%) CPI (General) 4 5 4.5 5 6 5.12 CFPI 4 5 4.2 5 6 5.2 Index"
        )
        cutoff = datetime(2026, 12, 14, 16, tzinfo=IST)
        with self.assertRaises(ValueError):
            macro.inflation(listing, cutoff - timedelta(minutes=1), lambda _: page)
        result = macro.inflation(listing, cutoff, lambda _: page)
        self.assertEqual(result["period"], "2026-11-30")
        self.assertEqual(result["previous_cpi_yoy_pct"], 4.5)
        with self.assertRaises(ValueError):
            macro.inflation(
                listing, cutoff, lambda _: page.replace("5.12 CFPI", "5.15 CFPI")
            )

    def test_flow_scope_and_date(self):
        row = {"date": "14-Dec-2026", "buyValue": 120, "sellValue": 100, "netValue": 20}
        series = [{**row, "category": k} for k in ("FII/FPI", "DII")]
        self.assertEqual(
            macro.flows(series, DAY)["provisional_cash_net_inr_crore"]["DII"], 20
        )
        for rows in (
            series[:1],
            series + series,
            [series[0], {**series[1], "netValue": 30}],
        ):
            with self.assertRaises(ValueError):
                macro.flows(rows, DAY)
        with self.assertRaises(ValueError):
            macro.flows(series, DAY + timedelta(days=1))

    def test_depository_net_sign_and_total(self):
        text = """Daily Trends in FPI Investments on 14-Dec-2026
        | Net Investment (Rs. Crore) |
        | 14-Dec-2026 | Equity | Stock Exchange | 100 | 112 | (12) |
        | Primary market & others | 50 | 10 | 40 |
        | Sub-total | 150 | 122 | 28 |"""
        values = macro.nsdl_equity(text, DAY)["equity_net_inr_crore"]
        self.assertEqual(values["Stock Exchange"], -12)
        with self.assertRaises(ValueError):
            macro.nsdl_equity(text.replace("150 | 122 | 28", "151 | 122 | 29"), DAY)

    def test_rates_week_ends_cross_year(self):
        sample = (
            "Date : Jan 12, 2027 Cash Reserve Ratio and Interest Rates "
            "Item/Week Ended 2026 2027 Jan. 9 Dec. 11 Dec. 18 Dec. 25 Jan. 1 Jan. 8 1 2 3 4 5 6 Ratios "
            "Policy Repo Rate 5.25 6.00 6.00 6.00 6.00 6.00 "
            "10-Year G-Sec Par Yield (FBIL) 6.00 7.12 7.10 7.20 7.25 7.26"
        )
        result = macro.weekly(sample, date(2027, 1, 13))
        self.assertEqual(result["weeks_ended"][0], "2026-12-11")
        self.assertEqual(result["par_yield_10y_pct"][0], 7.12)
        with self.assertRaises(ValueError):
            macro.weekly(sample.replace("Dec. 18", "Dec. 20"), date(2027, 1, 13))

    def test_rotation_relative_to_nifty(self):
        dates = [str(DAY + timedelta(days=i)) for i in range(6)]
        series = {
            "Nifty 50": {dates[0]: 100, dates[-1]: 102},
            "Nifty Bank": {dates[0]: 100, dates[-1]: 99},
            "Nifty Auto": {dates[0]: 100},
        }
        self.assertEqual(
            macro.rotation(series, dates)["5"]["sector_excess_pp"], {"Nifty Bank": -3}
        )


class RiskTests(unittest.TestCase):
    def setUp(self):
        self.dates = [str(DAY - timedelta(days=i)) for i in reversed(range(61))]
        self.market = {d: 100 + i % 3 for i, d in enumerate(self.dates)}
        self.series = {
            "A": self.market,
            "B": dict.fromkeys(self.dates, 100),
            "W": dict(list(self.market.items())[-22:]),
        }
        self.snapshot = {
            "as_of": str(DAY),
            "holdings": {
                "A": {"quantity": 3, "average": 95, "sector": "Banking"},
                "B": {"quantity": 1, "average": 105, "sector": "Metals"},
            },
        }
        self.universe = {
            "A": ("Banking", "Nifty Bank"),
            "B": ("Metals", "Nifty Metal"),
            "W": ("Banking", "Nifty Bank"),
        }

    def run_report(self):
        return risk.analyse(
            self.snapshot,
            self.universe,
            {"A": 100, "B": 100},
            self.series,
            {"Nifty 50": self.market},
            self.dates,
        )

    def test_weighted_beta_stress_and_contributions(self):
        report = self.run_report()
        book = report["portfolio"]
        self.assertEqual(book["positions"]["A"]["unrealised_inr"], 15)
        self.assertEqual(book["windows"]["60"]["nifty_beta"], 0.75)
        self.assertEqual(book["windows"]["60"]["market_shock_inr"], -15)
        self.assertEqual(book["sector_stress_inr"]["Banking"], -30)
        self.assertEqual(
            report["instruments"]["A"]["windows"]["60"]["variance_contribution_pct"],
            100,
        )
        watch = report["instruments"]["W"]
        self.assertEqual(watch["same_sector_holdings"], ["A"])
        self.assertEqual(watch["windows"]["20"]["basket_correlation"], 1)
        self.assertIn("unknown", watch["windows"]["60"])
        self.assertNotIn("variance_contribution_pct", watch["windows"]["20"])

    def test_missing_prices_never_redistribute_exposure(self):
        del self.series["B"][self.dates[1]]
        windows = self.run_report()["portfolio"]["windows"]
        self.assertEqual(windows["60"]["missing_holdings"], ["B"])
        self.assertNotIn("nifty_beta", windows["60"])
        self.assertIn("nifty_beta", windows["20"])
        with self.assertRaises(ValueError):
            risk.exposure(self.snapshot, {"A": 100})

    def test_drawdown_includes_first_loss(self):
        self.assertEqual(risk.performance([-0.2, 0.25, -0.1])["max_drawdown_pct"], -20)
