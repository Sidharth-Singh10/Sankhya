"""Native specialist shadow review. No execution, sizing or live state writes."""

import argparse
import itertools
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

from . import committee as c
from .committee_archive import freeze
from .financials import suspect_zero_diluted

TASKS = {
    "equity": "Assess franchise, valuation, cash conversion, governance and disclosures. For banks use capital and asset quality.",
    "macro": "Identify a dated Indian macro driver, transmission mechanism and counter-scenario. Flag missing vintages.",
    "quant": "Check returns, drawdown, correlation windows and entry evidence. Never infer confirmation from a touch or a single close.",
    "risk": "Independently test permanent impairment, leverage, audit concerns and overlapping portfolio exposure.",
    "challenge": "Test the strongest contrary explanation for the listed triggers. Concede supported conclusions. Identify what would resolve disputes.",
    "chair": "Synthesize all four reports and resolve any challenge. Preserve dissent and uncertainty. Distinguish business, valuation, discovery and ownership.",
}
SIGNALS = ("routine", "opportunity", "conflict", "structural")


def check(packet):
    c.validate(packet)
    if packet.get("version") != 2:
        raise ValueError("scope-preserving archive required")
    sources = packet["sources"]
    close = sources["exchange"]["data"]["close"]
    filing = sources.get("filing", {}).get("data")
    trailing = sources.get("trailing", {}).get("data")
    if trailing:
        eps = trailing.get("four_quarter_diluted_eps")
        periods = [date.fromisoformat(d) for d in trailing["periods"]]
        refs = trailing["filings"]
        cutoff = datetime.fromisoformat(trailing["as_of"])
        if (
            not filing
            or trailing["scope"] != "Consolidated"
            or trailing["as_of"][:10] != packet["day"]
            or not cutoff.tzinfo
            or len(periods) != 4
            or len(refs) != 4
            or periods[0].isoformat() != filing["period"]
            or not all(
                80 <= (a - b).days <= 100 for a, b in itertools.pairwise(periods)
            )
            or any(
                refs[0][key] != filing[key] for key in ("sha256", "published", "url")
            )
            or len({v["sha256"] for v in refs}) != 4
            or any(
                not re.fullmatch("[a-f0-9]{64}", v["sha256"])
                or not period <= datetime.fromisoformat(v["published"]).date()
                or datetime.fromisoformat(v["published"]) > cutoff
                for period, v in zip(periods, refs, strict=True)
            )
            or suspect_zero_diluted(filing)
            or (
                "pe" in trailing
                and (
                    not c.qarp.positive(eps)
                    or not math.isclose(close / eps, trailing["pe"], abs_tol=0.00051)
                )
            )
        ):
            raise ValueError("unverified trailing valuation")
    if "scenarios" in sources:
        for case in c.qarp.CASES:
            row = sources["scenarios"]["data"][case]
            wealth = row["terminal_price"] + sum(row["dividends"])
            if not all(
                math.isclose(row[key], value, rel_tol=1e-8, abs_tol=1e-10)
                for key, value in (
                    ("wealth", wealth),
                    ("total_return", wealth / close - 1),
                    ("cagr", (wealth / close) ** 0.2 - 1),
                )
            ):
                raise ValueError("scenario return mismatch")


def triggers(packet, reports):
    reasons = {v["signal"] for v in reports.values() if v["signal"] != "routine"}
    if packet["blocked"]:
        reasons.add("existing restriction")
    sources = packet["sources"]
    discrepancies = sources["limitations"]["data"].get("discrepancies") or []
    if any(isinstance(v, dict) for v in discrepancies):
        reasons.add("financial discrepancy")
    if (
        "scenarios" in sources
        and sources["scenarios"]["data"]["base"]["present_value"]
        >= sources["exchange"]["data"]["close"]
    ):
        reasons.add("potential value")
    return sorted(reasons)


def request(role, packet, prior, reasons):
    agent = {"challenge": "risk", "chair": "main"}.get(role, role)
    brief = c.brief(role, TASKS[role], packet)
    brief += " The recorded result contains packet, prior and reasons. Cite packet source keys, not e1. Keep quarterly and cumulative periods distinct. Separate standalone and consolidated. Implied book growth is not ROE. One adverse observation is not structural deterioration."
    if role not in ("chair", "challenge"):
        brief += " Add JSON field signal: routine|opportunity|conflict|structural (one literal). Escalate only material conflicts, credible potential value or structural damage, not routine gaps or volatility."
    return {
        "agent": agent,
        "brief": brief,
        "data": {"packet": packet, "prior": prior, "reasons": reasons},
    }


def assess(role, text, packet):
    parsed = json.loads(text.strip().removeprefix("```json").removesuffix("```"))
    report = c.verify(role, parsed, packet)
    if role not in ("chair", "challenge"):
        if parsed.get("signal") not in SIGNALS:
            raise ValueError("invalid signal")
        report["signal"] = parsed["signal"]
    return report


def review(packet, ask, directory, seconds=1800):
    check(packet)
    if not 0 < seconds <= 1800:
        raise ValueError("invalid instrument deadline")
    start = time.monotonic()
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)

    def save(name, value):
        with (directory / f"{name}.json").open("x") as stream:
            stream.write(c.encode(value))

    save("packet", packet)

    def stage(role, question):
        left = seconds - (time.monotonic() - start)
        if left < 1:
            raise TimeoutError("instrument deadline")
        answer, trace = ask(question, left)
        record = {
            "request": c.digest(question),
            "brief": question["brief"],
            "trace": trace,
            "response": answer,
        }
        save(role, record)
        return record

    try:
        result = _run(packet, stage)
        elapsed = time.monotonic() - start
        if elapsed > seconds:
            raise TimeoutError("instrument deadline")
        result["elapsed_s"] = elapsed
        save("complete", result)
        return result
    except Exception as exc:
        save(
            "failure",
            {
                "error": type(exc).__name__,
                "review": "manual",
                "packet": c.digest(packet),
            },
        )
        raise


def _run(packet, stage):
    def run(role, prior, reasons):
        question = request(role, packet, prior, reasons)
        record = stage(role, question)
        trace = record["trace"]
        agent = question["agent"]
        expected = "main" if agent == "main" else f"archive.{agent}.1"
        if (
            record["request"] != c.digest(question)
            or record["brief"] != question["brief"]
            or trace["agent"] != agent
            or trace["run"] != expected
            or not trace["session"]
            or trace["models"] != [c.MODEL.split("/")[1]]
            or trace["gateway"] != "opencode.ai"
        ):
            raise ValueError("invalid native provenance")
        return assess(role, record["response"], packet), trace

    reports = {}
    traces = {}
    with ThreadPoolExecutor(4) as pool:
        jobs = {
            role: pool.submit(run, role, {}, [])
            for role in TASKS
            if role not in ("challenge", "chair")
        }
        for role, job in jobs.items():
            reports[role], traces[role] = job.result()
    reasons = triggers(packet, reports)
    if reasons:
        reports["challenge"], traces["challenge"] = run(
            "challenge", reports.copy(), reasons
        )
    chair, traces["chair"] = run("chair", reports, reasons)
    if len({v["session"] for v in traces.values()}) != len(traces):
        raise ValueError("reused session")
    gaps = c.evidence_gaps(packet)
    return {
        "mode": "native-shadow",
        "packet": c.digest(packet),
        "review": "manual",
        "chair": chair,
        "discovery": "insufficient" if gaps else chair["discovery"],
        "gaps": gaps,
        "blocked": packet["blocked"],
        "timing": packet["timing"],
        "triggers": reasons,
        "reports": reports,
        "traces": traces,
    }


def audit(directory):
    def read(name):
        return json.loads((directory / f"{name}.json").read_bytes())

    packet = read("packet")
    check(packet)
    result = read("complete")
    rebuilt = _run(packet, lambda role, _: read(role))
    if (
        not 0 <= result.pop("elapsed_s") <= 1800
        or result != rebuilt
        or {p.stem for p in directory.glob("*.json")}
        != {"packet", "complete", *rebuilt["traces"]}
    ):
        raise ValueError("native replay mismatch")
    return rebuilt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbol")
    parser.add_argument("day")
    for key in ("report", "evidence", "bhav"):
        parser.add_argument(key, type=Path)
    parser.add_argument(
        "--run", action="store_true", help="Send verified evidence to OpenCode"
    )
    args = parser.parse_args()
    packet = freeze(
        args.report.read_bytes(),
        args.evidence.read_bytes(),
        args.bhav.read_bytes(),
        args.symbol,
        args.day,
    )
    check(packet)
    print(c.digest(packet), flush=True)
    if args.run:
        directory = Path.home() / ".local/share/sankhya/native" / str(time.time_ns())
        print(directory, flush=True)
        ask = c.cli(
            Path(__file__).resolve().parents[1],
            Path.home() / ".tauric/tradingagents",
            native=True,
        )
        review(packet, ask, directory)
        audit(directory)
        print("Native shadow review complete; awaiting manual review.")


if __name__ == "__main__":
    main()
