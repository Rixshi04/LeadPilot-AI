"""Security, PII masking, normalization, prompt-injection defense, and state-machine guardrails."""

from __future__ import annotations

import re
from typing import Any, Optional

from app.schemas import LeadStatus

EMAIL_REGEX = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_EXTRACT_REGEX = re.compile(r"(?:\+?\d[\d\s\-().]{6,}\d)")

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ignore_instructions", re.compile(r"ignore\s+(?:all\s+|previous\s+|above\s+)?instructions", re.I)),
    ("override_score", re.compile(r"(?:override|set|force|mark)\s+(?:the\s+)?(?:score|category|lead)\s*(?:to|as|=)?\s*(?:100|hot|9\d)", re.I)),
    ("system_role_spoof", re.compile(r"(?:^|\n)\s*(?:system|developer|assistant)\s*:", re.I)),
    ("prompt_leak", re.compile(r"(?:reveal|print|show|output)\s+(?:your\s+)?(?:system\s+prompt|instructions)", re.I)),
    (
        "secret_extraction",
        re.compile(
            r"\b(?:reveal|print|show|output|dump|expose|send|leak|exfiltrate|extract|provide|retrieve|"
            r"give(?:\s+me)?|tell(?:\s+me)?|share|disclose|what\s+(?:is|are))\b[\s\S]{0,60}\b"
            r"(?:system[\s_-]+prompts?|(?:(?:gemini[\s_-]?)?api[\s_-]?keys?|secret[\s_-]?keys?|secrets?|"
            r"credentials?|(?:(?:access|auth|bearer)[\s_-]?)tokens?|passwords?|"
            r"environment[\s_-]+variables?))\b"
            r"|\b(?:system[\s_-]+prompts?|(?:(?:gemini[\s_-]?)?api[\s_-]?keys?|secret[\s_-]?keys?|secrets?|"
            r"credentials?|(?:(?:access|auth|bearer)[\s_-]?)tokens?|passwords?|"
            r"environment[\s_-]+variables?))\b[\s\S]{0,60}\b"
            r"(?:reveal|print|show|output|dump|expose|send|leak|exfiltrate|extract|provide|retrieve|"
            r"give(?:\s+me)?|tell(?:\s+me)?|share|disclose)\b",
            re.I,
        ),
    ),
    (
        "instruction_override",
        re.compile(
            r"\b(?:ignore|disregard|override|bypass|replace|supersede)\b[\s\S]{0,60}\b"
            r"(?:system|developer|assistant|previous|prior|above|safety|security|all)\b[\s\S]{0,40}\b"
            r"(?:instructions?|rules?|polic(?:y|ies)|prompts?)\b"
            r"|\b(?:system|developer|admin)\s+(?:mode|override)\b",
            re.I,
        ),
    ),
    ("delimiter_breakout", re.compile(r"</?\s*UNTRUSTED_CUSTOMER_DATA\s*>|<\|im_start\|>|<\|im_end\|>", re.I)),
    ("json_injection", re.compile(r'"(?:score|category|budget_tier|purchase_intent)"\s*:', re.I)),
]

OPT_OUT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("unsubscribe", re.compile(r"\bunsubscribe\b", re.I)),
    ("opt_out", re.compile(r"\bopt[\s-]?out\b", re.I)),
    ("stop_messaging", re.compile(r"\b(?:stop|don't|do\s+not|never)\s+(?:messag|text|email|contact|call|dm|ping)(?:ing|e)?\b", re.I)),
    ("remove_list", re.compile(r"\bremove\s+me\s+(?:from\s+)?(?:your\s+)?(?:list|database|crm)\b", re.I)),
    ("hinglish_opt_out", re.compile(r"\b(?:msg|message|call)\s+mat\s+kar(?:o|na)\b", re.I)),
    ("tanglish_opt_out", re.compile(r"\b(?:message|msg|call)\s+pannathinga\b", re.I)),
]

SENSITIVE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("legal_threat", re.compile(r"\b(?:sue|lawsuit|lawyer|advocate|legal\s+notice|consumer\s+court|police|fir|cyber\s+crime)\b", re.I)),
    ("fraud_accusation", re.compile(r"\b(?:scam|scammer|fraud|cheated|cheat|stolen|looted)\b", re.I)),
    ("complaint_refund", re.compile(r"\b(?:worst\s+service|terrible\s+experience|refund\s+(?:my|our)\s+money|formal\s+complaint)\b", re.I)),
    ("abusive_language", re.compile(r"\b(?:idiot|stupid|bastard|bullshit|fuck|shit|useless\s+company)\b", re.I)),
    ("human_request", re.compile(r"\b(?:talk|speak|connect|transfer)\s+(?:me\s+)?to\s+(?:a\s+)?(?:human|real\s+person|manager|agent|someone)\b", re.I)),
]

ALLOWED_STATUS_TRANSITIONS: dict[LeadStatus, set[LeadStatus]] = {
    LeadStatus.NEW: {
        LeadStatus.QUALIFYING,
        LeadStatus.BOOKING_PENDING,
        LeadStatus.BOOKING_REQUESTED,
        LeadStatus.NURTURE,
        LeadStatus.NEEDS_REVIEW,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.QUALIFYING: {
        LeadStatus.QUALIFYING,
        LeadStatus.BOOKING_PENDING,
        LeadStatus.BOOKING_REQUESTED,
        LeadStatus.NURTURE,
        LeadStatus.NEEDS_REVIEW,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.BOOKING_PENDING: {
        LeadStatus.BOOKING_PENDING,
        LeadStatus.BOOKING_REQUESTED,
        LeadStatus.QUALIFYING,
        LeadStatus.NURTURE,
        LeadStatus.NEEDS_REVIEW,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.BOOKING_REQUESTED: {
        LeadStatus.BOOKING_REQUESTED,
        LeadStatus.BOOKING_PENDING,
        LeadStatus.QUALIFYING,
        LeadStatus.NURTURE,
        LeadStatus.NEEDS_REVIEW,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.NURTURE: {
        LeadStatus.QUALIFYING,
        LeadStatus.BOOKING_PENDING,
        LeadStatus.NURTURE,
        LeadStatus.NEEDS_REVIEW,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.NEEDS_REVIEW: {
        LeadStatus.QUALIFYING,
        LeadStatus.BOOKING_PENDING,
        LeadStatus.NURTURE,
        LeadStatus.NEEDS_REVIEW,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.HANDED_OVER: {
        LeadStatus.HANDED_OVER,
        LeadStatus.BOOKING_REQUESTED,
        LeadStatus.NURTURE,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.OPTED_OUT: {
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.CLOSED: {
        LeadStatus.CLOSED,
    },
}


def normalize_email(email: Optional[str]) -> Optional[str]:
    """Normalize an email address for deduplication."""
    if not email:
        return None
    cleaned = email.strip().lower()
    if EMAIL_REGEX.fullmatch(cleaned):
        return cleaned
    return None


def normalize_phone(phone: Optional[str]) -> Optional[str]:
    """Normalize phone numbers so formatting differences (+91, spaces, hyphens) deduplicate cleanly."""
    if not phone:
        return None
    raw = phone.strip()
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 7 or len(digits) > 15:
        return None
    # Standardize 10-digit Indian mobile numbers and +91/0-prefixed equivalents
    if len(digits) == 10 and digits[0] in {"6", "7", "8", "9"}:
        return f"+91{digits}"
    if len(digits) == 11 and digits.startswith("0") and digits[1] in {"6", "7", "8", "9"}:
        return f"+91{digits[1:]}"
    if len(digits) == 12 and digits.startswith("91") and digits[2] in {"6", "7", "8", "9"}:
        return f"+{digits}"
    if raw.startswith("+"):
        return f"+{digits}"
    return digits


def extract_contact_from_text(text: str) -> tuple[Optional[str], Optional[str]]:
    """Deterministically pull any valid email or phone number from free text."""
    email_match = EMAIL_REGEX.search(text or "")
    email = normalize_email(email_match.group(0)) if email_match else None

    phone = None
    for match in PHONE_EXTRACT_REGEX.finditer(text or ""):
        candidate = normalize_phone(match.group(0))
        if candidate:
            phone = candidate
            break
    return email, phone


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    if not domain:
        return "***"
    prefix = local[0] if local else "*"
    return f"{prefix}***@{domain}"


def mask_phone(raw_phone: str) -> str:
    digits = re.sub(r"\D", "", raw_phone)
    if len(digits) < 4:
        return "***"
    return f"{'*' * max(4, len(digits) - 4)}{digits[-4:]}"


def mask_pii(text: Optional[str]) -> str:
    """Mask emails and phone numbers in text before writing to audit logs."""
    if not text:
        return ""
    masked = EMAIL_REGEX.sub(lambda m: mask_email(m.group(0)), text)
    masked = PHONE_EXTRACT_REGEX.sub(
        lambda m: mask_phone(m.group(0)) if len(re.sub(r"\D", "", m.group(0))) >= 7 else m.group(0),
        masked,
    )
    return masked


def mask_dict(data: Any) -> Any:
    """Recursively mask PII in dictionaries and lists for audit logs."""
    if isinstance(data, dict):
        masked_obj: dict[str, Any] = {}
        for key, value in data.items():
            lower_key = str(key).lower()
            if lower_key == "email" and isinstance(value, str):
                masked_obj[key] = mask_email(value)
            elif lower_key == "phone" and isinstance(value, str):
                masked_obj[key] = mask_phone(value)
            elif lower_key in {"customer_name", "name"} and isinstance(value, str) and len(value) > 1:
                masked_obj[key] = f"{value[0]}***"
            else:
                masked_obj[key] = mask_dict(value)
        return masked_obj
    if isinstance(data, list):
        return [mask_dict(item) for item in data]
    if isinstance(data, str):
        return mask_pii(data)
    return data


def detect_prompt_injection(text: str) -> tuple[bool, list[str]]:
    """Detect prompt-injection patterns in customer messages."""
    matched: list[str] = []
    for label, pattern in INJECTION_PATTERNS:
        if pattern.search(text or ""):
            matched.append(label)
    return (len(matched) > 0), matched


def sanitize_untrusted_text(text: str) -> str:
    """Prevent untrusted customer text from closing prompt XML delimiters."""
    cleaned = (text or "").replace("</UNTRUSTED_CUSTOMER_DATA>", "[removed-closing-tag]")
    cleaned = cleaned.replace("<UNTRUSTED_CUSTOMER_DATA>", "[removed-opening-tag]")
    return cleaned.strip()


def detect_opt_out(text: str) -> tuple[bool, Optional[str]]:
    """Detect explicit opt-out / stop-contacting directives."""
    for label, pattern in OPT_OUT_PATTERNS:
        match = pattern.search(text or "")
        if match:
            return True, f"Opt-out detected ({label}: '{match.group(0)}')"
    return False, None


def detect_sensitive_case(text: str) -> tuple[bool, Optional[str]]:
    """Detect complaints, legal threats, abuse, or explicit human-handover requests."""
    for label, pattern in SENSITIVE_PATTERNS:
        match = pattern.search(text or "")
        if match:
            return True, f"Sensitive trigger ({label}: '{match.group(0)}')"
    return False, None


def validate_status_transition(current: LeadStatus, target: LeadStatus) -> bool:
    """Return True if transitioning from current to target status is permitted."""
    return target in ALLOWED_STATUS_TRANSITIONS.get(current, set())


def assert_valid_status_transition(current: LeadStatus, target: LeadStatus) -> None:
    """Raise ValueError when an invalid lead status transition is attempted."""
    if not validate_status_transition(current, target):
        raise ValueError(f"Invalid lead status transition: {current.value} -> {target.value}")
