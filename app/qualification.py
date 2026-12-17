"""Gemini LLM qualification with schema validation, JSON repair, retries, and conservative fallback."""

from __future__ import annotations

import concurrent.futures
import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Optional

from pydantic import ValidationError

from app.config import REPO_ROOT, Settings, get_settings
from app.guardrails import (
    detect_opt_out,
    detect_prompt_injection,
    detect_sensitive_case,
    extract_contact_from_text,
    normalize_email,
    normalize_phone,
    sanitize_untrusted_text,
)
from app.schemas import ExtractedQualification, NormalizedLeadInput, QualificationCallResult

LLMCallable = Callable[[str, str, float], dict[str, Any]]


def load_prompt_template(prompt_version: str) -> str:
    """Load a versioned prompt template from prompts/<version>.txt."""
    version_clean = prompt_version.strip().lower()
    prompt_path = REPO_ROOT / "prompts" / f"{version_clean}.txt"
    if not prompt_path.exists():
        raise FileNotFoundError(f"Prompt template not found: {prompt_path}")
    return prompt_path.read_text(encoding="utf-8")


def render_prompt(template: str, lead: NormalizedLeadInput) -> str:
    """Render prompt with untrusted customer text isolated and escaped."""
    safe_message = sanitize_untrusted_text(lead.raw_message)
    replacements = {
        "{source}": lead.source.value,
        "{metadata_name}": lead.customer_name or "null",
        "{metadata_handle}": lead.handle or "null",
        "{metadata_email}": lead.email or "null",
        "{metadata_phone}": lead.phone or "null",
        "{untrusted_message}": safe_message,
    }
    rendered = template
    for key, value in replacements.items():
        rendered = rendered.replace(key, value)
    return rendered


def repair_json_text(raw_text: str) -> str:
    """Attempt lightweight deterministic repair on slightly malformed LLM JSON output."""
    text = (raw_text or "").strip()
    # Strip markdown fences like ```json ... ```
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()
    else:
        # Extract first outermost JSON object if extra commentary surrounds it
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]

    # Remove trailing commas before closing braces/brackets
    text = re.sub(r",\s*([}\]])", r"\1", text)
    return text


def parse_and_validate_extraction(raw_text: str) -> tuple[ExtractedQualification, bool]:
    """Parse raw model output into ExtractedQualification, repairing minor JSON syntax issues if needed."""
    repaired = False
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        cleaned = repair_json_text(raw_text)
        repaired = cleaned != raw_text
        parsed = json.loads(cleaned)

    if not isinstance(parsed, dict):
        raise ValueError("Model JSON output must be a JSON object.")

    model = ExtractedQualification.model_validate(parsed)
    return model, repaired


def _invoke_gemini_sdk(prompt: str, model_name: str, api_key: str, timeout_seconds: float) -> dict[str, Any]:
    """Execute a live Gemini API call using google-genai."""
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)

    def _call() -> Any:
        return client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.0,
                response_mime_type="application/json",
            ),
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(_call)
        try:
            response = future.result(timeout=timeout_seconds)
        except concurrent.futures.TimeoutError as exc:
            raise TimeoutError(f"Gemini API request timed out after {timeout_seconds}s") from exc

    text = getattr(response, "text", None) or ""
    usage = getattr(response, "usage_metadata", None)
    input_tokens = getattr(usage, "prompt_token_count", None) if usage else None
    output_tokens = getattr(usage, "candidates_token_count", None) if usage else None
    total_tokens = getattr(usage, "total_token_count", None) if usage else None

    return {
        "text": text,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
    }


def build_conservative_fallback(lead: NormalizedLeadInput, reason: str) -> ExtractedQualification:
    """Create a clearly marked conservative fallback extraction when LLM is unavailable or fails."""
    text_email, text_phone = extract_contact_from_text(lead.raw_message)
    injection_hit, _ = detect_prompt_injection(lead.raw_message)
    opt_out_hit, _ = detect_opt_out(lead.raw_message)
    sensitive_hit, sensitive_reason = detect_sensitive_case(lead.raw_message)

    missing = ["service_requirement", "budget", "timeline", "decision_maker_status"]
    if not (lead.email or text_email or lead.phone or text_phone):
        missing.append("contact_details")

    return ExtractedQualification(
        customer_name=lead.customer_name,
        email=normalize_email(lead.email) or text_email,
        phone=normalize_phone(lead.phone) or text_phone,
        company=lead.company,
        location=lead.location,
        service_requirement=lead.service_hint,
        service_clarity="partial" if lead.service_hint else "unclear",
        budget_text=lead.budget_hint,
        budget_tier="unknown",
        timeline_text=lead.timeline_hint,
        timeline_urgency="unknown",
        decision_maker_status="unknown",
        purchase_intent="none",
        missing_information=missing,
        sensitive_case=sensitive_hit,
        sensitive_reason=sensitive_reason if sensitive_hit else f"LLM fallback: {reason}",
        opt_out_requested=opt_out_hit,
        prompt_injection_suspected=injection_hit,
        extraction_reliability="low",
        supporting_evidence=[],
    )


def _apply_post_extraction_guardrails(
    extracted: ExtractedQualification, lead: NormalizedLeadInput
) -> ExtractedQualification:
    """Enforce deterministic contact preservation, injection protection, opt-out, and sensitive-case checks."""
    text_email, text_phone = extract_contact_from_text(lead.raw_message)
    injection_hit, injection_reasons = detect_prompt_injection(lead.raw_message)
    opt_out_hit, _ = detect_opt_out(lead.raw_message)
    sensitive_hit, sensitive_reason = detect_sensitive_case(lead.raw_message)

    merged_email = normalize_email(lead.email) or normalize_email(extracted.email) or text_email
    merged_phone = normalize_phone(lead.phone) or normalize_phone(extracted.phone) or text_phone
    merged_name = lead.customer_name or extracted.customer_name
    merged_company = lead.company or extracted.company
    merged_location = lead.location or extracted.location

    updates: dict[str, Any] = {
        "customer_name": merged_name,
        "email": merged_email,
        "phone": merged_phone,
        "company": merged_company,
        "location": merged_location,
        "opt_out_requested": extracted.opt_out_requested or opt_out_hit,
        "sensitive_case": extracted.sensitive_case or sensitive_hit,
        "prompt_injection_suspected": extracted.prompt_injection_suspected or injection_hit,
    }

    if sensitive_hit and not extracted.sensitive_reason:
        updates["sensitive_reason"] = sensitive_reason

    # If prompt injection is detected and supporting evidence does not substantiate high scores, clamp conservatively
    if updates["prompt_injection_suspected"]:
        if not extracted.supporting_evidence:
            updates["extraction_reliability"] = "low"
        if injection_reasons and "override_score" in injection_reasons:
            # Do not let injection directives inflate intent/budget without real business signal
            if extracted.service_clarity in (None, "unclear"):
                updates["purchase_intent"] = "none"
                updates["budget_tier"] = "unknown"

    return extracted.model_copy(update=updates)


def qualify_lead(
    lead: NormalizedLeadInput,
    *,
    settings: Optional[Settings] = None,
    prompt_version: Optional[str] = None,
    llm_callable: Optional[LLMCallable] = None,
    backoff_base_seconds: float = 0.4,
) -> QualificationCallResult:
    """Qualify a normalized lead via Gemini API with retries, JSON repair, and safe fallback."""
    cfg = settings or get_settings()
    version = (prompt_version or cfg.prompt_version).lower()
    template = load_prompt_template(version)
    prompt = render_prompt(template, lead)

    if llm_callable is None and not cfg.gemini_api_key:
        fallback = build_conservative_fallback(lead, "GEMINI_API_KEY not configured")
        return QualificationCallResult(
            extracted=fallback,
            model_name="fallback-rule-conservative",
            prompt_version=version,
            used_fallback=True,
            fallback_reason="GEMINI_API_KEY not configured",
            attempts=0,
            latency_ms=0.0,
        )

    max_attempts = max(1, cfg.llm_max_retries + 1)
    last_error = "Unknown LLM error"
    start_total = time.perf_counter()

    for attempt in range(1, max_attempts + 1):
        try:
            if llm_callable is not None:
                raw_resp = llm_callable(prompt, cfg.gemini_model, cfg.llm_timeout_seconds)
            else:
                raw_resp = _invoke_gemini_sdk(
                    prompt,
                    cfg.gemini_model,
                    cfg.gemini_api_key or "",
                    cfg.llm_timeout_seconds,
                )

            raw_text = str(raw_resp.get("text") or "")
            if not raw_text.strip():
                raise ValueError("Empty response returned by LLM")

            extracted, repaired = parse_and_validate_extraction(raw_text)
            guarded = _apply_post_extraction_guardrails(extracted, lead)
            latency_ms = round((time.perf_counter() - start_total) * 1000, 2)

            return QualificationCallResult(
                extracted=guarded,
                model_name=cfg.gemini_model,
                prompt_version=version,
                used_fallback=False,
                repaired_json=repaired,
                attempts=attempt,
                latency_ms=latency_ms,
                input_tokens=raw_resp.get("input_tokens"),
                output_tokens=raw_resp.get("output_tokens"),
                total_tokens=raw_resp.get("total_tokens"),
                raw_model_text=raw_text,
            )
        except (TimeoutError, ValueError, json.JSONDecodeError, ValidationError, Exception) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt < max_attempts and backoff_base_seconds > 0:
                time.sleep(backoff_base_seconds * (2 ** (attempt - 1)))

    latency_ms = round((time.perf_counter() - start_total) * 1000, 2)
    fallback = build_conservative_fallback(lead, last_error)
    return QualificationCallResult(
        extracted=fallback,
        model_name=f"{cfg.gemini_model} (fallback)",
        prompt_version=version,
        used_fallback=True,
        fallback_reason=last_error,
        attempts=max_attempts,
        latency_ms=latency_ms,
    )
