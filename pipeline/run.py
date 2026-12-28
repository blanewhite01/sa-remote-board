"""Entry point: python -m pipeline --out docs/jobs.json"""
import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from . import config, eligibility, hours, llm, pay, sources

CATEGORY_RULES = [
    ("Expert evaluation", r"\b(expert|specialist)\b.*\b(ai trainer|ai tutor|evaluat|reviewer|annotat)|\bai (trainer|tutor)\b.*\b(expert|phd|lawyer|doctor)"),
    ("AI training", r"annotat|data label|ai train|rater|rlhf|prompt eval|model evaluat|ai tutor"),
    ("Virtual assistant", r"virtual assistant|executive assistant|personal assistant|administrative|admin assistant|office assistant"),
    ("Customer support", r"customer (support|service|success|care)|support (agent|specialist|representative)|help ?desk|technical support"),
    ("Finance / billing", r"account(ant|s payable|s receivable)|bookkeep|billing|payroll|finance|claims|collections"),
    ("Sales / lead gen", r"\bsales\b|\bsdr\b|\bbdr\b|lead gen|appointment sett|account executive|business development"),
    ("Content / transcription", r"writer|content|transcri|editor|translat|copywrit|proofread"),
    ("Tech / QA / dev", r"engineer|developer|\bqa\b|devops|software|data scientist|programmer|sysadmin|security analyst"),
]
_CAT = [(name, re.compile(pat, re.I)) for name, pat in CATEGORY_RULES]


def categorise(title: str, hint: str = "") -> str:
    for name, pat in _CAT:
        if pat.search(title):
            return name
    for name, pat in _CAT:
        if pat.search(hint or ""):
            return name
    return "Other"


def live_fx() -> Optional[float]:
    if not config.FX_LIVE:
        return None
    try:
        import requests

        r = requests.get("https://open.er-api.com/v6/latest/USD", timeout=config.HTTP_TIMEOUT,
                         headers={"User-Agent": config.USER_AGENT})
        r.raise_for_status()
        rate = float(r.json()["rates"]["ZAR"])
        return rate if 5 < rate < 60 else None
    except Exception as exc:
        print(f"[fx] live rate unavailable ({type(exc).__name__}), using default", file=sys.stderr)
        return None


def snippet(text: str) -> str:
    flat = re.sub(r"\s+", " ", text or "").strip()
    return flat[: config.SNIPPET_CHARS].rstrip() + ("..." if len(flat) > config.SNIPPET_CHARS else "")


def dedupe(rows: List[dict]) -> List[dict]:
    seen, out = set(), []
    for r in rows:
        key = (re.sub(r"\W+", "", r["company"].lower()), re.sub(r"\W+", "", r["title"].lower()))
        if key in seen or (r["url"] and ("u", r["url"]) in seen):
            continue
        seen.add(key)
        if r["url"]:
            seen.add(("u", r["url"]))
        out.append(r)
    return out


def too_old(posted: str, max_days: int) -> bool:
    if not posted:
        return False
    try:
        d = datetime.fromisoformat(posted).replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return datetime.now(timezone.utc) - d > timedelta(days=max_days)


def build_job(row: dict, verdict: eligibility.Verdict, fx: float, hours_per_week: float) -> dict:
    salary = (
        row.get("salary")
        or pay.parse_salary_text(row.get("salary_text", ""))
        or pay.parse_pay_phrase(row["title"])
        or pay.parse_pay_phrase(row["text"][:3000])
    )
    url = row["url"] if row["url"].startswith("https://") else ""
    return {
        "id": row["id"],
        "source": row["source"],
        "title": row["title"],
        "company": row["company"],
        "url": url,
        "category": categorise(row["title"], row.get("category_hint", "")),
        "posted": row["posted"],
        "location": row["location"][:120],
        "snippet": snippet(row["text"]),
        "eligibility": {"label": verdict.label, "evidence": verdict.evidence, "method": verdict.method},
        "hours": hours.detect(f"{row['title']}. {row['text']}"),
        "pay": pay.enrich(salary, fx, hours_per_week),
        "flags": eligibility.scam_flags(row["title"], row["text"]),
    }


def process(rows: List[dict], fx: float, hours_per_week: float, screener=None, apply_age=True) -> Dict:
    rows = dedupe([r for r in rows if r["title"] and not (apply_age and too_old(r["posted"], config.MAX_AGE_DAYS))])
    counts = {"Open": 0, "Likely": 0, "Unclear": 0, "Excluded": 0}
    jobs = []
    for row in rows:
        verdict = eligibility.classify(row["title"], row["text"], row["location"])
        if screener and verdict.needs_llm:
            verdict = screener.refine(row["title"], row["text"], verdict)
        counts[verdict.label] += 1
        if verdict.label == "Excluded":
            continue
        jobs.append(build_job(row, verdict, fx, hours_per_week))
    jobs.sort(key=lambda j: (eligibility.ORDER[j["eligibility"]["label"]], bool(j["flags"]), j["posted"] and -int(j["posted"].replace("-", "")) or 0))
    return {"jobs": jobs, "counts": counts, "screened": len(rows)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build jobs.json for the SA remote board.")
    ap.add_argument("--out", default="docs/jobs.json")
    ap.add_argument("--offline", metavar="FILE", help="read normalised listings from a JSON file instead of the network")
    ap.add_argument("--no-llm", action="store_true", help="rules only, no model calls")
    ap.add_argument("--max-llm", type=int, default=config.MAX_LLM_CALLS)
    ap.add_argument("--sources", nargs="*", help="limit to these sources")
    args = ap.parse_args(argv)

    if args.offline:
        try:
            rows = json.loads(Path(args.offline).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Cannot read {args.offline}: {exc}", file=sys.stderr)
            return 2
        per_source = {}
        for r in rows:
            per_source[r["source"]] = per_source.get(r["source"], 0) + 1
        sample = True
    else:
        results = sources.fetch_all(args.sources)
        per_source = {k: len(v) for k, v in results.items()}
        rows = [r for v in results.values() for r in v]
        sample = False
        if not rows:
            print("No listings fetched from any source. Leaving the existing output untouched.", file=sys.stderr)
            return 2

    fx = (None if args.offline else live_fx()) or config.FX_DEFAULT
    screener = None
    if not args.no_llm and llm.available():
        screener = llm.Screener(max_calls=args.max_llm)
    elif not args.no_llm:
        print("[llm] no ANTHROPIC_API_KEY or anthropic package, using rules only", file=sys.stderr)

    result = process(rows, fx, config.HOURS_PER_WEEK, screener, apply_age=not args.offline)

    out = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sample": sample,
            "fx": round(fx, 2),
            "hours_per_week": config.HOURS_PER_WEEK,
            "tax": {
                "year": config.TAX_YEAR,
                "rebate": config.SARS_REBATE_PRIMARY,
                "brackets": [[cap, rate] for cap, rate in config.SARS_BRACKETS],
            },
            "counts": result["counts"],
            "screened": result["screened"],
            "sources": {k: dict(sources.SOURCE_INFO.get(k, {"name": k, "url": ""}), listings=v) for k, v in per_source.items()},
            "llm": {"used": bool(screener), "calls": screener.calls if screener else 0, "errors": screener.errors if screener else 0,
                    "model": config.MODEL if screener else None},
        },
        "jobs": result["jobs"],
    }
    path = Path(args.out)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        print(f"Cannot write {path}: {exc}", file=sys.stderr)
        return 1
    c = result["counts"]
    print(f"Wrote {len(result['jobs'])} jobs to {path} (Open {c['Open']}, Likely {c['Likely']}, "
          f"Unclear {c['Unclear']}, Excluded {c['Excluded']})", file=sys.stderr)
    return 0
