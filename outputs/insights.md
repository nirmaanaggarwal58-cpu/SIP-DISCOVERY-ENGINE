# Why first-time investors stop their first SIP

**Evidence base:** 2,669 public items (Google Play & App Store reviews, YouTube comments, ValuePickr threads), anonymised with a salted hash. 1,106 describe a personal investing decision; the rest are praise or content. Quotes are verbatim (99.5% substrings verified by script).

**Headline:** First-time mutual fund investors frequently abandon SIPs due to technical friction in autopay mandates and opaque unit allocation processes during the first 12 months.

## The funnel in numbers

- raw 18,455 → deduped 18,070 → hard-filtered 8,991 → **SIP-relevant 2,669**
- applicable (non-N/A) rows: **1,106**
- stopped / paused / setup_failed (the 'drop' cohort): **483**
  - setup_failed 279 · stopped 182 · paused 22

### Friction is concentrated in the app, not just the market

| product | applicable | friction | share |
|---|---:|---:|---:|
| Groww | 689 | 164 | 23.8% |
| INDmoney | 192 | 160 | 83.3% |
| Zerodha Coin | 225 | 189 | 84.0% |

| source | applicable | friction | share |
|---|---:|---:|---:|
| appstore | 74 | 56 | 75.7% |
| forums | 3 | 0 | 0.0% |
| playstore | 478 | 396 | 82.8% |
| youtube | 551 | 61 | 11.1% |

## Themes

### T1 — Autopay and KYC Friction

Barrier tags: `kyc_mandate_autopay, bank_linking_failure`

Investors face significant hurdles when setting up or maintaining autopay mandates, leading to repeated SIP cancellations. Technical failures during bank linking and KYC verification prevent successful order execution. These barriers often cause users to stop their investment journey before or shortly after their first SIP.

**Who:** New users attempting to automate their first investment.

**Tension:** The desire for automated, hands-off investing is blocked by manual, error-prone verification processes.

**Implication (direction, not advice):** Streamlining the mandate registration flow and providing clearer error messaging for KYC failures could reduce early-stage drop-offs.

Evidence:
> “I have already created multiple time SIP order place but order not executed” — playstore / Zerodha Coin / month_0_3
> “when you complete almost 9 month, it says Autopay is not supported.” — playstore / INDmoney / month_3_12
> “bhai maine same procedure mai sip star Kiya tha but 5 bar sip cancel huwa” — youtube / Groww / month_0_3

### T2 — Opaque Unit Allocation and Tracking

Barrier tags: `units_pending_money_debited, external_holdings_tracking`

Users express anxiety when money is debited from their bank accounts but units are not immediately reflected in the app. The lack of transparency regarding processing times and holding details leads to a loss of trust. This uncertainty is a primary driver for users to stop their SIPs within the first 3 months.

**Who:** Investors in their first 90 days who are sensitive to liquidity and confirmation.

**Tension:** The expectation of real-time digital feedback clashes with the T+n settlement reality of mutual funds.

**Implication (direction, not advice):** Improving the visibility of the 'in-progress' status and providing clear timelines for unit allocation could mitigate user anxiety.

Evidence:
> “My unit allocation is still pending even after 1 week” — playstore / Groww / month_0_3
> “They take about 5 to 7 days for each order to process! Till this time your money gets locked.” — playstore / Zerodha Coin / month_0_3
> “Maine sip start to Kari hai... But kab Tak paise bharne hai ye to kahi show nahi kar raha” — youtube / Groww / month_0_3

## Corners the data does not cover

- Does the lack of clarity on unit allocation stem from a lack of financial literacy or a genuine failure in app communication?
- Would proactive notifications regarding settlement timelines reduce the 'stopped' event count?

## Method & limitations

- Sample is self-reported public feedback; praise and silence over-represent pleased users.
- 1,563 / 2,669 relevant rows were not about a personal SIP decision and are excluded from the 1,106-row evidence base; totals below include all rows.
- `journey_stage=unclear` dominates (1,406); counts per stage are directional only.
- Blind evaluator audit (n=48): drop-vs-keep F1 0.957, product_friction kappa 0.77, quotes 100% verbatim; event kappa 0.47. The extractor treats pre-start questions and friction complaints without an explicit decision as N/A, so the 1,106 applicable count is conservative (audit implies ~17% more could qualify); drop-cohort counts are unaffected (F1 0.957).
- Product friction shares are affected by voice-count asymmetry (Groww 689 vs rivals); cross-product comparisons are directional, not a quality ranking.
- The data is heavily skewed toward users who experienced negative outcomes (self-reported complaints), which may not represent the silent majority of successful investors.
- The sample size of 2,669 items is limited to public feedback, potentially missing private support tickets or internal churn data.
- Evidence for the 'month_3_12' stage is thin, making it difficult to draw definitive conclusions about long-term retention drivers compared to the 'month_0_3' stage.

*No fund or stock recommendations are made, and no fear/FOMO/urgency framing is used.*
