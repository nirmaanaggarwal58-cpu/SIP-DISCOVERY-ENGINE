# Discovery Engine

A small, auditable pipeline that **discovers** why first-time mutual fund investors
in India stop their SIP within 12 months — using only public feedback.

> Business goal: increase the % of first-time MF investors who still have an active
> SIP 12 months after starting their first one.
>
> This repo covers **discovery only**. Solutions must later respect two hard
> constraints: **no fund/stock recommendations** and **no fear / FOMO / urgency nudges**.

---

## Principles

| Rule | How it is enforced |
|---|---|
| Public data only | Collectors read public pages/APIs; each source has an `enabled` flag in `config.py` |
| Respect robots/ToS | Check `PRODUCT_SITE` + source robots.txt before enabling a collector; `SOURCES[*].enabled` gates it |
| Rate limits | `REQUEST_DELAY_SECONDS`, `MAX_RETRIES`, single-threaded collectors |
| Anonymous | `config.anon_id()` — salted SHA-256, truncated to 12 chars (`user_3f9a1c8b2d4e`) |
| No fabrication | Empty/failed sources are logged and skipped, never filled in |
| Traceable | Every stage writes a row to `outputs/run_log.json` |
| Cheap reruns | LLM calls cached on disk by `sha256(prompt + payload + model)` |

---

## Setup (Windows PowerShell)

```powershell
cd discovery-engine
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt

copy .env.example .env
# then edit .env: GEMINI_API_KEY, PRODUCT_NAME, ANON_SALT
```

> The venv was built with the only interpreter available on this machine (3.12).
> The code itself is 3.11-compatible (no 3.12-only syntax).

---

## Folder layout

```
discovery-engine/
├── config.py            # product, keywords, date range, sources, LLM + privacy settings
├── requirements.txt
├── .env.example
├── data/
│   ├── raw/             # untouched collected JSON/JSONL, one file per source
│   ├── clean/           # normalized, deduped, anonymized text
│   └── labeled/         # LLM-labeled rows (theme, stage, sentiment, evidence quote)
├── outputs/             # run_log.json, sources_status.json, final insights, charts
├── src/                 # pipeline stages (see run order)
├── eval/                # hand-labeled sample + agreement metrics
└── app/                 # Streamlit explorer for the evidence base
```

---

## Run order

Run **from the project root** so `import config` / `from src import ...` resolve.
Each stage is idempotent and appends its own row to `outputs/run_log.json`.

| # | Stage | Command | Writes |
|---|---|---|---|
| 0 | Preflight (key, dirs, date range) | `python -m src.preflight` | run log row |
| 1 | Collect per source | `python -m src.collect --source all` | `data/raw/<source>.jsonl` |
| | | `python -m src.collect --source playstore` | |
| | | `python -m src.collect --source appstore` | |
| | | `python -m src.collect --source reddit` | |
| | | `python -m src.collect --source youtube` | |
| | | `python -m src.collect --source forums` | |
| | | `python -m src.collect --dry-run` | nothing (shows missing keys) |
| 2 | Clean + dedupe + PII + LLM relevance tag | `python -m src.clean` | `data/clean/clean.jsonl`, `outputs/funnel.png` |
| 3 | Extract evidence (LLM) | `python -m src.extract` | `data/labeled/extracted.jsonl` |
| 3a | Derive themes from extraction | (groupby) | `outputs/themes.json` |
| 4 | Evaluate labels vs. hand sample | `python -m src.evaluate` | `eval/metrics.json` |
| 5 | Synthesize themes + jobs + tensions | `python -m src.synthesize` | `outputs/insights.md`, `outputs/themes.json` |
| 6 | Build evidence log for the case study | `python -m src.evidence_log` | `outputs/evidence_log.md` |
| 7 | Explore | `streamlit run app/explorer.py` | — |

Stage 2 keeps only rows the LLM marked `sip_relevant`, so the separate
`filter_relevant` step from the original plan is folded into it (one prompt
instead of two passes over the same rows, and the funnel is logged in one place:
raw → deduped → filtered → relevant).

Stages 1–7 are built one at a time; the shared plumbing (config, run log, cache),
stage 1 (collect) and stage 2 (clean) are in place.

---

## Evidence Log contract

`outputs/run_log.json` is a JSON array. Required keys per row:

```json
{
  "stage": "collect",
  "source": "playstore",
  "rows_in": 0,
  "rows_out": 1287,
  "timestamp": "2026-11-03T09:41:12Z",
  "status": "ok",
  "notes": "2 pages, 2000 reviews requested"
}
```

`status` is `ok` | `failed` | `skipped`. Failures carry `error` instead of `notes`,
so a missing source is visible in the case study rather than silently absent.

Write a row from any script:

```python
from src.logging_utils import log_run, log_failure

try:
    items = collect_something()
    log_run("collect", "reddit", rows_in=0, rows_out=len(items))
except Exception as exc:
    log_failure("collect", "reddit", exc)   # logged, never raised
    continue_with_next_source()
```

---

## LLM usage

**Google Gemini only** (`google-generativeai`, `GEMINI_API_KEY`), `temperature=0`
for stable labels. Default model `gemini-3.5-flash-lite`; override with
`GEMINI_MODEL` in `.env`.

All calls go through `src/llm.py`, which caches by
`sha256(prompt + payload + model)` so a rerun costs nothing:

```python
from src.llm import call_json
result = call_json(PROMPT, {"text": item["text"]})   # cached automatically
```

> There is deliberately no Claude/Anthropic adapter — this project has no
> `ANTHROPIC_API_KEY`, and any request naming Claude is treated as a slip and
> served by Gemini.
>
> The brief specified `gemini-1.5-flash`. That model was retired by the API
> (HTTP 404, Nov 2026). The free tier caps requests *per model per day*, and
> `gemini-3.5-flash-lite` hit its 500/day ceiling after one full run, so the
> default for batch tagging/extraction is `gemini-3.1-flash-lite-preview` —
> same lite tier, separate bucket. `gemini-3.5-flash` (20/day) remains
> reserved for small high-value calls such as final synthesis.
>
> `LLM_MAX_TOKENS=8192` because Gemini's *thinking* tokens count against the
> output budget — a 4000-token cap truncated the JSON mid-string.

---

## Source status

| Source | Status | Note |
|---|---|---|
| Google Play | collected | Groww + Zerodha Coin + INDmoney, newest + 1-3★ buckets |
| Apple App Store | collected | public iTunes RSS, `country=in` |
| Reddit | **blocked** | API policy restriction — documented limitation, no workaround attempted |
| YouTube | collected | yt-dlp fallback, 12 queries + 4 personal-finance channels |
| Forums | collected | ValuePickr via Discourse; TradingQ&A robots-disallowed; Quora ToS-skipped |

---

## Compliance notes for the writeup

- Quote **short excerpts**, never full posts; link the permalink instead.
- Report counts and themes, not identifiable individuals.
- `data/raw/` may contain unhashed scraped text — it stays local and is gitignored;
  anonymization happens in the `clean` stage and everything downstream only uses
  `anon_author` fields.
