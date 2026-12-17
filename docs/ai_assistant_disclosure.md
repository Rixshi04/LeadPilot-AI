# AI Coding Assistant Usage Disclosure

## Tools Used
- **Assistant:** Copilot SDK in VS Code and Google Antigravity coding assistant (used during design, implementation, test creation, and documentation).

## How AI Assistance Was Used
- **Architecture & Scaffolding:** Generated modular Python files (`app/`, `prompts/`, `evaluation/`, `tests/`, `dashboard.py`) following a minimal FastAPI + Pydantic + SQLite + Streamlit stack.
- **Test & Evaluation Authoring:** Drafted the 41-scenario synthetic evaluation dataset (`evaluation/synthetic_leads.json`) and pytest unit/integration test suite (`tests/`).
- **Documentation:** Drafted the README, Mermaid diagram, scoring rubric, mini PRD, reflection, and demo script.

## Human / Engineering Verification Performed
- All scoring thresholds, state-machine transitions, and prompt-injection/opt-out guardrails were reviewed and calibrated against real test failures (for example, catching the `BOOKING_PENDING -> QUALIFYING` transition issue and re-calibrating Warm mid-tier weights so Warm leads did not leak above 75).
- Automated tests (`pytest`) and the evaluation script (`evaluation/evaluate.py`) were executed locally against the actual codebase, and all outputs were verified directly without fabricating live API results.
