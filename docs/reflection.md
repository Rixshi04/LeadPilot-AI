# Engineering Reflection — LeadPilot AI

## Limitations
- **Simulated Delivery & Scheduling:** Outbound messages and consultation bookings are simulated in SQLite tables (`delivery_logs`, `booking_requests`) to keep the system safe and runnable offline. Production deployment would plug Meta Graph API, SMTP/SendGrid, and Google Calendar adapters into `_dispatch_simulated_delivery()`.
- **Pending Live Gemini Benchmark:** Without a live `GEMINI_API_KEY` in the current environment, end-to-end live Gemini accuracy and token cost remain unmeasured (`PENDING`), while the deterministic offline benchmark and mocked unit tests validate all pipeline logic.
- **Single-File SQLite Concurrency:** SQLite is ideal for a single-agency deployment, but high-concurrency webhook bursts would eventually benefit from PostgreSQL and an async worker queue.

## Latency & Cost Considerations
- **Latency:** A single synchronous Gemini Flash extraction call typically takes ~0.5–1.5s; bounded retries (`LLM_MAX_RETRIES=2`) with exponential backoff cap worst-case latency under `LLM_TIMEOUT_SECONDS`. Deterministic scoring, deduplication, and SQLite persistence add <5 ms per lead.
- **Cost Control:** Webhook idempotency (`event_id`) prevents re-invoking the LLM on retries, and deterministic opt-out/sensitive regex guardrails can short-circuit replies without extra LLM calls. Using `gemini-2.5-flash` with concise prompts keeps per-lead token footprint small; exact live costs are only reported when API token usage is observed.

## Future Improvements
1. **Live Evaluation Run:** Execute `evaluation/evaluate.py --mode live` with a production Gemini API key and log real token costs and multilingual edge cases.
2. **Few-Shot Multilingual Examples:** Add 3–4 anonymized Hinglish and Tamil-English few-shot examples to `prompts/v3.txt` if live evaluation shows edge-case drift.
3. **Background Retry Worker:** Run a periodic background job to automatically drain `error_queue` items with exponential backoff rather than relying solely on operator retry clicks.
