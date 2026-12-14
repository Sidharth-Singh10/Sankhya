import unittest

from .thesis import assess, summary


class OwnershipReview(unittest.TestCase):
    def setUp(self):
        self.day = "2026-12-14"
        self.source = {"date": "2026-11-05", "url": "https://example.org/results"}
        self.baseline = {"rationale": "Recurring royalties", "risks": "Loss of licence"}
        self.view = {
            "condition": "intact",
            "valuation": "fair",
            "duration": "temporary",
            "change": "Maintenance outage",
            "recovery": "Restart confirmed",
            "consequence": "Lost production",
            "refs": ["quarter"],
        }
        self.break_event = dict(
            self.source,
            symbol="TEST",
            reviewed_on=self.day,
            driver="franchise",
            finding="structural_break",
            change="Licence revoked",
            recovery="Reinstatement",
            consequence="Royalty stream at risk",
        )

    def evaluate(self, **kwargs):
        options = {
            "symbol": "TEST",
            "day": self.day,
            "baseline": self.baseline,
            "proposal": self.view,
            "sources": {"quarter": self.source},
            "fresh": True,
            "reason": "clear",
        }
        return assess(**(options | kwargs))

    def test_valuation_is_not_an_exit(self):
        costly = self.evaluate(proposal=self.view | {"valuation": "expensive"})
        self.assertEqual(costly["state"], "Hold")
        self.assertTrue(costly["block_additions"])
        self.assertTrue(self.evaluate(previous=costly, fresh=False)["block_additions"])
        self.assertFalse(self.evaluate(previous=costly)["block_additions"])
        self.assertEqual(self.evaluate(reason="invalidation")["state"], "Hold")

    def test_accumulation_requires_price_and_thesis(self):
        self.view["valuation"] = "attractive"
        self.assertEqual(self.evaluate()["state"], "Hold")
        self.assertEqual(self.evaluate(in_zone=True)["state"], "Accumulate")
        self.assertEqual(
            self.evaluate(in_zone=True, addition_blocked=True)["state"], "Hold"
        )
        self.assertEqual(self.evaluate(in_zone=True, caution=True)["state"], "Caution")
        self.assertEqual(self.evaluate(in_zone=True, event=True)["state"], "Reassess")

    def test_unknown_or_late_sources_cannot_clear_risk(self):
        for refs in (
            {},
            {"quarter": self.source | {"date": "2026-12-15"}},
            {"quarter": self.source | {"date": "2025-01-01"}},
        ):
            self.assertEqual(self.evaluate(sources=refs)["state"], "Caution")
        previous = self.evaluate(reason="adverse")
        self.assertEqual(
            self.evaluate(previous=previous, proposal=None)["state"], "Reassess"
        )
        self.assertEqual(
            self.evaluate(previous=previous, day="2026-12-15")["state"], "Reassess"
        )
        self.assertEqual(
            self.evaluate(
                previous=previous,
                day="2026-12-15",
                sources={"quarter": self.source | {"date": "2026-12-15"}},
            )["state"],
            "Hold",
        )
        self.assertEqual(self.evaluate(reason="missing")["state"], "Caution")

    def test_agent_cannot_authorise_exit_review(self):
        claim = self.view | {"condition": "structural", "review": self.break_event}
        self.assertEqual(self.evaluate(proposal=claim)["state"], "Reassess")
        for override in (
            {"symbol": "OTHER"},
            {"driver": "price"},
            {"reviewed_on": "2026-12-13"},
            {"recovery": ""},
            {"date": "2026-12-15"},
        ):
            self.assertEqual(
                self.evaluate(proposal=claim, review=self.break_event | override)[
                    "state"
                ],
                "Reassess",
            )

    def test_exit_explanation_and_persistent_review(self):
        report = self.evaluate(review=self.break_event)
        self.assertEqual(report["state"], "Exit review")
        for field in (
            "Licence revoked",
            "Recurring royalties",
            "Royalty stream at risk",
            "Reinstatement",
            "Structural",
        ):
            self.assertIn(field, summary(report))
        following = self.evaluate(previous=report)
        self.assertTrue(following["block_additions"])
        self.assertNotIn("Licence revoked", summary(following))
        resolution = self.break_event | {
            "finding": "resolved",
            "change": "Licence reinstated",
        }
        self.assertEqual(
            self.evaluate(previous=report, review=resolution, fresh=False)["state"],
            "Exit review",
        )
        self.assertEqual(
            self.evaluate(previous=report, review=resolution)["state"], "Hold"
        )

    def test_no_silent_rewrite(self):
        report = self.evaluate()
        for changes in (
            {"symbol": "OTHER"},
            {"day": "2026-11-30"},
            {"baseline": self.baseline | {"risks": "none"}},
        ):
            with self.assertRaises(ValueError):
                self.evaluate(previous=report, **changes)
