"""FastAPI backend exposing webhooks, CRM endpoints, human review, metrics, and error recovery."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, Query

from app.config import Settings, get_settings
from app.database import CRMDatabase, DatabaseError
from app.schemas import (
    CustomerReplyRequest,
    HumanReviewDecisionRequest,
    InstagramMessagePayload,
    ProcessLeadResponse,
    StatusUpdateRequest,
    WebsiteEnquiryPayload,
)
from app.workflow import (
    SAMPLE_SCENARIOS,
    handle_no_reply_conservative,
    normalize_instagram_payload,
    normalize_website_payload,
    process_customer_reply,
    process_normalized_lead,
    resolve_human_review,
    retry_error_queue_item,
)


def create_app(db_path: Optional[str] = None) -> FastAPI:
    """Create a FastAPI application instance bound to the configured SQLite database."""
    application = FastAPI(
        title="LeadPilot AI — Intelligent Lead Qualification & Automation API",
        version="1.0.0",
        description="Lightweight FastAPI + Gemini + SQLite CRM pipeline for Prewise Digital.",
    )

    def get_db() -> CRMDatabase:
        cfg = get_settings(db_path_override=db_path)
        return CRMDatabase(cfg.database_path)

    def get_cfg() -> Settings:
        return get_settings(db_path_override=db_path)

    @application.get("/health")
    def health(cfg: Settings = Depends(get_cfg)) -> dict[str, Any]:
        return {
            "status": "ok",
            "model": cfg.gemini_model,
            "prompt_version": cfg.prompt_version,
            "llm_configured": bool(cfg.gemini_api_key),
        }

    @application.get("/samples")
    def get_sample_scenarios() -> list[dict[str, Any]]:
        return SAMPLE_SCENARIOS

    @application.post("/webhooks/instagram", response_model=ProcessLeadResponse)
    def ingest_instagram_lead(
        payload: InstagramMessagePayload,
        db: CRMDatabase = Depends(get_db),
        cfg: Settings = Depends(get_cfg),
    ) -> ProcessLeadResponse:
        normalized = normalize_instagram_payload(payload)
        try:
            return process_normalized_lead(normalized, db=db, settings=cfg)
        except DatabaseError as exc:
            raise HTTPException(status_code=500, detail=f"CRM storage error: {exc}") from exc

    @application.post("/webhooks/website", response_model=ProcessLeadResponse)
    def ingest_website_lead(
        payload: WebsiteEnquiryPayload,
        db: CRMDatabase = Depends(get_db),
        cfg: Settings = Depends(get_cfg),
    ) -> ProcessLeadResponse:
        normalized = normalize_website_payload(payload)
        try:
            return process_normalized_lead(normalized, db=db, settings=cfg)
        except DatabaseError as exc:
            raise HTTPException(status_code=500, detail=f"CRM storage error: {exc}") from exc

    @application.get("/leads")
    def list_leads(
        search: Optional[str] = Query(default=None),
        category: Optional[str] = Query(default=None),
        status: Optional[str] = Query(default=None),
        db: CRMDatabase = Depends(get_db),
    ) -> list[dict[str, Any]]:
        return db.list_leads(search=search, category=category, status=status)

    @application.get("/leads/{lead_id}")
    def get_lead_detail(lead_id: str, db: CRMDatabase = Depends(get_db)) -> dict[str, Any]:
        lead = db.get_lead(lead_id)
        if not lead:
            raise HTTPException(status_code=404, detail="Lead not found")
        return {
            "lead": lead,
            "activities": db.get_activities(lead_id),
            "clarifications": db.get_clarifications(lead_id),
            "booking_requests": db.get_booking_requests(lead_id),
            "delivery_logs": db.get_delivery_logs(lead_id),
            "audit_logs": db.get_audit_logs(lead_id),
        }

    @application.post("/leads/{lead_id}/reply", response_model=ProcessLeadResponse)
    def submit_customer_reply(
        lead_id: str,
        payload: CustomerReplyRequest,
        db: CRMDatabase = Depends(get_db),
        cfg: Settings = Depends(get_cfg),
    ) -> ProcessLeadResponse:
        try:
            return process_customer_reply(lead_id, payload, db=db, settings=cfg)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.post("/leads/{lead_id}/no-reply")
    def trigger_no_reply(lead_id: str, db: CRMDatabase = Depends(get_db)) -> dict[str, Any]:
        try:
            return handle_no_reply_conservative(lead_id, db=db)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.post("/leads/{lead_id}/review")
    def submit_human_review(
        lead_id: str,
        payload: HumanReviewDecisionRequest,
        db: CRMDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        try:
            return resolve_human_review(lead_id, payload, db=db)
        except ValueError as exc:
            status_code = 404 if "not found" in str(exc).lower() else 400
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    @application.post("/leads/{lead_id}/status")
    def update_lead_status(
        lead_id: str,
        payload: StatusUpdateRequest,
        db: CRMDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        try:
            updated = db.transition_lead_status(lead_id, payload.new_status)
            db.add_activity(
                lead_id,
                "STATUS_UPDATED",
                payload.actor,
                f"Status updated to {payload.new_status.value}. {payload.note}".strip(),
            )
            return updated
        except ValueError as exc:
            status_code = 404 if "not found" in str(exc).lower() else 400
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    @application.get("/metrics")
    def get_metrics(db: CRMDatabase = Depends(get_db)) -> dict[str, Any]:
        return {
            "overview": db.get_overview_metrics(),
            "recent_activities": db.get_activities(limit=20),
            "booking_requests": db.get_booking_requests(),
            "delivery_logs": db.get_delivery_logs(limit=20),
        }

    @application.get("/audit-logs")
    def get_audit_logs(
        lead_id: Optional[str] = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        db: CRMDatabase = Depends(get_db),
    ) -> list[dict[str, Any]]:
        return db.get_audit_logs(lead_id=lead_id, limit=limit)

    @application.get("/error-queue")
    def get_error_queue(
        status: Optional[str] = Query(default=None),
        db: CRMDatabase = Depends(get_db),
    ) -> list[dict[str, Any]]:
        return db.get_error_queue(status=status)

    @application.post("/error-queue/{error_id}/retry")
    def retry_error_item(
        error_id: int,
        db: CRMDatabase = Depends(get_db),
        cfg: Settings = Depends(get_cfg),
    ) -> dict[str, Any]:
        try:
            return retry_error_queue_item(error_id, db=db, settings=cfg)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return application


app = create_app()
