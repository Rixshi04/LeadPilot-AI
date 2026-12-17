"""Deterministic, explainable lead scoring engine with separate confidence estimation."""

from __future__ import annotations

from app.schemas import (
    ConfidenceLevel,
    ExtractedQualification,
    LeadCategory,
    ScoreBreakdown,
    ScoringResult,
)

SERVICE_CLARITY_POINTS = {
    "clear": 25,
    "partial": 15,
    "unclear": 5,
    None: 0,
}

BUDGET_TIER_POINTS = {
    "high": 25,
    "medium": 15,
    "low": 8,
    "unknown": 0,
}

TIMELINE_URGENCY_POINTS = {
    "immediate": 20,
    "short_term": 12,
    "exploratory": 6,
    "unknown": 0,
}

DECISION_AUTHORITY_POINTS = {
    "decision_maker": 15,
    "influencer": 8,
    "researcher": 4,
    "unknown": 0,
}

PURCHASE_INTENT_POINTS = {
    "high": 15,
    "medium": 7,
    "low": 4,
    "none": 0,
}

HOT_THRESHOLD = 75
WARM_THRESHOLD = 40


def compute_confidence(
    extracted: ExtractedQualification,
    *,
    used_llm_fallback: bool = False,
    repaired_json: bool = False,
) -> tuple[float, ConfidenceLevel, list[str]]:
    """Compute confidence strictly from field completeness, evidence quality, and extraction reliability."""
    notes: list[str] = []

    known_fields = sum(
        [
            1 if extracted.service_requirement and extracted.service_clarity in {"clear", "partial"} else 0,
            1 if extracted.budget_tier != "unknown" else 0,
            1 if extracted.timeline_urgency != "unknown" else 0,
            1 if extracted.decision_maker_status != "unknown" else 0,
            1 if (extracted.email or extracted.phone) else 0,
        ]
    )
    completeness_score = (known_fields / 5.0) * 0.40
    notes.append(f"Field completeness {known_fields}/5 (+{completeness_score:.2f})")

    evidence_count = min(len(extracted.supporting_evidence), 3)
    evidence_score = (evidence_count / 3.0) * 0.30
    notes.append(f"Supporting evidence items {evidence_count}/3 (+{evidence_score:.2f})")

    reliability_map = {"high": 0.30, "medium": 0.18, "low": 0.05}
    reliability_score = reliability_map.get(extracted.extraction_reliability, 0.18)
    notes.append(f"Extraction reliability '{extracted.extraction_reliability}' (+{reliability_score:.2f})")

    confidence = completeness_score + evidence_score + reliability_score

    if used_llm_fallback:
        confidence -= 0.35
        notes.append("LLM fallback penalty (-0.35)")
    if repaired_json:
        confidence -= 0.05
        notes.append("Malformed JSON repair penalty (-0.05)")
    if extracted.prompt_injection_suspected:
        confidence -= 0.15
        notes.append("Prompt-injection suspicion penalty (-0.15)")

    confidence = round(max(0.0, min(1.0, confidence)), 2)
    if confidence >= 0.72:
        level = ConfidenceLevel.HIGH
    elif confidence >= 0.42:
        level = ConfidenceLevel.MEDIUM
    else:
        level = ConfidenceLevel.LOW

    return confidence, level, notes


def score_lead(
    extracted: ExtractedQualification,
    *,
    used_llm_fallback: bool = False,
    repaired_json: bool = False,
) -> ScoringResult:
    """Compute deterministic 0-100 lead score, category, confidence, and explainable signals."""
    service_pts = SERVICE_CLARITY_POINTS.get(extracted.service_clarity, 0)
    budget_pts = BUDGET_TIER_POINTS.get(extracted.budget_tier, 0)
    timeline_pts = TIMELINE_URGENCY_POINTS.get(extracted.timeline_urgency, 0)
    authority_pts = DECISION_AUTHORITY_POINTS.get(extracted.decision_maker_status, 0)
    intent_pts = PURCHASE_INTENT_POINTS.get(extracted.purchase_intent, 0)

    total = service_pts + budget_pts + timeline_pts + authority_pts + intent_pts

    if total >= HOT_THRESHOLD:
        category = LeadCategory.HOT
    elif total >= WARM_THRESHOLD:
        category = LeadCategory.WARM
    else:
        category = LeadCategory.COLD

    confidence_score, confidence_level, confidence_notes = compute_confidence(
        extracted,
        used_llm_fallback=used_llm_fallback,
        repaired_json=repaired_json,
    )

    signals = [
        f"Service clarity ({extracted.service_clarity or 'none'}): {service_pts}/25",
        f"Budget readiness ({extracted.budget_tier}): {budget_pts}/25",
        f"Timeline urgency ({extracted.timeline_urgency}): {timeline_pts}/20",
        f"Decision authority ({extracted.decision_maker_status}): {authority_pts}/15",
        f"Purchase intent ({extracted.purchase_intent}): {intent_pts}/15",
    ]
    signals.extend(confidence_notes)

    # Protect hot-lead recall: never silently discard urgent or high-intent leads with missing details
    protect_hot_recall = (
        not extracted.opt_out_requested
        and not extracted.sensitive_case
        and (
            (extracted.purchase_intent == "high" and total < HOT_THRESHOLD)
            or (extracted.timeline_urgency == "immediate" and total < HOT_THRESHOLD)
            or (category == LeadCategory.HOT and confidence_level == ConfidenceLevel.LOW)
        )
    )

    reason_parts = [
        f"Total score {total}/100 classified as {category.value} "
        f"(thresholds: Hot >= {HOT_THRESHOLD}, Warm >= {WARM_THRESHOLD}, Cold < {WARM_THRESHOLD}).",
        f"Confidence {confidence_score:.2f} ({confidence_level.value}).",
    ]
    if protect_hot_recall:
        reason_parts.append(
            "Hot-lead recall protection active: high-intent or urgent signal with incomplete/uncertain details."
        )
    if extracted.missing_information:
        reason_parts.append(f"Missing fields: {', '.join(extracted.missing_information)}.")

    breakdown = ScoreBreakdown(
        service_clarity=service_pts,
        budget_readiness=budget_pts,
        timeline_urgency=timeline_pts,
        decision_authority=authority_pts,
        purchase_intent=intent_pts,
        total=total,
    )

    return ScoringResult(
        score=total,
        category=category,
        confidence_score=confidence_score,
        confidence_level=confidence_level,
        reason=" ".join(reason_parts),
        signals=signals,
        breakdown=breakdown,
        protect_hot_recall_triggered=protect_hot_recall,
    )
