import hashlib
import json
import unittest
from datetime import date
from unittest.mock import patch

from . import committee as c
from . import evaluation, monitor
from . import investment as inv


class Investment(unittest.TestCase):
    def setUp(self):
        self.day = "2026-12-14"
        self.next = date(2026, 12, 15)
        cursor = date.fromisoformat(self.day)
        self.bars = []
        for _ in range(60):
            cursor = date.fromisoformat(monitor.previous_session(cursor, set()))
            self.bars.insert(
                0,
                {
                    "date": str(cursor),
                    "low": 99,
                    "high": 103,
                    "close": 100,
                    "volume": 200,
                },
            )
        self.bars[40]["low"] = 89
        self.bars[54]["low"] = 90
        self.stock = {
            "ticker": "TEST",
            "sector": "Test",
            "snapshot": self.day,
            "held": False,
            "zone_tranches": [],
            "review_reason": "clear",
            "researched": self.day,
            "research_close": 100,
            "research_volume": 200,
            "invalidation": None,
        }
        self.actions = (
            b'[{"symbol":"TEST","subject":"Dividend","exDate":"10-Nov-2026"}]'
        )
        self.report = {
            "day": self.day,
            "sector": "Test",
            "snapshot": self.day,
            "price": 100,
            "volume": 200,
            "actions_sha256": hashlib.sha256(self.actions).hexdigest(),
            "action_breaks": [],
            "sector_checks": {"fcf": {"per_share": 95}},
        }
        self.packet = {
            "held": False,
            "sources": {"exposure": {"data": {"position": None}}},
        }
        self.research = {
            "packet": c.digest(self.packet),
            "chair": {
                "business": "intact",
                "valuation": "fair",
                "finding": "durable business",
            },
            "discovery": "investigate",
            "triggers": [],
            "blocked": False,
            "gaps": [],
        }
        self.model = {
            "bank_inconsistent": False,
            "band": "Reasonable",
            "hurdle": 0.12,
            "cases": {
                "base": {"present_value": 95, "wealth": 200},
                "bear": {"wealth": 92, "present_value": 50},
            },
        }

    def build(self):
        with (
            patch.object(inv.native, "audit", return_value=self.research),
            patch.object(inv, "freeze", return_value=self.packet),
            patch.object(inv, "verify_financials", return_value=(85, self.model)),
        ):
            return inv.build(
                None,
                json.dumps(self.report).encode(),
                b"",
                b"",
                self.stock,
                self.bars,
                set(),
                invalidated=False,
                action_bytes=self.actions,
                portfolio={},
            )

    def handoff(self, p):
        return inv.handoff(
            p,
            self.stock | {"snapshot": str(self.next)},
            {},
            self.next,
            set(),
            invalidated=False,
            approved_sha256=c.digest(p),
        )

    def test_initial_zone_needs_support_invalidation_and_sector_check(self):
        self.assertFalse(self.build()["proposals"])
        self.bars[0]["low"] = 81
        plan = self.build()
        self.assertEqual(plan["ownership"], "not_held")
        self.assertEqual(plan["invalidation"]["close_below"], 81)
        self.assertEqual(self.handoff(plan)["zone_tranches"][0]["zone"], [89, 90])
        self.assertFalse(self.stock["zone_tranches"])
        self.report["sector_checks"] = {}
        self.assertFalse(self.handoff(self.build())["zone_tranches"])
        self.model["cases"]["bear"]["wealth"] = 88
        self.assertEqual(self.build()["decision"], "wait")

    def test_reviewed_rule_preserved_through_alert(self):
        tranche = {"id": "T1", "zone": [88, 91], "confirm": "Official close in zone"}
        self.stock.update(zone_tranches=[tranche], invalidation={"close_below": 80})
        plan = self.build()
        item = self.handoff(plan)["zone_tranches"][0]
        self.assertEqual(item, tranche)
        state = {}
        rule = monitor.Rule(close_in_zone=True)

        def tick(price, official):
            return evaluation.decision(
                state,
                rule,
                item["zone"],
                price,
                str(self.next),
                {"official": official},
                False,
            )[1]

        self.assertFalse(tick(89, False))
        self.assertTrue(tick(89, True))
        self.assertFalse(tick(89, True))
        tranche["confirm"] = "Different test"
        with self.assertRaises(ValueError):
            self.handoff(plan)
        self.stock["event_pause"] = True
        self.assertFalse(self.build()["zones"])

    def test_reject_gaps_and_changed_action_evidence(self):
        self.bars[2]["date"] = self.bars[1]["date"]
        with self.assertRaisesRegex(ValueError, "session"):
            self.build()
        self.actions += b" "
        with self.assertRaisesRegex(ValueError, "action archive"):
            self.build()

    def test_listing_gap_never_becomes_a_quality_score(self):
        unknown = inv.qarp.quality({}, {}, self.day)
        self.assertEqual(
            inv.verify_financials({"quality": unknown}, {"day": self.day}), (None, None)
        )
        with self.assertRaisesRegex(ValueError, "quality score"):
            inv.verify_financials(
                {"quality": unknown | {"score": 90}}, {"day": self.day}
            )
