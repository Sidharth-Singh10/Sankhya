import json
import unittest
from datetime import datetime

from . import listings as l
from .financials import IST


class ListingEvidence(unittest.TestCase):
    def setUp(self):
        master = b"SYMBOL, SERIES, DATE OF LISTING, PAID UP VALUE, ISIN NUMBER, FACE VALUE\nABC,EQ,05-JAN-2026,1,INE000A01012,1\n"
        self.identity = l.listing(master, "ABC", "INE000A01012", "2026-01-21")

    def test_market_screen_checks_multiplicity_and_isin(self):
        event = {
            "symbol": "XYZ",
            "isin": "INE000B01012",
            "series": "EQ",
            "subject": "Dividend",
            "exDate": "10-Jan-2026",
            "recDate": "10-Jan-2026",
        }
        sheet = b"SYMBOL,SERIES,PURPOSE,EX-DATE,RECORD DATE\nXYZ,EQ,Dividend,10-Jan-2026,10-Jan-2026\n"

        def screen(rows, raw=sheet):
            return l.action_screen(
                self.identity, {2026: (json.dumps(rows).encode(), raw)}
            )["events"]

        self.assertEqual(screen([event]), [])
        matched = event | {"symbol": "ABC", "isin": self.identity["isin"]}
        self.assertEqual(screen([matched], sheet.replace(b"XYZ", b"ABC")), [matched])
        for rows in ([], [event, event], [event | {"isin": self.identity["isin"]}]):
            with self.assertRaises(ValueError):
                screen(rows)

    def test_listing_date_is_not_the_report_date(self):
        row = {
            "date": "02-JAN-2026",
            "broadcastDate": "06-Jan-2026 10:00:00",
            "isin": self.identity["isin"],
            "symbol": "ABC",
            "pr_and_prgrp": "65",
            "public_val": "35",
            "xbrl": "https://nsearchives.nseindia.com/corporate/xbrl/example.xml",
        }

        def xml(scale):
            text = """<xbrl><ScripCode>500001</ScripCode><Symbol>ABC</Symbol>
            <ISIN>INE000A01012</ISIN><DateOfReport>2026-01-02</DateOfReport>
            <DateOfListing>2026-01-05</DateOfListing>
            <unit id="shares"><measure>xbrli:shares</measure></unit>
            <unit id="pure"><measure>xbrli:pure</measure></unit>"""
            for group, count in (
                ("ShareholdingOfPromoterAndPromoterGroup", 65),
                ("PublicShareholding", 35),
                ("ShareholdingPattern", 100),
            ):
                text += f"""<context id="{group}">
                <identifier scheme="http://www.nseindia.com/NSESymbol">ABC</identifier>
                <instant>2026-01-05</instant>
                <explicitMember dimension="CategoryOfShareholdersAxis">{group}Member</explicitMember>
                </context><NumberOfShares contextRef="{group}" unitRef="shares">{count}</NumberOfShares>
                <ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="{group}" unitRef="pure">{count * scale / 100}</ShareholdingAsAPercentageOfTotalNumberOfShares>"""
            return (text + "</xbrl>").encode()

        def parse(raw, day=21):
            return l.listing_pattern(
                self.identity, row, raw, datetime(2026, 1, day, tzinfo=IST)
            )

        for scale in (1, 100):
            self.assertEqual(parse(xml(scale))["percentages"]["promoter"], 65)
        for bad in (
            xml(10),
            xml(1).replace(b">35</", b">34</"),
            xml(1).replace(b"05</instant>", b"02</instant>"),
            xml(1).replace(b">ABC</identifier>", b">XYZ</identifier>"),
        ):
            with self.assertRaises(ValueError):
                parse(bad)
        with self.assertRaises(ValueError):
            parse(xml(1), 5)
