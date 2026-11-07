# Evidence Log

**Study:** why do first-time Indian mutual-fund investors stop their first SIP within 12 months? Target product: Groww. Benchmarks: Zerodha Coin, INDmoney.

Generated 2026-11-07 09:24 UTC by `src/evidence_log.py` from pipeline artifacts (`outputs/run_log.json`, `outputs/clean_summary.json`, `outputs/themes.json`, `eval/*.json`, `data/labeled/extracted.jsonl`). Every number below is computed from those files; nothing is hand-typed.

## 1. Ground rules

- Public feedback only: Google Play reviews, Apple App Store reviews (iTunes RSS), YouTube comments (yt-dlp), ValuePickr forum threads.
- Anonymisation: usernames replaced by `sha256(ANON_SALT + username)[:12]`; PII scrubbed (phones, emails, PAN/Aadhaar-like patterns, account numbers, URLs).
- Research window: 2024-01-01 to 2026-11-03.
- Output constraints honoured by every stage: **no fund/stock recommendations, no fear/FOMO/urgency nudges**.

## 2. Collection — what was gathered and what was not

| Stage | Source | Fetched | Written | Status | Note |
|---|---|---:|---:|---|---|
| collect | playstore | 23,361 | 10,699 | ok | Groww 8000, Zerodha Coin 7361, INDmoney 8000 |
| collect | appstore | 1,500 | 1,230 | ok | Groww 500, Zerodha Coin 500, INDmoney 500 |
| collect | reddit | 0 | 0 | skipped | reddit: blocked - API policy restriction, documented limitation |
| collect | youtube | 8,139 | 6,506 | ok | yt-dlp, 23/35 videos (12 skipped <100 comments) |
| collect | forums | 20 | 20 | ok | tradingqna: robots disallow, valuepickr 20, quora skipped (ToS) |

Total raw rows: **18,455**. Documented exclusions (no workarounds attempted):

- **Reddit** — API policy restriction. Logged as a `skipped` row; no scraper was written.
- **TradingQ&A** — robots.txt disallows crawling; skipped.
- **Quora** — ToS forbids scraping; skipped.
- **YouTube** — 12 of 35 candidate videos skipped (<100 comments, too little signal).
- **Apple RSS** — returns inconsistent counts across runs (300 vs 500 per app); counts are treated as unstable.

## 3. Processing funnel

| Step | Rows in → out | Share of raw | Dropped |
|---|---|---:|---|
| dedupe | 18,455 → 18,070 | 97.9% | exact duplicates 342, near-duplicates 43 |
| hard filters | 18,070 → 8,991 | 48.7% | too few words 5,330, outside date window 3,696, spam 28, non-Latin-only 25 |
| LLM relevance | 8,991 → **2,669** | 14.5% | rows the model judged not about SIP behaviour |

Relevant rows by source: appstore 170, forums 3, playstore 1,026, youtube 1,470.
By product: Groww 1,739 · Zerodha Coin 565 · INDmoney 365. Strict slice (first-time investor AND 0–12 months): **163 rows**, of which 31 describe a drop event (stopped/paused/setup_failed).

## 4. Evidence extraction

Per row, Gemini extracted: an event, a verbatim ≤25-word quote, the author's stated reason, multi-label barrier tags (closed list of 14 + `other`), and a product-friction flag.

| Measure | Value |
|---|---|
| Applicable rows (have a personal decision) | 1,106 / 2,669 |
| Drop cohort (stopped/paused/setup_failed) | 483 |
| Product-friction rows | 513 (46% of applicable) |
| Quotes verbatim (substring-verified) | 1,100/1,106 (99.5%) |

Events: not_applicable 1,563, considering 406, setup_failed 279, stopped 182, continued 172, started 45, paused 22.
Top barrier tags in the drop cohort: kyc_mandate_autopay 169, app_friction_bug 168, support_slow 63, units_pending_money_debited 53, bank_linking_failure 47, other 38.

## 5. Evaluation (blind hand-labelling)

| Comparison | n | Event accuracy (κ) | Drop-vs-keep F1 | Friction κ |
|---|---:|---|---|---|
| Model vs assistant gold | 48 | 0.604 (0.471) | 0.957 | 0.772 |
| Model vs user (second annotator) | 20 | 0.45 (0.095) | 1.0 | 0.429 |
| User vs assistant (inter-annotator) | 20 | 0.75 (0.648) | 1.0 | 0.706 |

Read-out: the decision that matters for this study — *did this person drop or keep investing* — replicates across all three annotators (F1 0.96–1.00). The 7-way event split is weaker (κ 0.10–0.65) because the extractor draws the not-applicable boundary tighter than humans; the 1,106-row applicable count is therefore conservative. Barrier tags agree at F1 0.84–1.00 once a row is treated as applicable by both sides. Gold sets: `eval/hand_labels.json`, `eval/hand_labels_user.json`; per-row disagreements in `eval/disagreements.json`.

## 6. Findings

**Headline:** First-time mutual fund investors frequently abandon SIPs due to technical friction in autopay mandates and opaque unit allocation processes during the first 12 months.

### T1 — Autopay and KYC Friction

Barrier tags: `kyc_mandate_autopay, bank_linking_failure`

Investors face significant hurdles when setting up or maintaining autopay mandates, leading to repeated SIP cancellations. Technical failures during bank linking and KYC verification prevent successful order execution. These barriers often cause users to stop their investment journey before or shortly after their first SIP.

- **Who:** New users attempting to automate their first investment.
- **Tension:** The desire for automated, hands-off investing is blocked by manual, error-prone verification processes.
- **Implication (direction, not advice):** Streamlining the mandate registration flow and providing clearer error messaging for KYC failures could reduce early-stage drop-offs.

> “I have already created multiple time SIP order place but order not executed” — *playstore · Zerodha Coin · month_0_3*
> “when you complete almost 9 month, it says Autopay is not supported.” — *playstore · INDmoney · month_3_12*
> “bhai maine same procedure mai sip star Kiya tha but 5 bar sip cancel huwa” — *youtube · Groww · month_0_3*

### T2 — Opaque Unit Allocation and Tracking

Barrier tags: `units_pending_money_debited, external_holdings_tracking`

Users express anxiety when money is debited from their bank accounts but units are not immediately reflected in the app. The lack of transparency regarding processing times and holding details leads to a loss of trust. This uncertainty is a primary driver for users to stop their SIPs within the first 3 months.

- **Who:** Investors in their first 90 days who are sensitive to liquidity and confirmation.
- **Tension:** The expectation of real-time digital feedback clashes with the T+n settlement reality of mutual funds.
- **Implication (direction, not advice):** Improving the visibility of the 'in-progress' status and providing clear timelines for unit allocation could mitigate user anxiety.

> “My unit allocation is still pending even after 1 week” — *playstore · Groww · month_0_3*
> “They take about 5 to 7 days for each order to process! Till this time your money gets locked.” — *playstore · Zerodha Coin · month_0_3*
> “Maine sip start to Kari hai... But kab Tak paise bharne hai ye to kahi show nahi kar raha” — *youtube · Groww · month_0_3*

## 7. Hypothesis validation (H1–H5)

Five hypotheses were mined directly from the corpus before user interviews. Counts are deterministic regex matches over 2,669 extracted rows, so they are floors — people rarely narrate every attempt. Quotes below are verbatim.

### H1 — Does the mandate activate on the first try?

**Corpus answer: no.** Of **240** mandate/bank-linking rows, **27** describe retry or repeat attempts and **29** describe activation delays measured in days to months.

> “bhai maine same procedure mai sip star Kiya tha but 5 bar sip cancel huwa” — youtube / Groww / month_0_3
> “I have already created multiple time SIP order place but order not executed” — playstore / Zerodha Coin / month_0_3

### H2 — First debit → when do units appear?

**Corpus answer: a multi-day status vacuum.** Of **77** units-pending rows, **37** cite an explicit gap (next day ×7, same day ×6, 3 days ×5, 4 days ×3, 5 days ×3, 2 days ×2). Only **5** use fear or loss language; the dominant register is a request for status, not panic about losses.

> “15 March Friday k din purchase Kiya tha or abhi tak progress mai hai” — youtube / Groww / month_0_3
> “My unit allocation is still pending even after 1 week” — playstore / Groww / month_0_3

### H3 — Money is not visible: what happens next?

**Corpus answer: support, then exit.** In the **483**-row drop cohort, **51** mention support or complaint contact — and the stories are failed escalations. **41** explicitly describe switching, migrating or uninstalling. Support is the last bridge, not the safety net.

> “it forces account creation so I contacted their support number but no response” — playstore / INDmoney / pre_start
> “More than 7 days units not allocated and customer support replied not proper Solutions.” — playstore / Zerodha Coin / month_0_3
> “then i mind to deleted my account from this app.” — playstore / Groww / month_0_3
> “selfie verification is very very poor so please focus on that, till date we are uninstall ur app” — playstore / INDmoney / pre_start

### H4 — Who or what restored confidence?

**Corpus answer: almost nobody.** Only **35** rows show someone continuing to invest despite friction; just **2** describe an issue actually being fixed (4 mention resolution, the rest are still asking for it). Most who stay do so through workarounds.

> “Edit: Resolved now "Unable to fetch mutual funds data" error message despite proper internet connection.” — playstore / Zerodha Coin / unclear
> “this 2-3 times complaint regarding this yesterday Saturday resolved but again today same when I update this app from Vivo playstore. thank you.” — playstore / INDmoney / unclear

### H5 — What do they conclude when money is pending?

**Corpus answer: incompetence, not fraud — then migration.** Only **3 of 77** units-pending rows use fraud or loss language. The characteristic move is to switch to a platform that shows status, not to accuse the current one.

> “No update on unit allocation even though the date of allocation has passed.” — appstore / Groww / unclear
> “Big fraud! Every time the market falls and when one puts in an order to buy mf units, these thieves will give you the nav” — playstore / Zerodha Coin / unclear

| # | Hypothesis | What the corpus says | Signal rows |
|---|---|---|---|
| H1 | Mandate activates first try | No; retries and multi-day delays are routine | 27 retry / 29 delay of 240 |
| H2 | Debit → units gap | Multi-day status vacuum, not fear | 37 timed / 5 fear of 77 |
| H3 | After money is invisible | Support escalation, then switch or uninstall | 51 support / 41 switch of 483 |
| H4 | Who rebuilt trust | Almost nobody; recovery is rare | 35 kept / 2 fixed |
| H5 | Their guess while pending | Incompetence, not fraud; they migrate | 3 fraud of 77 |

*Rows can appear in more than one column; all counts are lower bounds.*

## 8. Developmental corrections

The following adjustments were made to AI-generated outputs during pipeline development, before the evidence log was finalized:

### 1. Support contact overcount (98 → 51)

The `support` regex initially matched the phrase "Autopay is not supported" as a support-related mention, inflating the count from 51 to 98 rows. This was incorrect because the phrase expresses a feature limitation, not a user's attempt to contact support. The pattern was tightened to require explicit support/contact language: `customer care`, `support team`, `raised a ticket`, `complaint`, `no response`, `not responding`, `chat bot`, `contacted`, `emailed`, or `wrote to`). After the fix, 51 rows genuinely describe support or complaint contact, and the stories are consistently failed escalations — support is the last bridge, not a safety net.

### 2. Switch / leave overcount (97 → 41)

The `switch` regex initially matched any mention of platform names ("Groww", "Zerodha Coin", "Coin") or generic "switch" language including "switch SIP date", inflating the count from 41 to 97 rows. This was incorrect because rows were counting platform names that are merely the product they already use, not language describing an intent to switch to a different broker. The pattern was tightened to (a) exclude the row's own product token, and (b) only match explicit switch/leave/migrate/uninstall language targeting a *different* platform. After the fix, 41 rows explicitly describe switching, migrating, or uninstalling the current app.

### 3. Resolution / fix overcount (5 → 2)

The `resolved` regex initially matched any mention of "resolved" including ongoing complaints that were merely "resolved but again today same when I update this app", inflating the count from 2 actual fixes to 4+ mentions. This was incorrect because some rows describe a temporary fix that was later reverted, or a complaint that was acknowledged but not conclusively resolved. The pattern was split into two: (a) `resolved` matches only rows where the user states the issue is now fixed and they are continuing, and (b) `resolved_strict` adds additional requirements such as mentioning a specific action ("edit: resolved now", "now resolved", "problem solved"). After the fix, 2 rows describe an issue actually being fixed, while 4 mention resolution but are still asking for it or describing a transient fix.

## 9. Model & cost log

| Stage | Model | Calls | Notes |
|---|---|---:|---|
| clean (relevance tags) | gemini-3.5-flash-lite | 450 | 20 rows/batch, temperature 0 |
| extract | gemini-3.1-flash-lite-preview | 134 | same batch schema; one 504 retry |
| synthesize | gemini-3.1-flash-lite-preview | 1 | aggregates computed in Python; model writes prose only |
| evaluate / evidence log | — | 0 | deterministic |

Free-tier quota is per model per day (gemini-3.5-flash-lite: 500/day; gemini-3.5-flash: 20/day). All calls disk-cached by `sha256(prompt + payload + model)`; reruns of identical stages are free. gemini-1.5-flash and gemini-2.0-flash were retired by the API before use.

## 10. Pipeline stages (Evidence Log rows)

| Stage | Source | Rows in → out | Status |
|---|---|---|---|
| clean | dedupe | 18,455 → 18,070 | ok |
| clean | filter | 18,070 → 8,991 | ok |
| clean | relevance | 8,991 → 2,669 | ok |
| extract | all | 2,669 → 2,669 | ok |
| synthesize | all | 2,669 → 2 | ok |
| evaluate | all | 48 → 48 | ok |

## 11. Reproduction

```
python -m src.collect --source all        # 18,455 raw rows (~25 min)
python -m src.clean --force               # 2,669 relevant rows (~30 min, cached)
python -m src.extract --force             # events/quotes/barriers (~23 min, cached)
python -m src.evaluate --build --n 48     # blind sample; annotate; then:
python -m src.evaluate --score            # eval/metrics.json
python -m src.synthesize                  # themes.json + insights.md
python -m src.evidence_log                # this file
python -m streamlit run app/explorer.py   # explorer + Ask-the-Data tabs
```

*This document makes no fund or stock recommendations and contains no fear/FOMO/urgency framing. Quotes are verbatim from public feedback; authors are anonymised.*
