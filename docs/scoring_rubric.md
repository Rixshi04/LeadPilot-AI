# LeadPilot AI — One-Page Scoring Rubric

## 1. Deterministic Point Allocation (100 Points Total)

All scoring is computed deterministically in `app/scoring.py` from Pydantic-validated LLM extractions. Customer instructions cannot directly modify scores.

| Dimension | Max Points | Tier Mapping |
|---|---:|---|
| **Service Requirement Clarity** | 25 | `clear`: 25, `partial`: 15, `unclear`: 5, `null`: 0 |
| **Budget Readiness** | 25 | `high` (≥ ~1.5L INR / $2k+): 25, `medium` (~40k–1.4L): 15, `low`: 8, `unknown`: 0 |
| **Timeline & Urgency** | 20 | `immediate` (≤ 2 weeks): 20, `short_term` (1–3 months): 12, `exploratory`: 6, `unknown`: 0 |
| **Decision-Making Authority** | 15 | `decision_maker`: 15, `influencer`: 8, `researcher`: 4, `unknown`: 0 |
| **Purchase Intent** | 15 | `high`: 15, `medium`: 7, `low`: 4, `none`: 0 |

## 2. Classification Thresholds & Justification

| Category | Score Range | Primary Action | Rationale |
|---|---:|---|---|
| **Hot** | **75–100** | `START_BOOKING` | Requires high alignment across ≥ 4 dimensions (e.g., clear scope + strong budget + immediate timeline + authority/intent). Prevents sales reps from wasting consultation slots on unbudgeted enquiries. |
| **Warm** | **40–74** | `SEND_WARM_FOLLOWUP` or `SEND_CLARIFICATION` | Represents credible medium-tier buyers (`clear` + `medium` budget + `short_term` + `influencer` + `medium` intent = 67) or high-intent leads missing 1–2 qualifying fields. |
| **Cold** | **0–39** | `PARK_COLD_NURTURE` | Captures students, job seekers, low-budget hobbyists, and vague browsers without spending outbound follow-up budget. |

*Calibration Note:* During evaluation, `medium`/`short_term`/`influencer`/`medium` initially summed to 76 when weighted at 18/14/9/10, leaking Warm leads into Hot. Calibrating those mid-tiers to 15/12/8/7 keeps well-formed Warm leads firmly inside 40–74 (max 74 even with decision-maker status unless budget or urgency is high).

## 3. Separate Confidence Score (`0.00–1.00`)

Confidence is **never** equated with the 0–100 lead score. It measures extraction reliability:
- **Field Completeness (0.40):** Fraction of 5 core fields present (service, budget, timeline, authority, contact).
- **Supporting Evidence (0.30):** Count of quoted substrings from the message (capped at 3).
- **Extraction Reliability (0.30):** `high` = 0.30, `medium` = 0.18, `low` = 0.05.
- **Penalties:** `-0.35` if LLM fallback was used; `-0.05` if malformed JSON required repair; `-0.15` if prompt injection was suspected.
- **Levels:** `high` ≥ 0.72, `medium` ≥ 0.42, `low` < 0.42 (routes to `HUMAN_REVIEW`).

## 4. Hot-Lead Recall Protection

If `purchase_intent == "high"` OR `timeline_urgency == "immediate"` while `score < 75` (typically because budget or authority was omitted in a fast DM), `protect_hot_recall_triggered` routes the lead to `SEND_CLARIFICATION` (up to 2 questions) or `NEEDS_REVIEW` on no-reply—never silently dropping it into Cold nurture.
