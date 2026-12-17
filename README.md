# LeadPilot AI — Intelligent Lead Qualification and Automation System

LeadPilot AI is a lightweight, reliability-focused B2B lead qualification and CRM routing system built for **Prewise Digital**. It implements an end-to-end **Capture → Qualify → Store → Score → Act** pipeline using FastAPI, the Gemini API (`google-genai`), Pydantic, SQLite, Scikit-learn, and Streamlit.

## Architecture Overview

1. **Capture (`app/workflow.py`, `app/main.py`)**: Accepts inbound leads from simulated Instagram DM and Website enquiry webhooks (`POST /webhooks/instagram`, `POST /webhooks/website`) and normalizes them into `NormalizedLeadInput`.
2. **Qualify (`app/qualification.py`, `prompts/v1.txt`, `prompts/v2.txt`)**: Calls Gemini (`gemini-3.5-flash-lite` by default) to extract structured `ExtractedQualification` JSON. Handles timeouts, bounded exponential-backoff retries, malformed JSON repair, and conservative fallback when the API is unavailable.
3. **Guardrails (`app/guardrails.py`)**: Enforces prompt-injection detection and untrusted XML delimiter escaping, deterministic opt-out and sensitive-case detection, contact normalization (`+91` phone & lowercase email), PII masking in audit logs, and valid Python state-machine transitions.
4. **Store (`app/database.py`)**: Persists leads, source history, activities, clarifications, simulated booking requests, masked audit logs, simulated delivery logs, and a persistent error queue in SQLite (`data/leadpilot.db`). Deduplicates across channels strictly by normalized email or phone (never by name alone) and enforces webhook idempotency via `event_id`.
5. **Score (`app/scoring.py`)**: Deterministic 100-point scoring across Service Clarity (25), Budget Readiness (25), Timeline Urgency (20), Decision Authority (15), and Purchase Intent (15), classifying Hot (75–100), Warm (40–74), and Cold (0–39). Keeps `confidence` separate from score and protects Hot-lead recall.
6. **Act (`app/actions.py`)**: Routes leads to simulated consultation booking (`START_BOOKING`), clarification (`SEND_CLARIFICATION`, max 2 questions), approved Warm follow-up (`SEND_WARM_FOLLOWUP`), Cold nurture (`PARK_COLD_NURTURE`), human review (`HUMAN_REVIEW`), immediate sensitive handover (`SENSITIVE_HANDOVER`), or opt-out block (`OPT_OUT_BLOCKED`).
7. **Dashboard (`dashboard.py`)**: Minimal 4-section Streamlit CRM (`Overview`, `Lead Simulator`, `CRM`, `Evaluation & Human Review`).

## Project Structure

```text
leadpilot-ai/
├── app/
│   ├── __init__.py
│   ├── actions.py
│   ├── config.py
│   ├── database.py
│   ├── guardrails.py
│   ├── main.py
│   ├── qualification.py
│   ├── schemas.py
│   ├── scoring.py
│   └── workflow.py
├── prompts/
│   ├── v1.txt
│   └── v2.txt
├── evaluation/
│   ├── synthetic_leads.json
│   ├── evaluate.py
│   └── results/
├── tests/
├── docs/
├── dashboard.py
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

## Installation & Setup

```powershell
# 1. Install dependencies
python -m pip install -r requirements.txt

# 2. Configure environment variables
copy .env.example .env
# Edit .env and add your GEMINI_API_KEY (optional for offline/fallback testing)
```

## Running Locally

```powershell
# Terminal 1: Start FastAPI backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# Terminal 2: Start Streamlit CRM dashboard
python -m streamlit run dashboard.py --server.port 8501
```

Open the dashboard at `http://127.0.0.1:8501` and API docs at `http://127.0.0.1:8000/docs`.

## Render Deployment

The root [`render.yaml`](./render.yaml) defines separate free web services for the API and dashboard. Add `GEMINI_API_KEY` in Render when prompted; automatic deploys are disabled. The API uses local SQLite on an ephemeral filesystem, so this configuration is for demos only and data may be lost when the service restarts.

## Testing & Evaluation Commands

```powershell
# Run automated unit and API tests
python -m pytest tests -v

# Optional one-call live Gemini test (opt-in; any API failure fails the test)
# Set LEADPILOT_REQUIRE_LIVE_GEMINI=1 before running this test.
python -m pytest tests/test_live_gemini.py -v

# Run the offline simulated benchmark (default; no Gemini calls)
python evaluation/evaluate.py
python evaluation/evaluate.py --mode mock

# Full 82-request live evaluation (requires GEMINI_API_KEY and explicit approval)
python evaluation/evaluate.py --mode live
```

## Design Disclosure, Assumptions & Limitations

- **Simulated Outbound Delivery & Bookings:** No real Instagram, WhatsApp, email, or calendar APIs are called. Outbound messages are stored in `delivery_logs` and booking slots in `booking_requests` with `REQUEST_RECORDED_SIMULATED`.
- **LLM Fallback:** When `GEMINI_API_KEY` is missing or the API fails/times out after bounded retries, the pipeline uses a clearly marked conservative fallback (`used_llm_fallback=True`) and routes the lead to `NEEDS_REVIEW` rather than fabricating extraction results.
- **Synthetic Data Only:** All sample scenarios and evaluation cases use synthetic customer profiles.
- **Single-Node SQLite:** Suitable for lightweight agency volume; concurrent high-throughput webhook bursts would eventually warrant PostgreSQL or an async worker queue.
