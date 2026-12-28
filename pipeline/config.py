"""Shared settings. Every value can be overridden with an environment variable."""
import os


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return int(default)


# Rand per US dollar used when the live rate cannot be fetched.
FX_DEFAULT = _float("USD_ZAR", 18.0)
# Set to "0" to skip the live exchange-rate lookup.
FX_LIVE = os.getenv("FX_LIVE", "1") != "0"
# Weekly hours assumed when converting an hourly rate to a monthly figure.
HOURS_PER_WEEK = _float("HOURS_PER_WEEK", 30.0)

# SARS individual income tax, tax year 2025/26, resident under 65.
# Check these against the current SARS tables each March.
TAX_YEAR = "2025/26"
SARS_BRACKETS = [
    (237_100, 0.18),
    (370_500, 0.26),
    (512_800, 0.31),
    (673_000, 0.36),
    (857_900, 0.39),
    (1_817_000, 0.41),
    (None, 0.45),  # None means no upper limit
]
SARS_REBATE_PRIMARY = 17_235

MODEL = os.getenv("ANTHROPIC_MODEL", "claude-haiku-5-5")
MAX_LLM_CALLS = _int("MAX_LLM_CALLS", 150)
LLM_GAP_SECONDS = _float("LLM_GAP_SECONDS", 1.3)
LLM_MAX_TRIES = _int("LLM_MAX_TRIES", 4)

MAX_AGE_DAYS = _int("MAX_AGE_DAYS", 30)
HTTP_TIMEOUT = _int("HTTP_TIMEOUT", 20)
USER_AGENT = "sa-remote-board/0.1 (job aggregator; contact via repository issues)"

SNIPPET_CHARS = 280
RULE_TEXT_CHARS = 6000
LLM_TEXT_CHARS = 4000

CATEGORIES = [
    "AI training",
    "Expert evaluation",
    "Virtual assistant",
    "Customer support",
    "Tech / QA / dev",
    "Finance / billing",
    "Sales / lead gen",
    "Content / transcription",
    "Other",
]
