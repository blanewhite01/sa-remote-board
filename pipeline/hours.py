"""Work out when a role expects you online, converted to South African time (SAST, UTC+2)."""
import re
from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

SAST = ZoneInfo("Africa/Johannesburg")

TZ_NAMES = {
    "ET": "America/New_York", "EST": "America/New_York", "EDT": "America/New_York", "EASTERN": "America/New_York",
    "CT": "America/Chicago", "CST": "America/Chicago", "CDT": "America/Chicago", "CENTRAL": "America/Chicago",
    "MT": "America/Denver", "MST": "America/Denver", "MDT": "America/Denver", "MOUNTAIN": "America/Denver",
    "PT": "America/Los_Angeles", "PST": "America/Los_Angeles", "PDT": "America/Los_Angeles", "PACIFIC": "America/Los_Angeles",
    "UTC": "UTC", "GMT": "UTC", "CET": "Europe/Berlin", "BST": "Europe/London",
}
_TZ_ALT = r"EST|EDT|ET|CST|CDT|CT|MST|MDT|MT|PST|PDT|PT|UTC|GMT|CET|BST|Eastern|Central|Mountain|Pacific"

_RANGE = re.compile(
    r"(?P<s>\d{1,2})(?::(?P<sm>\d{2}))?\s*(?P<sap>am|pm|a\.m\.|p\.m\.)?\s*(?:-|–|—|to)\s*"
    r"(?P<e>\d{1,2})(?::(?P<em>\d{2}))?\s*(?P<eap>am|pm|a\.m\.|p\.m\.)?\s*\(?(?P<tz>" + _TZ_ALT + r")\b",
    re.I,
)
_TZ_ONLY = re.compile(r"\b(?P<tz>EST|EDT|CST|CDT|MST|MDT|PST|PDT|ET|CT|MT|PT|UTC|GMT|CET)\b|"
                      r"\b(?P<word>Eastern|Central|Mountain|Pacific)\s+(?:time|hours|timezone|time zone)\b", )
_OVERLAP = re.compile(r"(\d{1,2})\s*\+?\s*hours?\s+(?:of\s+)?overlap", re.I)
_FLEX = re.compile(r"any time ?zone|all time ?zones|flexible hours|asynchronous|\basync\b|work any hours", re.I)


def _hour24(h: int, ap: Optional[str]) -> int:
    if not ap:
        return h
    pm = ap.lower().startswith("p")
    if pm and h < 12:
        return h + 12
    if not pm and h == 12:
        return 0
    return h


def _convert(tz_key: str, start: tuple, end: tuple, ref: date) -> dict:
    zone = ZoneInfo(TZ_NAMES[tz_key.upper()])
    s = datetime(ref.year, ref.month, ref.day, start[0], start[1], tzinfo=zone).astimezone(SAST)
    e = datetime(ref.year, ref.month, ref.day, end[0] % 24, end[1], tzinfo=zone).astimezone(SAST)
    s_min, e_min = s.hour * 60 + s.minute, e.hour * 60 + e.minute
    late = e_min <= s_min or e_min > 22 * 60 or s_min < 5 * 60
    return {
        "local": f"{start[0]:02d}:{start[1]:02d}-{end[0] % 24:02d}:{end[1]:02d}",
        "sast": f"{s:%H:%M}-{e:%H:%M}",
        "late": late,
    }


def detect(text: str, ref: Optional[date] = None) -> dict:
    """Return {mode, tz, local, sast, late, note}. mode: fixed, assumed, overlap, flexible or unspecified."""
    ref = ref or datetime.now(SAST).date()
    text = text or ""

    m = _RANGE.search(text)
    if m:
        sh, eh = int(m.group("s")), int(m.group("e"))
        sap, eap = m.group("sap"), m.group("eap")
        if 1 <= sh <= 12 and 1 <= eh <= 12:
            s24, e24 = _hour24(sh, sap), _hour24(eh, eap)
            if not sap and not eap and e24 <= s24:
                e24 += 12
            elif eap and not sap and s24 >= e24:
                s24 = _hour24(sh, "am")
            tz = m.group("tz").upper()
            if tz in TZ_NAMES:
                conv = _convert(tz, (s24, int(m.group("sm") or 0)), (e24, int(m.group("em") or 0)), ref)
                return {"mode": "fixed", "tz": tz, "note": f"{m.group(0).strip()} converted", **conv}

    o = _OVERLAP.search(text)
    if o:
        return {"mode": "overlap", "tz": None, "local": None, "sast": None, "late": False,
                "note": f"{o.group(1)} hours of overlap with the team"}

    if _FLEX.search(text):
        return {"mode": "flexible", "tz": None, "local": None, "sast": None, "late": False,
                "note": "Flexible or asynchronous hours"}

    t = _TZ_ONLY.search(text)
    if t:
        tz = (t.group("tz") or t.group("word")).upper()
        if tz in TZ_NAMES:
            conv = _convert(tz, (9, 0), (17, 0), ref)
            return {"mode": "assumed", "tz": tz, "note": f"{tz} mentioned, assuming 9am to 5pm", **conv}

    return {"mode": "unspecified", "tz": None, "local": None, "sast": None, "late": False,
            "note": "No hours stated"}
