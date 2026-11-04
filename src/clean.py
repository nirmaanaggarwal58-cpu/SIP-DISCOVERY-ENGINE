"""
Stage 2 - clean, dedupe, PII-scrub and LLM-tag the raw collection.

Funnel:  raw -> deduped -> filtered -> relevant

  1. merge every data/raw/*.jsonl
  2. exact dedupe, then MinHash/LSH near-duplicate removal
  3. drop <8-word rows, spam/promo, and non-Latin-script-only text
  4. scrub PII (phones, emails, PAN, Aadhaar, account numbers, IFSC)
  5. LLM-tag in batches of 20 with a strict JSON schema:
        sip_relevant, journey_stage, author_type, language
  6. keep only sip_relevant rows

Outputs:
    data/clean/clean.jsonl            final rows
    data/labeled/llm_tags.jsonl       checkpoint (resumable, append-only)
    outputs/clean_summary.json        funnel + distributions
    outputs/funnel.png                funnel chart
    outputs/run_log.json              3 rows: dedupe, filter, relevance

Usage:
    python -m src.clean
    python -m src.clean --limit 200          # smoke test, stratified by source
    python -m src.clean --skip-llm           # dedupe+filter only
    python -m src.clean --force              # ignore checkpoint, re-label all
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import re
import unicodedata
import zlib
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Iterator

import config as cfg
from src.logging_utils import get_logger, log_failure, log_run

log = get_logger("clean")

# --------------------------------------------------------------------------
# PII patterns (order matters: specific -> generic)
# --------------------------------------------------------------------------
URL_RE = re.compile(r"https?://\S+|www\.\S+")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]{2,}")
PHONE_RE = re.compile(r"(?:\+?91[\s-]?)?\b[6-9]\d{9}\b")
PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.IGNORECASE)
AADHAAR_RE = re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b")
IFSC_RE = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b", re.IGNORECASE)
ACCOUNT_RE = re.compile(r"\b\d{9,18}\b")
HANDLE_RE = re.compile(r"(?<!\w)@\w{2,}")
SPAM_RE = [re.compile(p, re.IGNORECASE) for p in cfg.SPAM_PATTERNS]

CHECKPOINT_PATH = cfg.DATA_LABELED / "llm_tags.jsonl"


# ==========================================================================
# Text prep
# ==========================================================================
def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = text.replace("\u200b", " ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def scrub_pii(text: str) -> str:
    """Replace identifiers with stable placeholders - never delete the sentence."""
    text = URL_RE.sub(" [link] ", text)
    text = EMAIL_RE.sub(" [email] ", text)
    text = PAN_RE.sub(" [pan] ", text)
    text = AADHAAR_RE.sub(" [aadhaar] ", text)
    text = IFSC_RE.sub(" [ifsc] ", text)
    text = PHONE_RE.sub(" [phone] ", text)
    text = ACCOUNT_RE.sub(" [account] ", text)
    text = HANDLE_RE.sub(" [user] ", text)
    return re.sub(r"\s+", " ", text).strip()


def word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9']+", text))


def is_spam(text: str) -> bool:
    hits = sum(1 for rx in SPAM_RE if rx.search(text))
    return hits >= 1 and len(text) < 400


def is_non_latin_only(text: str) -> bool:
    """True for pure Devanagari/Tamil/etc. Hinglish is Latin script, so it stays."""
    latin = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    other = sum(1 for ch in text if ch.isalpha() and not ch.isascii())
    return other >= 10 and other > latin


# ==========================================================================
# Dedupe
# ==========================================================================
def exact_key(text: str) -> str:
    return hashlib.sha1(re.sub(r"[^a-z0-9 ]", "", text.lower()).encode()).hexdigest()


def _minhash(text: str, perms: int, k: int = 4) -> tuple[int, ...] | None:
    """MinHash signature over word k-shingles (crc32 keeps it fast + stable)."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    if len(words) < k:
        return None
    shingles = {" ".join(words[i:i + k]) for i in range(len(words) - k + 1)}
    return tuple(min(zlib.crc32(f"{p}:{s}".encode()) for s in shingles)
                 for p in range(perms))


def near_duplicate_indices(signatures: list[tuple[int, ...] | None],
                           threshold: float, bands: int = 16) -> set[int]:
    """
    LSH banding + signature comparison. Returns indices that are near-duplicates
    of an earlier row (so the earlier, usually cleaner, copy is kept).
    """
    perms = len(signatures[0]) if signatures and signatures[0] else 64
    rows = max(perms // bands, 1)
    buckets: dict[tuple[int, tuple[int, ...]], list[int]] = {}
    dupes: set[int] = set()

    for idx, sig in enumerate(signatures):
        if sig is None:
            continue
        is_dupe = False
        for band in range(bands):
            key = (band, sig[band * rows:(band + 1) * rows])
            for other in buckets.get(key, []):
                if other in dupes:
                    continue
                other_sig = signatures[other]
                if other_sig is None:
                    continue
                same = sum(1 for a, b in zip(sig, other_sig) if a == b)
                if same / perms >= threshold:
                    is_dupe = True
                    break
            buckets.setdefault(key, []).append(idx)
            if is_dupe:
                break
        if is_dupe:
            dupes.add(idx)
    return dupes


# ==========================================================================
# LLM tagging
# ==========================================================================
TAG_PROMPT = """You are tagging public feedback for a product study on why \
first-time mutual fund investors in India stop their SIP within 12 months.

For EACH item, decide:

1. sip_relevant (true/false)
   true  = the text is about SIP / monthly mutual-fund investing behaviour, OR about a
           product problem that blocked a SIP, autopay/mandate, onboarding or KYC step.
   false = generic praise ("nice app"), stock/trading/IPO/loan talk, unrelated chatter,
           pure questions about a fund's returns with no investing behaviour, spam.
   Be strict: a review that only says the app is good or bad is FALSE.

2. journey_stage: pre_start | month_0_3 | month_3_12 | 12_plus | unclear
   pre_start  = researching, about to start, KYC/first-SIP setup not yet done
   month_0_3  = started very recently (days/weeks, "just started", "first SIP")
   month_3_12 = a few months in, still under a year
   12_plus    = a year or more, or explicitly "1 year", "long term"
   unclear    = no time signal. Never guess.

3. author_type: first_time_investor | experienced | advisor_influencer | unclear
   first_time_investor = describes their own first SIP / being new
   experienced         = years of investing, compares strategies, talks from experience
   advisor_influencer  = teaches, promotes, sells, or addresses an audience
   unclear             = cannot tell

4. language: en | hinglish | other
   en = English, hinglish = Hindi written in Latin script, other = anything else.

Rules:
- Judge only what is written. Never invent a duration, stage, or persona.
- Quote no personal data. Ignore links and promotional text.

Return ONLY this JSON shape, one object per input item, same ids:
{"items":[{"id":"<id>","sip_relevant":true,"journey_stage":"unclear",\
"author_type":"unclear","language":"en"}]}"""


def _payload_item(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "text": row["text"][:700],
        "thread_title": (row.get("thread_title") or "")[:120],
        "source": row.get("source"),
        "rating": row.get("rating"),
    }


def _normalise_tags(rec: dict[str, Any]) -> dict[str, Any]:
    """Clamp model output to the agreed enums. Bad values become 'unclear'."""
    stage = rec.get("journey_stage")
    author = rec.get("author_type")
    lang = rec.get("language")
    return {
        "sip_relevant": bool(rec.get("sip_relevant") is True),
        "journey_stage": stage if stage in cfg.JOURNEY_STAGES else "unclear",
        "author_type": author if author in cfg.AUTHOR_TYPES else "unclear",
        "language": lang if lang in cfg.LANGUAGES else "other",
    }


def _load_checkpoint() -> dict[str, dict[str, Any]]:
    done: dict[str, dict[str, Any]] = {}
    if not CHECKPOINT_PATH.exists():
        return done
    with CHECKPOINT_PATH.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
                done[rec["id"]] = rec
            except (json.JSONDecodeError, KeyError):
                continue
    return done


def tag_rows(rows: list[dict[str, Any]], batch_size: int, force: bool) -> list[dict[str, Any]]:
    """
    Label rows with the LLM, appending to an append-only checkpoint so a crash
    or quota wall costs only the in-flight batch.
    """
    from src.llm import call_json

    CHECKPOINT_PATH.parent.mkdir(parents=True, exist_ok=True)
    done = {} if force else _load_checkpoint()
    if force and CHECKPOINT_PATH.exists():
        CHECKPOINT_PATH.unlink()

    todo = [r for r in rows if r["id"] not in done]
    log.info("LLM tagging: %s rows (%s already checkpointed) with %s",
             len(todo), len(rows) - len(todo), cfg.llm_model())
    if todo:
        log.info("batches of %s at %s req/min -> ~%.0f min",
                 batch_size, cfg.LLM_REQUESTS_PER_MINUTE,
                 len(todo) / batch_size * (60 / cfg.LLM_REQUESTS_PER_MINUTE) / 60)

    batches = (len(todo) + batch_size - 1) // batch_size
    with CHECKPOINT_PATH.open("a", encoding="utf-8") as out:
        for n, start in enumerate(range(0, len(todo), batch_size), 1):
            batch = todo[start:start + batch_size]
            payload = {"items": [_payload_item(r) for r in batch]}
            result = call_json(TAG_PROMPT, payload)          # retries inside
            got = {item.get("id"): item for item in result.get("items", [])
                   if isinstance(item, dict) and item.get("id")}

            # one retry for ids the model skipped
            missing = [r for r in batch if r["id"] not in got]
            if missing:
                retry = call_json(TAG_PROMPT, {"items": [_payload_item(r) for r in missing]})
                got.update({i.get("id"): i for i in retry.get("items", [])
                            if isinstance(i, dict) and i.get("id")})

            for row in batch:
                tags = _normalise_tags(got.get(row["id"], {}))
                rec = {"id": row["id"], **tags}
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                done[row["id"]] = rec
            out.flush()

            if n % 10 == 0 or n == batches:
                pct = 100 * n / max(batches, 1)
                log.info("  %s/%s batches (%0.0f%%)", n, batches, pct)

    return [{**row, **done[row["id"]]} for row in rows if row["id"] in done]


# ==========================================================================
# IO + reporting
# ==========================================================================
def load_raw() -> tuple[list[dict[str, Any]], dict[str, int]]:
    rows: list[dict[str, Any]] = []
    per_source: dict[str, int] = {}
    for path in sorted(glob.glob(str(cfg.DATA_RAW / "*.jsonl"))):
        source = Path(path).stem
        count = 0
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                    count += 1
                except json.JSONDecodeError:
                    log.warning("skipping malformed line in %s", path)
        per_source[source] = count
    return rows, per_source


def stratified_sample(rows: list[dict[str, Any]], n: int) -> list[dict[str, Any]]:
    """Take n rows spread across sources (so a smoke test isn't all Play Store)."""
    by_source: dict[str, list[dict]] = {}
    for row in rows:
        by_source.setdefault(row.get("source", "?"), []).append(row)
    out: list[dict] = []
    idx = 0
    while len(out) < n:
        added = False
        for src_rows in by_source.values():
            if idx < len(src_rows) and len(out) < n:
                out.append(src_rows[idx])
                added = True
        if not added:
            break
        idx += 1
    return out


def plot_funnel(counts: list[tuple[str, int]], path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    labels = [c[0] for c in counts]
    values = [c[1] for c in counts]
    top = max(values) or 1

    fig, ax = plt.subplots(figsize=(8, 4.2))
    bars = ax.barh(labels[::-1], values[::-1], color="#2f6f5e")
    for bar, value in zip(bars, values[::-1]):
        ax.text(bar.get_width() + top * 0.01, bar.get_y() + bar.get_height() / 2,
                f"{value:,}  ({100 * value / top:.1f}%)", va="center", fontsize=10)
    ax.set_xlim(0, top * 1.22)
    ax.set_xlabel("rows")
    ax.set_title("Discovery funnel: raw -> relevant SIP feedback")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean + LLM-tag public feedback.")
    parser.add_argument("--limit", type=int, default=None,
                        help="cap input rows (stratified by source) for a smoke test")
    parser.add_argument("--batch-size", type=int, default=cfg.LLM_BATCH_SIZE)
    parser.add_argument("--skip-llm", action="store_true",
                        help="stop after dedupe+filter (no API calls)")
    parser.add_argument("--force", action="store_true",
                        help="ignore the tag checkpoint and re-label everything")
    args = parser.parse_args()

    cfg.ensure_dirs()
    raw, per_source = load_raw()
    if args.limit:
        raw = stratified_sample(raw, args.limit)
    total_raw = len(raw)

    # ---- 1. normalize + PII scrub + exact dedupe -------------------------
    exact_dropped = 0
    seen: set[str] = set()
    stage1: list[dict[str, Any]] = []
    for row in raw:
        text = scrub_pii(normalize(row.get("text", "")))
        if not text:
            exact_dropped += 1
            continue
        key = exact_key(text)
        if key in seen:
            exact_dropped += 1
            continue
        seen.add(key)
        stage1.append({**row, "text": text})

    # ---- 2. near-duplicate removal (MinHash + LSH) -----------------------
    sigs = [_minhash(r["text"], cfg.CLEAN_MINHASH_PERMS) for r in stage1]
    near_dupes = near_duplicate_indices(sigs, cfg.CLEAN_NEAR_DUP_JACCARD)
    stage2 = [r for i, r in enumerate(stage1) if i not in near_dupes]

    # ---- 3. hard filters --------------------------------------------------
    dropped: Counter[str] = Counter()
    stage3: list[dict[str, Any]] = []
    for row in stage2:
        text = row["text"]
        if word_count(text) < cfg.CLEAN_MIN_WORDS:
            dropped["too_few_words"] += 1
            continue
        if is_spam(text):
            dropped["spam"] += 1
            continue
        if is_non_latin_only(text):
            dropped["non_latin_only"] += 1
            continue
        date = row.get("date")
        if (cfg.CLEAN_DATE_FILTER and date
                and not (cfg.DATE_FROM <= date <= cfg.DATE_TO)):
            dropped["out_of_range"] += 1
            continue
        stage3.append(row)

    # ---- 4. LLM tagging ---------------------------------------------------
    if args.skip_llm:
        tagged = stage3
        relevant = stage3
        batch_count = 0
    else:
        tagged = tag_rows(stage3, args.batch_size, args.force)
        relevant = [r for r in tagged if r.get("sip_relevant")]
        batch_count = (len(stage3) + args.batch_size - 1) // args.batch_size

    # ---- 5. write ---------------------------------------------------------
    out_path = cfg.DATA_CLEAN / "clean.jsonl"
    with out_path.open("w", encoding="utf-8") as fh:
        for row in relevant:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    by_source = Counter(r.get("source") for r in relevant)
    by_stage = Counter(r.get("journey_stage", "unclear") for r in relevant)
    by_author = Counter(r.get("author_type", "unclear") for r in relevant)
    by_lang = Counter(r.get("language", "other") for r in relevant)

    funnel = [
        ("raw", total_raw),
        ("deduped", len(stage2)),
        ("filtered", len(stage3)),
        ("relevant", len(relevant)),
    ]
    summary = {
        "funnel": dict(funnel),
        "dropped": {
            "exact_duplicate": exact_dropped,
            "near_duplicate": len(near_dupes),
            **dict(dropped),
        },
        "rows_in_by_source": per_source,
        "rows_out_by_source": dict(by_source),
        "journey_stage": dict(by_stage),
        "author_type": dict(by_author),
        "language": dict(by_lang),
        "llm_provider": "gemini",
        "llm_model": cfg.llm_model(),
        "batch_size": args.batch_size,
        "limit": args.limit,
    }
    (cfg.OUTPUTS / "clean_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    plot_funnel(funnel, cfg.OUTPUTS / "funnel.png")

    # ---- 6. Evidence Log rows --------------------------------------------
    log_run("clean", "dedupe", rows_in=total_raw, rows_out=len(stage2),
            notes=f"exact -{exact_dropped}, near -{len(near_dupes)}")
    log_run("clean", "filter", rows_in=len(stage2), rows_out=len(stage3),
            notes=", ".join(f"{k} -{v}" for k, v in dropped.most_common()))
    log_run("clean", "relevance", rows_in=len(stage3), rows_out=len(relevant),
            notes=f"gemini/{cfg.llm_model()}, {batch_count} batches")

    # ---- 7. human summary -------------------------------------------------
    print("\nFUNNEL")
    for label, value in funnel:
        share = 100 * value / total_raw if total_raw else 0
        print(f"  {label:10} {value:6}  {share:5.1f}%")
    print("\nDROPPED")
    for reason, value in summary["dropped"].items():
        print(f"  {reason:18} {value:6}")
    print("\nRELEVANT BY SOURCE")
    for src, value in by_source.most_common():
        print(f"  {src:16} {value:6}")
    print("\nRELEVANT BY JOURNEY STAGE")
    for stage in cfg.JOURNEY_STAGES:
        value = by_stage.get(stage, 0)
        share = 100 * value / len(relevant) if relevant else 0
        print(f"  {stage:12} {value:6}  {share:5.1f}%")
    print("\nRELEVANT BY AUTHOR TYPE")
    for author, value in by_author.most_common():
        print(f"  {author:20} {value:6}")
    print("\nRELEVANT BY LANGUAGE")
    for lang, value in by_lang.most_common():
        print(f"  {lang:10} {value:6}")
    print(f"\nWrote {out_path}")
    print(f"Wrote {cfg.OUTPUTS / 'funnel.png'}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log_failure("clean", "all", exc)
        raise
