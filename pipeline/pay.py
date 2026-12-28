"""Pay parsing and South African take-home estimates.

Only USD pay is converted. Pay in other currencies is kept as text and shown without a rand figure.
"""
import re
from typing import Optional

from . import config

_NUM = re.compile(
    r"(?P<cur>[$€£])?\s?(?P<num>\d[\d,]*(?:\.\d+)?)\s?(?P<k>[kK])?\b"
)


def sars_tax(annual_zar: float) -> float:
    """Annual SARS tax for a resident under 65, after the primary rebate."""
    if annual_zar <= 0:
        return 0.0
    tax, prev = 0.0, 0.0
    for cap, rate in config.SARS_BRACKETS:
        upper = annual_zar if cap is None else min(annual_zar, cap)
        if annual_zar > prev:
            tax += (upper - prev) * rate
        if cap is None or annual_zar <= cap:
            break
        prev = cap
    return max(0.0, tax - config.SARS_REBATE_PRIMARY)


def net_monthly_zar(usd_month: float, fx: float) -> float:
    """Take-home rand per month for a gross USD monthly income."""
    annual = usd_month * 12 * fx
    return (annual - sars_tax(annual)) / 12


def net_from_zar(zar_month: float) -> float:
    """Take-home rand per month for a gross rand monthly income."""
    annual = zar_month * 12
    return (annual - sars_tax(annual)) / 12


def parse_salary_text(text: str) -> Optional[dict]:
    """Return {low, high, period, currency} from free text such as '$40-60/hour', or None."""
    if not text:
        return None
    lowered = text.lower()
    if not (re.search(r"[$€£]", text) or re.search(r"\b(usd|eur|gbp|zar)\b", lowered) or re.search(r"\bR\s?\d", text) or re.search(r"\d\s?k\b", lowered)):
        return None
    currency = "USD"
    if "€" in text or "eur" in lowered:
        currency = "EUR"
    elif "£" in text or "gbp" in lowered:
        currency = "GBP"
    elif re.search(r"\bzar\b|\bR\s?\d", text):
        currency = "ZAR"

    values, ks = [], []
    for m in _NUM.finditer(text):
        raw = m.group("num").replace(",", "")
        try:
            val = float(raw)
        except ValueError:
            continue
        has_k = bool(m.group("k"))
        if has_k:
            val *= 1000
        # Ignore bare small numbers with no currency or k marker (years, counts).
        if not m.group("cur") and not has_k and val < 1000 and "hour" not in lowered and "/hr" not in lowered:
            continue
        values.append(val)
        ks.append(has_k)
    if not values:
        return None
    if len(values) >= 2 and ks[1] and not ks[0] and values[0] < 1000:
        values[0] *= 1000  # "$80-110k" means 80k to 110k
    low, high = min(values[:2]), max(values[:2])

    if re.search(r"hour|/\s?hr|\bhr\b|per hr", lowered):
        period = "hour"
    elif re.search(r"month|/\s?mo\b|per mo\b", lowered):
        period = "month"
    elif re.search(r"week|/\s?wk", lowered):
        period = "week"
    elif re.search(r"year|annual|/\s?yr|per annum|\bpa\b", lowered):
        period = "year"
    elif high < 500:
        period = "hour"
    elif high < 20000:
        period = "month"
    else:
        period = "year"
    return {"low": low, "high": high, "period": period, "currency": currency}


_PHRASE = re.compile(
    r"(?P<a>[$€£]\s?\d[\d,]*(?:\.\d+)?\s?[kK]?)"
    r"(?:\s?(?:-|–|—|to)\s?(?P<b>[$€£]?\s?\d[\d,]*(?:\.\d+)?\s?[kK]?))?"
    r"\s?(?:USD|EUR|GBP)?\s?"
    r"(?P<per>/\s?(?:hr|hour|h|yr|year|mo|month)\b|per\s+(?:hour|year|month|annum)\b|an\s+hour\b|a\s+year\b|a\s+month\b"
    r"|annually\b|hourly\b|monthly\b|yearly\b)",
    re.I,
)


def _amount(token: str) -> float:
    t = token.strip()
    mult = 1000 if t.lower().endswith("k") else 1
    digits = re.sub(r"[^\d.]", "", t)
    return float(digits) * mult if digits else 0.0


def parse_pay_phrase(text: str) -> Optional[dict]:
    """Strict parser for free text. Needs a currency symbol and a period word next to the amount,
    so addresses, zip codes and revenue figures are not read as pay."""
    m = _PHRASE.search(text or "")
    if not m:
        return None
    a, b = _amount(m.group("a")), (_amount(m.group("b")) if m.group("b") else 0.0)
    if b and m.group("b").strip().lower().endswith("k") and not m.group("a").strip().lower().endswith("k") and a < 1000:
        a *= 1000
    per = m.group("per").lower()
    if re.search(r"hour|hr|/\s?h\b", per):
        period = "hour"
    elif re.search(r"month|mo\b", per):
        period = "month"
    else:
        period = "year"
    sym = m.group("a").strip()[0]
    currency = {"$": "USD", "€": "EUR", "£": "GBP"}.get(sym, "USD")
    return {"low": min(a, b or a), "high": max(a, b or a), "period": period, "currency": currency}


BOUNDS = {"hour": (5, 600), "week": (100, 15_000), "month": (300, 80_000), "year": (5_000, 1_000_000)}


def plausible(p: Optional[dict]) -> bool:
    """Reject parser noise such as $0.30 an hour or $80 a year."""
    if not p:
        return False
    lo, hi = BOUNDS.get(p.get("period"), (0, 0))
    return lo <= p["low"] and p["high"] <= hi


def from_numbers(low, high, currency="USD", period="year") -> Optional[dict]:
    """Build a pay dict from structured API fields. Zero or missing values mean no pay."""
    try:
        lo = float(low) if low else 0.0
        hi = float(high) if high else 0.0
    except (TypeError, ValueError):
        return None
    if lo <= 0 and hi <= 0:
        return None
    if lo <= 0:
        lo = hi
    if hi <= 0:
        hi = lo
    return {"low": min(lo, hi), "high": max(lo, hi), "period": period, "currency": (currency or "USD").upper()}


def monthly_usd(amount: float, period: str, hours_per_week: float) -> float:
    if period == "hour":
        return amount * hours_per_week * 52 / 12
    if period == "week":
        return amount * 52 / 12
    if period == "month":
        return amount
    return amount / 12


def enrich(pay: Optional[dict], fx: float, hours_per_week: float) -> Optional[dict]:
    """Add USD per month and net rand per month to a pay dict. Returns None if pay is unusable."""
    if not pay or not plausible(pay):
        return None
    out = dict(pay)
    if out["high"] > 5 * out["low"]:
        out["high"] = out["low"]  # a very wide band is usually several roles or noise
    lo = monthly_usd(out["low"], out["period"], hours_per_week)
    hi = monthly_usd(out["high"], out["period"], hours_per_week)
    cur = out.get("currency")
    if cur == "USD":
        out.update(
            usd_month_low=round(lo), usd_month_high=round(hi),
            net_zar_low=round(net_monthly_zar(lo, fx)), net_zar_high=round(net_monthly_zar(hi, fx)),
        )
    elif cur == "ZAR":
        out.update(
            usd_month_low=round(lo / fx), usd_month_high=round(hi / fx),
            net_zar_low=round(net_from_zar(lo)), net_zar_high=round(net_from_zar(hi)),
        )
    else:
        out.update(usd_month_low=None, usd_month_high=None, net_zar_low=None, net_zar_high=None)
    return out
