# LeadPilot AI — Workflow Diagram

```mermaid
flowchart TD
    IG["Instagram DM Webhook (/webhooks/instagram)"] --> NORM["Normalize to NormalizedLeadInput"]
    WEB["Website Form Webhook (/webhooks/website)"] --> NORM

    NORM --> IDEM{"Duplicate event_id?"}
    IDEM -- Yes --> SKIP["Return Idempotently (No LLM / No Outbound)"]
    IDEM -- No --> QUAL["Gemini Extraction (Prompt V2 + JSON Repair + Retries)"]

    QUAL -- "Timeout / API Error / No Key" --> FALLBACK["Conservative Fallback (used_llm_fallback=True)"]
    QUAL -- "Valid JSON (Pydantic)" --> GUARD["Post-Extraction Guardrails (PII, Injection, Opt-Out, Sensitive)"]
    FALLBACK --> GUARD

    GUARD --> DEDUP{"Match Normalized Email or Phone?"}
    DEDUP -- Yes --> MERGE["Merge Source History into Existing Lead"]
    DEDUP -- No --> CREATE["Create New Lead in SQLite CRM"]

    MERGE --> SCORE["Deterministic Scoring (0-100) + Separate Confidence"]
    CREATE --> SCORE

    SCORE --> ROUTE{"Routing Decision"}
    ROUTE -- "Opt-Out" --> OPT["OPT_OUT_BLOCKED (Block All Outbound)"]
    ROUTE -- "Complaint / Legal / Abuse / Human" --> SENS["SENSITIVE_HANDOVER -> NEEDS_REVIEW"]
    ROUTE -- "Fallback or Low Confidence" --> HREV["HUMAN_REVIEW -> NEEDS_REVIEW"]
    ROUTE -- "Hot-Recall Protected / >=2 Missing" --> CLAR["SEND_CLARIFICATION (Max 2 Qs) -> QUALIFYING"]
    ROUTE -- "Hot (75-100)" --> BOOK["START_BOOKING -> BOOKING_PENDING"]
    ROUTE -- "Warm (40-74)" --> WARM["SEND_WARM_FOLLOWUP -> NURTURE"]
    ROUTE -- "Cold (0-39)" --> COLD["PARK_COLD_NURTURE -> NURTURE"]

    BOOK -- "Preferred Slot Reply" --> BCONF["BOOKING_REQUESTED (Simulated Confirmation)"]
    CLAR -- "Customer Reply" --> QUAL
    CLAR -- "No Reply" --> NOREPLY["Conservative Re-score / NEEDS_REVIEW"]

    WARM --> DELIV["Simulated Delivery Logger"]
    BOOK --> DELIV
    CLAR --> DELIV
    DELIV -- "Failure" --> ERRQ["SQLite error_queue (Retryable)"]
    CREATE -- "SQLite Write Failure" --> ERRQ
```
