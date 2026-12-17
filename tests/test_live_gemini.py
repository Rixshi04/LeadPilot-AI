"""Single-call live Gemini integration test with optional offline skip."""

from __future__ import annotations

import os

import pytest

from app.config import get_settings
from app.database import CRMDatabase
from app.schemas import WebsiteEnquiryPayload
from app.workflow import normalize_website_payload, process_normalized_lead

LIVE_TEST_REQUIRED = os.getenv("LEADPILOT_REQUIRE_LIVE_GEMINI") == "1"

@pytest.mark.skipif(
    not LIVE_TEST_REQUIRED,
    reason="Set LEADPILOT_REQUIRE_LIVE_GEMINI=1 to run this live request; failures will fail the test.",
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
    assert not res.used_llm_fallback, f"Live Gemini qualification failed: {res.fallback_reason}"
    assert res.extracted is not None
    assert res.scoring is not None
    assert res.scoring.category.value in {"Hot", "Warm"}
