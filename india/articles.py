"""Dated handoff from a connected Firecrawl MCP session, restricted to publisher URLs."""

import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta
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
    records = {}
    for offset in range(6, -1, -1):
        then = date.fromisoformat(day) - timedelta(days=offset)
        path = ROOT / "articles" / str(then) / (symbol + ".json")
        if path.exists():
            for url, item in json.loads(path.read_bytes()).items():
                if (
                    0
                    <= (
                        date.fromisoformat(day) - date.fromisoformat(item["published"])
                    ).days
                    <= 7
                ):
                    records[url] = item
    return sorted(records.items(), key=lambda pair: pair[1]["published"])[-4:]


def published_extract(item, html, labels, *, archive=None):
    """Only public articleBody metadata from a matching dated publisher record."""
    host = urlsplit(item["url"]).hostname or ""
    if not any(host == d or host.endswith("." + d) for d in PUBLISHERS):
        return None
    for block in re.findall(
        r"""<script\b[^>]*type=["']application/ld\+json["'][^>]*>(.*?)</script>""",
        html,
        re.IGNORECASE | re.DOTALL,
    ):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        nodes = data if isinstance(data, list) else [data]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            if isinstance(node.get("@graph"), list):
                nodes.extend(node["@graph"])
            if str(node.get("isAccessibleForFree")).lower() == "false" or not node.get(
                "articleBody"
            ):
                continue
            try:
                dt = datetime.fromisoformat(node["datePublished"])
                if (
                    not dt.tzinfo
                    or str(dt.astimezone(IST).date()) != item["at"][:10]
                    or dt > datetime.now(IST)
                ):
                    continue
                modified = datetime.fromisoformat(
                    node.get("dateModified") or node["datePublished"]
                )
                if not modified.tzinfo or modified < dt or modified > datetime.now(IST):
                    continue
            except (KeyError, ValueError, TypeError):
                continue
            text = " ".join(str(node["articleBody"]).split())
            for label in labels:
                hit = re.search(r"\b" + re.escape(label) + r"\b", text, re.IGNORECASE)
                if hit and len(text) >= 300:
                    digest = hashlib.sha256(text.encode()).hexdigest()
                    if (
                        archive is not None
                        and str(node.get("isAccessibleForFree")).lower() == "true"
                    ):
                        save(
                            archive / (digest + ".json"),
                            json.dumps(
                                {
                                    "body": text,
                                    "url": item["url"],
                                    "published": dt.isoformat(),
                                    "modified": modified.isoformat(),
                                    "retrieved": datetime.now(IST).isoformat(),
                                    "sha256": digest,
                                }
                            ).encode(),
                        )
                    return {
                        "url": item["url"],
                        "published": item["at"][:10],
                        "sha256": digest,
                        "excerpt": text[max(0, hit.start() - 180) : hit.end() + 350],
                    }
    return None


if __name__ == "__main__":
    for item in json.load(sys.stdin):
        ingest(item)
