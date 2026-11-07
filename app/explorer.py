"""
Streamlit app - two tabs.

Tab 1 "Explorer": read-only filters over data/labeled/extracted.jsonl.
Tab 2 "Ask the Data": grounded Q&A over the corpus.

    .\\.venv\\Scripts\\python.exe -m streamlit run app/explorer.py

Ask-the-Data design rules:
  * context = outputs/insights.md digest + 50 top quote records
    (strict slice first, then most-tagged applicable rows; deterministic)
  * one Gemini call per question via src.llm.call_json (cached, throttled)
  * answers must cite 2-3 quote ids from the context; each cited quote is
    re-verified as a verbatim substring of the source row
  * any failure of grounding/coverage -> "Not enough evidence..." message,
    never a free-generation fallback
  * hard limit: 10 questions per browser session
"""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from pathlib import Path

import pandas as pd
import streamlit as st

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config as cfg
from src.llm import call_json

st.set_page_config(page_title="SIP Discovery Explorer", layout="wide")

DATA = Path("data/labeled/extracted.jsonl")
INSIGHTS = Path("outputs/insights.md")

JOURNEY_STAGES = ["pre_start", "month_0_3", "month_3_12", "12_plus", "unclear"]
AUTHOR_TYPES = ["first_time_investor", "experienced", "advisor_influencer", "unclear"]
EVENTS = ["started", "paused", "stopped", "continued", "considering",
          "setup_failed", "not_applicable"]
DROP_EVENTS = {"stopped", "paused", "setup_failed"}
STRICT_WINDOW = ("month_0_3", "month_3_12")
ASK_LIMIT = 10
ASK_MODEL = "gemini-3.1-flash-lite-preview"   # gemini-1.5-flash retired by API

FALLBACK = "Not enough evidence in the corpus to answer this reliably"
BANNER = "Based on public feedback analysis only. Not investment advice."

ASK_PROMPT = f"""You answer questions about a corpus of public feedback from Indian
mutual-fund app users (app reviews, YouTube comments, one forum thread), collected to
understand why first-time investors stop their first SIP within 12 months.

You receive: (a) a digest of computed statistics, (b) up to 50 verbatim quote records
with ids.

HARD RULES
1. Use ONLY the provided context. Never add facts, numbers or quotes from memory.
2. Cite 2-3 quotes by their id in quote_ids. The quote text itself must appear
   verbatim in those records - do not edit or stitch quotes.
3. If the context does not contain enough relevant evidence, set answerable=false
   and leave answer empty. Do not guess.
4. answerable=false is REQUIRED for: investment advice, fund/stock recommendations,
   questions about the future, or anything the quotes do not cover.
5. Answer in <=180 words, plain and direct. Describe patterns in the feedback.
   No fear/FOMO/urgency language, no advice, no company bashing.
6. confidence: "high" only when multiple independent quotes support the answer.

Return ONLY this JSON:
{{"answerable": true, "answer": "...", "quote_ids": ["id1", "id2"], "confidence": "high"}}"""


@st.cache_data(show_spinner="loading extracted.jsonl ...")
def load_rows() -> list[dict]:
    return [json.loads(line) for line in DATA.open(encoding="utf-8")]


# ==========================================================================
# Tab 1 - Explorer
# ==========================================================================

def multiselect(label: str, values: list[str]) -> list[str]:
    picked = st.sidebar.multiselect(label, values)
    return picked or values


def render_explorer(rows: list[dict]) -> None:
    st.sidebar.header("Filters")
    products = multiselect("Product", sorted({r.get("product") or "Unknown" for r in rows}))
    sources = multiselect("Source", sorted({r.get("source") or "?" for r in rows}))
    stages = multiselect("Journey stage", JOURNEY_STAGES)
    authors = multiselect("Author type", AUTHOR_TYPES)
    events = multiselect("Event", EVENTS)
    tags = st.sidebar.multiselect(
        "Barrier tags (any of)",
        sorted({t for r in rows for t in r.get("barrier_tags", [])}))
    query = st.sidebar.text_input("Text contains")
    applicable_only = st.sidebar.checkbox("Applicable only (hide N/A)", value=True)
    friction_only = st.sidebar.checkbox("Product friction only", value=False)
    strict_only = st.sidebar.checkbox(
        "Strict slice (first-time AND 0-12m)", value=False,
        help="author_type=first_time_investor AND journey_stage in 0-12m")

    def keep(r: dict) -> bool:
        if (r.get("product") or "Unknown") not in products:
            return False
        if (r.get("source") or "?") not in sources:
            return False
        if (r.get("journey_stage") or "unclear") not in stages:
            return False
        if (r.get("author_type") or "unclear") not in authors:
            return False
        if (r.get("event") or "not_applicable") not in events:
            return False
        if tags and not (set(tags) & set(r.get("barrier_tags", []))):
            return False
        if applicable_only and r.get("event") == "not_applicable":
            return False
        if friction_only and not r.get("product_friction"):
            return False
        if strict_only and not (r.get("author_type") == "first_time_investor"
                                and r.get("journey_stage") in STRICT_WINDOW):
            return False
        if query and query.lower() not in r.get("text", "").lower():
            return False
        return True

    view = sorted([r for r in rows if keep(r)],
                  key=lambda r: r.get("date") or "", reverse=True)

    applicable = [r for r in view if r.get("event") != "not_applicable"]
    drop = [r for r in applicable if r.get("event") in DROP_EVENTS]
    friction = [r for r in applicable if r.get("product_friction")]
    strict = [r for r in view if r.get("author_type") == "first_time_investor"
              and r.get("journey_stage") in STRICT_WINDOW]

    st.subheader("Evidence explorer")
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Rows shown", f"{len(view):,}")
    k2.metric("Applicable", f"{len(applicable):,}")
    k3.metric("Drop cohort", f"{len(drop):,}",
              f"{100 * len(drop) / len(applicable):.0f}%" if applicable else None)
    k4.metric("Product friction", f"{len(friction):,}",
              f"{100 * len(friction) / len(applicable):.0f}%" if applicable else None)
    st.caption(f"Strict slice in view: {len(strict)} rows")

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Events")
        if applicable:
            st.bar_chart(pd.Series(Counter(r["event"] for r in applicable)))
    with c2:
        st.subheader("Barrier tags (top 12)")
        tag_counts = Counter(t for r in applicable for t in r.get("barrier_tags", []))
        if tag_counts:
            st.bar_chart(pd.Series(dict(tag_counts.most_common(12))))

    st.dataframe([{
        "date": r.get("date"), "product": r.get("product"), "source": r.get("source"),
        "event": r.get("event"), "stage": r.get("journey_stage"),
        "friction": r.get("product_friction"),
        "tags": ", ".join(r.get("barrier_tags", [])),
        "quote": r.get("quote"), "text": (r.get("text") or "")[:160],
    } for r in view], width="stretch", height=400)

    for r in view[:60]:
        head = f"{r.get('date') or 'undated'} · {r.get('product')} · {r.get('source')} · {r.get('event')}"
        with st.expander(head):
            if r.get("quote"):
                st.markdown(f"> **“{r['quote']}”**")
            if r.get("reason"):
                st.markdown(f"Stated reason: {r['reason']}")
            st.caption(f"tags: {', '.join(r.get('barrier_tags', [])) or '—'} · "
                       f"friction: {r.get('product_friction')} · stage: {r.get('journey_stage')}")
            st.text(r.get("text"))

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(view[0].keys()) if view else ["id"],
                            extrasaction="ignore")
    writer.writeheader()
    for r in view:
        row = dict(r)
        row["barrier_tags"] = ";".join(r.get("barrier_tags", []))
        writer.writerow(row)
    st.download_button("Download filtered rows (CSV)", buf.getvalue(),
                       "sip_evidence_filtered.csv", "text/csv")


# ==========================================================================
# Tab 2 - Ask the Data
# ==========================================================================

def _quote_rows(rows: list[dict], k: int = 50) -> list[dict]:
    """Deterministic context sample: strict slice first, then most-tagged rows."""
    def base(r):
        return (r.get("event") != "not_applicable" and r.get("quote")
                and len(r.get("barrier_tags", [])) > 0)

    def score(r):
        return (-len(r.get("barrier_tags", [])), r["id"])

    picked: list[dict] = []
    per_tag: Counter = Counter()

    for pool in (
        [r for r in rows if base(r) and r.get("author_type") == "first_time_investor"
         and r.get("journey_stage") in STRICT_WINDOW],
        [r for r in rows if base(r)],
    ):
        for r in sorted(pool, key=score):
            if len(picked) >= k:
                return picked
            if any(per_tag[t] >= 4 for t in r.get("barrier_tags", [])):
                continue
            picked.append(r)
            for t in r.get("barrier_tags", []):
                per_tag[t] += 1
    return picked


def build_context(rows: list[dict]) -> dict:
    digest = INSIGHTS.read_text(encoding="utf-8")[:6000] if INSIGHTS.exists() else ""
    quotes = [{
        "id": r["id"], "quote": r["quote"], "reason": r.get("reason", ""),
        "event": r["event"], "tags": r.get("barrier_tags", []),
        "source": r.get("source"), "product": r.get("product"),
        "journey_stage": r.get("journey_stage"), "author_type": r.get("author_type"),
    } for r in _quote_rows(rows)]
    return {"insights_digest": digest, "quotes": quotes}


def answer_question(question: str, rows: list[dict]) -> dict:
    """Returns {ok, answer, evidence, confidence}. Never raises on model issues."""
    context = build_context(rows)
    try:
        result = call_json(ASK_PROMPT, {"question": question, **context},
                           model=ASK_MODEL)
    except Exception:
        return {"ok": False, "answer": FALLBACK, "evidence": [], "confidence": ""}

    by_id = {q["id"]: q for q in context["quotes"]}
    evidence = []
    for qid in (result.get("quote_ids") or [])[:3]:
        rec = by_id.get(qid)
        src = rows_by_id(rows).get(qid)
        if rec and src and rec["quote"].lower() in src["text"].lower():
            evidence.append(rec)
    answerable = bool(result.get("answerable")) and result.get("confidence") != "low"
    if not answerable or len(evidence) < 2 or not (result.get("answer") or "").strip():
        return {"ok": False, "answer": FALLBACK, "evidence": [],
                "confidence": result.get("confidence", "")}
    return {"ok": True, "answer": result["answer"], "evidence": evidence,
            "confidence": result.get("confidence", "")}


@st.cache_data(show_spinner=False)
def rows_by_id_cached(rows: tuple) -> dict:
    return {r["id"]: r for r in rows}


def rows_by_id(rows: list[dict]) -> dict:
    return rows_by_id_cached(tuple(rows))


def render_ask(rows: list[dict]) -> None:
    st.subheader("Ask the Data")
    st.error(BANNER)

    used = st.session_state.get("ask_count", 0)
    st.caption(f"Questions used: {used}/{ASK_LIMIT} · grounded in insights.md + "
               f"50 top quotes · every quote re-verified verbatim · "
               f"model: {ASK_MODEL} (1.5-flash is retired)")

    question = st.text_input("Your question",
                             placeholder="e.g. why do first-time investors stop their SIP?")
    ask = st.button("Ask", disabled=used >= ASK_LIMIT, type="primary")

    if used >= ASK_LIMIT:
        st.warning(f"Session limit reached ({ASK_LIMIT} questions). Reload the page for a new session.")

    if ask and question.strip():
        st.session_state["ask_count"] = used + 1
        with st.spinner("Searching the corpus ..."):
            result = answer_question(question.strip(), rows)

        if not result["ok"]:
            st.warning(FALLBACK)
        else:
            st.markdown(result["answer"])
            st.caption(f"confidence: {result['confidence']}")
            st.markdown("**Evidence**")
            for ev in result["evidence"]:
                st.markdown(
                    f"> “{ev['quote']}”\n>\n> — *{ev.get('source')} · {ev.get('product')} · "
                    f"{ev.get('journey_stage')} · tags: {', '.join(ev.get('tags', []))}*")

    st.divider()
    st.caption("Answers come only from this project's collected corpus. "
               "No investment advice, no fund recommendations.")


def main() -> None:
    rows = load_rows()
    tab1, tab2 = st.tabs(["Explorer", "Ask the Data"])
    with tab1:
        render_explorer(rows)
    with tab2:
        render_ask(rows)


if __name__ == "__main__":
    main()
