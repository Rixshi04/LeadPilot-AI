"""Pydantic schemas for normalized leads, LLM extraction, scoring, and API contracts."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class LeadSource(str, Enum):
    INSTAGRAM = "instagram"
    WEBSITE = "website"


class LeadCategory(str, Enum):
    HOT = "Hot"
    WARM = "Warm"
    COLD = "Cold"


class ConfidenceLevel(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class LeadStatus(str, Enum):
    NEW = "NEW"
    QUALIFYING = "QUALIFYING"
    BOOKING_PENDING = "BOOKING_PENDING"
    BOOKING_REQUESTED = "BOOKING_REQUESTED"
    NURTURE = "NURTURE"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    HANDED_OVER = "HANDED_OVER"
    OPTED_OUT = "OPTED_OUT"
    CLOSED = "CLOSED"


class RoutingAction(str, Enum):
    START_BOOKING = "START_BOOKING"
    BOOKING_CONFIRMED_SIMULATED = "BOOKING_CONFIRMED_SIMULATED"
    SEND_CLARIFICATION = "SEND_CLARIFICATION"
    SEND_WARM_FOLLOWUP = "SEND_WARM_FOLLOWUP"
    PARK_COLD_NURTURE = "PARK_COLD_NURTURE"
    HUMAN_REVIEW = "HUMAN_REVIEW"
    SENSITIVE_HANDOVER = "SENSITIVE_HANDOVER"
    OPT_OUT_BLOCKED = "OPT_OUT_BLOCKED"


class InstagramMessagePayload(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=128)
    sender_handle: str = Field(..., min_length=1, max_length=128)
    sender_name: Optional[str] = None
    message_text: str = Field(..., min_length=1, max_length=4000)
    email: Optional[str] = None
    phone: Optional[str] = None
    timestamp: Optional[str] = None


class WebsiteEnquiryPayload(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=128)
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    company: Optional[str] = None
    location: Optional[str] = None
    service: Optional[str] = None
    budget: Optional[str] = None
    timeline: Optional[str] = None
    message: str = Field(..., min_length=1, max_length=4000)
    timestamp: Optional[str] = None


class NormalizedLeadInput(BaseModel):
    event_id: str
    source: LeadSource
    customer_name: Optional[str] = None
    handle: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    company: Optional[str] = None
    location: Optional[str] = None
    service_hint: Optional[str] = None
    budget_hint: Optional[str] = None
    timeline_hint: Optional[str] = None
    raw_message: str
    received_at: str = Field(default_factory=utc_now_iso)


_NULL_SENTINELS = {"", "null", "none", "n/a", "na", "unknown", "not specified", "not mentioned"}


class ExtractedQualification(BaseModel):
    customer_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    company: Optional[str] = None
    location: Optional[str] = None
    service_requirement: Optional[str] = None
    service_clarity: Optional[Literal["clear", "partial", "unclear"]] = None
    budget_text: Optional[str] = None
    budget_tier: Literal["high", "medium", "low", "unknown"] = "unknown"
    timeline_text: Optional[str] = None
    timeline_urgency: Literal["immediate", "short_term", "exploratory", "unknown"] = "unknown"
    decision_maker_status: Literal["decision_maker", "influencer", "researcher", "unknown"] = "unknown"
    purchase_intent: Literal["high", "medium", "low", "none"] = "none"
    missing_information: list[str] = Field(default_factory=list)
    sensitive_case: bool = False
    sensitive_reason: Optional[str] = None
    opt_out_requested: bool = False
    prompt_injection_suspected: bool = False
    extraction_reliability: Literal["high", "medium", "low"] = "medium"
    supporting_evidence: list[str] = Field(default_factory=list)

    @field_validator(
        "customer_name",
        "email",
        "phone",
        "company",
        "location",
        "service_requirement",
        "budget_text",
        "timeline_text",
        "sensitive_reason",
        mode="before",
    )
    @classmethod
    def normalize_nullable_strings(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        text = str(value).strip()
        if text.lower() in _NULL_SENTINELS:
            return None
        return text

    @field_validator("service_clarity", mode="before")
    @classmethod
    def normalize_service_clarity(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        text = str(value).strip().lower()
        if text in _NULL_SENTINELS:
            return None
        if text in {"clear", "partial", "unclear"}:
            return text
        return "partial"

    @field_validator("budget_tier", mode="before")
    @classmethod
    def normalize_budget_tier(cls, value: Any) -> str:
        if value is None:
            return "unknown"
        text = str(value).strip().lower()
        if text in {"high", "medium", "low", "unknown"}:
            return text
        return "unknown"

    @field_validator("timeline_urgency", mode="before")
    @classmethod
    def normalize_timeline_urgency(cls, value: Any) -> str:
        if value is None:
            return "unknown"
        text = str(value).strip().lower()
        if text in {"immediate", "short_term", "exploratory", "unknown"}:
            return text
        return "unknown"

    @field_validator("decision_maker_status", mode="before")
    @classmethod
    def normalize_dm_status(cls, value: Any) -> str:
        if value is None:
            return "unknown"
        text = str(value).strip().lower()
        if text in {"decision_maker", "influencer", "researcher", "unknown"}:
            return text
        return "unknown"

    @field_validator("purchase_intent", mode="before")
    @classmethod
    def normalize_purchase_intent(cls, value: Any) -> str:
        if value is None:
            return "none"
        text = str(value).strip().lower()
        if text in {"high", "medium", "low", "none"}:
            return text
        return "none"

    @field_validator("extraction_reliability", mode="before")
    @classmethod
    def normalize_reliability(cls, value: Any) -> str:
        if value is None:
            return "medium"
        text = str(value).strip().lower()
        if text in {"high", "medium", "low"}:
            return text
        return "medium"

    @field_validator("missing_information", "supporting_evidence", mode="before")
    @classmethod
    def normalize_string_lists(cls, value: Any) -> list[str]:
        if not value:
            return []
        if isinstance(value, str):
            return [value.strip()] if value.strip() else []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        return []


class QualificationCallResult(BaseModel):
    extracted: ExtractedQualification
    model_name: str
    prompt_version: str
    used_fallback: bool = False
    fallback_reason: Optional[str] = None
    repaired_json: bool = False
    attempts: int = 1
    latency_ms: float = 0.0
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    raw_model_text: Optional[str] = None


class ScoreBreakdown(BaseModel):
    service_clarity: int
    budget_readiness: int
    timeline_urgency: int
    decision_authority: int
    purchase_intent: int
    total: int


class ScoringResult(BaseModel):
    score: int
    category: LeadCategory
    confidence_score: float
    confidence_level: ConfidenceLevel
    reason: str
    signals: list[str]
    breakdown: ScoreBreakdown
    protect_hot_recall_triggered: bool = False


class CustomerReplyRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    event_id: Optional[str] = None


class HumanReviewDecisionRequest(BaseModel):
    reviewer: str = Field(..., min_length=1, max_length=100)
    resolution_note: str = Field(..., min_length=1, max_length=1000)
    override_category: Optional[LeadCategory] = None
    new_status: LeadStatus = LeadStatus.HANDED_OVER


class StatusUpdateRequest(BaseModel):
    new_status: LeadStatus
    actor: str = Field(default="operator", min_length=1, max_length=100)
    note: str = Field(default="", max_length=500)


class ProcessLeadResponse(BaseModel):
    lead_id: str
    event_id: str
    duplicate_event: bool = False
    deduplicated_existing_lead: bool = False
    status: LeadStatus
    assigned_owner: str
    action: RoutingAction
    action_message: str
    clarifying_questions: list[str] = Field(default_factory=list)
    extracted: Optional[ExtractedQualification] = None
    scoring: Optional[ScoringResult] = None
    used_llm_fallback: bool = False
    delivery_status: Optional[str] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
