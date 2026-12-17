"""Live Gemini API integration test (runs only when GEMINI_API_KEY is configured)."""

from __future__ import annotations

import os

import pytest

from app.config import get_settings
from app.database import CRMDatabase
from app.schemas import WebsiteEnquiryPayload
from app.workflow import normalize_website_payload, process_normalized_lead


@pytest.mark.skipif(
    not (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")),
    reason="GEMINI_API_KEY not configured; skipping live Gemini integration test.",
)
def test_live_gemini_qualification_and_routing() -> None:
    cfg = get_settings()
    db = CRMDatabase(":memory:")
    lead = normalize_website_payload(
        WebsiteEnquiryPayload(
            event_id="live-int-001",
            name="Ananya Sharma",
            email="ananya@kaveri.example",
            phone="+91 98401 22334",
            company="Kaveri Logistics",
            service="AI Lead Qualification",
            budget="INR 2.5 Lakhs",
            timeline="Within 2 weeks",
            message=(
                "I am Founder at Kaveri Logistics. Budget INR 2.5 Lakhs approved. "
                "We want to deploy AI lead qualification within 2 weeks. Please book a call."
            ),
        )
    )
    res = process_normalized_lead(lead, db=db, settings=cfg)
    assert res.used_llm_fallback is False
    assert res.extracted is not None
    assert res.scoring is not None
    assert res.scoring.category.value in {"Hot", "Warm"}
