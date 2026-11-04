"""
Stage 5 - evaluate the extraction against a hand-labelled gold set.

Flow (two commands):

    python -m src.evaluate --build --n 48
        writes eval/sample_to_label.json  (rows WITHOUT model labels, so the
        annotator labels blind) and prints a compact view for labelling.

    # annotator fills eval/hand_labels.json:
    # {"annotator": "...", "labels": {"<id>": {"event": "...", "barrier_tags":
    #   [...], "product_friction": false}}}

    python -m src.evaluate --score
        writes eval/metrics.json + eval/disagreements.json

Metrics: event accuracy + Cohen's kappa, drop-vs-keep precision/recall/F1,
multi-label barrier-tag micro P/R/F1, product_friction accuracy + kappa,
quote-verbatim rate.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

import config as cfg
from src.logging_utils import get_logger, log_run

log = get_logger("evaluate")

EVAL_DIR = Path("eval")
SAMPLE_PATH = EVAL_DIR / "sample_to_label.json"
GOLD_PATH = EVAL_DIR / "hand_labels.json"
METRICS_PATH = EVAL_DIR / "metrics.json"
DISAGREE_PATH = EVAL_DIR / "disagreements.json"

EVENTS = ["started", "paused", "stopped", "continued",
          "considering", "setup_failed", "not_applicable"]
DROP_EVENTS = {"stopped", "paused", "setup_failed"}
KEEP_EVENTS = {"started", "continued", "considering"}
MIN_PER_EVENT = 3
STRICT_QUOTA = 8   # first-time + 0-12m rows always included


def load_rows() -> list[dict[str, Any]]:
    path = cfg.DATA_LABELED / "extracted.jsonl"
    return [json.loads(l) for l in open(path, encoding="utf-8")]


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def stratified_sample(rows: list[dict[str, Any]], n: int, seed: int = 7) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    by_event: dict[str, list[dict]] = {}
    for r in rows:
        by_event.setdefault(r["event"], []).append(r)

    # proportional allocation with a floor per class
    alloc = {e: max(MIN_PER_EVENT, round(n * len(v) / len(rows)))
             for e, v in by_event.items()}
    total = sum(alloc.values())
    if total > n:                      # trim the biggest classes back to n
        excess = total - n
        order = sorted(alloc, key=lambda e: -alloc[e])
        for e in order:
            if excess <= 0:
                break
            take = min(excess, alloc[e] - MIN_PER_EVENT)
            alloc[e] -= take
            excess -= take

    picked: list[dict] = []
    for event, k in alloc.items():
        pool = by_event.get(event, [])
        picked.extend(rng.sample(pool, min(k, len(pool))))

    # guarantee first-time 0-12m representation by swapping out N/A rows
    strict_pool = [r for r in rows if r["author_type"] == "first_time_investor"
                   and r["journey_stage"] in ("month_0_3", "month_3_12")
                   and r not in picked]
    if strict_pool:
        chosen = rng.sample(strict_pool, min(STRICT_QUOTA, len(strict_pool)))
        chosen_ids = {r["id"] for r in chosen}
        na_pool = [r for r in picked if r["event"] == "not_applicable"
                   and r["id"] not in chosen_ids]
        drop = set(r["id"] for r in na_pool[:len(chosen)])
        picked = [r for r in picked if r["id"] not in drop] + chosen
    return picked


def build(n: int) -> None:
    rows = load_rows()
    sample = stratified_sample(rows, n)
    out = [{"id": r["id"], "text": r["text"][:700],
            "thread_title": r.get("thread_title") or "",
            "source": r.get("source"), "product": r.get("product"),
            "rating": r.get("rating")} for r in sample]
    EVAL_DIR.mkdir(exist_ok=True)
    SAMPLE_PATH.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {SAMPLE_PATH} ({len(out)} rows, no model labels - annotate blind)")
    print("event mix:", dict(Counter(r["event"] for r in rows if r["id"] in
                                     {s['id'] for s in out})))


# --------------------------------------------------------------------------
# score
# --------------------------------------------------------------------------

def kappa(a: list[str], b: list[str]) -> float:
    n = len(a)
    if n == 0:
        return 0.0
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[c] * cb[c] for c in set(ca) | set(cb)) / (n * n)
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(f, 3)}


def score() -> None:
    rows = {r["id"]: r for r in load_rows()}
    gold = json.loads(GOLD_PATH.read_text(encoding="utf-8"))
    labels: dict[str, dict] = gold["labels"]
    ids = [i for i in labels if i in rows]
    if len(ids) < 10:
        raise SystemExit(f"only {len(ids)} gold labels found in {GOLD_PATH}")

    evt_true, evt_pred = [], []
    bin_true, bin_pred = [], []
    fric_true, fric_pred = [], []
    tp = fp = fn = 0
    disagreements: list[dict] = []

    for i in ids:
        row, g = rows[i], labels[i]
        m = row["event"]
        evt_true.append(g["event"])
        evt_pred.append(m)

        gt_bin = ("drop" if g["event"] in DROP_EVENTS else
                  "keep" if g["event"] in KEEP_EVENTS else "na")
        m_bin = ("drop" if m in DROP_EVENTS else
                 "keep" if m in KEEP_EVENTS else "na")
        if gt_bin != "na" and m_bin != "na":
            bin_true.append(gt_bin)
            bin_pred.append(m_bin)

        gt_tags = set(g.get("barrier_tags", []))
        m_tags = set(row.get("barrier_tags", []))
        tp += len(gt_tags & m_tags)
        fp += len(m_tags - gt_tags)
        fn += len(gt_tags - m_tags)

        fric_true.append(bool(g.get("product_friction")))
        fric_pred.append(bool(row.get("product_friction")))

        if (g["event"] != m or gt_tags != m_tags
                or bool(g.get("product_friction")) != bool(row.get("product_friction"))):
            disagreements.append({
                "id": i, "text": row["text"][:280],
                "gold": {"event": g["event"], "barrier_tags": sorted(gt_tags),
                         "product_friction": bool(g.get("product_friction"))},
                "model": {"event": m, "barrier_tags": sorted(m_tags),
                          "product_friction": bool(row.get("product_friction"))}})

    tp_b = sum(1 for t, p in zip(bin_true, bin_pred) if t == p == "drop")
    fp_b = sum(1 for t, p in zip(bin_true, bin_pred) if t != "drop" and p == "drop")
    fn_b = sum(1 for t, p in zip(bin_true, bin_pred) if t == "drop" and p != "drop")

    verbatim = sum(1 for i in ids if rows[i].get("quote")
                   and rows[i]["quote"].lower() in rows[i]["text"].lower())
    with_quote = sum(1 for i in ids if rows[i].get("quote"))

    metrics = {
        "annotator": gold.get("annotator", "unknown"),
        "n_scored": len(ids),
        "event": {"accuracy": round(sum(1 for a, b in zip(evt_true, evt_pred) if a == b) / len(ids), 3),
                  "kappa": round(kappa(evt_true, evt_pred), 3)},
        "drop_vs_keep": {"n": len(bin_true), **prf(tp_b, fp_b, fn_b)},
        "barrier_tags_micro": prf(tp, fp, fn),
        "product_friction": {
            "accuracy": round(sum(1 for a, b in zip(fric_true, fric_pred) if a == b) / len(ids), 3),
            "kappa": round(kappa([str(x) for x in fric_true], [str(x) for x in fric_pred]), 3)},
        "quote_verbatim": {"with_quote": with_quote,
                           "verbatim": verbatim,
                           "rate": round(verbatim / with_quote, 3) if with_quote else 0.0},
        "disagreements": len(disagreements),
    }
    METRICS_PATH.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    DISAGREE_PATH.write_text(json.dumps(disagreements, indent=1, ensure_ascii=False), encoding="utf-8")

    log_run("evaluate", "all", rows_in=len(ids), rows_out=len(ids), status="ok",
            notes=f"event_acc={metrics['event']['accuracy']} kappa={metrics['event']['kappa']} "
                  f"tags_f1={metrics['barrier_tags_micro']['f1']}")
    print(json.dumps(metrics, indent=2))
    print(f"\nwrote {METRICS_PATH} and {DISAGREE_PATH}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--score", action="store_true")
    parser.add_argument("--n", type=int, default=48)
    args = parser.parse_args()
    if args.build:
        build(args.n)
    if args.score:
        score()
    if not (args.build or args.score):
        parser.print_help()


if __name__ == "__main__":
    main()
