import unittest
from datetime import date, datetime, timedelta

from . import domestic as d
from . import policy as p


class GovernmentIndices(unittest.TestCase):
    def test_wholesale_embargo_and_commodity_identity(self):
        release = """till 12:00 Noon of 14th December 2026 OFFICE OF THE ECONOMIC ADVISER
        FINAL INDEX FOR THE MONTH OF SEPTEMBER 2026
        Provisional Estimates of Wholesale Price Index (Base Year 2022-23) for the month of November 2026
        index for All Commodities for November 2026 stands at 113.6, whereas it was 113.3 in October 2026"""
        rows = [
            [
                "Level",
                "Commodity Name",
                "Commodity Code",
                "Commodity Weight",
                "Nov-25",
                "Oct-26",
                "Nov-26",
            ],
            ["ALL", "All Commodities", "1000000000", 100, 101.5, 113.3, 113.6],
            *[["Item", name, code, 1, 100, 110, 121] for code, name in d.ITEMS.items()],
        ]
        now = datetime(2026, 12, 14, 12, tzinfo=d.IST)
        result = d.parse("wpi", rows, release, now)
        self.assertEqual(result["values"]["Iron Ore"]["mom_pct"], 10)
        self.assertEqual(result["values"]["Iron Ore"]["yoy_pct"], 21)
        for bad, when in [
            (release, now - timedelta(seconds=1)),
            (release.replace("113.6", "113.8"), now),
            (release.replace("2022-23", "2011-12"), now),
        ]:
            with self.assertRaises(ValueError):
                d.parse("wpi", rows, bad, when)
        rows[2][1] = "Unrelated commodity"
        with self.assertRaises(ValueError):
            d.parse("wpi", rows, release, now)

    def test_production_compares_both_denominators_to_pdf(self):
        text = """till 5:00 PM of 20th November 2026 OFFICE OF THE ECONOMIC ADVISER
        FINAL INDEX FOR THE MONTH OF SEPTEMBER 2026
        Provisional Index of Core Industries for the month of October 2026 (Base Year 2022-23)
        Oct-25 1 2 3 4 5 6 7 8 9 10 Sep-26 1 2 3 4 5 6 7 8 9 10 Oct-26 (P) 1 2 3 4 5 6 7 8 9 10 Data for October 2026"""
        rows = [
            ["Index: Overall and Sector-wise (Base Year 2022-23)"],
            ["Months/Years", *d.OUTPUT],
            *[[label, 10, *range(1, 10)] for label in ("Oct-25", "Sep-26", "Oct-26")],
        ]
        now = datetime(2026, 11, 20, 17, tzinfo=d.IST)
        self.assertEqual(
            d.parse("core", rows, text, now)["values"]["Iron Ore"]["index"], 9
        )
        rows[2][10] = 11
        with self.assertRaises(ValueError):
            d.parse("core", rows, text, now)


class PolicyArchive(unittest.TestCase):
    day = date(2022, 5, 4)
    index = b"""<td class="tableheader"><b>May 04, 2022</b></td>
    <td><a href="https://rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=123">Resolution of the Monetary Policy Committee</a></td>"""
    release = b"""Date : May 04, 2022 Resolution of the Monetary Policy Committee
    decided to increase the policy repo rate by 40 basis points from 4.0 per cent to 4.4 per cent."""

    def test_direct_resolution_identity_and_change(self):
        (entry,) = p.resolutions(self.index, 2023, self.day)
        row = p.decision(entry, self.release, self.day)
        self.assertEqual(row["repo_pct"], 4.4)
        self.assertEqual(row["earliest_use"], "2022-05-05")
        for raw in (
            self.release.replace(b"40 basis", b"25 basis"),
            self.release.replace(b"04,", b"05,"),
        ):
            with self.assertRaises(ValueError):
                p.decision(entry, raw, self.day)
        with self.assertRaises(ValueError):
            p.resolutions(self.index, 2022, self.day)

    def test_book_conflict_and_out_of_scope(self):
        (entry,) = p.resolutions(self.index, 2023, self.day)
        row = p.decision(entry, self.release, self.day)
        book = {
            "published": "2022-05-04",
            "source": "book",
            "sha256": "a" * 64,
            "series": [{"effective": "2022-04-01", "changes_pct": {"repo": 4}}],
        }
        self.assertEqual(p.reconcile([row], book, self.day)["checks"]["conflict"], 1)
        book["published"] = "2022-05-03"
        self.assertEqual(p.reconcile([row], book, self.day)["checks"]["outside"], 1)
        with self.assertRaises(ValueError):
            p.reconcile([row, row], book, self.day)
