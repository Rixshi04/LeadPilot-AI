"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str | None
    gemini_model: str
    database_path: str
    prompt_version: str
    llm_timeout_seconds: float
    llm_max_retries: int
    max_followup_attempts: int
    api_base_url: str


def get_settings(db_path_override: str | None = None) -> Settings:
    """Return current runtime settings from environment variables."""
    raw_db = db_path_override or os.getenv("DATABASE_PATH", "data/leadpilot.db")
    db_path = Path(raw_db)
    if not db_path.is_absolute() and raw_db != ":memory:":
        db_path = REPO_ROOT / db_path

    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or None,
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        database_path=str(db_path),
        prompt_version=os.getenv("PROMPT_VERSION", "v2"),
        llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "20")),
        llm_max_retries=int(os.getenv("LLM_MAX_RETRIES", "2")),
        max_followup_attempts=int(os.getenv("MAX_FOLLOWUP_ATTEMPTS", "2")),
        api_base_url=os.getenv("API_BASE_URL", "http://127.0.0.1:8000"),
    )
