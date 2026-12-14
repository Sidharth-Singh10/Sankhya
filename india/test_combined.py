import hashlib
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from . import financials as f
from . import ownership
from .actions import classify, on_basis
from .articles import news_index, published_extract
from .monitor import (
    Calendar,
    Event,
    binding_key,
    disclosure_events,
    last_session,
    previous_session,
    reviewed_rule,
    should_notify,
    step,
)
from .ownership import changes, insider_events, pattern


class IssuerEvidence(unittest.TestCase):
    def test_dual_listing_needs_same_bytes_and_equity_scrip(self):
        xml = b"<xbrl><ScripCode>500001</ScripCode><Symbol>TEST</Symbol><ISIN>INE000A01012</ISIN><DateOfReport>2026-09-30</DateOfReport></xbrl>"
        pattern = {
            "bse_code": "500001",
            "isin": "INE000A01012",
            "published": "2026-10-10T12:00:00+05:30",
            "period": "2026-09-30",
            "sha256": hashlib.sha256(xml).hexdigest(),
        }
        bse = {
            "scripcode": "500001",
            "at": "2026-12-14T12:00:00",
            "url": "https://www.bseindia.com/xml-data/corpfiling/AttachLive/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.pdf",
        }
        nse = {
            "symbol": "TEST",
            "url": "https://nsearchives.nseindia.in/corporate/test.pdf",
            "at": "2026-12-14T12:05:00",
        }

        def verify(item, pdf=b"%PDF-1", hour=13):
            return ownership.announcement_match(
                pattern,
                xml,
                item,
                nse,
                b"%PDF-1",
                pdf,
                datetime(2026, 12, 14, hour, tzinfo=f.IST),
            )

        self.assertEqual(verify(bse)["symbol"], "TEST")
        with self.assertRaises(ValueError):
            verify(bse | {"scripcode": "900001"})
        with self.assertRaises(ValueError):
            verify(bse, b"%PDF-2")
        with self.assertRaises(ValueError):
            verify(bse, hour=12)

    def test_vendor_broad_liquidity_preserves_cash_definition(self):
        facts = {
            "instant." + key: {"unit": "INR", "value": value}
            for key, value in (
                ("CashAndCashEquivalents", 50),
                ("BankBalanceOtherThanCashAndCashEquivalents", 60),
                ("CurrentInvestments", 90),
            )
        }
        record = {"period": "2026-09-30", "url": "filing", "facts": facts}
        vendor = {"total_cash": 200}
        bridge = f.cash_bridge(record, vendor)
        self.assertTrue(bridge["matches_broad_total"])
        self.assertFalse(f.reconcile({}, {"cash": 50}, vendor, bridge))
        self.assertFalse(
            f.cash_bridge(record, {"total_cash": 190})["matches_broad_total"]
        )
        del facts["instant.CurrentInvestments"]
        self.assertIsNone(f.cash_bridge(record, vendor))
        self.assertTrue(f.reconcile({}, {"cash": 50}, vendor))

    def test_sitemap_uses_publication_not_modification_and_binds_host(self):
        raw = b"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
            xmlns:n="http://www.google.com/schemas/sitemap-news/0.9">
            <url><loc>https://www.livemint.com/example</loc><lastmod>2026-12-14</lastmod>
            <n:news><n:publication><n:language>en</n:language></n:publication>
            <n:publication_date>2026-12-13T23:00:00Z</n:publication_date>
            <n:title>Example</n:title></n:news></url></urlset>"""

        def index(data):
            return news_index(
                data,
                "https://www.livemint.com/sitemap/today.xml",
                datetime(2026, 12, 14, 9, tzinfo=f.IST),
            )

        self.assertEqual(index(raw)[0]["at"], "2026-12-14T04:30:00+05:30")
        for invalid in (
            raw.replace(b"12-13", b"12-14"),
            raw.replace(b"12-13", b"12-01"),
            raw.replace(b"livemint.com", b"livemint.com.example"),
        ):
            self.assertFalse(index(invalid))

    def test_publisher_matches_date_and_company(self):
        item = {
            "url": "https://www.livemint.com/example",
            "at": "2026-12-14T09:00:00+05:30",
        }
        page = (
            '<script type="application/ld+json">'
            + json.dumps(
                {
                    "articleBody": "ABC Holdings " * 30,
                    "datePublished": "2026-12-14T08:00:00+05:30",
                }
            )
            + "</script>"
        )
        self.assertIn("ABC Holdings", published_extract(item, page, ["ABC"])["excerpt"])
        self.assertIsNone(published_extract(item, page, ["AB"]))
        self.assertIsNone(
            published_extract(item, page.replace("12-14", "12-13"), ["ABC"])
        )

    def test_scoped_ownership_and_denominator(self):
        xml = b"""<xbrl><Symbol>ABC</Symbol><ISIN>INE000A01012</ISIN><DateOfReport>2026-09-30</DateOfReport>
        <context id="p"><period><instant>2026-09-30</instant></period><scenario>
        <explicitMember dimension="a:CategoryOfShareholdersAxis">a:ShareholdingOfPromoterAndPromoterGroupMember</explicitMember>
        </scenario></context>
        <NumberOfShares contextRef="p" unitRef="shares">600</NumberOfShares>
        <NumberOfSharesEncumberedUnderPledged contextRef="p" unitRef="shares">30</NumberOfSharesEncumberedUnderPledged>
        <ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="p" unitRef="pure">0.60</ShareholdingAsAPercentageOfTotalNumberOfShares>
        <NumberOfShares contextRef="other" unitRef="shares">1000</NumberOfShares></xbrl>"""
        row = {
            "symbol": "ABC",
            "isin": "INE000A01012",
            "date": "30-Sep-2026",
            "pr_and_prgrp": "60",
            "broadcastDate": "01-Oct-2026 12:00:00",
            "revisionDate": "03-Oct-2026",
            "xbrl": "source",
        }
        latest = pattern(row, xml)
        self.assertEqual(latest["facts"]["pledged_of_promoter_pct"], 5)
        self.assertTrue(latest["published"].startswith("2026-10-03T23:59"))
        prior = {**latest, "period": "2026-06-30", "facts": {"promoter_pct": 59}}
        self.assertEqual(changes([latest, prior]), {"promoter_pct": 1})
        self.assertFalse(changes([latest, {**prior, "period": "2025-12-31"}]))
        with self.assertRaises(ValueError):
            pattern({**row, "symbol": "OTHER"}, xml)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ownership, "ROOT", Path(tmp)),
        ):
            path = Path(tmp) / "bse-patterns" / "ABC" / "filing.json"
            body = xml.replace(
                b"<xbrl>", b"<xbrl><ScripCode>123456</ScripCode>"
            ).replace(b">30<", b">60<")
            f.save(path.with_suffix(".xml"), body)
            f.save(
                path,
                json.dumps(
                    row
                    | {
                        "xbrl": "https://www.bseindia.com/example.xml",
                        "sha256": hashlib.sha256(body).hexdigest(),
                    }
                ).encode(),
            )
            nse = [latest | {"bse_code": "123456"}]

            def compare(day):
                return ownership.bse_checks(
                    "ABC", row["isin"], nse, datetime(2026, 10, day, tzinfo=f.IST)
                )

            self.assertFalse(compare(3))
            self.assertEqual(
                compare(4)[0]["differences"]["pledged_of_promoter_pct"], [5, 10]
            )
            path.with_suffix(".xml").write_bytes(xml)
            with self.assertRaises(ValueError):
                compare(4)

    def test_insider_transactions_are_not_merged(self):
        raw = b"""<xbrl><Symbol>ABC</Symbol><ISINCode>INE000A01012</ISINCode>
        <SecuritiesAcquiredOrDisposedNumberOfSecurity contextRef="a">10</SecuritiesAcquiredOrDisposedNumberOfSecurity>
        <SecuritiesAcquiredOrDisposedTransactionType contextRef="b">Sell</SecuritiesAcquiredOrDisposedTransactionType>
        <SecuritiesAcquiredOrDisposedTransactionType contextRef="a">Buy</SecuritiesAcquiredOrDisposedTransactionType>
        <ModeOfAcquisitionOrDisposal contextRef="a">ESOP</ModeOfAcquisitionOrDisposal></xbrl>"""
        self.assertEqual(
            insider_events("ABC", "INE000A01012", raw),
            [{"context": "a", "quantity": "10", "side": "Buy", "mode": "ESOP"}],
        )
        with self.assertRaises(ValueError):
            insider_events("ABC", "OTHER", raw)

    def test_bonus_and_split_rebase_only_before_ex_date(self):
        row = {
            "period": "2026-03-31",
            "published": "2026-04-15T13:00:00+05:30",
            "metrics": {"eps": 10, "implied_shares": 200, "face": 5},
        }
        split = {
            "subject": "Face Value Split (Sub-Division) - From Rs 5/- Per Share To Rs 2/- Per Share",
            "exDate": "10-May-2026",
        }
        bonus = {"subject": "Bonus 1:1", "exDate": "01-Jul-2026"}
        result, events = on_basis([row], [split, bonus, bonus], date(2026, 7, 1))
        self.assertEqual(result, [{"eps": 2, "implied_shares": 1000, "face": 2}])
        self.assertEqual(len(events), 2)
        self.assertEqual(on_basis([row], [split], date(2026, 5, 9))[0][0]["eps"], 10)
        self.assertIsNone(classify("Rights issue 1:2")[1])
        with self.assertRaises(ValueError):
            on_basis(
                [{**row, "published": "2026-05-12T10:00:00+05:30"}],
                [split],
                date(2026, 6, 1),
            )

    def test_aligned_cashflow(self):
        rows = [
            {
                "scope": "Consolidated",
                "isin": "ABC",
                "period": end,
                "published": end + "T17:00:00+05:30",
                "url": end,
                "metrics": {"operating_cash_flow": amount, "cash_flow_start": start},
            }
            for start, end, amount in [
                ("2025-04-01", "2025-09-30", 30),
                ("2025-04-01", "2026-03-31", 110),
                ("2026-04-01", "2026-09-30", 45),
            ]
        ]
        at = datetime(2026, 10, 1, tzinfo=f.IST)
        self.assertEqual(f.cashflow_ttm(rows, at)["value_inr"], 125)
        self.assertIsNone(f.cashflow_ttm(rows[1:], at))

    def test_bse_comparison_requires_matching_scope_and_checksum(self):
        when = datetime(2026, 12, 1, tzinfo=f.IST)
        local = {
            "scope": "Consolidated",
            "isin": "ABC",
            "period": "2026-09-30",
            "published": "2026-11-03T12:00:00+05:30",
            "url": "nse",
            "metrics": {"eps": 4},
        }
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(f, "ROOT", Path(tmp)),
            patch.object(
                f, "parse", return_value={**local, "url": "bse", "metrics": {"eps": 3}}
            ),
        ):
            path = Path(tmp) / "bse/ABC/a.json"
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps(
                    {
                        "symbol": "ABC",
                        "xbrl": "https://www.bseindia.com/a.xml",
                        "sha256": hashlib.sha256(b"a").hexdigest(),
                    }
                )
            )
            path.with_suffix(".xml").write_bytes(b"a")
            self.assertEqual(
                f.bse_reconciliation("ABC", [local], when)[0]["differences"],
                {"eps": [4, 3]},
            )
            self.assertFalse(
                f.bse_reconciliation("ABC", [{**local, "scope": "Standalone"}], when)
            )
            path.with_suffix(".xml").write_bytes(b"b")
            with self.assertRaises(ValueError):
                f.bse_reconciliation("ABC", [local], when)


class Confirmations(unittest.TestCase):
    def test_machine_gate_waits_for_official_evidence(self):
        spec = {"require_gate": "breadth", "daily_sma": True, "close_in_zone": True}
        rule = reviewed_rule(spec)
        state = {}
        for official, gates, notify in [
            (False, {}, False),
            (True, {}, False),
            (True, {"breadth": True}, True),
            (True, {"breadth": True}, False),
        ]:
            event = step(
                state,
                rule,
                (95, 99),
                97,
                "Mon",
                official=official,
                gates=gates,
                sma50=96,
            )
            self.assertEqual(
                should_notify(state, rule, event, automated_gate=True), notify
            )

    def test_weekend_session(self):
        cal = Calendar(
            set(),
            {
                "2026-12-12": {
                    "open": "10:00",
                    "close": "12:00",
                    "source": "https://nsearchives.nseindia.com/a.pdf",
                }
            },
        )
        self.assertFalse(last_session(date(2026, 12, 11), cal))
        self.assertTrue(last_session(date(2026, 12, 12), cal))
        self.assertEqual(previous_session(date(2026, 12, 14), cal), "2026-12-12")

    def test_rule_identity_and_recovery(self):
        t = {"id": "T1", "zone": [95, 99], "confirm": "close above 100"}
        self.assertNotEqual(
            binding_key("ABC", t), binding_key("ABC", {**t, "confirm": "volume too"})
        )
        for invalid in (
            {},
            {"unknown": True},
            {"min_volume": True},
            {"weekly_sma": "true"},
            {"reclaim": float("nan")},
        ):
            with self.assertRaises(ValueError):
                reviewed_rule(invalid)
        rule = reviewed_rule({"prior_below": 99.5, "reclaim": 100, "max_volume": 500})
        state = {}
        self.assertEqual(
            step(state, rule, (95, 99), 97, "Mon", official=True), Event.PENDING
        )
        self.assertEqual(
            step(state, rule, (95, 99), 101, "Tue", previous="Mon", volume=499),
            Event.WATCH,
        )
        self.assertEqual(
            step(
                state,
                rule,
                (95, 99),
                101,
                "Tue",
                previous="Mon",
                volume=500,
                official=True,
            ),
            Event.WATCH,
        )
        self.assertEqual(
            step(
                state,
                rule,
                (95, 99),
                101,
                "Tue",
                previous="Mon",
                volume=499,
                official=True,
            ),
            Event.CONFIRMED,
        )

    def test_invalid_is_sticky(self):
        rule = reviewed_rule(
            {"close_in_zone": True, "invalidate_below": 95, "invalidate_volume": 500}
        )
        state = {}
        self.assertEqual(
            step(state, rule, (95, 99), 94, "Mon", volume=501), Event.WATCH
        )
        self.assertEqual(
            step(state, rule, (95, 99), 94, "Mon", volume=501, official=True),
            Event.INVALID,
        )
        self.assertEqual(
            step(state, rule, (95, 99), 97, "Tue", official=True), Event.WATCH
        )

    def test_late_attachment(self):
        row = {
            "at": "2026-12-14T20:01:00",
            "title": "Board outcome",
            "url": "https://example.org/a",
        }
        state = {}
        self.assertFalse(disclosure_events(state, "ABC", [row]))
        row["excerpt"] = "A rights issue was approved."
        self.assertEqual(len(disclosure_events(state, "ABC", [row, row])), 1)
        self.assertIn("ABC", state["pauses"])
