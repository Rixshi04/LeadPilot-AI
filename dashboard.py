"""LeadPilot AI — Lightweight CRM & Lead Qualification Dashboard (Streamlit)."""

from __future__ import annotations

import json
import os
import hmac
import logging
from pathlib import Path
from typing import Any, Optional

import httpx
import pandas as pd
import streamlit as st

from app.config import REPO_ROOT, get_settings
from app.database import CRMDatabase
from app.schemas import (
    CustomerReplyRequest,
    HumanReviewDecisionRequest,
    InstagramMessagePayload,
    LeadCategory,
    LeadStatus,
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

st.set_page_config(
    page_title="LeadPilot AI — Prewise Digital CRM",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Subtle, clean CRM styling (neutral background, navy/charcoal text, restrained accents)
st.markdown(
    """
    <style>
    .stApp {
        background-color: #F8FAFC;
        color: #0F172A;
    }
    section[data-testid="stSidebar"] {
        background-color: #0F172A;
        color: #F8FAFC;
    }
    section[data-testid="stSidebar"] * {
        color: #E2E8F0;
    }
    div[data-testid="stMetric"] {
        background-color: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 8px;
        padding: 12px 16px;
    }
    .crm-card {
        background-color: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 8px;
        padding: 16px;
        margin-bottom: 12px;
    }
    .badge {
        display: inline-block;
        padding: 2px 10px;
        border-radius: 12px;
        font-size: 0.78rem;
        font-weight: 600;
    }
    .badge-hot { background-color: #FEE2E2; color: #991B1B; }
    .badge-warm { background-color: #FEF3C7; color: #92400E; }
    .badge-cold { background-color: #E2E8F0; color: #334155; }
    .badge-review { background-color: #DBEAFE; color: #1E40AF; }
    </style>
    """,
    unsafe_allow_html=True,
)


def _get_backend_client() -> tuple[Optional[str], bool, dict[str, Any]]:
    cfg = get_settings()
    try:
        resp = httpx.get(f"{cfg.api_base_url}/health", timeout=1.5)
        if resp.status_code == 200:
            return cfg.api_base_url, True, resp.json()
    except Exception:
        pass
    return None, False, {
        "model": cfg.gemini_model,
        "prompt_version": cfg.prompt_version,
        "llm_configured": bool(cfg.gemini_api_key),
    }


def _get_db() -> CRMDatabase:
    cfg = get_settings()
    return CRMDatabase(cfg.database_path)


def _api_or_local_submit_instagram(payload: dict[str, Any], api_url: Optional[str]) -> dict[str, Any]:
    if api_url:
        resp = httpx.post(f"{api_url}/webhooks/instagram", json=payload, timeout=30.0)
        resp.raise_for_status()
        return resp.json()
    norm = normalize_instagram_payload(InstagramMessagePayload.model_validate(payload))
    return process_normalized_lead(norm, db=_get_db()).model_dump()


def _api_or_local_submit_website(payload: dict[str, Any], api_url: Optional[str]) -> dict[str, Any]:
    if api_url:
        resp = httpx.post(f"{api_url}/webhooks/website", json=payload, timeout=30.0)
        resp.raise_for_status()
        return resp.json()
    norm = normalize_website_payload(WebsiteEnquiryPayload.model_validate(payload))
    return process_normalized_lead(norm, db=_get_db()).model_dump()


def _api_or_local_reply(lead_id: str, message: str, api_url: Optional[str]) -> dict[str, Any]:
    if api_url:
        resp = httpx.post(f"{api_url}/leads/{lead_id}/reply", json={"message": message}, timeout=30.0)
        resp.raise_for_status()
        return resp.json()
    return process_customer_reply(
        lead_id, CustomerReplyRequest(message=message), db=_get_db()
    ).model_dump()


def _api_or_local_no_reply(lead_id: str, api_url: Optional[str]) -> dict[str, Any]:
    if api_url:
        resp = httpx.post(f"{api_url}/leads/{lead_id}/no-reply", timeout=15.0)
        resp.raise_for_status()
        return resp.json()
    return handle_no_reply_conservative(lead_id, db=_get_db())


def _api_or_local_review(
    lead_id: str,
    reviewer: str,
    note: str,
    new_status: LeadStatus,
    override_category: Optional[LeadCategory],
    api_url: Optional[str],
) -> dict[str, Any]:
    body = {
        "reviewer": reviewer,
        "resolution_note": note,
        "new_status": new_status.value,
        "override_category": override_category.value if override_category else None,
    }
    if api_url:
        resp = httpx.post(f"{api_url}/leads/{lead_id}/review", json=body, timeout=15.0)
        resp.raise_for_status()
        return resp.json()
    return resolve_human_review(
        lead_id,
        HumanReviewDecisionRequest.model_validate(body),
        db=_get_db(),
    )


def _category_badge(category: Optional[str]) -> str:
    cat = category or "Cold"
    cls = {"Hot": "badge-hot", "Warm": "badge-warm", "Cold": "badge-cold"}.get(cat, "badge-cold")
    return f'<span class="badge {cls}">{cat}</span>'


def render_overview(db: CRMDatabase) -> None:
    st.title("Overview")
    st.caption("Real-time CRM metrics, lead distribution, and recent qualification activity.")

    metrics = db.get_overview_metrics()
    r1_col1, r1_col2, r1_col3 = st.columns(3)
    r1_col1.metric("Total Leads", metrics["total_leads"])
    r1_col2.metric("Hot Leads", metrics["hot_leads"])
    r1_col3.metric("Warm Leads", metrics["warm_leads"])

    r2_col1, r2_col2, r2_col3 = st.columns(3)
    r2_col1.metric("Cold Leads", metrics["cold_leads"])
    r2_col2.metric("Human Review Queue", metrics["human_review_queue"])
    r2_col3.metric("Booking Requests", metrics["booking_requests_recorded"])

    left, right = st.columns([1.1, 1.4])
    with left:
        st.subheader("Lead Distribution")
        dist_df = pd.DataFrame(
            {
                "Category": ["Hot", "Warm", "Cold"],
                "Count": [metrics["hot_leads"], metrics["warm_leads"], metrics["cold_leads"]],
            }
        ).set_index("Category")
        st.bar_chart(dist_df, color="#1E3A8A")

        st.markdown(
            f"""
            <div class="crm-card">
                <strong>Booking & Funnel Stats (Simulated)</strong><br/>
                • Awaiting Slot Selection: <strong>{metrics['booking_pending']}</strong><br/>
                • Booking Requests Recorded: <strong>{metrics['booking_requests_recorded']}</strong><br/>
                • Hot-to-Booking-Request Rate: <strong>{metrics['hot_to_booking_request_pct']}%</strong><br/>
                • Opted-Out Leads: <strong>{metrics['opted_out_leads']}</strong> | Open Errors: <strong>{metrics['open_errors']}</strong>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with right:
        st.subheader("Recent Activity")
        activities = db.get_activities(limit=15)
        if not activities:
            st.info("No activity recorded yet. Submit a lead in the Lead Simulator to begin.")
        else:
            act_df = pd.DataFrame(activities)[
                ["created_at", "lead_id", "activity_type", "actor", "summary"]
            ]
            st.dataframe(act_df, use_container_width=True, hide_index=True)


def render_lead_simulator(db: CRMDatabase, api_url: Optional[str], health: dict[str, Any]) -> None:
    st.title("Lead Simulator")
    st.caption(
        "Simulate inbound Instagram DMs or Website enquiries through the real Capture → Qualify → Store → Score → Act pipeline. "
        "Outbound messages and booking confirmations are simulated locally."
    )

    if not health.get("llm_configured"):
        st.info("Automatic qualification is limited; uncertain leads are sent for human review.")

    # Sample scenario loader
    sample_labels = ["Custom Input"] + [item["label"] for item in SAMPLE_SCENARIOS]
    selected_label = st.selectbox("Load Synthetic Sample Scenario", sample_labels)

    if st.button("Load Selected Sample", disabled=(selected_label == "Custom Input")):
        chosen = next(s for s in SAMPLE_SCENARIOS if s["label"] == selected_label)
        p = chosen["payload"]
        st.session_state["sim_source"] = chosen["source"]
        st.session_state["sim_event_id"] = p["event_id"]
        if chosen["source"] == "instagram":
            st.session_state["sim_name"] = p.get("sender_name") or ""
            st.session_state["sim_handle"] = p.get("sender_handle") or ""
            st.session_state["sim_email"] = p.get("email") or ""
            st.session_state["sim_phone"] = p.get("phone") or ""
            st.session_state["sim_company"] = ""
            st.session_state["sim_location"] = ""
            st.session_state["sim_service"] = ""
            st.session_state["sim_budget"] = ""
            st.session_state["sim_timeline"] = ""
            st.session_state["sim_message"] = p.get("message_text") or ""
        else:
            st.session_state["sim_name"] = p.get("name") or ""
            st.session_state["sim_handle"] = ""
            st.session_state["sim_email"] = p.get("email") or ""
            st.session_state["sim_phone"] = p.get("phone") or ""
            st.session_state["sim_company"] = p.get("company") or ""
            st.session_state["sim_location"] = p.get("location") or ""
            st.session_state["sim_service"] = p.get("service") or ""
            st.session_state["sim_budget"] = p.get("budget") or ""
            st.session_state["sim_timeline"] = p.get("timeline") or ""
            st.session_state["sim_message"] = p.get("message") or ""

    source = st.radio(
        "Inbound Source",
        options=["website", "instagram"],
        horizontal=True,
        index=0 if st.session_state.get("sim_source", "website") == "website" else 1,
    )

    with st.form("lead_sim_form"):
        c1, c2, c3 = st.columns(3)
        event_id = c1.text_input(
            "Unique Event ID (for webhook idempotency)",
            value=st.session_state.get("sim_event_id", f"{source[:3]}-demo-001"),
        )
        name = c2.text_input("Customer Name", value=st.session_state.get("sim_name", ""))
        email = c3.text_input("Email", value=st.session_state.get("sim_email", ""))

        c4, c5, c6 = st.columns(3)
        phone = c4.text_input("Phone", value=st.session_state.get("sim_phone", ""))
        if source == "instagram":
            handle = c5.text_input("Instagram Handle", value=st.session_state.get("sim_handle", "@demo_user"))
            company = c6.text_input("Company (optional)", value=st.session_state.get("sim_company", ""))
            location = ""
            service = ""
            budget = ""
            timeline = ""
        else:
            company = c5.text_input("Company", value=st.session_state.get("sim_company", ""))
            location = c6.text_input("Location", value=st.session_state.get("sim_location", ""))
            c7, c8, c9 = st.columns(3)
            service = c7.text_input("Service (Form Field)", value=st.session_state.get("sim_service", ""))
            budget = c8.text_input("Budget (Form Field)", value=st.session_state.get("sim_budget", ""))
            timeline = c9.text_input("Timeline (Form Field)", value=st.session_state.get("sim_timeline", ""))
            handle = ""

        message = st.text_area(
            "Customer Message",
            value=st.session_state.get("sim_message", ""),
            height=120,
            placeholder="Enter customer enquiry message (supports English, Hinglish, Tamil-English)...",
        )

        submitted = st.form_submit_button("Process Lead Through Workflow", type="primary")

    if submitted:
        if not message.strip() or not event_id.strip():
            st.error("Both Event ID and Customer Message are required.")
        else:
            if source == "instagram":
                payload = {
                    "event_id": event_id.strip(),
                    "sender_handle": (handle or "@unknown_handle").strip(),
                    "sender_name": name.strip() or None,
                    "message_text": message.strip(),
                    "email": email.strip() or None,
                    "phone": phone.strip() or None,
                }
                result = _api_or_local_submit_instagram(payload, api_url)
            else:
                payload = {
                    "event_id": event_id.strip(),
                    "name": name.strip() or None,
                    "email": email.strip() or None,
                    "phone": phone.strip() or None,
                    "company": company.strip() or None,
                    "location": location.strip() or None,
                    "service": service.strip() or None,
                    "budget": budget.strip() or None,
                    "timeline": timeline.strip() or None,
                    "message": message.strip(),
                }
                result = _api_or_local_submit_website(payload, api_url)
            st.session_state["last_sim_result"] = result

    result = st.session_state.get("last_sim_result")
    if result:
        st.divider()
        st.subheader(f"Workflow Result — Lead `{result['lead_id']}`")
        if result.get("duplicate_event"):
            st.info(result["action_message"])
            return
        if result.get("deduplicated_existing_lead"):
            st.info("Cross-channel deduplication matched an existing lead via normalized email/phone.")
        if result.get("used_llm_fallback"):
            st.warning("Conservative fallback was used (LLM unavailable or unconfigured).")

        scoring = result.get("scoring") or {}
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Lead Score", f"{scoring.get('score', 0)} / 100")
        m2.metric("Category", scoring.get("category", "N/A"))
        m3.metric(
            "Confidence",
            f"{scoring.get('confidence_score', 0):.2f} ({scoring.get('confidence_level', 'n/a')})",
        )
        m4.metric("Assigned Action", result.get("action", "N/A"))

        st.markdown(f"**Status:** `{result.get('status')}` | **Owner:** `{result.get('assigned_owner')}` | **Delivery (Simulated):** `{result.get('delivery_status')}`")
        st.success(f"**Action Output:** {result.get('action_message')}")
        st.markdown(f"**Scoring Explanation:** {scoring.get('reason', '')}")

        c_left, c_right = st.columns(2)
        with c_left:
            st.markdown("**Qualification details**")
            for field, value in (result.get("extracted") or {}).items():
                if value is not None and value != "":
                    st.write(f"{field.replace('_', ' ').title()}: {value}")
        with c_right:
            st.markdown("**Score Breakdown & Signals**")
            for field, value in (scoring.get("breakdown") or {}).items():
                st.write(f"{field.replace('_', ' ').title()}: {value}")
            for sig in scoring.get("signals") or []:
                st.write(f"- {sig}")

        # Interactive Reply / Booking / Clarification Simulator
        if result.get("status") in {"BOOKING_PENDING", "QUALIFYING"}:
            st.divider()
            st.subheader("Simulate Customer Reply")
            placeholder = (
                "e.g., Tomorrow at 4:00 PM IST works well"
                if result.get("status") == "BOOKING_PENDING"
                else "e.g., Budget is around INR 1.5 Lakhs and we want to launch in 3 weeks. I am the founder."
            )
            reply_text = st.text_input("Customer Reply Message", placeholder=placeholder, key="sim_reply_input")
            col_r1, col_r2 = st.columns([1, 1])
            if col_r1.button("Send Customer Reply"):
                if reply_text.strip():
                    reply_res = _api_or_local_reply(result["lead_id"], reply_text.strip(), api_url)
                    st.session_state["last_sim_result"] = reply_res
                    st.rerun()
                else:
                    st.warning("Enter a reply message first.")
            if result.get("status") == "QUALIFYING" and col_r2.button("Simulate No Reply (Score Conservatively)"):
                updated = _api_or_local_no_reply(result["lead_id"], api_url)
                st.info(
                    f"No reply handled conservatively: Status -> {updated['status']}, Owner -> {updated['assigned_owner']}"
                )


def render_crm(db: CRMDatabase, api_url: Optional[str]) -> None:
    st.title("CRM")
    st.caption("Search, filter, and inspect stored leads, clarification threads, booking requests, and delivery logs.")

    f1, f2, f3 = st.columns([2, 1, 1])
    search = f1.text_input("Search by Lead ID, Name, Email, Phone, Company, or Message")
    cat_filter = f2.selectbox("Category", ["All", "Hot", "Warm", "Cold"])
    status_filter = f3.selectbox(
        "Status",
        ["All"] + [s.value for s in LeadStatus],
    )

    leads = db.list_leads(search=search or None, category=cat_filter, status=status_filter)
    if not leads:
        st.info("No leads match the current filters.")
        return

    table_rows = [
        {
            "Lead ID": l["lead_id"],
            "Name": l["customer_name"] or "-",
            "Source": l["primary_source"],
            "Email": l["email"] or "-",
            "Phone": l["phone"] or "-",
            "Score": l["score"],
            "Category": l["category"] or "-",
            "Confidence": f"{l['confidence_score']:.2f} ({l['confidence_level']})",
            "Status": l["status"],
            "Owner": l["assigned_owner"],
            "Updated": l["updated_at"][:19],
        }
        for l in leads
    ]
    st.dataframe(pd.DataFrame(table_rows), use_container_width=True, hide_index=True)

    st.divider()
    selected_id = st.selectbox("Inspect Lead Details", [l["lead_id"] for l in leads])
    lead = db.get_lead(selected_id)
    if not lead:
        return

    st.subheader(f"{lead['lead_id']} — {lead['customer_name'] or 'Unnamed Lead'} · {lead['category'] or 'Unclassified'}")
    st.write(
        f"**Status:** `{lead['status']}` | **Owner:** `{lead['assigned_owner']}` | "
        f"**Score:** `{lead['score']}/100` | **Confidence:** `{lead['confidence_score']:.2f} ({lead['confidence_level']})` | "
        f"**Opt-Out:** `{lead['opt_out']}` | **Sensitive:** `{lead['sensitive_case']}`"
    )
    st.write(f"**Scoring Reason:** {lead['scoring_reason']}")

    t1, t2, t3, t4, t5 = st.tabs(
        ["Qualification & Sources", "Clarification & Booking", "Activity History", "Follow-up History", "Status Update"]
    )

    with t1:
        c1, c2 = st.columns(2)
        c1.markdown("**Extracted Fields**")
        for field, value in (lead.get("extracted") or {}).items():
            if value is not None and value != "":
                c1.write(f"{field.replace('_', ' ').title()}: {value}")
        c2.markdown("**Source History & Breakdown**")
        c2.write(lead.get("scoring_reason") or "Not yet scored")

    with t2:
        clarifications = db.get_clarifications(selected_id)
        if clarifications:
            st.markdown("**Clarification Conversation**")
            for item in clarifications:
                speaker = "AI Qualifier" if item["direction"] == "outbound_question" else "Customer"
                st.write(f"- **[{speaker}]** ({item['created_at'][:19]}): {item['message']}")
        else:
            st.info("No clarification messages for this lead.")

        bookings = db.get_booking_requests(selected_id)
        if bookings:
            st.markdown("**Simulated Booking Requests**")
            st.dataframe(pd.DataFrame(bookings), use_container_width=True, hide_index=True)

        if lead["status"] in {"BOOKING_PENDING", "QUALIFYING"}:
            with st.form(f"crm_reply_{selected_id}"):
                msg = st.text_input("Simulate Customer Reply")
                if st.form_submit_button("Submit Reply"):
                    if msg.strip():
                        _api_or_local_reply(selected_id, msg.strip(), api_url)
                        st.success("Reply processed.")
                        st.rerun()

    with t3:
        acts = db.get_activities(selected_id)
        if acts:
            st.dataframe(pd.DataFrame(acts)[["created_at", "activity_type", "actor", "summary"]], use_container_width=True, hide_index=True)
        else:
            st.info("No activities recorded.")

    with t4:
        dlogs = db.get_delivery_logs(selected_id)
        if dlogs:
            st.markdown("**Simulated Delivery Logs**")
            st.dataframe(pd.DataFrame(dlogs), use_container_width=True, hide_index=True)


    with t5:
        with st.form(f"status_form_{selected_id}"):
            target = st.selectbox("Target Status", [s.value for s in LeadStatus])
            note = st.text_input("Transition Note")
            if st.form_submit_button("Update Status"):
                try:
                    if api_url:
                        resp = httpx.post(
                            f"{api_url}/leads/{selected_id}/status",
                            json={"new_status": target, "actor": "CRM Operator", "note": note},
                            timeout=10.0,
                        )
                        if resp.status_code != 200:
                            st.error(resp.json().get("detail", "Transition failed"))
                        else:
                            st.success(f"Status updated to {target}")
                            st.rerun()
                    else:
                        db.transition_lead_status(selected_id, LeadStatus(target))
                        db.add_activity(selected_id, "STATUS_UPDATED", "CRM Operator", f"Status -> {target}. {note}")
                        st.success(f"Status updated to {target}")
                        st.rerun()
                except Exception as exc:
                    st.error(str(exc))


def render_evaluation_and_review(db: CRMDatabase, api_url: Optional[str], technical: bool = False) -> None:
    st.title("Technical Evaluation" if technical else "Human Review")
    if technical:
        tab_review, tab_eval, tab_errors = st.tabs(["Human Review Queue", "Prompt V1 vs V2 Evaluation", "Persistent Error Queue"])
    else:
        tab_review = st.container()

    with tab_review:
        st.subheader("Human Review Queue (`NEEDS_REVIEW`)")
        review_leads = db.list_leads(status=LeadStatus.NEEDS_REVIEW.value)
        if not review_leads:
            st.success("Human review queue is empty.")
        else:
            for lead in review_leads:
                with st.expander(
                    f"{lead['lead_id']} | {lead['customer_name'] or 'Unnamed'} | "
                    f"Score {lead['score']}/100 ({lead['category']}) | Conf: {lead['confidence_level']}",
                    expanded=True,
                ):
                    st.write(f"**Source:** `{lead['primary_source']}` | **Sensitive:** `{lead['sensitive_case']}`")
                    st.write(f"**Latest Message:** {lead['latest_message']}")
                    st.write(f"**Reason:** {lead['scoring_reason']}")

                    with st.form(f"review_form_{lead['lead_id']}"):
                        c1, c2, c3 = st.columns(3)
                        reviewer = c1.text_input("Reviewer Name", value="Senior Sales Ops")
                        target_status = c2.selectbox(
                            "Resolution Status",
                            [
                                LeadStatus.HANDED_OVER.value,
                                LeadStatus.BOOKING_PENDING.value,
                                LeadStatus.NURTURE.value,
                                LeadStatus.CLOSED.value,
                            ],
                        )
                        override_cat = c3.selectbox("Override Category (optional)", ["Keep Existing", "Hot", "Warm", "Cold"])
                        note = st.text_input("Resolution Note", value="Reviewed and assigned by operator.")
                        if st.form_submit_button("Resolve Review Item", type="primary"):
                            cat_val = None if override_cat == "Keep Existing" else LeadCategory(override_cat)
                            _api_or_local_review(
                                lead["lead_id"],
                                reviewer,
                                note,
                                LeadStatus(target_status),
                                cat_val,
                                api_url,
                            )
                            st.success(f"{lead['lead_id']} resolved as {target_status}.")
                            st.rerun()

    if not technical:
        return

    st.subheader("Masked audit trail")
    st.dataframe(pd.DataFrame(db.get_audit_logs(limit=100)), hide_index=True)
    with tab_eval:
        st.subheader("Evaluation Metrics & Prompt Comparison (V1 vs V2)")
        summary_path = REPO_ROOT / "evaluation" / "results" / "evaluation_summary.json"
        if not summary_path.exists():
            st.info("No evaluation results found yet. Run `python evaluation/evaluate.py` to generate results.")
        else:
            data = json.loads(summary_path.read_text(encoding="utf-8"))
            st.info(
                f"**Execution Mode:** `{data.get('mode')}` | **Live Gemini Evaluation Status:** `{data.get('live_gemini_status')}` | "
                f"**Dataset Size:** `{data.get('dataset_size')}` scenarios"
            )
            variants = data.get("variants", {})
            if variants:
                rows = []
                for vname, m in variants.items():
                    rows.append(
                        {
                            "Prompt": vname,
                            "Classification Accuracy": f"{m['classification_accuracy']:.1%}",
                            "Hot-Lead Recall": f"{m['hot_lead_recall']:.1%}",
                            "Field Extraction Acc": f"{m['field_extraction_accuracy']:.1%}",
                            "Routing Correctness": f"{m['routing_correctness']:.1%}",
                            "Duplicate Handling": f"{m['duplicate_handling_correctness']:.1%}",
                            "Avg Latency (ms)": m["avg_latency_ms"],
                            "Est Cost / Lead": m.get("estimated_cost_per_lead", "unavailable"),
                        }
                    )
                st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

                for vname, m in variants.items():
                    with st.expander(f"Prompt {vname.upper()} — Confusion Matrix & Per-Class Metrics", expanded=(vname == "v2")):
                        cm = m.get("confusion_matrix", {})
                        labels = cm.get("labels", ["Hot", "Warm", "Cold"])
                        matrix = cm.get("matrix", [])
                        if matrix:
                            cm_df = pd.DataFrame(matrix, index=[f"True {l}" for l in labels], columns=[f"Pred {l}" for l in labels])
                            st.write("**Confusion Matrix**")
                            st.dataframe(cm_df, use_container_width=True)
                        per_class = m.get("per_class_metrics", {})
                        if per_class:
                            st.write("**Per-Class Precision / Recall / F1**")
                            st.dataframe(pd.DataFrame(per_class).T, use_container_width=True)

    with tab_errors:
        st.subheader("Persistent SQLite Error Queue")
        errors = db.get_error_queue()
        if not errors:
            st.success("No errors recorded in the persistent error queue.")
        else:
            for err in errors:
                st.write(
                    f"**#{err['id']}** | `{err['error_type']}` | Status: `{err['status']}` | "
                    f"Retries: `{err['retry_count']}` | Error: {err['error_message']}"
                )
                if err["status"] == "OPEN":
                    if st.button(f"Retry Error #{err['id']}", key=f"retry_err_{err['id']}"):
                        res = retry_error_queue_item(err["id"], db=db)
                        st.info(f"Retry outcome: {res}")
                        st.rerun()


def main() -> None:
    password = os.getenv("DEMO_PASSWORD")
    if password and not st.session_state.get("demo_authenticated"):
        st.title("LeadPilot AI")
        with st.form("demo_login"):
            entered = st.text_input("Demo access password", type="password")
            if st.form_submit_button("Sign in"):
                if hmac.compare_digest(entered.encode(), password.encode()):
                    st.session_state["demo_authenticated"] = True
                    st.rerun()
                else:
                    st.error("Incorrect password.")
        return
    api_url, api_connected, health = _get_backend_client()
    db = _get_db()

    with st.sidebar:
        st.markdown("## LeadPilot AI")
        st.caption("Prewise Digital — Intelligent Lead Qualification")
        section = st.radio(
            "Navigation",
            ["Overview", "Lead Simulator", "CRM", "Human Review", "Technical Evaluation"],
            label_visibility="collapsed",
        )
        st.divider()
        st.caption("Synthetic-data demonstration · No real messages sent")
        if password and st.button("Sign out"):
            st.session_state.clear()
            st.rerun()

    if section == "Overview":
        render_overview(db)
    elif section == "Lead Simulator":
        render_lead_simulator(db, api_url, health)
    elif section == "CRM":
        render_crm(db, api_url)
    elif section == "Human Review":
        render_evaluation_and_review(db, api_url)
    else:
        st.caption(f"Model: {health.get('model')} · Prompt: {health.get('prompt_version')}")
        st.caption(f"Backend: {'Connected' if api_connected else 'Local workflow'}")
        render_evaluation_and_review(db, api_url, technical=True)


if __name__ == "__main__":
    main()
