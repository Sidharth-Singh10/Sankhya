"""Dated handoff from a connected Firecrawl MCP session, restricted to publisher URLs."""

import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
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


def news_index(raw, source, cutoff):
    """Publisher news sitemaps are dated discovery records, never article text."""
    host = urlsplit(source).hostname or ""
    if (
        not cutoff.tzinfo
        or urlsplit(source).scheme != "https"
        or not any(host == d or host.endswith("." + d) for d in PUBLISHERS)
        or b"<!DOCTYPE" in raw
    ):
        raise ValueError("untrusted sitemap or cutoff")
    root = ET.fromstring(raw)
    if root.tag != "{http://www.sitemaps.org/schemas/sitemap/0.9}urlset":
        raise ValueError("unexpected sitemap")
    digest = hashlib.sha256(raw).hexdigest()
    rows = {}
    for item in root.findall("{*}url"):
        url = item.findtext("{*}loc", "").strip()
        news = item.find("{*}news")
        if news is None or news.findtext("{*}publication/{*}language") != "en":
            continue
        try:
            at = datetime.fromisoformat(
                news.findtext("{*}publication_date", "").strip()
            )
            link = urlsplit(url)
            if (
                not at.tzinfo
                or not timedelta(0) <= cutoff - at <= timedelta(days=7)
                or link.scheme != "https"
                or link.netloc != host
            ):
                continue
        except ValueError:
            continue
        title = " ".join(news.findtext("{*}title", "").split())
        if title:
            rows[url] = {
                "url": url,
                "at": at.astimezone(IST).isoformat(),
                "title": title,
                "publisher": host,
                "index": source,
                "index_sha256": digest,
            }
    return list(rows.values())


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


def transcript(item, text, labels, cutoff):
    """Screen extracted exchange PDF text; short notices are not call transcripts."""
    at = datetime.fromisoformat(item["at"])
    if at.tzinfo is None:
        at = at.replace(tzinfo=IST)
    if cutoff.tzinfo is None or not 0 <= (cutoff - at).total_seconds() <= 125 * 86400:
        raise ValueError("transcript outside publication window")
    if not re.search(r"\btranscript\b", item["title"], re.IGNORECASE):
        raise ValueError("not a transcript filing")
    pages = re.split(r"(?m)^PAGE \d+\s", text)[1:]
    body = " ".join(text.split())
    if (
        len(pages) < 3
        or len(body) < 5000
        or not any(
            re.search(r"\b" + re.escape(label) + r"\b", body[:4000], re.IGNORECASE)
            for label in labels
            if label
        )
        or not re.search(
            r"conference call|earnings call|transcript|analyst meet",
            body[:6000],
            re.IGNORECASE,
        )
    ):
        raise ValueError("notice only, unreadable call or issuer mismatch")
    excerpts = []
    for n, page in enumerate(pages, 1):
        clean = " ".join(page.split())
        hit = re.search(
            r"\b(guidance|capex|cash flow|margins?|outlook|asset quality|realisation|realization|tariffs?|demand)\b",
            clean,
            re.IGNORECASE,
        )
        if hit:
            excerpts.append(
                {"page": n, "text": clean[max(0, hit.start() - 90) : hit.end() + 220]}
            )
    return {
        "published": at.isoformat(),
        "pages": len(pages),
        "source": item["url"],
        "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "excerpts": excerpts[:5],
        "scope": "Call commentary and questions; not independently verified financial facts.",
    }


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
