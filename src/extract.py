"""
Stage 3 - extract structured evidence from the SIP-relevant corpus.

Reads data/clean/clean.jsonl, calls Gemini per 20 rows, appends to a
resumable checkpoint, then writes data/labeled/extracted.jsonl.

Every output record is auditable:
  * quote must be a verbatim substring of the original text
    (a verifier pass reports the compliance rate at the end)
  * barrier_tags come from a closed list; misses go to `other`

Usage:
    python -m src.extract
    python -m src.extract --limit 60       # smoke test
    python -m src.extract --force          # ignore checkpoint, re-extract
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

import config as cfg
from src.llm import call_json
from src.logging_utils import get_logger, log_failure, log_run

log = get_logger("extract")

CHECKPOINT = cfg.DATA_LABELED / "llm_extract.jsonl"
OUT_PATH = cfg.DATA_LABELED / "extracted.jsonl"

BARRIER_TAGS = [
    "kyc_mandate_autopay",
    "units_pending_money_debited",
    "bank_linking_failure",
    "withdrawal_not_credited",
    "negative_returns_fear",
    "market_fall_fear",
    "knowledge_gap",
    "app_friction_bug",
    "support_slow",
    "cashflow_mismatch",
    "value_doubt_sip_worth",
    "goal_horizon_doubt",
    "external_holdings_tracking",
    "fund_choice_confusion",
]
EVENTS = ["started", "paused", "stopped", "continued",
          "considering", "setup_failed", "not_applicable"]

PROMPT = f"""You are extracting evidence for a product study on why first-time
Indian mutual-fund investors stop their first SIP within 12 months.

For EACH input item return one object with:

1. event: one of {EVENTS}
   started / paused / stopped / continued / considering describe a decision WITHIN
   the author's own investing journey. setup_failed = blocked at KYC/autopay/bank
   linking/unit allotment step. not_applicable = praise, generic questions,
   appeals to an audience, or no personal SIP behaviour.

2. quote: a span COPIED EXACTLY from the input text, at most 25 words.
   Empty string if event is not_applicable.

3. reason: one short sentence in the author's own terms, e.g.
   "the mandate took 15 days to activate" or "returns went negative from day one".
   No invented causes. Empty string if not_applicable.

4. barrier_tags: any subset of {BARRIER_TAGS}, plus "other" when the real cause
   is absent from the list. Empty list if not_applicable. Multi-label is allowed.

5. product_friction: true when the author describes the app/platform itself
   blocking a SIP step (crash, forced demat, mandate failure inside the app,
   missing re-KYC option). Otherwise false.

Rules:
- Judge only the written text. Never invent a duration, amount, or motive.
- If you cannot tell, use the empty values, not a guess.
- The quote must be a verbatim substring; do not fix spelling or punctuation.
- Hindi/Hinglish words may stay in the quote exactly as written.

Return ONLY this JSON:
{{"items":[{{"id":"<id>","event":"not_applicable","quote":"","reason":"",
"barrier_tags":[],"product_friction":false}}]}}"""


def _load_checkpoint() -> dict[str, dict[str, Any]]:
    done: dict[str, dict[str, Any]] = {}
    if not CHECKPOINT.exists():
        return done
    with CHECKPOINT.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
                done[rec["id"]] = rec
            except (json.JSONDecodeError, KeyError):
                continue
    return done


def _payload_item(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "text": row["text"][:700],
        "thread_title": (row.get("thread_title") or "")[:120],
        "source": row.get("source"),
        "product": row.get("product"),
        "rating": row.get("rating"),
    }


def _normalise(rec: dict[str, Any]) -> dict[str, Any]:
    event = rec.get("event")
    event = event if event in EVENTS else "not_applicable"
    raw_tags = rec.get("barrier_tags") or []
    tags = [t for t in raw_tags if isinstance(t, str)]
    tags = [t for t in tags if t in BARRIER_TAGS or t == "other"]
    tags = list(dict.fromkeys(tags))
    quote = str(rec.get("quote") or "").strip()
    reason = str(rec.get("reason") or "").strip()
    if event == "not_applicable":
        return {"event": event, "quote": "", "reason": "",
                "barrier_tags": [], "product_friction": False}
    return {"event": event,
            "quote": quote[:200],
            "reason": reason[:300],
            "barrier_tags": tags,
            "product_friction": bool(rec.get("product_friction") is True)}


def run_extraction(rows: list[dict[str, Any]], batch_size: int, force: bool) -> list[dict]:
    CHECKPOINT.parent.mkdir(parents=True, exist_ok=True)
    done = {} if force else _load_checkpoint()
    if force and CHECKPOINT.exists():
        CHECKPOINT.unlink()

    todo = [r for r in rows if r["id"] not in done]
    log.info("extraction: %s rows to go (%s checkpointed) with %s",
             len(todo), len(rows) - len(todo), cfg.llm_model())

    batches = (len(todo) + batch_size - 1) // batch_size
    with CHECKPOINT.open("a", encoding="utf-8") as out:
        for n, start in enumerate(range(0, len(todo), batch_size), 1):
            batch = todo[start:start + batch_size]
            payload = {"items": [_payload_item(r) for r in batch]}
            result = call_json(PROMPT, payload)
            got = {i.get("id"): i for i in result.get("items", [])
                   if isinstance(i, dict) and i.get("id")}

            missing = [r for r in batch if r["id"] not in got]
            if missing:
                log.warning("batch %s missing %d ids; retrying", n, len(missing))
                retry = call_json(PROMPT, {"items": [_payload_item(r) for r in missing]})
                got.update({i.get("id"): i for i in retry.get("items", [])
                            if isinstance(i, dict) and i.get("id")})

            for row in batch:
                rec = {"id": row["id"], **_normalise(got.get(row["id"], {}))}
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                done[row["id"]] = rec
            out.flush()

            if n % 10 == 0 or n == batches:
                log.info("  %s/%s batches (%.0f%%)", n, batches, 100 * n / max(batches, 1))

    return [{**row, **done[row["id"]]} for row in rows if row["id"] in done]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--batch-size", type=int, default=cfg.LLM_BATCH_SIZE)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    cfg.ensure_dirs()
    rows = [json.loads(l) for l in open(cfg.DATA_CLEAN / "clean.jsonl", encoding="utf-8")]
    if args.limit:
        rows = rows[:args.limit]
    total = len(rows)

    started = time.time()
    tagged = run_extraction(rows, args.batch_size, args.force)

    with OUT_PATH.open("w", encoding="utf-8") as fh:
        for row in tagged:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    # --- audit: quote verbatim compliance -------------------------------
    check_rows = [r for r in tagged if r.get("event") != "not_applicable"]
    verbatim = sum(1 for r in check_rows if r.get("quote") and r["quote"].lower() in r["text"].lower())
    n_tags = Counter(t for r in tagged for t in r.get("barrier_tags", []))
    n_event = Counter(r.get("event") for r in tagged)
    n_prod = sum(1 for r in tagged if r.get("product_friction"))
    other = n_tags.get("other", 0)

    log_run("extract", "all", rows_in=total, rows_out=len(tagged), status="ok",
            notes=f"{cfg.llm_model()} | event={dict(n_event)} | product_friction={n_prod}")

    print("\nEVENT")
    for event, value in n_event.most_common():
        print(f"  {event:16} {value:6}  {100*value/len(tagged):5.1f}%")
    print("\nBARRIER TAGS (multi-label)")
    for tag, value in n_tags.most_common():
        print(f"  {tag:32} {value:6}")
    print(f"\nproduct_friction true: {n_prod} rows")
    print(f"'other' tag uses:      {other} ({100*other/max(len(check_rows),1):.1f}% of applicable)")
    print(f"quote verbatim:        {verbatim}/{len(check_rows)} "
          f"({100*verbatim/max(len(check_rows),1):.1f}%)")
    print(f"elapsed: {time.time() - started:.0f}s")
    print(f"Wrote {OUT_PATH}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log_failure("extract", "all", exc)
        raise
