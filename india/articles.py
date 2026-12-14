"""Dated handoff from a connected Firecrawl MCP session, restricted to publisher URLs."""

import json
import re
import sys
from datetime import datetime
from urllib.parse import urlsplit

from .financials import IST, ROOT, save

PUBLISHERS = (
    "livemint.com",
    "economictimes.indiatimes.com",
    "business-standard.com",
    "moneycontrol.com",
    "thehindubusinessline.com",
    "reuters.com",
    "rbi.org.in",
    "sebi.gov.in",
    "nseindia.com",
    "nseindia.in",
)


def ingest(item):
    symbol = item["symbol"]
    link = urlsplit(item["url"])
    if (
        not re.fullmatch(r"[A-Z0-9][A-Z0-9&.-]{0,29}", symbol)
        or link.scheme != "https"
        or not any(
            link.hostname == d or (link.hostname or "").endswith("." + d)
            for d in PUBLISHERS
        )
    ):
        raise ValueError("unknown issuer or publisher")
    today = datetime.now(IST).date()
    published = datetime.fromisoformat(item["published"]).date()
    if not 0 <= (today - published).days <= 7:
        raise ValueError("outside evidence window")
    if not isinstance(item["excerpt"], str) or not 50 <= len(item["excerpt"]) <= 1800:
        raise ValueError("provide a short sourced excerpt")
    path = ROOT / "articles" / str(today) / (symbol + ".json")
    old = json.loads(path.read_bytes()) if path.exists() else {}
    old[item["url"]] = {
        "published": published.isoformat(),
        "excerpt": item["excerpt"],
        "retrieved": datetime.now(IST).isoformat(),
    }
    save(path, json.dumps(old).encode())


def articles(symbol, day):
    path = ROOT / "articles" / day / (symbol + ".json")
    return list(json.loads(path.read_bytes()).items())[-3:] if path.exists() else []


if __name__ == "__main__":
    for item in json.load(sys.stdin):
        ingest(item)
