import json
import unittest
from datetime import date

from . import financials, history, supplements
from .monitor import Event, Rule, step


class HistoricalEvidence(unittest.TestCase):
    def test_quarter_accession_and_contradiction(self):
        row = {
            "symbol": "TEST",
            "companyName": "Test Ltd",
            "isin": "INE000A01012",
            "period": "Quarterly",
            "cumulative": "Non-cumulative",
            "consolidated": "Consolidated",
            "fromDate": "01-Jul-2024",
            "toDate": "30-Sep-2024",
            "seqNumber": "123",
            "filingDate": "01-Nov-2024 15:29",
            "broadCastDate": "01-Nov-2024 15:29:00",
            "exchdisstime": "01-Nov-2024 15:32:00",
            "params": "abc",
            "industry": "-",
            "indAs": "Ind-AS",
            "format": "New",
            "xbrl": "test.xml",
        }
        raw = json.dumps(
            {
                "seqnum": "123",
                "longname": "Test Ltd",
                "periodEndDT": row["toDate"],
                "filingDate": row["filingDate"],
                "resultsData2": {
                    "re_diluted_eps": "2.1",
                    "re_face_val": "1",
                    "re_seq_num": "123",
                },
            }
        ).encode()
        xml = b"""<xbrl><unit id="INRPerShare"><divide>
        <unitNumerator><measure>iso4217:INR</measure></unitNumerator>
        <unitDenominator><measure>xbrli:shares</measure></unitDenominator></divide></unit>
        <Symbol contextRef="OneD">TEST</Symbol>
        <DateOfEndOfReportingPeriod contextRef="OneD">2024-09-30</DateOfEndOfReportingPeriod>
        <NatureOfReportStandaloneConsolidated contextRef="OneD">Consolidated</NatureOfReportStandaloneConsolidated>
        <FaceValueOfEquityShareCapital contextRef="OneD" unitRef="INRPerShare">1</FaceValueOfEquityShareCapital>
        <DilutedEarningsPerShareAfterExtraordinaryItems contextRef="OneD" unitRef="INRPerShare">2.1</DilutedEarningsPerShareAfterExtraordinaryItems>
        <DilutedEarningsPerShareAfterExtraordinaryItems contextRef="FourD" unitRef="INRPerShare">8</DilutedEarningsPerShareAfterExtraordinaryItems>
        </xbrl>"""
        filing = history.legacy(row, raw, xml)
        self.assertEqual(filing["metrics"]["eps"], 2.1)
        self.assertEqual(filing["published"], "2024-11-01T15:32:00+05:30")
        for bad in (
            xml.replace(b"2.1", b"8"),
            xml.replace(b"INR</", b"USD</"),
            xml.replace(b"TEST", b"OTHER"),
        ):
            with self.assertRaises(ValueError):
                history.legacy(row, raw, bad)
        with self.assertRaises(ValueError):
            history.legacy(row, raw.replace(b"123", b"124"), xml)

    def test_fiscal_rollover(self):
        old = {
            "currency": "INR",
            "source": "provider",
            "as_of": "2025-03-01T00:00:00Z",
            "eps_estimate": {"next_year": 12},
            "eps_fiscal_end": {"next_year": "2026-03-31"},
        }
        new = old | {
            "as_of": "2025-06-01T00:00:00Z",
            "eps_estimate": {"current_year": 11, "next_year": 15},
            "eps_fiscal_end": {"current_year": "2026-03-31", "next_year": "2027-03-31"},
        }
        self.assertEqual(
            financials.fiscal_revisions(old, new)["2026-03-31"]["change"], -1
        )
        self.assertFalse(financials.fiscal_revisions(old, new | {"currency": "USD"}))

    def test_gross_entitlements(self):
        a, b = (
            {"session": "2019-01-31", "close": 100},
            {"session": "2024-01-31", "close": 60},
        )
        events = [
            {"exDate": "10-Mar-2020", "subject": "Bonus 1:1"},
            {"exDate": "11-Mar-2021", "subject": "Dividend - Rs 3 Per Share"},
        ]
        self.assertEqual(history.historical_wealth(a, b, events)["wealth"], 126)
        with self.assertRaises(ValueError):
            history.historical_wealth(
                a, b, [{"exDate": "10-Mar-2020", "subject": "Demerger"}]
            )

    def test_deal_period_and_indian_number_format(self):
        day = date(2026, 1, 1)
        raw = b'Date,Symbol,Security Name,Client Name,Buy / Sell,Quantity Traded,Trade Price / Wght. Avg. Price\n01-JAN-2026,ABC,Company,Name,BUY,"1,00,000",50\n'
        self.assertEqual(supplements.deals(raw, day, day)[0]["quantity"], 100000)
        with self.assertRaises(ValueError):
            supplements.deals(raw.replace(b"01-JAN", b"02-JAN"), day, day)


class ConfirmationHistory(unittest.TestCase):
    def test_low_and_following_session(self):
        rule = Rule(low_in_zone=True, next_session=True, floor=105)
        state = {}

        def tick(day, prev):
            return step(
                state,
                rule,
                (100, 110),
                112,
                day,
                previous=prev,
                official=True,
                session_low=104,
            )

        self.assertEqual(tick("Fri", "Thu"), Event.WATCH)
        self.assertEqual(tick("Fri", "Thu"), Event.WATCH)
        self.assertEqual(tick("Tue", "Mon"), Event.WATCH)
        self.assertEqual(tick("Wed", "Tue"), Event.CONFIRMED)

    def test_relative_volume_and_reclaim(self):
        rule = Rule(
            consecutive=2,
            consecutive_reclaim=True,
            reclaim=111,
            relative_volume="above",
        )
        for first, expected in [(99, Event.WATCH), (100, Event.CONFIRMED)]:
            state = {}
            step(state, rule, (100, 110), 105, "Thu")
            for d, prev, qty in [("Fri", "Thu", first), ("Mon", "Fri", 110)]:
                result = step(
                    state,
                    rule,
                    (100, 110),
                    112,
                    d,
                    official=True,
                    previous=prev,
                    volume=qty,
                    mean=100,
                )
            self.assertEqual(result, expected)

    def test_gap_not_repeated_after_pending_exit(self):
        state = {}

        def tick(price):
            return step(
                state,
                Rule(manual=True),
                (100, 110),
                price,
                "Mon",
                opening=97,
                prior_close=115,
            )

        self.assertEqual(
            [tick(x) for x in (97, 104, 96, 95, 101)],
            [Event.GAP, Event.PENDING, Event.WATCH, Event.WATCH, Event.PENDING],
        )
