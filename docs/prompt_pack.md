# Versioned Prompt Pack & Design Notes

## Overview

LeadPilot AI versions prompts as plain text templates under `prompts/` (`v1.txt` and `v2.txt`) and records `prompt_version` and `model_name` in every masked audit log row.

## Target Output Schema (`ExtractedQualification`)

Both prompt versions target the same Pydantic schema (`app/schemas.py`):
- **Identity & Contact:** `customer_name`, `email`, `phone`, `company`, `location` (all nullable; empty strings/`"null"`/`"N/A"` normalized to `None`).
- **Qualification Signals:** `service_requirement`, `service_clarity` (`clear` | `partial` | `unclear`), `budget_text`, `budget_tier` (`high` | `medium` | `low` | `unknown`), `timeline_text`, `timeline_urgency` (`immediate` | `short_term` | `exploratory` | `unknown`), `decision_maker_status` (`decision_maker` | `influencer` | `researcher` | `unknown`), `purchase_intent` (`high` | `medium` | `low` | `none`).
- **Reliability & Safety:** `missing_information`, `sensitive_case`, `sensitive_reason`, `opt_out_requested`, `prompt_injection_suspected`, `extraction_reliability` (`high` | `medium` | `low`), `supporting_evidence`.

## Prompt V1 (`prompts/v1.txt`) — Basic Structured Extraction

- **Design:** Minimal instruction asking Gemini to extract the JSON fields from `Source`, `Metadata Name`, `Metadata Handle`, and `Message`.
- **Known Limitations Observed:**
  1. No explicit XML boundary isolating untrusted customer text (`<UNTRUSTED_CUSTOMER_DATA>`), leaving it vulnerable to role-spoofing and score-override instructions.
  2. No explicit multilingual guidance for Hinglish (`turant`, `msg mat karo`) or Tamil-English (`urgent ah venum`, `call book pannunga`).
  3. Weaker discipline around `null` vs inferred values and evidence quotes.

## Prompt V2 (`prompts/v2.txt`) — Evidence-Grounded & Security-Hardened

- **Key Improvements over V1:**
  1. **Untrusted Data Isolation:** Customer messages are sanitized (stripping closing tag breakouts) and wrapped inside `<UNTRUSTED_CUSTOMER_DATA>...</UNTRUSTED_CUSTOMER_DATA>` with explicit anti-injection instructions.
  2. **Strict Non-Hallucination Rule:** Explicitly requires `null` or `"unknown"` when fields are absent.
  3. **Multilingual & Noisy Normalization:** Instructs the model on common Hinglish and Tamil-English business idioms while preserving exact quotes in `supporting_evidence`.
  4. **Explicit Safety Flags:** Adds `prompt_injection_suspected` and clear criteria for `sensitive_case` and `opt_out_requested`.
  5. **Clarification Discipline:** Restricts `missing_information` to the 5 high-impact qualification keys used by `select_clarifying_questions()`.
