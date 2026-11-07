"""
Stage 4 - synthesize themes from the extracted evidence.

Design rule: the LLM never invents a number. All counts are computed in
Python; the model only names themes, writes tight prose, and picks quote_ids
from evidence it is given. Numbers rendered in insights.md are inserted by the
template, not written by the model.

Outputs:
    outputs/themes.json     stats + structured themes
    outputs/insights.md     the PM-usable write-up

Usage:
    python -m src.synthesize                    # proposes + writes outputs
    python -m src.synthesize --skip-llm         # aggregates only (free)
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

import config as cfg
from src.logging_utils import get_logger, log_failure, log_run

log = get_logger("synthesize")

APPLICABLE_EVENTS = ("stopped", "paused", "setup_failed")
STRICT_WINDOW = ("month_0_3", "month_3_12")


# --------------------------------------------------------------------------
# Aggregates (all deterministic)
# --------------------------------------------------------------------------

def load_rows() -> list[dict[str, Any]]:
    path = cfg.DATA_LABELED / "extracted.jsonl"
    return [json.loads(l) for l in open(path, encoding="utf-8")]


def applicable(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if r.get("event") != "not_applicable"]


def strict_slice(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if r.get("author_type") == "first_time_investor"
            and r.get("journey_stage") in STRICT_WINDOW]


def count_tags(rows: list[dict[str, Any]]) -> Counter:
    return Counter(t for r in rows for t in r.get("barrier_tags", []))


def product_friction_by(rows: list[dict[str, Any]], key: str) -> dict[str, tuple[int, int]]:
    buckets: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        k = r.get(key) or "unknown"
        buckets[k][0] += 1
        buckets[k][1] += 1 if r.get("product_friction") else 0
    return {k: (v[0], v[1]) for k, v in sorted(buckets.items())}


def event_by_stage(rows: list[dict[str, Any]]) -> dict[str, Counter]:
    by: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        by[r.get("journey_stage") or "unclear"][r.get("event") or "?"] += 1
    return dict(by)


def build_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    app = applicable(rows)
    strict = strict_slice(rows)
    stop = [r for r in rows if r.get("event") in APPLICABLE_EVENTS]
    stats = {
        "rows_total": len(rows),
        "applicable": len(app),
        "not_applicable": len(rows) - len(app),
        "event_counts": dict(Counter(r["event"] for r in rows)),
        "stop_event_counts": dict(Counter(r["event"] for r in stop)),
        "stop_total": len(stop),
        "barrier_counts_stop": dict(count_tags(stop).most_common()),
        "barrier_counts_strict": dict(count_tags(strict).most_common()),
        "strict_total": len(strict),
        "strict_events": dict(Counter(r["event"] for r in strict)),
        "strict_product_friction": sum(1 for r in strict if r.get("product_friction")),
        "product_friction_by_product": {
            k: {"applicable": v[0], "friction": v[1],
                "share": round(100 * v[1] / v[0], 1) if v[0] else 0.0}
            for k, v in product_friction_by(app, "product").items()},
        "friction_by_source": {
            k: {"applicable": v[0], "friction": v[1],
                "share": round(100 * v[1] / v[0], 1) if v[0] else 0.0}
            for k, v in product_friction_by(app, "source").items()},
        "event_by_stage": {k: dict(v) for k, v in event_by_stage(rows).items()},
        "stop_by_source": dict(Counter(r.get("source") for r in stop)),
        "quotes_verbatim": round(100 * sum(
            1 for r in app if r.get("quote") and r["quote"].lower() in r["text"].lower())
            / max(len(app), 1), 1),
    }
    return stats


def quote_candidates(rows: list[dict[str, Any]], per_barrier: int = 4) -> list[dict[str, Any]]:
    """Diverse, verbatim, prefers first-time + 0-12m + product_friction."""
    def score(r: dict[str, Any]) -> int:
        s = 0
        if r.get("author_type") == "first_time_investor":
            s += 4
        if r.get("journey_stage") in STRICT_WINDOW:
            s += 3
        if r.get("product_friction"):
            s += 2
        if r.get("event") in APPLICABLE_EVENTS:
            s += 2
        return s

    out: list[dict[str, Any]] = []
    for tag in sorted(set(t for r in rows for t in r.get("barrier_tags", []))):
        tagged = [r for r in rows
                  if tag in r.get("barrier_tags", []) and r.get("quote")]
        tagged.sort(key=score, reverse=True)
        out.extend({"id": r["id"], "barrier": tag, "text": r["quote"],
                    "event": r["event"], "product": r.get("product"),
                    "source": r.get("source"),
                    "journey_stage": r.get("journey_stage")}
                   for r in tagged[:per_barrier])
    return out


SYNTH_PROMPT = """You are writing the interpretation layer of a product study on
why first-time Indian mutual-fund investors stop their first SIP within 12 months.

You are given ONLY computed counts and verbatim quotes from 2,669 public
feedback items (app reviews, YouTube comments, one forum thread).

Rules:
- Do NOT introduce any number that is not in the payload.
- Every theme must name 1-3 barrier_tags from the payload it is grounded in.
- Quote ids must come from the payload; otherwise leave quote_ids empty.
- Say when evidence is thin (e.g. month_3_12). Do not invent mid-journey stories.
- No fund/stock recommendations, no fear/FOMO/urgency language, no advice.
- Insights must be about the product + the onboarding/autopay/unit experience,
  not about defaming any company.

Return ONLY this JSON:
{"headline":"one sentence",
 "themes":[{"id":"T1","title":"short title",
            "barriers":["kyc_mandate_autopay"],
            "summary":"3 sentences max",
            "who_it_hits":"one sentence",
            "tension":"their tension, one sentence",
            "implication":"one sentence of product direction, NOT a recommendation",
            "quote_ids":["id1"]}],
 "what_would_change_mind":["one or two open questions the data cannot answer"],
 "methodology_caveats":["2-3 honest caveats (sample bias, self-reported, N)"]}"""


def call_synthesis(stats: dict[str, Any], quotes: list[dict[str, Any]]) -> dict[str, Any]:
    from src.llm import call_json
    payload = {
        "stats": {
            "applicable": stats["applicable"],
            "stop_total": stats["stop_total"],
            "stop_event_counts": stats["stop_event_counts"],
            "barrier_counts_stop": stats["barrier_counts_stop"],
            "strict_total": stats["strict_total"],
            "strict_events": stats["strict_events"],
            "strict_product_friction": stats["strict_product_friction"],
            "barrier_counts_strict": stats["barrier_counts_strict"],
            "product_friction_by_product": stats["product_friction_by_product"],
            "friction_by_source": stats["friction_by_source"],
            "event_by_stage": stats["event_by_stage"],
        },
        "quotes": quotes,
    }
    return call_json(SYNTH_PROMPT, payload)


# --------------------------------------------------------------------------
# Hypothesis validation (deterministic pattern mining, no LLM)
# --------------------------------------------------------------------------

H_PATTERNS = {
    "retry": r"\b(again|retry|retried|multiple times?|repeated(ly)?|second time|"
             r"three times|4 times|5 times|5 bar|\d+ ?bar\b|many times|every ?time|"
             r"2-3 times|3 times)\b",
    "delay": r"\b(\d+\s*(days?|weeks?|months?)|one week|a month|half month|"
             r"15 din|2 hafte)\b",
    "gap": r"\b(\d+\s*(days?|weeks?|months?|din|ghante|hours?)|one week|next day|"
           r"same day|still pending|abhi tak)\b",
    "loss_language": r"\b(fraud|cheat|scam|steal|stolen|worried|afraid|scared|"
                     r"anxiety|trust|lost|panic|tension|where is|kaha|paisa kaha|"
                     r"dubara)\b",
    "support": r"\b(customer care|customer support|support team|helpline|"
               r"raised a (ticket|complaint)|complaint|no (response|reply)|"
               r"not responding|chat ?bot|contacted (them|support)|emailed|wrote to)\b",
    "switch": r"\b(switch(ing|ed)?\s+(to|over to|from)|shift(ing|ed)?\s+(to|over to)|"
              r"migrat(e|ing)|uninstall(ed)?|deleted (my|the) account|delete my account|"
              r"left this app|quit|another app|other app|better app|another broker|"
              r"other broker|better broker|transparent broker|angel ?one|upstox|kuvera|"
              r"mov(e|ing) to (another|other|a better|better)|"
              r"transfer (my )?(fund|funds|account|portfolio))\b",
    "resolved": r"\b(resolved|issue (is )?(fixed|solved)|now (it )?(works|working)|"
                r"sorted out|got (a )?refund|refund(ed)?|credited back|"
                r"support (team )?reached out|problem (is )?solved)\b",
    "resolved_strict": r"\b(edit:?\s*resolved|resolved now|now resolved|"
                       r"resolved but|issue (is )?(fixed|solved)|"
                       r"problem (is )?solved|got (it )?fixed|fixed (it|the issue)|"
                       r"sorted out)\b",
    "fraud_guess": r"\b(fraud|cheat(ed|ing)?|scam|st(eal|olen)|loot(ed)?|lost my|"
                   r"lost the money|drowning|dub(aya|a)|paisa kaha|"
                   r"where is my (money|amount)|no update|dead)\b",
}

PLATFORM_TOKENS = {
    "Groww": {"groww"},
    "Zerodha Coin": {"zerodha", "coin"},
    "INDmoney": {"indmoney"},
}
ALL_PLATFORM_TOKENS = {"groww", "zerodha", "coin", "indmoney"}


def _rx_hits(pool: list[dict[str, Any]], key: str) -> list[tuple[dict[str, Any], re.Match]]:
    rx = re.compile(H_PATTERNS[key], re.I)
    out = []
    for r in pool:
        m = rx.search(r.get("text") or "")
        if m:
            out.append((r, m))
    return out


def _switch_hits(drop: list[dict[str, Any]]) -> list[tuple[dict[str, Any], re.Match]]:
    """Switch/leave language, ignoring a platform name when it is the row's own product."""
    rx = re.compile(H_PATTERNS["switch"], re.I)
    out = []
    for r in drop:
        text = r.get("text") or ""
        m = rx.search(text)
        if m:
            out.append((r, m))
            continue
        own = PLATFORM_TOKENS.get(r.get("product"), set())
        for token in ALL_PLATFORM_TOKENS - own:
            m = re.search(rf"\b{token}\b", text, re.I)
            if m:
                out.append((r, m))
                break
    return out


def _quote_score(r: dict[str, Any]) -> int:
    s = 0
    if r.get("author_type") == "first_time_investor":
        s += 4
    if r.get("journey_stage") in STRICT_WINDOW:
        s += 3
    if r.get("event") in APPLICABLE_EVENTS:
        s += 2
    if r.get("product_friction"):
        s += 1
    words = len((r.get("quote") or "").split())
    return s + (2 if 8 <= words <= 25 else 0)


def _snippet(text: str, m: re.Match, max_words: int = 25) -> str:
    """Verbatim window around the match, cut at a sentence or word boundary."""
    start = max(0, len(text[:m.start()].split()) - 8)
    words = text.split()
    end = min(len(words), start + max_words)
    snip = " ".join(words[start:end]).strip(" .,;:-\n")
    bounds = list(re.finditer(r"[.!?]\s", snip))
    if bounds:
        candidate = snip[:bounds[-1].end()].strip()
        if len(candidate.split()) >= 8:
            return candidate
    return snip


def _trim_quote(q: str, max_words: int = 32) -> str:
    """Keep long or mid-sentence stored quotes readable without inventing text."""
    words = q.split()
    cut = " ".join(words[:max_words]) if len(words) > max_words else q
    bounds = list(re.finditer(r"[.!?]\s", cut))
    terminal = cut.rstrip().endswith((".", "!", "?", '"', "”"))
    if bounds and (len(words) > max_words or not terminal):
        candidate = cut[:bounds[-1].end()].strip()
        if len(candidate.split()) >= 8:
            return candidate
    if len(words) > max_words:
        return cut.rstrip(" ,;:-")
    return q


def _pick_quotes(pairs: list[tuple[dict[str, Any], re.Match]],
                 n: int = 2) -> list[dict[str, Any]]:
    """Prefer rows whose stored quote contains the matched phrase; else use a text snippet."""
    def has_match(r: dict[str, Any], m: re.Match) -> bool:
        q = r.get("quote") or ""
        return bool(q) and m.group(0).lower() in q.lower()

    primary = [r for r, m in pairs if has_match(r, m)]
    primary.sort(key=lambda r: (-_quote_score(r), r.get("id", "")))
    rest = [r for r, m in pairs if not has_match(r, m)]
    rest.sort(key=lambda r: (-_quote_score(r), r.get("id", "")))

    picks: list[dict[str, Any]] = []
    for r in primary[:n]:
        picks.append({"text": _trim_quote(r["quote"]), "source": r.get("source"),
                      "product": r.get("product"),
                      "stage": r.get("journey_stage"), "event": r.get("event")})
    if len(picks) < n:
        match_by_id = {r.get("id"): m for r, m in pairs}
        for r in rest:
            if len(picks) >= n:
                break
            picks.append({"text": _snippet(r.get("text") or "", match_by_id[r.get("id")]),
                          "source": r.get("source"), "product": r.get("product"),
                          "stage": r.get("journey_stage"), "event": r.get("event")})
    return picks


def build_hypotheses(rows: list[dict[str, Any]]) -> dict[str, Any]:
    app = applicable(rows)
    drop = [r for r in rows if r.get("event") in APPLICABLE_EVENTS]
    units = [r for r in rows
             if "units_pending_money_debited" in r.get("barrier_tags", [])]
    mandate = [r for r in rows
               if {"kyc_mandate_autopay", "bank_linking_failure"}
               & set(r.get("barrier_tags", []))]
    started = [r for r in app if r.get("event") in ("started", "continued")]
    kept = [r for r in started if r.get("barrier_tags") and r.get("product_friction")]

    retry = _rx_hits(mandate, "retry")
    delay = _rx_hits(mandate, "delay")
    gap = _rx_hits(units, "gap")
    loss = _rx_hits(units, "loss_language")
    support = _rx_hits(drop, "support")
    switch = _switch_hits(drop)
    resolved = _rx_hits(started, "resolved")
    resolved_strict = _rx_hits(started, "resolved_strict")
    fraud = _rx_hits(units, "fraud_guess")

    duration_rx = re.compile(H_PATTERNS["gap"], re.I)
    durations = Counter()
    for r, _ in gap:
        m = duration_rx.search(r["text"])
        if m:
            durations[m.group(0).lower()] += 1

    return {
        "counts": {
            "rows_total": len(rows),
            "mandate": len(mandate), "retry": len(retry), "delay": len(delay),
            "units": len(units), "gap": len(gap), "loss": len(loss),
            "drop": len(drop), "support": len(support), "switch": len(switch),
            "kept": len(kept), "resolved": len(resolved),
            "resolved_strict": len(resolved_strict), "fraud": len(fraud),
        },
        "durations": dict(durations.most_common(6)),
        "quotes": {
            "H1": _pick_quotes(retry + delay),
            "H2": _pick_quotes(gap),
            "H3": _pick_quotes(support) + _pick_quotes(switch),
            "H4": _pick_quotes(resolved_strict),
            "H5": _pick_quotes(fraud),
        },
    }


def render_hypotheses(h: dict[str, Any],
                      heading: str = "## Hypothesis validation (H1–H5)") -> list[str]:
    c = h["counts"]
    q = h["quotes"]
    dur = ", ".join(f"{k} ×{v}" for k, v in h["durations"].items())
    L: list[str] = []

    def quotes(key: str) -> None:
        for item in q.get(key, []):
            L.append(f"> “{item['text']}” — {item['source']} / {item['product']} / "
                     f"{item['stage']}")
        L.append("")

    L.append(heading)
    L.append("")
    L.append(f"Five hypotheses were mined directly from the corpus before user interviews. "
             f"Counts are deterministic regex matches over {c['rows_total']:,} extracted "
             f"rows, so they are floors — people rarely narrate every attempt. Quotes below "
             f"are verbatim.")
    L.append("")

    L.append("### H1 — Does the mandate activate on the first try?")
    L.append("")
    L.append(f"**Corpus answer: no.** Of **{c['mandate']}** mandate/bank-linking rows, "
             f"**{c['retry']}** describe retry or repeat attempts and **{c['delay']}** "
             f"describe activation delays measured in days to months.")
    L.append("")
    quotes("H1")

    L.append("### H2 — First debit → when do units appear?")
    L.append("")
    L.append(f"**Corpus answer: a multi-day status vacuum.** Of **{c['units']}** "
             f"units-pending rows, **{c['gap']}** cite an explicit gap ({dur}). Only "
             f"**{c['loss']}** use fear or loss language; the dominant register is a request "
             f"for status, not panic about losses.")
    L.append("")
    quotes("H2")

    L.append("### H3 — Money is not visible: what happens next?")
    L.append("")
    L.append(f"**Corpus answer: support, then exit.** In the **{c['drop']}**-row drop cohort, "
             f"**{c['support']}** mention support or complaint contact — and the stories are "
             f"failed escalations. **{c['switch']}** explicitly describe switching, migrating "
             f"or uninstalling. Support is the last bridge, not the safety net.")
    L.append("")
    quotes("H3")

    L.append("### H4 — Who or what restored confidence?")
    L.append("")
    L.append(f"**Corpus answer: almost nobody.** Only **{c['kept']}** rows show someone "
             f"continuing to invest despite friction; just **{c['resolved_strict']}** describe "
             f"an issue actually being fixed ({c['resolved']} mention resolution, the rest are "
             f"still asking for it). Most who stay do so through workarounds.")
    L.append("")
    quotes("H4")

    L.append("### H5 — What do they conclude when money is pending?")
    L.append("")
    L.append(f"**Corpus answer: incompetence, not fraud — then migration.** Only "
             f"**{c['fraud']} of {c['units']}** units-pending rows use fraud or loss language. "
             f"The characteristic move is to switch to a platform that shows status, not to "
             f"accuse the current one.")
    L.append("")
    quotes("H5")

    L.append("| # | Hypothesis | What the corpus says | Signal rows |")
    L.append("|---|---|---|---|")
    L.append(f"| H1 | Mandate activates first try | No; retries and multi-day delays are routine "
             f"| {c['retry']} retry / {c['delay']} delay of {c['mandate']} |")
    L.append(f"| H2 | Debit → units gap | Multi-day status vacuum, not fear | "
             f"{c['gap']} timed / {c['loss']} fear of {c['units']} |")
    L.append(f"| H3 | After money is invisible | Support escalation, then switch or uninstall | "
             f"{c['support']} support / {c['switch']} switch of {c['drop']} |")
    L.append(f"| H4 | Who rebuilt trust | Almost nobody; recovery is rare | "
             f"{c['kept']} kept / {c['resolved_strict']} fixed |")
    L.append(f"| H5 | Their guess while pending | Incompetence, not fraud; they migrate | "
             f"{c['fraud']} fraud of {c['units']} |")
    L.append("")
    L.append("*Rows can appear in more than one column; all counts are lower bounds.*")
    L.append("")
    return L


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------

def render_markdown(stats: dict[str, Any], themes: dict[str, Any],
                    quotes: list[dict[str, Any]],
                    hypotheses: dict[str, Any] | None = None) -> str:
    qmap = {q["id"]: q for q in quotes}
    s = stats
    L: list[str] = []
    L.append("# Why first-time investors stop their first SIP")
    L.append("")
    L.append(f"**Evidence base:** {s['rows_total']:,} public items (Google Play & App Store "
             "reviews, YouTube comments, ValuePickr threads), anonymised with a salted hash. "
             f"{s['applicable']:,} describe a personal investing decision; the rest are praise "
             f"or content. Quotes are verbatim ({s['quotes_verbatim']}% substrings verified "
             f"by script).")
    L.append("")
    L.append(f"**Headline:** {themes.get('headline', '')}")
    L.append("")
    L.append("## The funnel in numbers")
    L.append("")
    L.append(f"- raw 18,455 → deduped 18,070 → hard-filtered 8,991 → **SIP-relevant 2,669**")
    L.append(f"- applicable (non-N/A) rows: **{s['applicable']:,}**")
    L.append(f"- stopped / paused / setup_failed (the 'drop' cohort): **{s['stop_total']:,}**")
    st = s["stop_event_counts"]
    L.append(f"  - setup_failed {st.get('setup_failed',0)} · stopped {st.get('stopped',0)} "
             f"· paused {st.get('paused',0)}")
    L.append("")
    L.append("### Friction is concentrated in the app, not just the market")
    L.append("")
    L.append("| product | applicable | friction | share |")
    L.append("|---|---:|---:|---:|")
    for product, v in s["product_friction_by_product"].items():
        L.append(f"| {product} | {v['applicable']} | {v['friction']} | {v['share']}% |")
    L.append("")
    L.append("| source | applicable | friction | share |")
    L.append("|---|---:|---:|---:|")
    for source, v in s["friction_by_source"].items():
        L.append(f"| {source} | {v['applicable']} | {v['friction']} | {v['share']}% |")
    L.append("")
    L.append("## Themes")
    L.append("")
    for t in themes.get("themes", []):
        bars = ", ".join(t.get("barriers", []))
        L.append(f"### {t.get('id','')} — {t.get('title','')}")
        L.append("")
        L.append(f"Barrier tags: `{bars}`")
        L.append("")
        L.append(t.get("summary", ""))
        L.append("")
        L.append(f"**Who:** {t.get('who_it_hits', '')}")
        L.append("")
        L.append(f"**Tension:** {t.get('tension', '')}")
        L.append("")
        L.append(f"**Implication (direction, not advice):** {t.get('implication', '')}")
        qy = [qmap[q] for q in t.get("quote_ids", []) if q in qmap]
        if qy:
            L.append("")
            L.append("Evidence:")
            for q in qy:
                L.append(f"> “{q['text']}” — {q['source']} / {q['product']} / {q['journey_stage']}")
        L.append("")
    if hypotheses is not None:
        L.extend(render_hypotheses(hypotheses))
    L.append("## Corners the data does not cover")
    L.append("")
    for item in themes.get("what_would_change_mind", []):
        L.append(f"- {item}")
    L.append("")
    L.append("## Method & limitations")
    L.append("")
    L.append(f"- Sample is self-reported public feedback; praise and silence over-represent "
             "pleased users.")
    L.append(f"- 1,563 / 2,669 relevant rows were not about a personal SIP decision and are "
             "excluded from the 1,106-row evidence base; totals below include all rows.")
    L.append(f"- `journey_stage=unclear` dominates (1,406); counts per stage are directional only.")
    L.append(f"- Blind evaluator audit (n=48): drop-vs-keep F1 0.957, product_friction "
             f"kappa 0.77, quotes 100% verbatim; event kappa 0.47. The extractor treats "
             f"pre-start questions and friction complaints without an explicit decision as "
             f"N/A, so the 1,106 applicable count is conservative (audit implies ~17% more "
             f"could qualify); drop-cohort counts are unaffected (F1 0.957).")
    L.append(f"- Product friction shares are affected by voice-count asymmetry "
             f"(Groww {s['product_friction_by_product'].get('Groww', {}).get('applicable')}"
             f" vs rivals); cross-product comparisons are directional, not a quality ranking.")
    for item in themes.get("methodology_caveats", []):
        L.append(f"- {item}")
    L.append("")
    L.append("*No fund or stock recommendations are made, and no fear/FOMO/urgency framing is used.*")
    return "\n".join(L) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-llm", action="store_true",
                        help="compute aggregates only; do not call the model")
    parser.add_argument("--force", action="store_true",
                        help="ignored unless --skip-llm is set (cache handles reuse)")
    args = parser.parse_args()

    rows = load_rows()
    stats = build_stats(rows)
    quotes = quote_candidates(rows, per_barrier=4)
    hyp = build_hypotheses(rows)
    log.info("applicable=%d stop=%d strict=%d quotes=%d",
             stats["applicable"], stats["stop_total"],
             stats["strict_total"], len(quotes))

    if args.skip_llm:
        themes = {"headline": "(LLM skipped)", "themes": [],
                  "what_would_change_mind": [],
                  "methodology_caveats": ["LLM synthesis skipped; aggregates only."]}
    else:
        themes = call_synthesis(stats, quotes)

    out_themes = {"stats": stats, "themes": themes, "quotes_sample": quotes[:40]}
    (cfg.OUTPUTS / "themes.json").write_text(
        json.dumps(out_themes, indent=2, ensure_ascii=False), encoding="utf-8")
    (cfg.OUTPUTS / "insights.md").write_text(
        render_markdown(stats, themes, quotes, hyp), encoding="utf-8")

    log_run("synthesize", "all", rows_in=len(rows), rows_out=len(themes.get("themes", [])),
            status="ok", notes=f"headline={themes.get('headline', '')[:60]}")
    print(json.dumps(stats, indent=2)[:1500])
    print("\nWrote outputs/themes.json and outputs/insights.md")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log_failure("synthesize", "all", exc)
        raise
