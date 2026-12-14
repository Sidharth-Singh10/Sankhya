import io
import unittest
import zipfile
from datetime import datetime

from . import commodities, fund_tracking, sectors
from .financials import IST

NOW = datetime(2026, 12, 14, 16, tzinfo=IST)


def workbook(rows, strings):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "xl/styles.xml", '<styles><cellXfs><xf numFmtId="10"/></cellXfs></styles>'
        )
        archive.writestr(
            "xl/sharedStrings.xml",
            "<sst>" + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>",
        )
        for i, sheet in enumerate(rows, 1):
            xml = "<worksheet>"
            for n, row in enumerate(sheet, 1):
                xml += f'<row r="{n}">'
                for key, v in row.items():
                    kind = "s" if isinstance(v, str) else "n"
                    xml += f'<c r="{key}{n}" t="{kind}" s="0"><v>{strings.index(v) if kind == "s" else v}</v></c>'
                xml += "</row>"
            archive.writestr(f"xl/worksheets/sheet{i}.xml", xml + "</worksheet>")
    return buffer.getvalue()


class IssuerTests(unittest.TestCase):
    def test_bank_deltas_respect_identity_and_revisions(self):
        current = {
            "symbol": "XYZ",
            "isin": "A",
            "scope": "Standalone",
            "period": "2026-09-30",
            "published": "2026-10-25T18:00:00+05:30",
            "url": "filing",
            "metrics": {"gnpa_pct": 2.5},
        }
        prior = {
            **current,
            "period": "2026-06-30",
            "published": "2026-08-01T10:00:00+05:30",
            "metrics": {"gnpa_pct": 3.0},
        }
        future = {
            **prior,
            "published": "2026-12-15T10:00:00+05:30",
            "metrics": {"gnpa_pct": 2.0},
        }
        other = {**prior, "period": "2025-09-30", "isin": "B"}
        changes = sectors.bank_changes([current, prior, other, future], NOW, current)
        self.assertNotIn("yoy", changes)
        self.assertEqual(changes["qoq"]["change_percentage_points"]["gnpa_pct"], -0.5)

    def test_regulator_month_and_scope(self):
        html = 'Telecom Subscription Data as on October, 2026</div>02/12/2026</div><a href="/sites/default/files/sample.pdf">'
        table = "PAGE 2 Top five Broadband (Wired & Wireless) Service providers at the end of October 2026 Subscriber base (In million) 1. Alpha 5.1 2. Beta 4.1 3. Gamma 3.1 4. Delta 2.1 5. Epsilon 1.1"
        result = sectors.broadband(html, NOW.date(), lambda _: table)
        self.assertEqual(result["period"], "2026-10-31")
        with self.assertRaises(ValueError):
            sectors.broadband(
                html, NOW.date(), lambda _: table.replace("October", "September")
            )
        with self.assertRaises(ValueError):
            sectors.broadband(html, NOW.date().replace(day=1), lambda _: table)

    def test_conflicting_periods_and_cutoff(self):
        filing = {
            "symbol": "XYZ",
            "scope": "Standalone",
            "period": "2026-09-30",
            "published": "2026-10-25T18:00:00",
            "url": "filing",
            "metrics": {"cet1_pct": 13.5},
        }
        doc = {
            "url": "https://nsearchives.nseindia.com/a.pdf",
            "kind": "release",
            "at": "2026-10-25T18:00:00",
            "symbol": "XYZ",
        }
        text = "PAGE 3 Net Interest Margin (NIM) at 3.2%\nPAGE 4 Net Interest Margin (NIM) at 2.9%"
        inputs = [
            (doc, text),
            ({**doc, "symbol": "OTHER"}, text),
            ({**doc, "at": "2026-12-14T16:01:00"}, text),
        ]
        result = sectors.operating_report("XYZ", "Banking", NOW, filing, inputs)
        self.assertEqual(result["reported"], {"cet1_pct": 13.5})
        self.assertEqual(result["ambiguous"], ["nim"])
        self.assertEqual(len(result["excluded"]), 2)
        self.assertEqual(result["candidates"]["nim"][1]["page"], 4)
        filing["period"] = "2026-03-31"
        self.assertFalse(
            sectors.operating_report("XYZ", "Banking", NOW, filing, inputs)["reported"]
        )

    def test_event_window_and_unread(self):
        doc = {
            "symbol": "XYZ",
            "url": "one",
            "type": "Monthly Sales",
            "title": "",
            "at": "2026-12-01",
        }
        rows = [
            doc,
            doc,
            {**doc, "url": "two", "at": "2026-10-01"},
            {**doc, "url": "three"},
        ]
        result = sectors.event_report(
            "XYZ",
            "Automotive / EV",
            NOW,
            rows,
            lambda d: "PAGE 2 Domestic sales increased" if d["url"] == "one" else "",
        )
        self.assertEqual(result["unread"], ["three"])
        self.assertEqual(len(result["events"]), 1)

    def test_etf_age_scale_and_horizon(self):
        titles = [
            "Tracking Error (%) as on 01-Dec-2026",
            "Tracking Difference (%) as on 30-Nov-26",
            "1 Year",
            "Test Fund",
        ]
        row = {"B": "Test Fund", "D": -0.007}
        raw = workbook(
            [
                [{"D": titles[0]}, {"B": "Test Fund", "D": 0.001}],
                [{"D": titles[1]}, {"D": titles[2]}, row],
            ],
            titles,
        )
        report = fund_tracking.tracking(raw, "Test Fund", NOW.date())
        self.assertIn("tracking_error_pct", report["unknown"])
        self.assertEqual(report["tracking_difference_1y_pct"]["value"], -0.7)
        self.assertEqual(
            len(fund_tracking.tracking(raw, "Other Fund", NOW.date())["unknown"]), 2
        )

    def test_fund_size_keeps_month_end_separate(self):
        text = "Test Fund Type of Scheme: ETF AAUM: ₹ 500.00 Cr AUM: ₹ 420.00 Cr Date as on October 31, 2026"
        self.assertEqual(
            fund_tracking.fund_size(text, "Test Fund", NOW.date())["aum_inr_crore"], 420
        )
        with self.assertRaises(ValueError):
            fund_tracking.fund_size(
                text + " Date as on November 30, 2026", "Test Fund", NOW.date()
            )

    def test_monthly_benchmark_publication(self):
        strings = [
            "World Bank Commodity Price Data",
            "Updated on December 02, 2026",
            "Gold",
            "($/troy oz)",
            "2026M10",
            "2026M11",
        ]
        raw = workbook(
            [
                [],
                [
                    {"A": strings[0]},
                    {},
                    {},
                    {"A": strings[1]},
                    {"D": "Gold"},
                    {"D": strings[3]},
                    {"A": strings[4], "D": 100},
                    {"A": strings[5], "D": 105},
                ],
            ],
            strings,
        )
        out = commodities.parse(raw, "source", NOW.date())
        self.assertEqual(out["values"]["Gold"]["mom_pct"], 5)
        self.assertEqual(out["period_end"], "2026-11-30")
        for when in (NOW.replace(day=1), NOW.replace(year=2027)):
            with self.assertRaises(ValueError):
                commodities.parse(raw, "source", when.date())
