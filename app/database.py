"""Lightweight SQLite CRM storage, deduplication, audit logging, and persistent error queue."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from app.guardrails import assert_valid_status_transition, normalize_email, normalize_phone
from app.schemas import LeadStatus, utc_now_iso


class DatabaseError(RuntimeError):
    """Raised when a CRM SQLite operation fails."""


class CRMDatabase:
    """SQLite-backed CRM and reliability store."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._memory_conn: Optional[sqlite3.Connection] = None
        if db_path == ":memory:":
            self._memory_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._memory_conn.row_factory = sqlite3.Row
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        if self._memory_conn is not None:
            conn = self._memory_conn
            try:
                yield conn
                conn.commit()
            except Exception as exc:
                conn.rollback()
                raise DatabaseError(str(exc)) from exc
        else:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            try:
                yield conn
                conn.commit()
            except Exception as exc:
                conn.rollback()
                raise DatabaseError(str(exc)) from exc
            finally:
                conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS leads (
                    lead_id TEXT PRIMARY KEY,
                    primary_source TEXT NOT NULL,
                    source_history TEXT NOT NULL,
                    customer_name TEXT,
                    handle TEXT,
                    email TEXT,
                    normalized_email TEXT,
                    phone TEXT,
                    normalized_phone TEXT,
                    company TEXT,
                    location TEXT,
                    extracted_json TEXT,
                    score INTEGER DEFAULT 0,
                    category TEXT,
                    confidence_score REAL DEFAULT 0.0,
                    confidence_level TEXT,
                    scoring_reason TEXT,
                    scoring_signals_json TEXT,
                    scoring_breakdown_json TEXT,
                    status TEXT NOT NULL,
                    assigned_owner TEXT NOT NULL,
                    followup_count INTEGER DEFAULT 0,
                    clarification_count INTEGER DEFAULT 0,
                    opt_out INTEGER DEFAULT 0,
                    sensitive_case INTEGER DEFAULT 0,
                    latest_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_leads_norm_email ON leads(normalized_email);
                CREATE INDEX IF NOT EXISTS idx_leads_norm_phone ON leads(normalized_phone);
                CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status);
                CREATE INDEX IF NOT EXISTS idx_leads_category ON leads(category);

                CREATE TABLE IF NOT EXISTS webhook_events (
                    event_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    lead_id TEXT,
                    payload_hash TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS activities (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id TEXT NOT NULL,
                    activity_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    details_json TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS clarifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id TEXT NOT NULL,
                    turn_number INTEGER NOT NULL,
                    direction TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS booking_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id TEXT NOT NULL,
                    preferred_slot TEXT,
                    booking_status TEXT NOT NULL,
                    notes TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id TEXT,
                    event_id TEXT,
                    masked_input TEXT NOT NULL,
                    masked_output TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    action TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    prompt_version TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS delivery_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    recipient_masked TEXT NOT NULL,
                    message TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error_message TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS error_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    error_type TEXT NOT NULL,
                    lead_id TEXT,
                    event_id TEXT,
                    payload_json TEXT NOT NULL,
                    error_message TEXT NOT NULL,
                    retry_count INTEGER DEFAULT 0,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    @staticmethod
    def compute_payload_hash(payload: dict[str, Any]) -> str:
        serialized = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def get_webhook_event(self, event_id: str) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM webhook_events WHERE event_id = ?", (event_id,)
            ).fetchone()
            return dict(row) if row else None

    def record_webhook_event(
        self, event_id: str, source: str, lead_id: Optional[str], payload_hash: str, status: str = "processed"
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO webhook_events (event_id, source, lead_id, payload_hash, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO UPDATE SET
                    lead_id = excluded.lead_id,
                    status = excluded.status
                """,
                (event_id, source, lead_id, payload_hash, status, now),
            )

    def find_duplicate_lead(
        self, email: Optional[str], phone: Optional[str]
    ) -> Optional[dict[str, Any]]:
        """Deduplicate across channels ONLY by normalized email or normalized phone (never by name)."""
        norm_email = normalize_email(email)
        norm_phone = normalize_phone(phone)
        if not norm_email and not norm_phone:
            return None

        clauses: list[str] = []
        params: list[str] = []
        if norm_email:
            clauses.append("normalized_email = ?")
            params.append(norm_email)
        if norm_phone:
            clauses.append("normalized_phone = ?")
            params.append(norm_phone)

        query = f"SELECT * FROM leads WHERE {' OR '.join(clauses)} ORDER BY created_at ASC LIMIT 1"
        with self.connect() as conn:
            row = conn.execute(query, tuple(params)).fetchone()
            return self._deserialize_lead(dict(row)) if row else None

    def create_lead(
        self,
        *,
        primary_source: str,
        event_id: str,
        customer_name: Optional[str],
        handle: Optional[str],
        email: Optional[str],
        phone: Optional[str],
        company: Optional[str],
        location: Optional[str],
        latest_message: str,
        status: LeadStatus = LeadStatus.NEW,
        assigned_owner: str = "AI Qualifier",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        lead_id = f"LD-{uuid.uuid4().hex[:8].upper()}"
        norm_email = normalize_email(email)
        norm_phone = normalize_phone(phone)
        source_history = [{"source": primary_source, "event_id": event_id, "timestamp": now}]

        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO leads (
                    lead_id, primary_source, source_history, customer_name, handle,
                    email, normalized_email, phone, normalized_phone, company, location,
                    status, assigned_owner, latest_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lead_id,
                    primary_source,
                    json.dumps(source_history),
                    customer_name,
                    handle,
                    norm_email or email,
                    norm_email,
                    phone,
                    norm_phone,
                    company,
                    location,
                    status.value,
                    assigned_owner,
                    latest_message,
                    now,
                    now,
                ),
            )
        return self.get_lead(lead_id)  # type: ignore[return-value]

    def merge_lead_contact_and_source(
        self,
        lead_id: str,
        *,
        source: str,
        event_id: str,
        customer_name: Optional[str],
        handle: Optional[str],
        email: Optional[str],
        phone: Optional[str],
        company: Optional[str],
        location: Optional[str],
        latest_message: str,
    ) -> dict[str, Any]:
        existing = self.get_lead(lead_id)
        if not existing:
            raise DatabaseError(f"Lead not found for merge: {lead_id}")

        now = utc_now_iso()
        history = list(existing["source_history"])
        history.append({"source": source, "event_id": event_id, "timestamp": now})

        new_email = existing["email"] or normalize_email(email) or email
        new_norm_email = existing["normalized_email"] or normalize_email(email)
        new_phone = existing["phone"] or phone
        new_norm_phone = existing["normalized_phone"] or normalize_phone(phone)

        with self.connect() as conn:
            conn.execute(
                """
                UPDATE leads SET
                    source_history = ?,
                    customer_name = COALESCE(customer_name, ?),
                    handle = COALESCE(handle, ?),
                    email = ?,
                    normalized_email = ?,
                    phone = ?,
                    normalized_phone = ?,
                    company = COALESCE(company, ?),
                    location = COALESCE(location, ?),
                    latest_message = ?,
                    updated_at = ?
                WHERE lead_id = ?
                """,
                (
                    json.dumps(history),
                    customer_name,
                    handle,
                    new_email,
                    new_norm_email,
                    new_phone,
                    new_norm_phone,
                    company,
                    location,
                    latest_message,
                    now,
                    lead_id,
                ),
            )
        return self.get_lead(lead_id)  # type: ignore[return-value]

    def update_lead_qualification(
        self,
        lead_id: str,
        *,
        extracted: dict[str, Any],
        score: int,
        category: str,
        confidence_score: float,
        confidence_level: str,
        scoring_reason: str,
        scoring_signals: list[str],
        scoring_breakdown: dict[str, Any],
        status: LeadStatus,
        assigned_owner: str,
        opt_out: bool,
        sensitive_case: bool,
        customer_name: Optional[str] = None,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        company: Optional[str] = None,
        location: Optional[str] = None,
        increment_followup: bool = False,
        increment_clarification: bool = False,
    ) -> dict[str, Any]:
        existing = self.get_lead(lead_id)
        if not existing:
            raise DatabaseError(f"Lead not found: {lead_id}")

        current_status = LeadStatus(existing["status"])
        assert_valid_status_transition(current_status, status)

        now = utc_now_iso()
        norm_email = existing["normalized_email"] or normalize_email(email)
        norm_phone = existing["normalized_phone"] or normalize_phone(phone)

        with self.connect() as conn:
            conn.execute(
                """
                UPDATE leads SET
                    customer_name = COALESCE(?, customer_name),
                    email = COALESCE(?, email),
                    normalized_email = ?,
                    phone = COALESCE(?, phone),
                    normalized_phone = ?,
                    company = COALESCE(?, company),
                    location = COALESCE(?, location),
                    extracted_json = ?,
                    score = ?,
                    category = ?,
                    confidence_score = ?,
                    confidence_level = ?,
                    scoring_reason = ?,
                    scoring_signals_json = ?,
                    scoring_breakdown_json = ?,
                    status = ?,
                    assigned_owner = ?,
                    opt_out = ?,
                    sensitive_case = ?,
                    followup_count = followup_count + ?,
                    clarification_count = clarification_count + ?,
                    updated_at = ?
                WHERE lead_id = ?
                """,
                (
                    customer_name,
                    normalize_email(email) or email,
                    norm_email,
                    phone,
                    norm_phone,
                    company,
                    location,
                    json.dumps(extracted),
                    score,
                    category,
                    confidence_score,
                    confidence_level,
                    scoring_reason,
                    json.dumps(scoring_signals),
                    json.dumps(scoring_breakdown),
                    status.value,
                    assigned_owner,
                    1 if (opt_out or existing["opt_out"]) else 0,
                    1 if (sensitive_case or existing["sensitive_case"]) else 0,
                    1 if increment_followup else 0,
                    1 if increment_clarification else 0,
                    now,
                    lead_id,
                ),
            )
        return self.get_lead(lead_id)  # type: ignore[return-value]

    def transition_lead_status(
        self,
        lead_id: str,
        new_status: LeadStatus,
        *,
        assigned_owner: Optional[str] = None,
        category_override: Optional[str] = None,
    ) -> dict[str, Any]:
        existing = self.get_lead(lead_id)
        if not existing:
            raise DatabaseError(f"Lead not found: {lead_id}")

        current_status = LeadStatus(existing["status"])
        assert_valid_status_transition(current_status, new_status)

        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE leads SET
                    status = ?,
                    assigned_owner = COALESCE(?, assigned_owner),
                    category = COALESCE(?, category),
                    updated_at = ?
                WHERE lead_id = ?
                """,
                (new_status.value, assigned_owner, category_override, now, lead_id),
            )
        return self.get_lead(lead_id)  # type: ignore[return-value]

    def get_lead(self, lead_id: str) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM leads WHERE lead_id = ?", (lead_id,)).fetchone()
            return self._deserialize_lead(dict(row)) if row else None

    def list_leads(
        self,
        *,
        search: Optional[str] = None,
        category: Optional[str] = None,
        status: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if category and category != "All":
            clauses.append("category = ?")
            params.append(category)
        if status and status != "All":
            clauses.append("status = ?")
            params.append(status)
        if search:
            like = f"%{search.strip()}%"
            clauses.append(
                "(lead_id LIKE ? OR COALESCE(customer_name, '') LIKE ? OR COALESCE(email, '') LIKE ? "
                "OR COALESCE(phone, '') LIKE ? OR COALESCE(company, '') LIKE ? OR COALESCE(latest_message, '') LIKE ?)"
            )
            params.extend([like, like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM leads {where_sql} ORDER BY updated_at DESC", tuple(params)
            ).fetchall()
            return [self._deserialize_lead(dict(r)) for r in rows]

    def add_activity(
        self, lead_id: str, activity_type: str, actor: str, summary: str, details: Optional[dict[str, Any]] = None
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO activities (lead_id, activity_type, actor, summary, details_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (lead_id, activity_type, actor, summary, json.dumps(details or {}), now),
            )

    def get_activities(self, lead_id: Optional[str] = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if lead_id:
                rows = conn.execute(
                    "SELECT * FROM activities WHERE lead_id = ? ORDER BY id DESC LIMIT ?",
                    (lead_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM activities ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["details"] = json.loads(item.pop("details_json") or "{}")
                result.append(item)
            return result

    def add_clarification(self, lead_id: str, turn_number: int, direction: str, message: str) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO clarifications (lead_id, turn_number, direction, message, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (lead_id, turn_number, direction, message, now),
            )

    def get_clarifications(self, lead_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM clarifications WHERE lead_id = ? ORDER BY id ASC", (lead_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def upsert_booking_request(
        self, lead_id: str, booking_status: str, preferred_slot: Optional[str] = None, notes: str = ""
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM booking_requests WHERE lead_id = ? ORDER BY id DESC LIMIT 1",
                (lead_id,),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE booking_requests
                    SET preferred_slot = COALESCE(?, preferred_slot),
                        booking_status = ?,
                        notes = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (preferred_slot, booking_status, notes, now, existing["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO booking_requests (lead_id, preferred_slot, booking_status, notes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (lead_id, preferred_slot, booking_status, notes, now, now),
                )
            row = conn.execute(
                "SELECT * FROM booking_requests WHERE lead_id = ? ORDER BY id DESC LIMIT 1",
                (lead_id,),
            ).fetchone()
            return dict(row)

    def get_booking_requests(self, lead_id: Optional[str] = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if lead_id:
                rows = conn.execute(
                    "SELECT * FROM booking_requests WHERE lead_id = ? ORDER BY id DESC", (lead_id,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM booking_requests ORDER BY id DESC").fetchall()
            return [dict(r) for r in rows]

    def add_audit_log(
        self,
        *,
        lead_id: Optional[str],
        event_id: Optional[str],
        masked_input: str,
        masked_output: str,
        decision: str,
        action: str,
        model_name: str,
        prompt_version: str,
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (
                    lead_id, event_id, masked_input, masked_output,
                    decision, action, model_name, prompt_version, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lead_id,
                    event_id,
                    masked_input,
                    masked_output,
                    decision,
                    action,
                    model_name,
                    prompt_version,
                    now,
                ),
            )

    def get_audit_logs(self, lead_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if lead_id:
                rows = conn.execute(
                    "SELECT * FROM audit_logs WHERE lead_id = ? ORDER BY id DESC LIMIT ?",
                    (lead_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            return [dict(r) for r in rows]

    def add_delivery_log(
        self,
        *,
        lead_id: str,
        channel: str,
        action_type: str,
        recipient_masked: str,
        message: str,
        status: str,
        error_message: Optional[str] = None,
    ) -> int:
        now = utc_now_iso()
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO delivery_logs (
                    lead_id, channel, action_type, recipient_masked,
                    message, status, error_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (lead_id, channel, action_type, recipient_masked, message, status, error_message, now),
            )
            return int(cursor.lastrowid)

    def get_delivery_logs(self, lead_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if lead_id:
                rows = conn.execute(
                    "SELECT * FROM delivery_logs WHERE lead_id = ? ORDER BY id DESC LIMIT ?",
                    (lead_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM delivery_logs ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            return [dict(r) for r in rows]

    def enqueue_error(
        self,
        *,
        error_type: str,
        lead_id: Optional[str],
        event_id: Optional[str],
        payload: dict[str, Any],
        error_message: str,
    ) -> int:
        now = utc_now_iso()
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO error_queue (
                    error_type, lead_id, event_id, payload_json,
                    error_message, retry_count, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 0, 'OPEN', ?, ?)
                """,
                (error_type, lead_id, event_id, json.dumps(payload, default=str), error_message, now, now),
            )
            return int(cursor.lastrowid)

    def get_error_queue(self, status: Optional[str] = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM error_queue WHERE status = ? ORDER BY id DESC", (status,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM error_queue ORDER BY id DESC").fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["payload"] = json.loads(item.pop("payload_json") or "{}")
                result.append(item)
            return result

    def update_error_queue_item(self, error_id: int, status: str, increment_retry: bool = True) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE error_queue
                SET status = ?,
                    retry_count = retry_count + ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (status, 1 if increment_retry else 0, now, error_id),
            )

    def get_overview_metrics(self) -> dict[str, Any]:
        with self.connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
            hot = conn.execute("SELECT COUNT(*) FROM leads WHERE category = 'Hot'").fetchone()[0]
            warm = conn.execute("SELECT COUNT(*) FROM leads WHERE category = 'Warm'").fetchone()[0]
            cold = conn.execute("SELECT COUNT(*) FROM leads WHERE category = 'Cold'").fetchone()[0]
            review_queue = conn.execute(
                "SELECT COUNT(*) FROM leads WHERE status = 'NEEDS_REVIEW'"
            ).fetchone()[0]
            opted_out = conn.execute("SELECT COUNT(*) FROM leads WHERE opt_out = 1").fetchone()[0]
            booking_pending = conn.execute(
                "SELECT COUNT(*) FROM booking_requests WHERE booking_status = 'AWAITING_SLOT'"
            ).fetchone()[0]
            booking_requested = conn.execute(
                "SELECT COUNT(*) FROM booking_requests WHERE booking_status = 'REQUEST_RECORDED_SIMULATED'"
            ).fetchone()[0]
            open_errors = conn.execute(
                "SELECT COUNT(*) FROM error_queue WHERE status = 'OPEN'"
            ).fetchone()[0]

        conversion_rate = round((booking_requested / hot) * 100, 1) if hot > 0 else 0.0
        return {
            "total_leads": total,
            "hot_leads": hot,
            "warm_leads": warm,
            "cold_leads": cold,
            "human_review_queue": review_queue,
            "opted_out_leads": opted_out,
            "booking_pending": booking_pending,
            "booking_requests_recorded": booking_requested,
            "hot_to_booking_request_pct": conversion_rate,
            "open_errors": open_errors,
        }

    @staticmethod
    def _deserialize_lead(row: dict[str, Any]) -> dict[str, Any]:
        row["source_history"] = json.loads(row.get("source_history") or "[]")
        row["extracted"] = json.loads(row.pop("extracted_json") or "null")
        row["scoring_signals"] = json.loads(row.pop("scoring_signals_json") or "[]")
        row["scoring_breakdown"] = json.loads(row.pop("scoring_breakdown_json") or "{}")
        row["opt_out"] = bool(row.get("opt_out"))
        row["sensitive_case"] = bool(row.get("sensitive_case"))
        return row
