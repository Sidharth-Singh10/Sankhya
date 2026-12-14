import json
import unittest
from datetime import date, datetime
from pathlib import Path

from . import filing_coverage as fc
from .financials import IST


class Coverage(unittest.TestCase):
    day = date(2026, 9, 30)
    cutoff = datetime(2026, 11, 2, 15, 30, tzinfo=IST)

    def test_partial_and_overlapping_pages(self):
        row = {"seq_Id": "123", "symbol": "TEST", "xbrlFileSize": None}
        page = {
            "page": 0,
            "totalCount": 2,
            "size": 2,
            "data": [row, row | {"xbrlFileSize": "1 KB"}],
        }
        self.assertEqual(fc.pages([json.dumps(page)]), [row])
        for change in (
            {"totalCount": 3},
            {"data": [row, row | {"symbol": "OTHER"}]},
            {"page": 1},
        ):
            with self.assertRaises(ValueError):
                fc.pages([json.dumps(page | change)])
        small = page | {"size": 1, "data": [row]}
        with self.assertRaises(ValueError):
            fc.pages([json.dumps(small), json.dumps(small | {"page": 1})])

    def test_revision_and_ambiguous_time(self):
        old = {
            "symbol": "TEST",
            "consolidated": "Consolidated",
            "qe_Date": "30-SEP-2026",
            "broadcast_Date": "02-Nov-2026 14:15:00",
        }
        later = old | {"revised_Date": "02-Nov-2026 15:31:00"}
        key = ("TEST", "Consolidated")
        self.assertEqual(fc.latest([old, later], self.day, self.cutoff)[key], old)
        self.assertIsNone(fc.latest([old, old.copy()], self.day, self.cutoff)[key])
        with self.assertRaisesRegex(ValueError, "URL"):
            fc.resolve(
                old | {"xbrl": "https://example.org/issuer.xml"},
                "TEST",
                "TEST",
                "Consolidated",
                self.day,
                self.cutoff,
                None,
            )

    def test_announcement_identity_and_date(self):
        good = {"symbol": "TEST", "sm_isin": "A", "an_dt": "02-Nov-2026 15:29:00"}
        lead = good | {"sm_isin": "B"}

        def load(url, path):
            return json.dumps([good, lead, good | {"an_dt": "02-Nov-2026 15:31:00"}])

        out, gaps = fc.announcements(
            self.cutoff.date(), self.cutoff, Path("."), {"TEST": "A"}, load
        )
        self.assertFalse(gaps)
        self.assertEqual(out["TEST"], {"matched": [good], "leads": [lead]})

    def test_bad_consolidated_cannot_fall_back_to_standalone(self):
        broken = {
            "symbol": "TEST",
            "consolidated": "Consolidated",
            "qe_Date": "30-SEP-2026",
            "broadcast_Date": "02-Nov-2026 14:15:00",
            "seq_Id": "10",
            "xbrl": "invalid",
        }
        other = broken | {"consolidated": "Standalone", "seq_Id": "11"}
        result = fc.recover(
            [broken, other], {"TEST": "INE000A01012"}, self.day, self.cutoff, Path(".")
        )
        self.assertEqual(result["TEST"]["status"], "insufficient")
        self.assertEqual(result["TEST"]["accession"], "10")

    def test_cross_published_pdf_is_one_manual_lead(self):
        raw = b"%PDF-1.6\n%%EOF"
        a = fc.attachment("https://example.org/report.pdf", raw, "example.org")
        b = fc.attachment(
            "https://www.bseindia.com/xml-data/corpfiling/AttachHis/12345678-1234-1234-1234-123456789abc.pdf",
            raw,
        )
        self.assertEqual(a["sha256"], b["sha256"])
        self.assertEqual(a["status"], "manual")
        with self.assertRaises(ValueError):
            fc.attachment(
                "https://example.org.evil.test/report.pdf", raw, "example.org"
            )
