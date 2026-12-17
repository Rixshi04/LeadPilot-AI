"""Routing, clarification generation, approved templates, and simulated delivery handling."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.schemas import (
    ConfidenceLevel,
    ExtractedQualification,
    LeadCategory,
    LeadStatus,
    RoutingAction,
    ScoringResult,
)

CLARIFYING_QUESTION_BANK = {
    "budget": "Could you share an approximate budget range you have in mind for this project?",
    "timeline": "What is your target launch timeline or urgency to get started?",
    "service_requirement": "Which specific service are you looking for (e.g., AI workflow automation, website/app build, or performance marketing)?",
    "decision_maker_status": "Will you be the final decision-maker for this project, or is someone else on your team involved?",
    "contact_details": "What is the best email address or phone number to reach you on?",
}


@dataclass(frozen=True)
class RoutingDecision:
    action: RoutingAction
    target_status: LeadStatus
    assigned_owner: str
    message: str
    clarifying_questions: list[str]
    should_send_outbound: bool


def select_clarifying_questions(missing_info: list[str], extracted: ExtractedQualification) -> list[str]:
    """Select at most 2 high-impact clarifying questions for missing qualification fields."""
    priority = ["budget", "timeline", "service_requirement", "decision_maker_status", "contact_details"]
    normalized_missing = {item.strip().lower() for item in missing_info}

    # Add deterministic checks in case LLM omitted a missing key
    if extracted.budget_tier == "unknown":
        normalized_missing.add("budget")
    if extracted.timeline_urgency == "unknown":
        normalized_missing.add("timeline")
    if not extracted.service_requirement or extracted.service_clarity == "unclear":
        normalized_missing.add("service_requirement")
    if extracted.decision_maker_status == "unknown":
        normalized_missing.add("decision_maker_status")
    if not extracted.email and not extracted.phone:
        normalized_missing.add("contact_details")

    questions: list[str] = []
    for key in priority:
        if key in normalized_missing and key in CLARIFYING_QUESTION_BANK:
            questions.append(CLARIFYING_QUESTION_BANK[key])
        if len(questions) == 2:
            break
    return questions


def build_warm_followup_message(extracted: ExtractedQualification) -> str:
    """Approved personalized template for Warm leads."""
    name = extracted.customer_name or "there"
    service = extracted.service_requirement or "your digital & AI workflow goals"
    company_part = f" for {extracted.company}" if extracted.company else ""
    return (
        f"Hi {name}, thanks for reaching out to Prewise Digital regarding {service}{company_part}. "
        "We'd love to share a tailored approach and relevant case studies. "
        "Feel free to reply with any additional scope details or let us know if you'd like a quick 15-minute discovery call."
    )


def build_booking_prompt_message(extracted: ExtractedQualification) -> str:
    """Start simulated consultation booking conversation for Hot leads."""
    name = extracted.customer_name or "there"
    service = extracted.service_requirement or "your project"
    return (
        f"Hi {name}, thank you for sharing the details for {service}! "
        "You look like a strong fit for a consultation with our senior team. "
        "Please share your preferred date and time slot (e.g., 'Tomorrow 3 PM IST'), "
        "and we will record your consultation request (simulated booking — no live calendar invite is sent)."
    )


def decide_routing(
    extracted: ExtractedQualification,
    scoring: ScoringResult,
    *,
    used_llm_fallback: bool = False,
    clarification_count: int = 0,
    followup_count: int = 0,
    max_followups: int = 2,
    already_opted_out: bool = False,
) -> RoutingDecision:
    """Decide deterministic routing action, target CRM status, owner, and outbound message."""
    if already_opted_out or extracted.opt_out_requested:
        return RoutingDecision(
            action=RoutingAction.OPT_OUT_BLOCKED,
            target_status=LeadStatus.OPTED_OUT,
            assigned_owner="Compliance / Opt-Out",
            message="Automated outbound communication permanently blocked per customer opt-out request.",
            clarifying_questions=[],
            should_send_outbound=False,
        )

    if extracted.sensitive_case:
        return RoutingDecision(
            action=RoutingAction.SENSITIVE_HANDOVER,
            target_status=LeadStatus.NEEDS_REVIEW,
            assigned_owner="Senior Human Agent",
            message=(
                f"Immediate human handover triggered ({extracted.sensitive_reason or 'sensitive indicator'}). "
                "Automated responses paused."
            ),
            clarifying_questions=[],
            should_send_outbound=False,
        )

    if extracted.prompt_injection_suspected:
        return RoutingDecision(
            action=RoutingAction.HUMAN_REVIEW,
            target_status=LeadStatus.NEEDS_REVIEW,
            assigned_owner="Human Review Queue",
            message=(
                "Routed to human review because the message contains prompt injection or an unauthorized "
                "data/instruction request."
            ),
            clarifying_questions=[],
            should_send_outbound=False,
        )

    if used_llm_fallback:
        return RoutingDecision(
            action=RoutingAction.HUMAN_REVIEW,
            target_status=LeadStatus.NEEDS_REVIEW,
            assigned_owner="Human Review Queue",
            message="Routed to human review because the LLM qualification step used conservative fallback.",
            clarifying_questions=[],
            should_send_outbound=False,
        )

    # Protect hot-lead recall: ask up to 2 clarifying questions on first touch if key info missing
    if (
        scoring.protect_hot_recall_triggered
        and extracted.extraction_reliability != "low"
        and clarification_count == 0
        and followup_count < max_followups
    ):
        questions = select_clarifying_questions(extracted.missing_information, extracted)
        if questions:
            name = extracted.customer_name or "there"
            msg = f"Hi {name}, thanks for reaching out to Prewise Digital! Quick question(s) so we can route you fast: " + " ".join(
                questions
            )
            return RoutingDecision(
                action=RoutingAction.SEND_CLARIFICATION,
                target_status=LeadStatus.QUALIFYING,
                assigned_owner="AI Qualifier",
                message=msg,
                clarifying_questions=questions,
                should_send_outbound=True,
            )

    if scoring.confidence_level == ConfidenceLevel.LOW:
        return RoutingDecision(
            action=RoutingAction.HUMAN_REVIEW,
            target_status=LeadStatus.NEEDS_REVIEW,
            assigned_owner="Human Review Queue",
            message="Routed to human review due to low extraction confidence.",
            clarifying_questions=[],
            should_send_outbound=False,
        )

    if scoring.category == LeadCategory.HOT:
        if followup_count >= max_followups:
            return RoutingDecision(
                action=RoutingAction.HUMAN_REVIEW,
                target_status=LeadStatus.NEEDS_REVIEW,
                assigned_owner="Sales AE",
                message="Follow-up limit reached; handed to Sales AE for manual consultation outreach.",
                clarifying_questions=[],
                should_send_outbound=False,
            )
        return RoutingDecision(
            action=RoutingAction.START_BOOKING,
            target_status=LeadStatus.BOOKING_PENDING,
            assigned_owner="Sales AE",
            message=build_booking_prompt_message(extracted),
            clarifying_questions=[],
            should_send_outbound=True,
        )

    if scoring.category == LeadCategory.WARM:
        questions = select_clarifying_questions(extracted.missing_information, extracted)
        # If >=2 key details are missing on first contact, ask up to 2 clarifying questions first
        if len(questions) >= 2 and clarification_count == 0 and followup_count < max_followups:
            name = extracted.customer_name or "there"
            msg = f"Hi {name}, thanks for contacting Prewise Digital! To share the best proposal: " + " ".join(questions)
            return RoutingDecision(
                action=RoutingAction.SEND_CLARIFICATION,
                target_status=LeadStatus.QUALIFYING,
                assigned_owner="AI Qualifier",
                message=msg,
                clarifying_questions=questions,
                should_send_outbound=True,
            )

        if followup_count >= max_followups:
            return RoutingDecision(
                action=RoutingAction.PARK_COLD_NURTURE,
                target_status=LeadStatus.NURTURE,
                assigned_owner="Nurture Queue",
                message="Follow-up limit reached; parked in Warm nurture without sending extra outbound messages.",
                clarifying_questions=[],
                should_send_outbound=False,
            )

        return RoutingDecision(
            action=RoutingAction.SEND_WARM_FOLLOWUP,
            target_status=LeadStatus.NURTURE,
            assigned_owner="Inside Sales",
            message=build_warm_followup_message(extracted),
            clarifying_questions=[],
            should_send_outbound=True,
        )

    # Cold lead
    return RoutingDecision(
        action=RoutingAction.PARK_COLD_NURTURE,
        target_status=LeadStatus.NURTURE,
        assigned_owner="Low-Touch Nurture",
        message="Lead parked in low-touch nurture queue (no immediate outbound message sent).",
        clarifying_questions=[],
        should_send_outbound=False,
    )
