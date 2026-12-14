import unittest
from datetime import date, datetime

from .financials import IST, asof, parse, reconcile, valuation
from .monitor import (
    VOLUME_MISMATCH,
    Event,
    Rule,
    disclosure_events,
    last_session,
    previous_session,
    recoverable,
    should_notify,
    step,
    verify_answer_volume,
    verify_staged,
)


class Filings(unittest.TestCase):
    def test_quarter_is_not_ytd_and_crore_display_is_not_a_multiplier(self):
        xml = b"""<xbrl xmlns="http://www.xbrl.org/2003/instance">
        <context id="Q"><period><startDate>2026-07-01</startDate><endDate>2026-09-30</endDate></period></context>
        <context id="YTD"><period><startDate>2026-04-01</startDate><endDate>2026-09-30</endDate></period></context>
        <unit id="r"><measure>iso4217:INR</measure></unit>
        <Symbol contextRef="Q">TEST</Symbol><ISIN contextRef="Q">INE000A01012</ISIN>
        <NatureOfReportStandaloneConsolidated contextRef="Q">Standalone</NatureOfReportStandaloneConsolidated>
        <LevelOfRounding contextRef="Q">Crores</LevelOfRounding>
        <RevenueFromOperations contextRef="Q" unitRef="r">10000000</RevenueFromOperations>
        <RevenueFromOperations contextRef="YTD" unitRef="r">30000000</RevenueFromOperations>
        </xbrl>"""
        row = {
            "symbol": "TEST",
            "consolidated": "Standalone",
            "qe_Date": "30-SEP-2026",
            "broadcast_Date": "01-Nov-2026 15:45:00",
            "xbrl": "https://example.org",
        }
        self.assertEqual(parse(row, xml)["metrics"]["revenue"], 10000000)
        with self.assertRaises(ValueError):
            parse({**row, "consolidated": "Consolidated"}, xml)

    def test_asof_revision_and_corporate_action(self):
        records = [
            {
                "period": p,
                "published": t + "T15:00:00+05:30",
                "scope": "Consolidated",
                "isin": "TEST",
                "metrics": {"eps": 2, "face": 1},
            }
            for p, t in zip(
                ["2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"],
                ["2026-02-01", "2026-05-01", "2026-08-01", "2026-11-01"],
            )
        ]
        records.append(
            {
                **records[-1],
                "published": "2026-11-02T15:31:00+05:30",
                "metrics": {"eps": 9, "face": 1},
            }
        )
        cutoff = datetime(2026, 11, 2, 15, 30, tzinfo=IST)
        self.assertEqual(valuation(records, cutoff, 80, [])["pe"], 10)
        self.assertEqual(
            asof(records, cutoff.replace(minute=32), "Consolidated")[0]["metrics"][
                "eps"
            ],
            9,
        )
        self.assertNotIn(
            "pe",
            valuation(
                records, cutoff, 80, [{"exDate": "10-Jun-2026", "subject": "Demerger"}]
            ),
        )
        self.assertNotIn("pe", valuation(records, cutoff, 80, None))
        records[1]["metrics"]["eps"] = 0
        basic = {"unit": "INR/shares", "value": 2}
        records[1]["facts"] = {
            "quarter.BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations": basic
        }
        self.assertNotIn("pe", valuation(records, cutoff, 80, []))
        basic["value"] = 0
        self.assertEqual(
            valuation(records, cutoff, 80, [])["four_quarter_diluted_eps"], 6
        )
        self.assertEqual(
            reconcile({"four_quarter_diluted_eps": 10.27}, {}, {"trailing_eps": 2.89})[
                0
            ]["metric"],
            "trailing_eps",
        )


class Replay(unittest.TestCase):
    def test_setup_requires_inside_close_before_reclaim(self):
        state = {}
        rule = Rule(reclaim=110, setup_close=True, relative_volume="below")

        def close(day, price, volume):
            return step(
                state,
                rule,
                (100, 110),
                price,
                day,
                official=True,
                previous="Mon",
                session_low=105,
                session_high=112,
                mean=100,
                volume=volume,
            )

        self.assertEqual(close("Mon", 112, 80), Event.WATCH)
        self.assertEqual(close("Mon", 107, 120), Event.WATCH)
        self.assertEqual(close("Mon", 107, 80), Event.PENDING)
        self.assertEqual(close("Tue", 112, 120), Event.CONFIRMED)

    def test_one_notification_per_visit(self):
        for rule in (Rule(require_gate="thesis"), Rule(weekly_sma=True)):
            state = {}
            sent = []
            for official in (False, True, True):
                event = step(
                    state,
                    rule,
                    (100, 110),
                    105,
                    "today",
                    official=official,
                    weekly=True,
                    sma50=100,
                    gates={"thesis": True},
                )
                if should_notify(state, rule, event):
                    sent.append(event)
            self.assertEqual(
                sent, [Event.PENDING if rule.require_gate else Event.CONFIRMED]
            )

    def test_holiday_week(self):
        day = date(2026, 12, 24)
        holiday = {date(2026, 12, 25)}
        self.assertTrue(last_session(day, holiday))
        self.assertFalse(last_session(day, None))
        self.assertEqual(previous_session(date(2026, 12, 28), holiday), str(day))
        state = {}
        r = Rule(weekly_sma=True)
        self.assertEqual(
            step(state, r, (100, 110), 105, str(day), weekly=True, sma50=100),
            Event.PENDING,
        )
        self.assertEqual(
            step(
                state,
                r,
                (100, 110),
                105,
                str(day),
                weekly=True,
                sma50=100,
                official=True,
            ),
            Event.CONFIRMED,
        )

    def test_gap_and_reentry(self):
        state = {}

        def tick(value):
            return step(
                state,
                Rule(),
                (100, 110),
                value,
                "2026-12-14",
                opening=97,
                prior_close=115,
            )

        self.assertEqual(tick(97), Event.GAP)
        self.assertEqual(tick(97), Event.WATCH)
        self.assertEqual(tick(105), Event.CONFIRMED)
        self.assertEqual(tick(105), Event.WATCH)
        self.assertEqual(tick(114), Event.WATCH)
        self.assertEqual(tick(103), Event.CONFIRMED)

    def test_two_closes_and_duplicate_ticks(self):
        state = {}

        def close(day, prev):
            return step(
                state,
                Rule(consecutive=2, floor=100),
                (100, 110),
                102,
                day,
                official=True,
                previous=prev,
            )

        self.assertEqual(close("Thu", "Wed"), Event.PENDING)
        self.assertEqual(close("Thu", "Wed"), Event.WATCH)
        self.assertEqual(close("Mon", "Thu"), Event.CONFIRMED)

    def test_reclaim_requires_current_nav_and_volume(self):
        state = {}

        def tick(price, volume, day):
            return step(
                state,
                Rule(reclaim=101, min_volume=500, nav_limit=0.005),
                (99, 101),
                price,
                "today",
                official=True,
                volume=volume,
                nav={"date": day, "value": 102},
            )

        self.assertEqual(tick(100, 600, "today"), Event.PENDING)
        self.assertEqual(tick(102, 600, "yesterday"), Event.WATCH)
        self.assertEqual(tick(102, 400, "today"), Event.WATCH)
        self.assertEqual(tick(102, 600, "today"), Event.CONFIRMED)

    def test_material_disclosure_and_recovery(self):
        state = {}
        row = {
            "at": "2026-12-14T20:01:00",
            "title": "Credit rating downgrade",
            "url": "https://example.org/a",
        }
        self.assertEqual(len(disclosure_events(state, "ABC", [row, row])), 1)
        self.assertFalse(disclosure_events(state, "ABC", [row]))
        stock = {"review_reason": "missing"}
        self.assertTrue(recoverable(stock, "clear", True))
        for key in ["event_pause", "manual_pause", "invalidated"]:
            self.assertFalse(recoverable({**stock, key: True}, "clear", True))
        self.assertFalse(recoverable(stock, "clear", False))
        self.assertFalse(recoverable({"review_reason": "adverse"}, "clear", True))

    def test_fundamental_review_cannot_be_inferred(self):
        state = {}

        def check(gates):
            return step(
                state,
                Rule(require_gate="thesis"),
                (100, 110),
                105,
                "today",
                official=True,
                gates=gates,
            )

        self.assertEqual(check({}), Event.PENDING)
        self.assertEqual(check({"thesis": "yes"}), Event.WATCH)
        self.assertEqual(check({"thesis": True}), Event.CONFIRMED)

    def test_staged_verification(self):
        row = {"day": "2026-12-14", "date": "2026-12-14", "close": 100, "volume": 500}
        self.assertIsNone(verify_staged(row, row))
        for official in [
            None,
            {**row, "volume": 0},
            {**row, "close": 99},
            {**row, "volume": 499},
        ]:
            self.assertTrue(verify_staged(row, official))

    def test_only_volume_disagreement_permits_new_research(self):
        saved = {"day": "2026-12-14", "close": 103.17, "volume": 24228804}
        official = {"date": "2026-12-14", "close": 103.17, "volume": 24240779}
        self.assertEqual(verify_staged(saved, official), VOLUME_MISMATCH)
        for change in (
            {"date": "2026-12-11"},
            {"close": 103.16},
            {"volume": 0},
            {"volume": None},
        ):
            problem = verify_staged(saved, {**official, **change})
            self.assertTrue(problem)
            self.assertNotEqual(problem, VOLUME_MISMATCH)
        for quantity in (None, 24228804, "24240779", 24240779.0):
            self.assertFalse(
                verify_answer_volume({"session_volume": quantity}, official["volume"])
            )
        self.assertTrue(
            verify_answer_volume({"session_volume": 24240779}, official["volume"])
        )
