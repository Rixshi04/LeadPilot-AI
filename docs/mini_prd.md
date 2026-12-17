# Mini PRD — LeadPilot AI (Prewise Digital)

## 1. Problem Statement
Digital marketing and AI automation agencies like Prewise Digital receive inbound enquiries across fragmented channels—chiefly Instagram DMs and website contact forms—written in mixed English, Hinglish, and Tamil-English. Manual triage is slow, causes hot prospects to go cold while waiting for replies, duplicates contacts across channels, and risks sending automated follow-ups to opted-out or frustrated customers.

## 2. Target Users & Personas
- **Inside Sales / Account Executive (AE):** Needs qualified Hot leads immediately in a booking flow with clear scoring reasons.
- **Operations / Marketing Lead:** Needs deduplicated CRM records, Warm nurture drafts, and a clean Human Review queue for edge cases and complaints.
- **Prospective Customer:** Expects fast, relevant responses (or at most 1–2 concise clarifying questions), never spam after opting out.

## 3. Scope & Core Requirements
- **Capture & Normalize:** Unify Instagram DM and Website form payloads into one schema, preserving metadata and normalizing contact details.
- **Qualify (LLM + Guardrails):** Extract 15+ structured fields using Gemini (`google-genai`) and Pydantic validation. Never invent missing fields; handle timeouts, retries, and malformed JSON; fall back conservatively to human review when LLM is unavailable.
- **Store & Deduplicate:** Persist leads, source history, clarification turns, booking requests, masked audit logs, simulated delivery logs, and an error queue in SQLite. Deduplicate strictly by normalized email or normalized phone (never by name), and enforce webhook idempotency via `event_id`.
- **Score & Protect Recall:** Deterministic 0–100 rubric (Hot ≥ 75, Warm 40–74, Cold < 40) with a separate 0.0–1.0 confidence metric. Protect Hot-lead recall by asking up to 2 clarifying questions or escalating uncertain high-intent leads.
- **Act & Handover:**
  - *Hot:* Simulated consultation slot booking conversation (`BOOKING_PENDING` → `BOOKING_REQUESTED`).
  - *Warm:* Personalized follow-up from an approved template.
  - *Cold:* Low-touch nurture parking.
  - *Sensitive / Low Confidence:* Immediate human handover (`NEEDS_REVIEW`).
  - *Opt-Out:* Permanent block on automated outbound messaging (`OPTED_OUT`).
- **Dashboard & Evaluation:** Minimal 4-page Streamlit CRM (`Overview`, `Lead Simulator`, `CRM`, `Evaluation & Human Review`) and a 41-scenario V1 vs V2 evaluation suite.

## 4. Non-Goals (Out of Scope)
- Real Meta/WhatsApp/SMTP/Google Calendar integrations (explicitly simulated and logged locally).
- Multi-tenant auth, billing, Docker/microservices, or third-party agent frameworks.

## 5. Success Metrics
- **Hot-Lead Recall:** ≥ 95% on labelled evaluation suite.
- **Routing Correctness:** ≥ 90% across standard, duplicate, opt-out, sensitive, and injection cases.
- **Zero Duplicate Webhooks / Zero Post-Opt-Out Sends:** 100% enforcement in automated tests.
