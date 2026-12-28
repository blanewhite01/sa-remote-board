"""Rule-based screen: can someone living in South Africa apply?

Labels, best to worst: Open, Likely, Unclear, Excluded.
Each verdict carries a short quote from the listing as evidence.
"""
import re
from dataclasses import dataclass, field
from typing import List

from . import config

US = r"(?-i:U\.?S\.?A?\.?)"

# Text that rules a South African out.
EXCLUDE = [
    r"\b" + US + r"[- ]+only\b",
    r"\bunited states[- ]only\b",
    r"\b(?:authori[sz]ed|eligible|permitted|legally able|legally allowed) to work (?:legally )?in the (?:" + US + r"|united states)",
    r"\b(?:must|need to|required to) (?:currently )?(?:reside|live|be (?:located|based|living)) in (?:the )?(?:" + US + r"|united states|canada|uk|united kingdom|europe)",
    r"\b(?:(?-i:US|USA)|united states|american)[- ](?:based|residents?|citizens?)\b",
    r"\b(?:canada|canadian|uk|united kingdom|europe|european|eu|latam|latin america|apac|australia|india|philippines)[- ]+only\b",
    r"\bno (?:international|overseas|offshore) (?:candidates|applicants)\b",
    r"\b(?:do not|don't|cannot|can't|unable to) (?:accept|consider|hire) (?:international|overseas|offshore|candidates outside|applicants outside)",
    r"\bW-?2 only\b",
    r"\b(?:secret|top secret|ts/sci) (?:security )?clearance\b|\bactive (?:security )?clearance\b",
]

# Strong signs that South Africa is welcome.
OPEN_STRONG = [
    r"\bworld[- ]?wide\b",
    r"\banywhere in the world\b",
    r"\bwork from anywhere\b",
    r"\bfrom any country\b",
    r"\bany (?:country|location)\b",
    r"\bglobal(?:ly)?[- ]remote\b",
    r"\bsouth africa(?:n)?\b",
    r"\bafrica\b",
    r"\bopen to (?:all|international|worldwide)\b",
    r"\binternational (?:candidates|applicants) (?:are )?(?:welcome|encouraged)\b",
]

# Weaker signs. These alone give "Likely".
OPEN_WEAK = [
    r"\bemea\b",
    r"\bglobal(?:ly)?[- ](?:team|talent|hiring|candidates)\b",
    r"\bindependent contractor\b",
    r"\bcontractor\b",
    r"\bb2b\b",
    r"\bany time ?zone\b",
    r"\ball time ?zones\b",
]

NEUTRAL_LOCATION = {"", "remote", "flexible", "n/a", "na", "-", "anywhere", "remote (flexible)"}
LOCATION_OPEN = re.compile(r"world[- ]?wide|anywhere|global|africa|any country|all countries", re.I)
LOCATION_WEAK = re.compile(r"\bemea\b", re.I)

SCAM = [
    r"\bpay (?:a |an )?(?:fee|deposit|registration)\b",
    r"\bbuy (?:your own |the )?(?:equipment|laptop|software)\b",
    r"\b(?:send|deposit|cash) (?:us )?(?:a )?(?:check|cheque)\b",
    r"\bgift cards?\b",
    r"\bwire transfer\b",
    r"\bwhatsapp only\b|\btelegram only\b|\bcontact us on telegram\b",
    r"\bcrypto(?:currency)? (?:payment|wallet)\b",
    r"\bno (?:experience|interview) (?:needed|required|necessary)\b.*\b\$\d{3,}\s*(?:/|per) ?(?:day|week)\b",
]

_EXC = [re.compile(p, re.I) for p in EXCLUDE]
_OPEN_S = [re.compile(p, re.I) for p in OPEN_STRONG]
_OPEN_W = [re.compile(p, re.I) for p in OPEN_WEAK]
_SCAM = [re.compile(p, re.I | re.S) for p in SCAM]

ORDER = {"Open": 0, "Likely": 1, "Unclear": 2, "Excluded": 3}


@dataclass
class Verdict:
    label: str
    evidence: str = ""
    method: str = "rules"
    exclude_hits: List[str] = field(default_factory=list)
    open_hits: List[str] = field(default_factory=list)

    @property
    def needs_llm(self) -> bool:
        return self.label in ("Unclear", "Likely")


def _snippet(text: str, m: "re.Match") -> str:
    start, end = max(0, m.start() - 50), min(len(text), m.end() + 60)
    while start > 0 and not text[start - 1].isspace() and start < m.start():
        start += 1  # begin at a word boundary
    while end < len(text) and not text[end].isspace() and end > m.end():
        end -= 1  # finish at a word boundary
    return re.sub(r"\s+", " ", text[start:end]).strip()


def _first(patterns, text):
    for p in patterns:
        m = p.search(text)
        if m:
            return _snippet(text, m)
    return ""


def classify_location(location: str) -> str:
    """Return 'open', 'weak', 'excluded' or 'none' for a location field."""
    loc = (location or "").strip()
    if loc.lower() in NEUTRAL_LOCATION:
        return "none"
    if LOCATION_OPEN.search(loc):
        return "open"
    if LOCATION_WEAK.search(loc):
        return "weak"
    return "excluded"


def classify(title: str, text: str, location: str = "") -> Verdict:
    body = f"{title}. {text}"[: config.RULE_TEXT_CHARS]
    loc_class = classify_location(location)

    exc = _first(_EXC, body)
    if loc_class == "excluded":
        exc = exc or f"Location: {location.strip()}"
    strong = _first(_OPEN_S, body)
    if loc_class == "open":
        strong = f"Location: {location.strip()}"
    weak = _first(_OPEN_W, body)
    if loc_class == "weak":
        weak = weak or f"Location: {location.strip()}"

    if strong and not exc:
        return Verdict("Open", strong, open_hits=[strong])
    if weak and not exc and not strong:
        return Verdict("Likely", weak, open_hits=[weak])
    if exc and not strong:
        return Verdict("Excluded", exc, exclude_hits=[exc])
    if exc and strong:
        return Verdict("Unclear", f"{strong} | {exc}", exclude_hits=[exc], open_hits=[strong])
    return Verdict("Unclear", "")


def scam_flags(title: str, text: str) -> List[str]:
    body = f"{title}. {text}"
    return [_snippet(body, m) for p in _SCAM if (m := p.search(body))]
