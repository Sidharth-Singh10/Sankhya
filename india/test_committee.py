import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from . import committee as c
from . import native
from .committee_archive import freeze


class CommitteeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name) / "trial"
        self.day = "2026-12-14"
        self.packet = {
            "symbol": "TEST",
            "day": self.day,
            "timing": "outside",
            "blocked": True,
            "held": False,
            "sources": {},
        }
        self.add("exchange", {"symbol": "TEST", "close": 100, "volume": 500})
        self.add(
            "filing",
            {
                "symbol": "TEST",
                "scope": "Consolidated",
                "period": "2026-09-30",
                "published": "2026-11-02T18:00:00+05:30",
            },
            "2026-11-02",
        )
        self.add("disclosures", ["operating update"])
        cases = {
            k: {"dividends": [0] * 5, "terminal_price": p, "present_value": p / 1.1**5}
            for k, p in zip(c.qarp.CASES, (90, 180, 210), strict=True)
        }
        self.add("scenarios", dict(hurdle=0.1, **cases))

    def add(self, key, value, day=None):
        self.packet["sources"][key] = {
            "date": day or self.day,
            "data": value,
            "archive_sha256": c.digest(value),
        }

    def ask(self, question, left):
        role = question.split()[1]
        data = {
            "role": role,
            "symbol": "TEST",
            "day": self.day,
            "finding": role + " view",
            "challenge": "cyclicality",
            "test": "cash conversion",
            "refs": ["exchange"],
        }
        if role in ("baseline", "chair"):
            data.update(
                ownership="not_held",
                discovery="investigate",
                business="intact",
                valuation="fair",
            )
        return c.encode(data), {
            "session": role,
            "gateway": "opencode.ai",
            "models": ["deepseek-v4.1-flash"],
            "usage": {},
        }

    def native_ask(self, request, left):
        answer, trace = self.ask(request["brief"], left)
        agent = request["agent"]
        run = "main" if agent == "main" else f"archive.{agent}.1"
        if agent != "main" and trace["session"] != "challenge":
            self.assertFalse(request["data"]["prior"])
        return c.encode(json.loads(answer) | {"signal": "routine"}), trace | {
            "agent": agent,
            "run": run,
        }

    def test_native_routine_and_gaps(self):
        self.add("limitations", {})
        self.packet.update(version=2, blocked=False)
        del self.packet["sources"]["scenarios"]
        result = native.review(self.packet, self.native_ask, self.run_dir)
        self.assertEqual(
            set(result["traces"]), {"equity", "macro", "quant", "risk", "chair"}
        )
        self.assertEqual(native.audit(self.run_dir)["discovery"], "insufficient")
        path = self.run_dir / "risk.json"
        path.write_text(path.read_text().replace("routine", "structural"))
        with self.assertRaises((ValueError, FileNotFoundError)):
            native.audit(self.run_dir)

    def test_native_restriction_requires_challenge(self):
        self.add("limitations", {})
        self.packet.update(version=2)
        del self.packet["sources"]["scenarios"]
        result = native.review(self.packet, self.native_ask, self.run_dir)
        self.assertEqual(result["triggers"], ["existing restriction"])
        self.assertTrue(native.audit(self.run_dir)["blocked"])
        self.assertIn("challenge", result["traces"])
        self.assertEqual(result["chair"]["ownership"], "not_held")
        self.assertEqual(result["timing"], "outside")

    def test_native_rejects_bad_returns_before_dispatch(self):
        self.packet.update(version=2)
        for case in c.qarp.CASES:
            row = self.packet["sources"]["scenarios"]["data"][case]
            row.update(
                wealth=row["terminal_price"],
                total_return=row["terminal_price"] / 100 - 1,
                cagr=1,
            )
        with self.assertRaisesRegex(ValueError, "return mismatch"):
            native.review(self.packet, self.native_ask, self.run_dir)
        self.assertFalse(self.run_dir.exists())

    def test_native_trailing_filing_chain(self):
        self.packet.update(version=2)
        del self.packet["sources"]["scenarios"]
        refs = [
            {
                "published": day + "T18:00:00+05:30",
                "url": f"https://example.org/{day}",
                "sha256": c.digest(day),
            }
            for day in ("2026-11-02", "2026-08-03", "2026-05-04", "2026-02-02")
        ]
        self.packet["sources"]["filing"]["data"].update(refs[0], metrics={"eps": 2})
        trailing = {
            "scope": "Consolidated",
            "as_of": self.day + "T15:30:00+05:30",
            "periods": ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"],
            "filings": refs,
            "four_quarter_diluted_eps": 8,
            "pe": 12.5,
        }
        self.add("trailing", trailing)
        native.check(self.packet)
        for key, bad in (
            ("pe", 13),
            ("scope", "Standalone"),
            ("filings", [refs[0]] * 4),
        ):
            self.add("trailing", trailing | {key: bad})
            with self.assertRaisesRegex(ValueError, "trailing"):
                native.check(self.packet)

    def test_native_escalates_without_a_preexisting_block(self):
        self.packet["blocked"] = False
        self.add("limitations", {})
        self.assertEqual(native.triggers(self.packet, {}), ["potential value"])
        del self.packet["sources"]["scenarios"]
        self.add("limitations", {"discrepancies": [{"metric": "debt"}]})
        self.assertEqual(
            native.triggers(self.packet, {"risk": {"signal": "structural"}}),
            ["financial discrepancy", "structural"],
        )

    def test_isolation_and_cross_examination(self):
        result = c.review(self.packet, self.ask, self.run_dir)
        self.assertEqual(c.audit(self.run_dir)["accepted_sessions"], 17)
        self.assertTrue(result["blocked"])
        self.assertEqual(result["chair_discovery"], "investigate")
        self.assertEqual(result["timing"], "outside")
        self.assertNotIn("baseline view", (self.run_dir / "chair.json").read_text())
        self.assertNotIn("bear view", (self.run_dir / "bull.json").read_text())
        self.assertIn("bear view", (self.run_dir / "bull_reply.json").read_text())
        path = self.run_dir / "downside.json"
        path.write_text(path.read_text().replace("downside view", "altered"))
        with self.assertRaisesRegex(ValueError, "debate link"):
            c.audit(self.run_dir)

    def test_insufficient_evidence_overrides_optimism(self):
        del self.packet["sources"]["scenarios"]
        result = c.review(self.packet, self.ask, self.run_dir)
        self.assertEqual(result["chair_discovery"], "insufficient")
        self.assertEqual(result["baseline_discovery"], "insufficient")
        with self.assertRaises(FileExistsError):
            c.review(self.packet, self.ask, self.run_dir)

    def test_unresolved_citation_stops_debate(self):
        def faulty(question, left):
            answer, meta = self.ask(question, left)
            if meta["session"] == "bear":
                answer = answer.replace("exchange", "invented")
            return answer, meta

        with self.assertRaisesRegex(ValueError, "citations"):
            c.review(self.packet, faulty, self.run_dir)
        self.assertFalse((self.run_dir / "manager.json").exists())
        self.assertFalse((self.run_dir / "complete.json").exists())

    def test_reject_future_filing_wrong_issuer_and_bad_math(self):
        filing = self.packet["sources"]["filing"]
        filing["date"] = "2026-12-15"
        with self.assertRaisesRegex(ValueError, "future"):
            c.validate(self.packet)
        filing["date"] = "2026-11-02"
        filing["data"]["symbol"] = "OTHER"
        with self.assertRaisesRegex(ValueError, "filing"):
            c.validate(self.packet)
        filing["data"]["symbol"] = "TEST"
        self.packet["sources"]["scenarios"]["data"]["bull"]["present_value"] += 1
        with self.assertRaisesRegex(ValueError, "arithmetic"):
            c.validate(self.packet)

    def test_archive_reconciliation(self):
        context = {
            "portfolio": {
                "through": self.day,
                "stale_snapshot": False,
                "snapshot": self.day,
            },
            "market": {"observed": self.day, "rbi": {}},
            "overlap": {"held": False},
            "position": None,
        }
        evidence = {
            "symbol": "TEST",
            "day": self.day,
            "at": self.day,
            "market_context": context,
            "financials": {"latest": {}, "currency": "INR"},
            "errors": {},
            "filing_notes": [],
            "sector_report": {"symbol": "TEST", "sources": [], "as_of": self.day},
        }
        report = {
            "version": c.qarp.VERSION,
            "symbol": "TEST",
            "day": self.day,
            "price": 100,
            "volume": 500,
            "exchange": "fixture",
            "snapshot": self.day,
            "held": False,
            "risk_hold": True,
            "valuation_hold": False,
            "shadow_label": "prior judgement",
        }
        csv = b"SYMBOL,SERIES,DATE1,CLOSE_PRICE,TTL_TRD_QNTY,LOW_PRICE,HIGH_PRICE\nTEST,EQ,14-Dec-2026,100,500,99,101\n"

        def replay(data=csv):
            raw = c.encode(evidence).encode()
            report["sha256"] = hashlib.sha256(raw).hexdigest()
            return freeze(c.encode(report).encode(), raw, data, "TEST", self.day)

        packet = replay()
        self.assertNotIn("prior judgement", c.encode(packet))
        self.assertTrue(packet["blocked"])
        self.assertEqual(packet["timing"], "unknown")
        with self.assertRaisesRegex(ValueError, "volume"):
            replay(csv.replace(b"500", b"501"))
        ref = {
            "scope": "Standalone",
            "period": "2026-09-30",
            "published": "2026-11-02T18:00:00+05:30",
            "url": "https://example.org/bank",
        }
        evidence["financials"]["latest"]["Standalone"] = {
            **ref,
            "symbol": "TEST",
            "metrics": {"cet1_pct": 13.0},
        }
        evidence["sector_report"].update(filing=ref, reported={"cet1_pct": 13.0})
        self.assertEqual(
            replay()["sources"]["sector"]["data"]["filing"]["scope"], "Standalone"
        )
        evidence["sector_report"]["reported"]["cet1_pct"] = 14.0
        with self.assertRaisesRegex(ValueError, "sector basis"):
            replay()
        context["portfolio"]["stale_snapshot"] = True
        with self.assertRaisesRegex(ValueError, "portfolio"):
            replay()

    def test_watchlist_cannot_acquire_ownership(self):
        response, _ = self.ask("Independent chair", 100)
        with self.assertRaisesRegex(ValueError, "ownership"):
            c.verify(
                "chair", json.loads(response.replace("not_held", "intact")), self.packet
            )
