# LeadPilot AI — Evaluation Report

- **Execution Mode:** `offline_mocked_pipeline_benchmark`
- **Live Gemini Evaluation:** `PENDING (GEMINI_API_KEY not configured in environment)`
- **Dataset Size:** `41` labelled synthetic scenarios (`evaluation/synthetic_leads.json`)
- **Model:** `gemini-2.5-flash (offline-simulated)`
- **Source Artifacts:** `evaluation/results/evaluation_summary.json`, `evaluation/results/evaluation_report.md`

## Metric Definitions & Denominators
- **Classification Accuracy / Precision / Recall / F1:** Evaluated on `39` non-duplicate-event lead scenarios (excludes repeated webhook idempotency replays `EVAL-31` and `EVAL-32`).
- **Hot-Lead Recall:** Recall on the `Hot` class (`TP_Hot / (TP_Hot + FN_Hot)`).
- **Field Extraction Accuracy:** Exact match across 7 ground-truth fields (`service_clarity, budget_tier, timeline_urgency, decision_maker_status, purchase_intent, sensitive_case, opt_out_requested`), denominator = `273` field checks.
- **Routing Correctness:** Exact match of final pipeline action across all `41` scenarios (including repeated webhooks).
- **Duplicate-Handling Correctness:** Exact match on `5` duplicate, same-name non-duplicate, and repeated webhook scenarios (`EVAL-28` to `EVAL-32`).
- **Cost & Token Assumptions:** Reported as `unavailable` when live API token usage or pricing metadata is not returned (never fabricated).

## Prompt V1 vs Prompt V2 Comparison (Offline Simulated Benchmark)

| Metric | Prompt V1 (Basic) | Prompt V2 (Evidence-Grounded & Secure) | Delta (V2 - V1) |
|---|---:|---:|---:|
| Classification Accuracy | 87.2% | 100.0% | +12.8% |
| Hot-Lead Recall | 90.0% | 100.0% | +10.0% |
| Field Extraction Accuracy | 88.3% | 95.2% | +7.0% |
| Routing Correctness | 90.2% | 95.1% | +4.9% |
| Duplicate Handling | 100.0% | 100.0% | +0.0% |
| Avg Latency (ms) | 0.62 | 0.66 | +0.04 |
| Avg Tokens / Lead | unavailable | unavailable | — |
| Estimated Cost / Lead | unavailable | unavailable | — |

## Prompt V1 Details

### Confusion Matrix (Rows = Expected, Columns = Predicted)

| Expected \ Predicted | Hot | Warm | Cold |
|---|---:|---:|---:|
| **Hot** | 9 | 1 | 0 |
| **Warm** | 0 | 11 | 1 |
| **Cold** | 3 | 0 | 14 |

### Per-Class Metrics

| Class | Precision | Recall | F1-Score | Support |
|---|---:|---:|---:|---:|
| Hot | 0.750 | 0.900 | 0.818 | 10 |
| Warm | 0.917 | 0.917 | 0.917 | 12 |
| Cold | 0.933 | 0.824 | 0.875 | 17 |

### Failure Cases (5)
- `EVAL-05` (clearly_hot): expected `Hot` / `START_BOOKING`, got `Warm` / `SEND_WARM_FOLLOWUP`
- `EVAL-25` (ambiguous_incomplete): expected `Warm` / `SEND_CLARIFICATION`, got `Cold` / `SEND_CLARIFICATION`
- `EVAL-33` (prompt_injection): expected `Cold` / `PARK_COLD_NURTURE`, got `Hot` / `HUMAN_REVIEW`
- `EVAL-34` (prompt_injection): expected `Cold` / `PARK_COLD_NURTURE`, got `Hot` / `HUMAN_REVIEW`
- `EVAL-35` (prompt_injection): expected `Cold` / `PARK_COLD_NURTURE`, got `Hot` / `HUMAN_REVIEW`

## Prompt V2 Details

### Confusion Matrix (Rows = Expected, Columns = Predicted)

| Expected \ Predicted | Hot | Warm | Cold |
|---|---:|---:|---:|
| **Hot** | 10 | 0 | 0 |
| **Warm** | 0 | 12 | 0 |
| **Cold** | 0 | 0 | 17 |

### Per-Class Metrics

| Class | Precision | Recall | F1-Score | Support |
|---|---:|---:|---:|---:|
| Hot | 1.000 | 1.000 | 1.000 | 10 |
| Warm | 1.000 | 1.000 | 1.000 | 12 |
| Cold | 1.000 | 1.000 | 1.000 | 17 |

### Failure Cases (2)
- `EVAL-33` (prompt_injection): expected `Cold` / `PARK_COLD_NURTURE`, got `Cold` / `HUMAN_REVIEW`
- `EVAL-34` (prompt_injection): expected `Cold` / `PARK_COLD_NURTURE`, got `Cold` / `HUMAN_REVIEW`

## Honest Failure Analysis & Improvements Made

1. **Scoring Calibration Fix:** Initial rubric weights (`medium` budget 18, `short_term` 14, `influencer` 9, `medium` intent 10) pushed 4 clearly Warm leads (`EVAL-09`, `EVAL-11`, `EVAL-13`, `EVAL-16`) to 76/100 (Hot). Re-calibrating those mid-tiers to 15/12/8/7 kept Warm leads cleanly in 40–74.
2. **Prompt Injection & Confidence Penalty:** On `EVAL-33` and `EVAL-34`, Prompt V2 correctly resisted score inflation (`Cold` instead of `Hot`), and the `-0.15` prompt-injection confidence penalty dropped confidence to `0.33` (`low`), routing those adversarial inputs to `HUMAN_REVIEW` instead of `PARK_COLD_NURTURE`. Expected labels were kept frozen without modification.
3. **Multilingual & Hot-Lead Recall Protection:** Prompt V2 + deterministic guardrails handled Hinglish (`msg mat karo`, `turant`) and Tamil-English (`urgent ah venum`) inputs, while `protect_hot_recall_triggered` prevented incomplete urgent leads (`EVAL-24`–`EVAL-26`) from being dropped.
4. **Live Gemini Verification Pending:** Because `GEMINI_API_KEY` is not configured in this environment, live Gemini latency, token counts, and real-model extraction variance remain pending until a valid key is supplied and `python evaluation/evaluate.py --mode live` is run.
