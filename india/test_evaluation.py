import json
import unittest
from datetime import datetime, timedelta

from . import evaluation as ev
from . import monitor as m
from .financials import IST


class SignalAudit(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 1, 5, 16, tzinfo=IST)
        self.days = [str((self.start + timedelta(days=n)).date()) for n in range(3)]
        self.stock = {"ticker": "TEST", "sector": "Banking"}
        self.zone = {"id": "T1", "zone": [95, 105], "confirm": "Reviewed condition"}
        self.prices = {"TEST": dict(zip(self.days, [100, 90, 110], strict=True))}
        self.indices = {"Nifty 50": dict(zip(self.days, [100, 101, 103], strict=True))}

    def observation(self, n=0, rule=None, *, mode="live", official=True):
        rule = rule or m.Rule(close_in_zone=True)
        at = self.start + timedelta(days=n)
        d = self.days[n]
        price = self.prices["TEST"][d]
        inputs = {"official": official, "volume": 100}
        state = {}
        event, notify = ev.decision(
            state, rule, self.zone["zone"], price, d, inputs, False
        )
        row = ev.record(
            self.stock,
            self.zone,
            rule,
            at,
            price,
            inputs,
            {},
            state,
            event,
            notify,
            False,
            mode=mode,
            quote_at=at,
        )
        return json.loads(json.dumps(row))

    def score(self, rows, breaks=None):
        return ev.evaluate(
            rows,
            self.days,
            self.prices,
            self.indices,
            {},
            breaks or {},
            mode="live",
            horizons=(1, 2, 5),
        )

    def test_special_session_slots_exclude_close_and_unfinished_windows(self):
        start = self.start.replace(hour=14, minute=20)
        end = start + timedelta(minutes=75)

        def batch(offset, **changes):
            return {
                "checked_at": (start + timedelta(minutes=offset)).isoformat(),
                "expected": ["TEST"],
                **changes,
            }

        rows = [
            batch(10),
            batch(25, missing=["TEST"]),
            batch(35, stale=["TEST"]),
            batch(45),
            batch(46),
            batch(75),
        ]
        slots = ev.checkpoints(start, end, rows, end)
        self.assertEqual(
            [x["status"] for x in slots],
            ["covered", "incomplete", "stale_snapshot", "ambiguous", "missing"],
        )
        self.assertEqual(
            ev.checkpoints(start, end, rows, start + timedelta(minutes=19)), slots[:1]
        )

    def test_live_handoff_requires_unique_confirmed_receipt(self):
        row = self.observation()
        run = {
            "markers": ["Review ID: " + row["id"][:24]],
            "status": "completed",
            "outcome": "delivered",
            "receipt": "delivered",
            "failure_notice": False,
        }
        self.assertEqual(ev.handoff(row, [run]), "delivered")
        for runs in (
            [],
            [run, run],
            [run | {"markers": run["markers"] * 2}],
            [run | {"receipt": None}],
            [run | {"failure_notice": True}],
            [run | {"markers": []}],
        ):
            self.assertEqual(ev.handoff(row, runs), "unverified")
        with self.assertRaises(ValueError):
            ev.handoff(self.observation(mode="simulation"), [run])

    def test_duplicates_and_immature_horizons(self):
        row = self.observation()
        report = self.score([row, row])
        self.assertEqual(report["verified_observations"], 1)
        self.assertEqual([x["class"] for x in report["events"]], ["touch", "confirmed"])
        result = report["events"][1]["outcomes"]
        self.assertTrue(result["1"]["negative_forward_return"])
        self.assertEqual(result["2"]["return_pct"], 10)
        self.assertEqual(result["2"]["max_drawdown_pct"], -10)
        self.assertEqual(result["2"]["excess_pp"]["Nifty 50"], 7)
        self.assertEqual(result["5"], {"status": "pending"})

    def test_replay_rejects_revised_evidence_and_outcome(self):
        row = self.observation()
        row["inputs"]["volume"] = 999
        self.assertTrue(self.score([row])["excluded"])
        row = self.observation()
        row["notify"] = False
        del row["id"]
        row["id"] = ev.digest(row)
        self.assertRaisesRegex(ValueError, "replay mismatch", ev.verify, row)
        with self.assertRaises(ValueError):
            self.score([self.observation(mode="simulation")])

    def test_touch_does_not_confirm_intraday(self):
        row = self.observation(official=False)
        report = self.score([row])
        self.assertEqual(report["counts"], {"PENDING": 1})
        self.assertNotIn("unconfirmed_rise", report["events"][0]["outcomes"]["2"])

    def test_corrected_exchange_volume_is_not_silently_substituted(self):
        result = ev.evaluate(
            [self.observation()],
            self.days,
            self.prices,
            self.indices,
            {},
            {},
            mode="live",
            volumes={"TEST": {self.days[0]: 99}},
        )
        self.assertFalse(result["events"])
        self.assertIn("volume", result["excluded"][0]["reason"])

    def test_unconfirmed_rise_requires_full_coverage(self):
        rows = [self.observation(n, m.Rule(min_volume=200)) for n in range(3)]
        self.assertTrue(
            self.score(rows)["events"][0]["outcomes"]["2"]["unconfirmed_rise"]
        )
        self.assertNotIn(
            "unconfirmed_rise", self.score(rows[::2])["events"][0]["outcomes"]["2"]
        )
        manual = [self.observation(n, m.Rule(manual=True)) for n in range(3)]
        self.assertNotIn(
            "unconfirmed_rise", self.score(manual)["events"][0]["outcomes"]["2"]
        )

    def test_gaps_and_rebases_are_not_losses(self):
        rows = [self.observation()]
        result = self.score(rows, {"TEST": {self.days[1]}})
        self.assertEqual(result["events"][0]["outcomes"]["2"]["status"], "basis_break")
        del self.prices["TEST"][self.days[1]]
        result = self.score(rows)
        self.assertEqual(
            result["events"][1]["outcomes"]["2"]["status"], "missing_close"
        )
        self.assertNotIn(
            "negative_forward_return", result["events"][1]["outcomes"]["2"]
        )

    def test_breakout_replay_and_reset(self):
        trigger = {"id": "B", "min_close": 99, "min_volume": 250}
        state = {}
        self.assertTrue(ev.breakout(state, trigger, 100, self.start, 250, 95))
        row = ev.record(
            self.stock,
            trigger,
            None,
            self.start,
            100,
            {"official": True, "volume": 250},
            {},
            state,
            m.Event.CONFIRMED,
            True,
            False,
            mode="live",
            quote_at=self.start,
        )
        self.assertEqual(ev.verify(row), self.days[0])
        self.assertFalse(ev.breakout(state, trigger, 100, self.start, 250, 95))
        self.assertFalse(ev.breakout(state, trigger, 94, self.start, 250, 95))
        self.assertTrue(state["armed"])
