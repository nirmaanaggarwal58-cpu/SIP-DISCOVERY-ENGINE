# PROGRESS

Last updated: 2026-11-04

## Goal
Discover why first-time Indian MF investors stop their first SIP within 12 months.
Constraints for any later solution: **no fund/stock recommendations**, **no fear/FOMO/urgency nudges**.

## Status

| Stage | File | State |
|---|---|---|
| Scaffold, config, run log, cache | `config.py`, `src/logging_utils.py`, `src/cache.py` | done |
| Collect (5 sources) | `src/collect.py` | done, 18,455 raw rows |
| Clean + dedupe + PII + LLM tags | `src/clean.py` | **done**, 2,669 relevant rows |
| LLM wrapper (Gemini only) | `src/llm.py` | done, live-tested |
| Extract evidence (event/quote/reason/barriers) | `src/extract.py` | **done**, 2026-11-04, `gemini-3.1-flash-lite-preview` |
| Evaluate vs hand labels | `src/evaluate.py` | **done**, 2026-11-05, n=48 blind |
| Synthesize themes / insights | `src/synthesize.py` | **done**, 2026-11-05 |

## Data on disk

```
data/raw/playstore.jsonl    10,699
data/raw/appstore.jsonl      1,230
data/raw/youtube.jsonl       6,506
data/raw/forums.jsonl           20
data/raw/reddit.jsonl       (absent - blocked)
data/clean/clean.jsonl       2,669   <- sip_relevant only
data/labeled/llm_tags.jsonl  8,991   <- full tag checkpoint (reusable)
data/labeled/extracted.jsonl 2,669   <- event/quote/reason/barrier_tags
data/labeled/llm_extract.jsonl 2669  <- extraction checkpoint (reusable)
```

`outputs/run_log.json` = 5 collect + 3 clean + 1 extract rows.

## Extraction results (2026-11-04)

`gemini-3.1-flash-lite-preview`, 134 batches, one 504 retry, 99.5% of quotes
verbatim, 4.9% legitimate `other` usage.

- not_applicable: 1,563 (58.6%) — praise / AMC questions / market aphorisms. OK.
- considering 406 · setup_failed 279 · stopped 182 · continued 172 · started 45 · paused 22
- product_friction: 513 rows (513/1,106 applicable = 46%)
- top barrier tags: app_friction_bug 218 · kyc_mandate_autopay 194 ·
  knowledge_gap 122 · units_pending_money_debited 77 · fund_choice_confusion 71 ·
  support_slow 69 · bank_linking_failure 50
- stopped/paused/setup_failed = 483 rows; their top tags: kyc_mandate_autopay 169,
  app_friction_bug 168, support_slow 63, units_pending_money_debited 53,
  bank_linking_failure 47
- **Strict first-time 0–12m (163 rows): 34 started, 19 continued, 23 considering,
  19 stopped, 11 setup_failed, 1 paused; 56 N/A; 37/163 flagged product_friction.
  Top tags: units_pending_money_debited 15, kyc_mandate_autopay 15,
  app_friction_bug 10, negative_returns_fear 7.**
  The strict-set stop mechanisms are *delivery failures* (units not allotted,
  mandate not activating) more than market fear.

## Eval (2026-11-05, n=48, blind hand labels in `eval/hand_labels.json`)

- drop-vs-keep (stopped/paused/setup_failed vs rest): **P 0.92 / R 1.00 / F1 0.957**
- product_friction: accuracy 0.896, kappa 0.772 · quotes verbatim 20/20
- event: accuracy 0.604, kappa 0.471 · barrier tags micro-F1 0.528 (recall 0.40)
- 23 disagreements reviewed (`eval/disagreements.json`): dominant pattern is the
  extractor marking pre-start questions and friction complaints as N/A — a
  prompt-definition artefact, not misreading. Drop cohort (the decision that
  matters) is essentially unaffected.

## Clean funnel (production run, 2026-11-04)

| Step | Rows | Dropped |
|---|---|---|
| raw | 18,455 | — |
| deduped | 18,070 | exact 342, near-dup 43 |
| filtered | 8,991 | too_few_words 5,330; out_of_range 3,696; spam 28; non_latin 25 |
| relevant (`sip_relevant`) | **2,669 (14.5%)** | — |

Relevant by source: youtube 1,470 · playstore 1,026 · appstore 170 · forums 3.
By journey stage: pre_start 863 · month_0_3 174 · month_3_12 49 · 12_plus 177 ·
unclear 1,406. By author: first_time_investor 914 · experienced 393 ·
advisor_influencer 10 · unclear 1,352. Language: en 1,950 · hinglish 717 · other 2.
By product: Groww 1,739 · Zerodha Coin 565 · INDmoney 365.

Only **163 rows are `first_time_investor` AND within 0–12 months** — that is the
core evidence set for the stop-within-12-months question. Plan for it being
small: label themes on the wider 2,669, but quote only what the strict slice
supports.

## Decisions locked

- **Target app:** Groww. Competitors: Zerodha Coin (`com.zerodha.coin`), INDmoney (`in.indwealth`).
- **LLM:** Gemini only (`GEMINI_API_KEY`), default `gemini-3.1-flash-lite-preview`.
  Free-tier quota is *per model per day*: `gemini-3.5-flash-lite` = 500/day
  (exhausted today by the clean run), `gemini-3.5-flash` = 20/day,
  `gemini-3.1-flash-lite-preview` absorbed the extract run.
  `gemini-1.5-flash` is retired (HTTP 404); `gemini-2.0-flash` retired too.
  No Claude/Anthropic adapter exists — a prompt naming Claude is a slip, use Gemini.
- **Extraction vs labeling:** extraction is the primary stage. Theme labels are
  derived (groupby) from extracted fields, so no second LLM pass unless a wall
  case appears.
- **Reddit:** blocked by API policy. Logged as
  `reddit: blocked - API policy restriction, documented limitation`.
  No workaround exists in the code and none should be added.
- **Anonymity:** `anon_id = sha256(ANON_SALT:username)[:12]`. `ANON_SALT` is now
  set in `.env`, so all hashes come from the same salt (full re-collect done).
- **Topic tags:** the v1 rule-based `topic` field was superseded by LLM fields
  `sip_relevant`, `journey_stage`, `author_type`, `language`.
- **Caching:** sha256(prompt + payload + model) on disk. Reruns are free.
- **Model pinning:** one model per labeling run; never mix models mid-stage.

## Next step (exact)

Extraction, synthesis and evaluation are done — do not rerun them unless the
prompt/barrier list changes (that invalidates the LLM cache and re-bills quota).

```powershell
cd "C:\Users\Nirmaan aggarwal\discovery-engine"
.\.venv\Scripts\Activate.ps1
```

1. `app/explorer.py`: Streamlit explorer over `data/labeled/extracted.jsonl` —
   filter by product / journey_stage / barrier_tags / event; show verbatim
   quotes with source. Read-only, no LLM calls.
2. `outputs/evidence_log.md`: auditable chain (raw → funnel → extraction →
   eval metrics → themes) generated from `outputs/run_log.json` +
   `eval/metrics.json`.

## Known issues / gotchas

- **Quota is the bottleneck, and it is per model per day.** Use `gemini-3.1-flash-lite-preview`
  for large batches; treat `gemini-3.5-flash` (20/day) as reserved for final-synthesis only.
  A 429 on one model does not mean the others are exhausted; probe before assuming failure.
- **PowerShell mangles inline Python quotes** and mangles UTF-8 output. Write a
  temp `.py` file and set `$env:PYTHONIOENCODING="utf-8"`.
- **Only 163 rows are first-time-investor + 0–12 months.** The theme layer can
  label all 2,669, but every claim in the final write-up must be traceable to
  that strict slice or be labelled as directional.
- **50%+ of relevant rows have `journey_stage=unclear`** (1,406 / 2,669). Do not
  guess stages in synthesis; report the unclear share honestly.
- **Forums are thin:** 3 relevant rows after the 2024+ window. Widen
  `DATE_FROM` for forums only if forum evidence becomes load-bearing.
- **Apple RSS is inconsistent:** 300 vs 500 reviews/app across runs.
- **YouTube is slow:** ~37s/video at 500 comments; 23/35 candidates used.

## Keys in `.env`

`GEMINI_API_KEY` set · `ANON_SALT` set · `YOUTUBE_API_KEY` absent (yt-dlp fallback) ·
`REDDIT_*` absent and not needed. No Anthropic key — Gemini is the only backend.

## Resume prompt for a fresh session

> Working dir `C:\Users\Nirmaan aggarwal\discovery-engine`. Read `PROGRESS.md`,
> `README.md`, `src/clean.py`, and `outputs/run_log.json`. Continue from the
> "Next step" section. Don't rebuild finished stages.
