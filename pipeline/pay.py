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


def parse_salary_text(text: str) -> Optional[dict]:
    """Return {low, high, period, currency} from free text such as '$40-60/hour', or None."""
    if not text:
        return None
    lowered = text.lower()
    if not (re.search(r"[$€£]", text) or re.search(r"\b(usd|eur|gbp)\b", lowered) or re.search(r"\d\s?k\b", lowered)):
        return None
    currency = "USD"
    if "€" in text or "eur" in lowered:
        currency = "EUR"
    elif "£" in text or "gbp" in lowered:
        currency = "GBP"

    values = []
    for m in _NUM.finditer(text):
        raw = m.group("num").replace(",", "")
        try:
            val = float(raw)
        except ValueError:
            continue
        if m.group("k"):
            val *= 1000
        # Ignore bare small numbers with no currency or k marker (years, counts).
        if not m.group("cur") and not m.group("k") and val < 1000 and "hour" not in lowered and "/hr" not in lowered:
            continue
        values.append(val)
    if not values:
        return None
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
    if not pay:
        return None
    out = dict(pay)
    if pay.get("currency") != "USD":
        out.update(usd_month_low=None, usd_month_high=None, net_zar_low=None, net_zar_high=None)
        return out
    lo = monthly_usd(pay["low"], pay["period"], hours_per_week)
    hi = monthly_usd(pay["high"], pay["period"], hours_per_week)
    out.update(
        usd_month_low=round(lo),
        usd_month_high=round(hi),
        net_zar_low=round(net_monthly_zar(lo, fx)),
        net_zar_high=round(net_monthly_zar(hi, fx)),
    )
    return out
