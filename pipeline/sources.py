"""Listing sources. Each fetcher returns normalised dicts and never raises.

Field names below were written from the providers' public documentation and have not been checked
against live responses from the build sandbox. The first run will show per-source counts. A source
that returns zero is logged, and the other sources still run.

Respect each provider's terms. Remotive and RemoteOK ask for attribution and a link back, and ask you
not to hammer the API. One run a day is well inside that.
"""
import html
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Dict, List, Optional

import requests

from . import config, pay

SOURCE_INFO = {
    "remotive": {"name": "Remotive", "url": "https://remotive.com"},
    "remoteok": {"name": "Remote OK", "url": "https://remoteok.com"},
    "wwr": {"name": "We Work Remotely", "url": "https://weworkremotely.com"},
    "himalayas": {"name": "Himalayas", "url": "https://himalayas.app"},
}


def strip_html(raw: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw or "", flags=re.S | re.I)
    text = re.sub(r"<br\s*/?>|</p>|</li>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()


def parse_date(value) -> Optional[datetime]:
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            v = float(value)
            if v > 1e12:
                v /= 1000.0
            return datetime.fromtimestamp(v, tz=timezone.utc)
        s = str(value).strip()
        if re.fullmatch(r"\d{9,13}", s):
            return parse_date(int(s))
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            dt = parsedate_to_datetime(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def _get(url: str, params: Optional[dict] = None):
    resp = requests.get(
        url,
        params=params,
        headers={"User-Agent": config.USER_AGENT, "Accept": "application/json, application/xml;q=0.9"},
        timeout=config.HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    return resp


def _row(source, jid, title, company, url, location, text, posted, category_hint="", salary=None, salary_text=""):
    return {
        "id": f"{source}:{jid}",
        "source": source,
        "title": (title or "").strip(),
        "company": (company or "").strip(),
        "url": url or "",
        "location": (location or "").strip(),
        "text": text or "",
        "posted": posted.date().isoformat() if posted else "",
        "category_hint": category_hint or "",
        "salary": salary,
        "salary_text": salary_text or "",
    }


def fetch_remotive() -> List[dict]:
    data = _get("https://remotive.com/api/remote-jobs").json()
    out = []
    for j in data.get("jobs", []):
        text = strip_html(j.get("description", ""))
        out.append(_row(
            "remotive", j.get("id"), j.get("title"), j.get("company_name"), j.get("url"),
            j.get("candidate_required_location"), text, parse_date(j.get("publication_date")),
            j.get("category", ""), salary_text=j.get("salary", ""),
        ))
    return out


def fetch_remoteok() -> List[dict]:
    data = _get("https://remoteok.com/api").json()
    out = []
    for j in data:
        if not isinstance(j, dict) or not j.get("position"):
            continue  # first element is a legal notice
        text = strip_html(j.get("description", ""))
        sal = pay.from_numbers(j.get("salary_min"), j.get("salary_max"), "USD", "year")
        out.append(_row(
            "remoteok", j.get("id") or j.get("slug"), j.get("position"), j.get("company"), j.get("url"),
            j.get("location"), text, parse_date(j.get("epoch") or j.get("date")),
            " ".join(j.get("tags") or []), salary=sal,
        ))
    return out


def fetch_wwr() -> List[dict]:
    root = ET.fromstring(_get("https://weworkremotely.com/remote-jobs.rss").content)
    out = []
    for item in root.iter("item"):
        raw_title = (item.findtext("title") or "").strip()
        company, _, title = raw_title.partition(":")
        if not title:
            company, title = "", raw_title
        link = (item.findtext("link") or item.findtext("guid") or "").strip()
        out.append(_row(
            "wwr", link or raw_title, title, company, link,
            item.findtext("region") or "", strip_html(item.findtext("description") or ""),
            parse_date(item.findtext("pubDate")), item.findtext("category") or "",
        ))
    return out


def fetch_himalayas() -> List[dict]:
    out, page_size = [], 20
    for page in range(5):
        data = _get("https://himalayas.app/jobs/api", params={"limit": page_size, "offset": page * page_size}).json()
        jobs = data.get("jobs", [])
        for j in jobs:
            restrictions = j.get("locationRestrictions") or []
            loc = ", ".join(str(r) for r in restrictions) if isinstance(restrictions, list) else str(restrictions)
            sal = pay.from_numbers(j.get("minSalary"), j.get("maxSalary"), j.get("currency") or "USD", "year")
            cats = j.get("categories") or []
            out.append(_row(
                "himalayas", j.get("guid") or j.get("applicationLink") or j.get("title"),
                j.get("title"), j.get("companyName"), j.get("applicationLink") or j.get("guid"),
                loc, strip_html(j.get("description") or j.get("excerpt") or ""),
                parse_date(j.get("pubDate")), " ".join(map(str, cats)), salary=sal,
            ))
        if len(jobs) < page_size:
            break
        time.sleep(1.0)
    return out


FETCHERS: Dict[str, Callable[[], List[dict]]] = {
    "remotive": fetch_remotive,
    "remoteok": fetch_remoteok,
    "wwr": fetch_wwr,
    "himalayas": fetch_himalayas,
}


def fetch_all(names: Optional[List[str]] = None) -> Dict[str, List[dict]]:
    results = {}
    for name, fn in FETCHERS.items():
        if names and name not in names:
            continue
        try:
            rows = fn()
        except Exception as exc:  # one broken source must not stop the run
            print(f"[source:{name}] failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            rows = []
        print(f"[source:{name}] {len(rows)} listings", file=sys.stderr)
        results[name] = rows
    return results
