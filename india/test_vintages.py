import hashlib
import json
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime

from . import actions, articles, history, sectors, supplements
from .financials import IST


class Coverage(unittest.TestCase):
    def test_linked_transcript_requires_bound_notice_and_issuer(self):
        body = "PAGE 1 Margin discussion"
        filing = {
            "symbol": "TEST",
            "period": "2026-03-31",
            "published": "2026-04-15",
            "scope": "Consolidated",
            "url": "filing",
        }
        url = "https://issuer.example/call.pdf"
        proof = {
            "symbol": "TEST",
            "source": url,
            "announcement": "https://nsearchives.nseindia.in/corporate/notice.pdf",
            "text_sha256": hashlib.sha256(body.encode()).hexdigest(),
            "pdf_sha256": "b" * 64,
            "announcement_sha256": "c" * 64,
        }
        doc = {
            "symbol": "TEST",
            "kind": "transcript",
            "at": "2026-04-16",
            "url": url,
            "verification": proof,
        }

        def accepted(text, host):
            return sectors.operating_report(
                "TEST",
                "Power",
                datetime(2026, 5, 1, tzinfo=IST),
                filing,
                [(doc, text)],
                issuer_host=host,
            )["sources"]

        self.assertTrue(accepted(body, "issuer.example"))
        self.assertFalse(accepted(body, None))
        self.assertFalse(accepted(body + " altered", "issuer.example"))
        proof["announcement"] = "https://other.example/notice.pdf"
        self.assertFalse(accepted(body, "issuer.example"))

    def test_bank_reserves_require_unsegmented_same_issuer_instant(self):
        xml = """<xbrl><context id="OneD"><identifier>TEST</identifier></context>
        <context id="OneI"><identifier>TEST</identifier><instant>2024-09-30</instant></context>
        <unit id="INR"><measure>iso4217:INR</measure></unit>
        <PaidUpValueOfEquityShareCapital contextRef="OneD" unitRef="INR">200</PaidUpValueOfEquityShareCapital>
        <ReservesAndSurplus contextRef="OneI" unitRef="INR">900</ReservesAndSurplus></xbrl>"""

        def book(raw):
            return history.bank_book(ET.fromstring(raw), "TEST", "2024-09-30", 2)

        self.assertEqual(book(xml)["implied_shares"], 100)
        for bad in (
            xml.replace("30</instant>", "29</instant>"),
            xml.replace("<instant>", "<scenario/><instant>"),
            xml.replace("TEST", "OTHER"),
        ):
            with self.assertRaises(ValueError):
                book(bad)

    def test_calendar_maker_identity_and_partial_month(self):
        chart = b'{"labels":["Sample Ltd"],"datasets":[{"data":[103]}]}'
        table = json.dumps(
            [
                {"yearAsString": "2026-January", "registeredVehicleCount": 100},
                {"yearAsString": "2026-February", "registeredVehicleCount": 3},
            ]
        ).encode()

        def parse(raw):
            return supplements.registrations(
                "SAMPLE LTD", 2026, "2026-02-02", raw, table
            )

        self.assertEqual(parse(chart)["values"], {"2026-01": 100})
        for bad in (chart.replace(b"103", b"100"), chart.replace(b"Sample", b"Other")):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_petition_posting_date_not_order_date(self):
        page = b"""Date of posting Order on website
        <tr><td>1</td><td>1/TT/2025</td><td><a href="2026/orders/1.pdf">Tariff <strong>Sample Ltd</strong></a></td>
        <td>01.01.2026</td><td>05.01.2026</td><td>Transmission</td></tr>"""
        with self.assertRaises(ValueError):
            supplements.transmission_orders(page, "2026-01-03", "Sample Ltd")
        self.assertEqual(
            supplements.transmission_orders(page, "2026-01-06", "Sample Ltd")[
                "records"
            ][0]["posted"],
            "2026-01-05",
        )

    def test_rate_revision_cutoff_and_rolling_coverage(self):
        first = {
            "published": "2024-01-01",
            "earliest_use": "2024-01-02",
            "source": "a",
            "sha256": "a",
            "series": [
                {"effective": "2020-01-01", "changes_pct": {"repo": 4}},
                {"effective": "2021-01-01", "changes_pct": {"repo": 5}},
            ],
        }
        second = first | {
            "published": "2025-01-01",
            "earliest_use": "2025-01-02",
            "source": "b",
            "sha256": "b",
            "series": [{"effective": "2021-01-01", "changes_pct": {"repo": 5.5}}],
        }
        self.assertFalse(
            supplements.rate_revisions([first, second], "2025-01-01")["revisions"]
        )
        (revision,) = supplements.rate_revisions([second, first], "2025-01-02")[
            "revisions"
        ]
        self.assertEqual(revision["before"], {"repo": 5})
        self.assertEqual(revision["after"], {"repo": 5.5})

    def test_category_arithmetic_and_no_equity_proxy(self):
        headers = [""] * 4 + [
            field + " January 2026 (INR in crore)"
            for field in ("Funds Mobilized", "Repurchase/ Redemption", "Net Inflow")
        ]
        rows = [["", ""], ["", ""], headers, ["", "GOLD ETF", 0, 0, 100, 120, -20]]
        result = supplements.fund_flows(rows, "2026-01")
        self.assertEqual(list(result["categories"]), ["Gold ETF"])
        older = supplements.fund_flows(
            [*rows, ["", "Other ETFs", 0, 0, 10, 5, 5]], "2026-01"
        )
        self.assertEqual(set(older["categories"]), {"Gold ETF", "Other ETFs"})
        rows[-1][-1] = 20
        with self.assertRaises(ValueError):
            supplements.fund_flows(rows, "2026-01")

    def test_no_subsidiary_inference(self):
        data = {
            "records": [{"firm": "Sample Limited"}, {"firm": "Sample Labs Ltd."}],
            "total": 3,
        }
        screen = supplements.match_recalls(
            data, [{"Company Name": "Sample Ltd.", "Series": "EQ", "Symbol": "SAMPLE"}]
        )
        self.assertEqual(len(screen["matched"]), 1)
        self.assertTrue(screen["truncated"])

    def test_transcript_notice_is_not_a_call(self):
        item = {"at": "2026-03-05T16:30:00", "title": "Transcript", "url": "exchange"}
        at = datetime(2026, 3, 6, tzinfo=IST)
        text = "PAGE 1 Sample Limited earnings call\n"
        with self.assertRaises(ValueError):
            articles.transcript(item, text, ["Sample Limited"], at)
        text += (
            "PAGE 2 " + ("Cash flow from operations. " * 250) + "\nPAGE 3 Thank you."
        )
        self.assertEqual(
            articles.transcript(item, text, ["Sample Limited"], at)["excerpts"][0][
                "page"
            ],
            2,
        )
        with self.assertRaises(ValueError):
            articles.transcript(item, text, ["Other Limited"], at)

    def test_demerger_evidence_is_not_an_eps_adjustment(self):
        source = {
            "published": "2025-11-15T12:00:00+05:30",
            "url": "https://nsearchives.nseindia.in/corporate/a.pdf",
        }
        docs = {"allotment": b"shares", "allocation": b"costs"}
        review = {
            key: source | {"sha256": hashlib.sha256(raw).hexdigest()}
            for key, raw in docs.items()
        }
        review.update(
            symbol="TEST",
            isin="INE000A01012",
            resulting_symbol="NEW",
            effective="2025-10-01",
            record_date="2025-10-10",
            ratio="1/1",
            retained_pct="60",
            resulting_pct="40",
            filings=list("abcd"),
        )
        event = {
            "symbol": "TEST",
            "isin": review["isin"],
            "subject": "Demerger",
            "exDate": "10-Oct-2025",
            "recDate": "10-Oct-2025",
        }
        rows = []
        for digest, period in zip(
            review["filings"],
            ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"],
            strict=True,
        ):
            facts = {
                "quarter.DilutedEarningsLossPerShareFrom" + label + "Operations": {
                    "value": value,
                    "unit": "INR/shares",
                    "start": period[:5] + f"{int(period[5:7]) - 2:02d}-01",
                }
                for label, value in (("Continuing", -1), ("Discontinued", 0))
            }
            rows.append(
                {
                    "period": period,
                    "symbol": "TEST",
                    "scope": "Consolidated",
                    "isin": review["isin"],
                    "metrics": {"eps": -1},
                    "facts": facts,
                    "sha256": digest,
                    "published": period + "T19:00:00+05:30",
                }
            )

        def eligible():
            return actions.continuing_basis(
                rows,
                [event, event | {"subject": "Rights"}],
                review,
                docs,
                datetime(2026, 12, 1, tzinfo=IST),
            )

        self.assertEqual(eligible(), [event | {"subject": "Rights"}])
        rows[-1]["metrics"]["eps"] = 1
        with self.assertRaises(ValueError):
            eligible()
        rows[-1]["metrics"]["eps"] = -1
        docs["allocation"] = b"revised"
        with self.assertRaises(ValueError):
            eligible()
