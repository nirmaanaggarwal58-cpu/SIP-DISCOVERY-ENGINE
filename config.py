"""
Central configuration for the Discovery Engine.

Everything stage-specific stays out of this file; this only holds values that
more than one stage needs (paths, keywords, sources, LLM settings, privacy).

Run all stages from the project root, e.g.:
    python -m src.some_stage
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from dotenv import load_dotenv

# Load .env if present. Missing file is fine (CI / fresh clone).
load_dotenv()

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent

DATA_RAW = BASE_DIR / "data" / "raw"
DATA_CLEAN = BASE_DIR / "data" / "clean"
DATA_LABELED = BASE_DIR / "data" / "labeled"
OUTPUTS = BASE_DIR / "outputs"
CACHE_DIR = BASE_DIR / ".cache" / "llm"      # disk cache for LLM calls
LOG_DIR = OUTPUTS / "logs"

RUN_LOG_PATH = OUTPUTS / "run_log.json"      # Evidence Log feed
SOURCES_STATUS_PATH = OUTPUTS / "sources_status.json"

ALL_DIRS = [DATA_RAW, DATA_CLEAN, DATA_LABELED, OUTPUTS, CACHE_DIR, LOG_DIR]


def ensure_dirs() -> None:
    """Create every project directory. Safe to call from any stage."""
    for path in ALL_DIRS:
        path.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------
# Product
# --------------------------------------------------------------------------
# Set PRODUCT_NAME in .env (defaults to the app chosen for this case study).
PRODUCT_NAME = os.getenv("PRODUCT_NAME", "Groww")
PRODUCT_SITE = os.getenv("PRODUCT_SITE", "")          # used for robots.txt checks
APP_PACKAGE_ID = os.getenv("APP_PACKAGE_ID", "")      # Android package id, e.g. com.x.y
APP_STORE_ID = os.getenv("APP_STORE_ID", "")          # Apple numeric app id

# --------------------------------------------------------------------------
# Apps: target + competitors (same benchmark set on every source)
# --------------------------------------------------------------------------
APPS: dict[str, dict[str, str]] = {
    "Groww": {
        "play": os.getenv("APP_PACKAGE_ID") or "com.nextbillion.groww",
        "appstore": os.getenv("APP_STORE_ID") or "",   # resolved at runtime if blank
    },
    "Zerodha Coin": {"play": "com.zerodha.coin", "appstore": ""},
    "INDmoney": {"play": "in.indwealth", "appstore": ""},
}
TARGET_APP = PRODUCT_NAME

# --------------------------------------------------------------------------
# Research scope
# --------------------------------------------------------------------------
# Keywords are grouped by the hypothesis each one probes, so the labeling stage
# can later trace a theme back to how it was collected.
KEYWORDS: dict[str, list[str]] = {
    # How people describe the product / category
    "brand": [PRODUCT_NAME, f"{PRODUCT_NAME} app", f"{PRODUCT_NAME} sip"],
    "category": [
        "mutual fund app", "SIP app", "best SIP app India",
        "direct mutual funds", "mutual fund investment app",
    ],
    # Onboarding a first SIP
    "first_sip": [
        "first SIP", "started my first SIP", "first mutual fund",
        "new to mutual funds", "beginner SIP", "how to start SIP",
        "SIP kaise start kare",
    ],
    # The behaviour we care about: stopping / continuing
    "dropoff": [
        "stopped my SIP", "SIP cancelled", "SIP paused", "cancel SIP",
        "SIP band kar diya", "stopped investing", "SIP discontinued",
        "why did you stop SIP",
    ],
    "continuation": [
        "SIP for 1 year", "stayed invested", "continuing my SIP",
        "long term SIP", "SIP discipline",
    ],
    # Trust, money movement, support
    "money": [
        "SIP autopay failed", "mandate failed", "auto debit failed",
        "SIP payment failed", "refund not received", "money stuck",
    ],
    "trust": [
        "is it safe", "scam", "fraud", "SEBI registered", "hidden charges",
        "expense ratio", "portfolio loss",
    ],
    "support": [
        "customer care", "support not responding", "no response from support",
        "chat support", "complaint",
    ],
    # App experience
    "app_experience": [
        "app crash", "app slow", "KYC stuck", "KYC rejected",
        "login issue", "OTP not received", "app update",
    ],
}

# Flat list used by collectors (deduped, order preserved).
SEARCH_KEYWORDS: list[str] = list(dict.fromkeys(k for bucket in KEYWORDS.values() for k in bucket))

# Inclusive date window for collected posts/reviews.
DATE_FROM = os.getenv("DATE_FROM", "2024-01-01")
DATE_TO = os.getenv("DATE_TO", "2026-11-03")

# Language mix expected in Indian public feedback.
LANGUAGES = ["en", "hi", "hinglish"]

# --------------------------------------------------------------------------
# Sources
# --------------------------------------------------------------------------
# enabled=False keeps a source documented but skipped (logged as "skipped").
SOURCES: dict[str, dict] = {
    "reddit": {
        # Blocked by API policy. Collector logs a documented limitation and
        # makes no network call. YouTube volume was expanded to compensate.
        "enabled": False,
        "subreddits": [],
        "max_items_per_query": 0,
    },
    "playstore": {
        "enabled": True,
        "max_reviews": 2000,
    },
    "appstore": {
        "enabled": True,
        "country": "in",
        "max_reviews": 1000,
    },
    "mouthshut": {
        "enabled": False,   # check robots.txt / ToS before enabling
        "max_pages": 20,
    },
    "twitter": {
        "enabled": False,   # API access required; off by default
    },
}

# Per-source collection caps (override with --limit on the CLI).
PLAYSTORE_NEWEST = 5000          # newest reviews per app
PLAYSTORE_RATING_BUCKET = 1000   # 1-3 star reviews per app (fixes positive bias)
APPSTORE_MAX_PAGES = 10          # Apple RSS caps at ~10 pages
REDDIT_POSTS_PER_QUERY = 25
REDDIT_COMMENTS_PER_POST = 15
YOUTUBE_MAX_VIDEOS = 50
YOUTUBE_MAX_COMMENTS = 500        # hard cap per video
YOUTUBE_MIN_COMMENTS = 100        # skip videos below this (too little signal)
YOUTUBE_VIDEOS_PER_QUERY = 3
YOUTUBE_VIDEOS_PER_CHANNEL = 2
FORUM_MAX_TOPICS = 20

# Query sets (kept here so the discovery brief is auditable in one place).
REDDIT_QUERIES = [
    "SIP stopped", "paused SIP", "SIP not working", "first SIP",
    "SIP returns negative", "should I continue SIP", "SIP mandate failed",
    f"{PRODUCT_NAME} SIP", "started SIP 1 year ago",
]   # collected: NO - Reddit API access is blocked by policy (see SOURCES)

YOUTUBE_QUERIES = [
    "SIP for beginners India", "should I stop SIP",
    "SIP mistakes", "mutual fund for beginners",
    # added to compensate for the Reddit gap
    "stopped my SIP", "paused SIP India", "SIP not working Groww",
    "should I continue SIP when market falls", "SIP returns disappointing",
    "mutual fund SIP mistake", "SIP 1 year returns", "first SIP India experience",
]

# Personal-finance channels: pull their SIP-for-beginners videos and comments.
# Matched by channel display name (handles change and some have no search tab).
YOUTUBE_CHANNELS = [
    "Pranjal Kamra",
    "Akshat Shrivastava",
    "CA Rachana Ranade",      # channel displays as "CA Rachana Phadke Ranade"
    "Groww",
]
FORUM_QUERIES = [
    "SIP stopped", "paused SIP", "first SIP", "SIP mandate failed",
    f"{PRODUCT_NAME} SIP",
]

# Reddit read-only OAuth (optional; public .json is often IP-blocked).
REDDIT_CLIENT_ID = os.getenv("REDDIT_CLIENT_ID", "")
REDDIT_CLIENT_SECRET = os.getenv("REDDIT_CLIENT_SECRET", "")

YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "")

# Politeness. Every collector must sleep at least this long between requests.
REQUEST_DELAY_SECONDS = 2.0
REQUEST_TIMEOUT_SECONDS = 30
MAX_RETRIES = 3
USER_AGENT = (
    "DiscoveryEngine/0.1 (PM case-study research; contact: set YOUR_EMAIL in .env)"
)

# Defaults to the generic UA; override in .env if Reddit asks for contact info.
REDDIT_USER_AGENT = os.getenv("REDDIT_USER_AGENT", USER_AGENT)

# --------------------------------------------------------------------------
# Cleaning
# --------------------------------------------------------------------------
CLEAN_MIN_CHARS = 40          # shorter than this is usually "good app" / emoji noise
CLEAN_DATE_FILTER = True      # keep only DATE_FROM..DATE_TO

# Rule-based topic tags. Ordered by priority when hit-counts tie.
# Deterministic and auditable on purpose: the LLM only labels themes later.
TOPIC_TAGS = ["kyc_onboarding", "app_bug_support", "sip_journey", "other"]

TOPIC_KEYWORDS: dict[str, list[str]] = {
    "kyc_onboarding": [
        "kyc", "pan card", "pan ", "aadhaar", "aadhar", "video kyc", "re-kyc",
        "account opening", "open account", "onboarding", "sign up", "signup",
        "verification", "verify", "nominee", "bank account add", "first time",
        "new user", "registration",
    ],
    "app_bug_support": [
        "crash", "crashes", "hangs", "hang", "bug", "glitch", "not opening",
        "not working", "doesn't work", "does not work", "login", "log in",
        "otp", "app update", "slow", "freeze", "frozen", "error", "failed",
        "failure", "autopay", "auto debit", "auto-debit", "mandate", "nach",
        "payment", "debited", "deducted", "not credited", "refund", "reversal",
        "customer care", "customer support", "support", "complaint", "ticket",
        "no response", "chat support", "uninstall", "worst app",
    ],
    "sip_journey": [
        "sip", "systematic investment", "monthly investment", "invest",
        "investment", "mutual fund", "nav", "returns", "xirr", "cagr",
        "portfolio", "redeem", "redemption", "withdraw", "stop", "stopped",
        "pause", "paused", "cancel", "cancelled", "continue", "discontinue",
        "market fall", "market crash", "correction", "long term", "compounding",
        "goal", "corpus", "swp", "lumpsum", "lump sum", "elss", "index fund",
    ],
}

# Promo/spam patterns removed before any labeling (esp. YouTube comments).
SPAM_PATTERNS = [
    r"\btelegram\b", r"\bwhatsapp\b", r"\bdm me\b", r"\bjoin my\b",
    r"free webinar", r"\bwebinar\b.*\b(register|join)\b", r"\breferral\b",
    r"promo code", r"use my link", r"click (the|this) link", r"\bcourse link\b",
    r"earn \d+", r"\bguaranteed returns?\b", r"\b100% returns?\b",
]

# --------------------------------------------------------------------------
# Privacy
# --------------------------------------------------------------------------
# Usernames are hashed with a secret salt so the mapping is not reversible.
# Keep ANON_SALT in .env; never commit it.
ANON_SALT = os.getenv("ANON_SALT", "dev-only-salt-change-me")


def anon_id(username: str) -> str:
    """Stable, non-reversible pseudonym: 'user_3f9a1c8b2d4e'."""
    digest = hashlib.sha256(f"{ANON_SALT}:{username.strip().lower()}".encode()).hexdigest()
    return f"user_{digest[:12]}"


# --------------------------------------------------------------------------
# Cleaning / dedupe
# --------------------------------------------------------------------------
CLEAN_MIN_WORDS = 8           # below this it's "nice app" noise
CLEAN_NEAR_DUP_JACCARD = 0.85 # MinHash similarity above this = near-duplicate
CLEAN_MINHASH_PERMS = 64
CLEAN_DATE_FILTER = True

# LLM tagging contract (validated after every call).
JOURNEY_STAGES = ["pre_start", "month_0_3", "month_3_12", "12_plus", "unclear"]
AUTHOR_TYPES = ["first_time_investor", "experienced", "advisor_influencer", "unclear"]
LANGUAGES = ["en", "hinglish", "other"]
LLM_BATCH_SIZE = 20
LLM_REQUESTS_PER_MINUTE = 15   # free-tier safe; lower if you see 429s

# --------------------------------------------------------------------------
# LLM
# --------------------------------------------------------------------------
# Single backend: Google Gemini (google-generativeai). There is no Claude /
# Anthropic adapter by design - only GEMINI_API_KEY exists for this project.
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite-preview")

LLM_MAX_TOKENS = 8192       # includes Gemini "thinking" tokens, so keep headroom
LLM_TEMPERATURE = 0.0        # deterministic: we want stable labels
LLM_TIMEOUT_SECONDS = 90
LLM_CACHE_ENABLED = True


def llm_model() -> str:
    """Model id used for every LLM call."""
    return GEMINI_MODEL


def require_api_key() -> str:
    """Fail loudly and early in LLM stages, with a useful message.

    Local runs read GEMINI_API_KEY from .env (load_dotenv above). On Streamlit
    Community Cloud the key comes from the app's Secrets (st.secrets) instead.
    """
    key = GEMINI_API_KEY
    if not key:
        try:
            import streamlit as st

            key = st.secrets.get("GEMINI_API_KEY", "")
        except Exception:
            key = ""
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Add it to discovery-engine/.env locally "
            "or to the app's Secrets on Streamlit Cloud."
        )
    return key
