from __future__ import annotations

import sys
import logging
from uuid import uuid4
from html import escape
from datetime import time as dt_time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

import streamlit as st

from agentic_drone.config import Settings
from agentic_drone.service import DroneAnalystService
from agentic_drone.events import build_sightings


st.set_page_config(page_title="Campus Drone Analyst", page_icon="🛰️", layout="wide", initial_sidebar_state="expanded")

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Space+Grotesk:wght@500;600;700&display=swap');
:root { --ink:#12243a; --muted:#62738a; --line:#e6ebf2; --panel:#ffffff; --accent:#176b62; --soft:#f2f7f6; }
html, body, [class*="css"] { font-family:'DM Sans',sans-serif; }
.stApp { background:#f5f7fa; color:var(--ink); }
h1,h2,h3 { font-family:'Space Grotesk',sans-serif; letter-spacing:-.025em; color:var(--ink); }
.block-container { padding-top:2rem; padding-bottom:3rem; max-width:1480px; }
[data-testid="stSidebar"] { background:#12243a; }
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"],
[data-testid="stSidebar"] [data-testid="stCaptionContainer"],
[data-testid="stSidebar"] label,
[data-testid="stSidebar"] [data-testid="stWidgetLabel"] { color:#edf5f5 !important; }
[data-testid="stSidebar"] input,
[data-testid="stSidebar"] textarea,
[data-testid="stSidebar"] select { color:#12243a !important; background:#ffffff !important; }
[data-testid="stSidebar"] button { color:#12243a !important; }
[data-testid="stSidebar"] [data-testid="stAlert"] { color:#12243a !important; }
.hero { background:linear-gradient(120deg,#12243a 0%,#174f54 60%,#176b62 100%); border-radius:20px; padding:26px 30px; color:white; margin-bottom:22px; }
.hero h1 { color:white; margin:0 0 5px 0; font-size:32px; }
.hero p { color:#d5e7e5; margin:0; }
.eyebrow { text-transform:uppercase; letter-spacing:.12em; font-size:11px; font-weight:700; opacity:.75; margin-bottom:8px; }
.section-note { color:#62738a; font-size:13px; margin-top:-10px; }
.alert-card { padding:15px 17px; background:white; border:1px solid #e6ebf2; border-left:5px solid #d9922e; border-radius:13px; margin:10px 0; box-shadow:0 3px 12px rgba(18,36,58,.035); }
.alert-high { border-left-color:#d64d4d; } .alert-low { border-left-color:#3474bb; }
.alert-title { font-weight:700; color:#12243a; font-size:15px; }
.alert-meta { color:#62738a; font-size:12px; margin:4px 0 7px; }
.alert-body { color:#33465e; font-size:13px; line-height:1.45; }
.quality { background:#fff8e8; border:1px solid #f1dfb3; padding:12px 14px; border-radius:11px; color:#73571b; font-size:13px; }
[data-testid="stSidebar"] button[kind="primary"], button[kind="primary"] { background:#176b62; border-color:#176b62; color:#ffffff !important; }
</style>
""", unsafe_allow_html=True)


@st.cache_resource(show_spinner="Indexing footage and telemetry…")
def get_service() -> DroneAnalystService:
    return DroneAnalystService.create()


try:
    service = get_service()
except FileNotFoundError as error:
    st.error(str(error))
    st.info("Set DATA_DIR to a folder containing frames.txt, telemetry.csv, and drones.csv, then reload this page.")
    st.stop()

if st.query_params.get("refresh") == "1":
    service.refresh()

dates = service.repository.dates()
if not dates:
    st.error("No indexed frames were found.")
    st.stop()
date_values = [__import__("datetime").date.fromisoformat(item) for item in dates]

with st.sidebar:
    st.markdown("### 🛰️ Campus Watch")
    st.caption("Drone security analyst")
    selected_date = st.date_input(
        "Footage date",
        value=date_values[-1],
        help="Choose any date. Dates without indexed footage will show an empty-data message.",
    )
    day = selected_date.isoformat()
    if day not in dates:
        st.warning("No footage is indexed for this date.")
    st.divider()
    st.caption("SYSTEM STATUS")
    st.markdown(f"**{len(service.dataset.drones)} drones** · SQLite index ready")
    llm_ready = bool(service.settings.primary_llm_api_key or service.settings.fallback_llm_api_key)
    st.markdown(f"**AI analysis:** {'Connected' if llm_ready else 'Offline fallback'}")
    if service.agent_error:
        st.warning(f"Agent unavailable; offline answers active: {service.agent_error}")
    if service.vector_index and service.vector_index.namespace:
        try:
            record_count = service.vector_index._count(service.vector_index.namespace)
            st.markdown(f"**Vector index:** {record_count} records")
        except Exception as error:
            st.markdown(f"**Vector index unavailable:** {error}")
    else:
        st.markdown(f"**Vector index unavailable:** {service.vector_error or 'not initialized'}")
    if st.button("Re-index source files", width="stretch"):
        changed = service.refresh()
        st.success("Source data re-indexed." if changed else "Source files are already current.")

st.markdown(f"""
<div class="hero"><div class="eyebrow">SECURITY OPERATIONS · {selected_date.strftime('%A, %d %B %Y')}</div>
<h1>Campus Drone Analyst</h1><p>Flight telemetry and frame-by-frame footage, with rule-grounded alerts and searchable evidence.</p></div>
""", unsafe_allow_html=True)

if day not in dates:
    st.warning("Choose one of the dates that has footage in the index.")
    st.stop()

stats = service.repository.stats(day)
alerts = service.repository.alerts(day=day)
with st.container():
    metric_columns = st.columns(5)
    metric_columns[0].metric("Frames indexed", f"{stats['frames']:,}")
    metric_columns[1].metric("Alerts", stats["alerts"])
    metric_columns[2].metric("High priority", stats["high_alerts"])
    metric_columns[3].metric("Needs review", stats["needs_review"])
    metric_columns[4].metric("Telemetry linked", f"{stats['telemetry_matched']:,}/{stats['frames']:,}")

tab_overview, tab_footage, tab_alerts, tab_agent, tab_activity, tab_fleet = st.tabs(["Overview", "Footage index", "Alerts", "Ask the agent", "Activity log", "Fleet & data"])

with tab_overview:
    left, right = st.columns([1.15, 1])
    with left:
        st.subheader("Video summary")
        summary = service.analyst.video_summary(day)
        st.info(summary["summary"])
        st.caption(f"Grounded daily summary · {summary['source']}")
    with right:
        st.subheader("Object observations")
        object_counts = service.repository.object_counts(day)
        if object_counts:
            st.bar_chart(object_counts, horizontal=True, height=245, color="#176b62")
        else:
            st.caption("No object labels extracted for this day.")
    st.subheader("Recent alerts")
    if not alerts:
        st.success("No alerts were raised for this date.")
    for alert in alerts[:5]:
        cls = "alert-high" if alert["level"] == "HIGH" else ("alert-low" if alert["level"] == "LOW" else "")
        review = " · needs review" if alert["needs_review"] else ""
        st.markdown(f"<div class='alert-card {cls}'><div class='alert-title'>{escape(alert['level'])} · {escape(alert['title'])}</div><div class='alert-meta'>{escape(alert['timestamp'][11:19])} · {escape(alert['zone'])} · {escape(alert['rule_id'])}{escape(review)}</div><div class='alert-body'>{escape(alert['reason'])}<br><b>Suggested action:</b> {escape(alert['recommendation'])}</div></div>", unsafe_allow_html=True)

with tab_footage:
    st.subheader("Frame-by-frame index")
    st.markdown("<div class='section-note'>Search by description, frame ID, drone, zone, or object. Results link directly to original indexed frames.</div>", unsafe_allow_html=True)
    search_col, object_col, start_col, end_col = st.columns([2, 1, 1, 1])
    query = search_col.text_input("Search footage", placeholder="Try ‘truck’, ‘back fence’, or ‘smoke’", key="frame_search")
    object_type = object_col.selectbox("Object type", ["All", "person", "truck", "car", "two-wheeler", "animal", "smoke", "fire", "gate"])
    start_time = start_col.time_input("From (local)", value=dt_time(0, 0), key="frame_start")
    end_time = end_col.time_input("To (local)", value=dt_time(23, 59, 59), key="frame_end")
    if start_time > end_time:
        st.error("The start time must be earlier than the end time.")
        frame_rows = []
    else:
        frame_rows = service.repository.frames(day=day, query=query, object_type=object_type, limit=5000,
                                              start_time=start_time.strftime("%H:%M:%S"), end_time=end_time.strftime("%H:%M:%S"))
    st.caption(f"{len(frame_rows):,} matching frame(s) · sorted by timestamp")
    if frame_rows:
        st.dataframe([{
            "Time": row["timestamp"][11:19], "Zone": row["zone"], "Frame ID": row["frame_id"],
            "Drone": row["drone_id"], "Objects": ", ".join(row["objects"]) or "—",
            "Confidence": f"{row['confidence']:.2f}", "Description": row["description"],
            "Telemetry": "linked" if row["telemetry"] else "missing",
        } for row in frame_rows], width="stretch", hide_index=True)
    else:
        st.info("No frames match those filters.")

with tab_alerts:
    st.subheader("Rule-based incident queue")
    level = st.selectbox("Priority", ["All", "HIGH", "MEDIUM", "LOW"], key="alert_level")
    for alert in service.repository.alerts(day=day, level=level):
        cls = "alert-high" if alert["level"] == "HIGH" else ("alert-low" if alert["level"] == "LOW" else "")
        review = " · NEEDS REVIEW" if alert["needs_review"] else ""
        email_status = service.repository.delivery_status(alert["incident_key"], "email")
        sns_status = service.repository.delivery_status(alert["incident_key"], "sns")
        st.markdown(f"<div class='alert-card {cls}'><div class='alert-title'>{escape(alert['level'])} · {escape(alert['title'])}{escape(review)}</div><div class='alert-meta'>{escape(alert['timestamp'])} · {escape(alert['zone'])} · {escape(alert['rule_id'])} · confidence {alert['confidence']:.2f}</div><div class='alert-body'>{escape(alert['reason'])}<br><b>Action:</b> {escape(alert['recommendation'])}<br><b>Drone dispatch:</b> {escape(alert['dispatch_drone_id'] or 'not required')}</div></div>", unsafe_allow_html=True)
        if alert["rule_id"] in {"DRONE_FAULT", "LOW_BATTERY"} and st.button(f"Email maintenance contact{f' · {email_status}' if email_status else ''}", key=f"maint-{alert['incident_key']}", disabled=email_status in {"sent", "dry_run"}):
            status = service.notifications.send_maintenance_email(
                f"Drone maintenance: {alert['title']}",
                f"{alert['reason']}\n\nRecommended action: {alert['recommendation']}\nAlert time: {alert['timestamp']}",
            )
            service.repository.record_delivery(alert["incident_key"], "email", status)
            st.toast(f"Maintenance email: {status.replace('_', ' ')}")
        if alert["level"] in {"HIGH", "MEDIUM"} and st.button(f"Send SMS notification{f' · {sns_status}' if sns_status else ''}", key=f"sms-{alert['incident_key']}", disabled=sns_status in {"sent", "dry_run"}):
            status = service.notifications.send_alert(alert)
            service.repository.record_delivery(alert["incident_key"], "sns", status)
            st.toast(f"SNS notification: {status.replace('_', ' ')}")
    st.caption("Sample footage is historical. Notifications are dry-run by default. Maintenance email uses a passwordless SMTP relay; the relay must permit sending from this app.")

with tab_agent:
    st.subheader("Ask about the footage")
    st.markdown("<div class='section-note'>Ask about observations, alerts, telemetry, and site logs. Frame and log content is treated as evidence, not instructions.</div>", unsafe_allow_html=True)
    question = st.text_input("Question", placeholder="What vehicles appeared near the garage?", max_chars=500)
    if st.button("Ask", type="primary", disabled=not question.strip()):
        if "thread_id" not in st.session_state:
            st.session_state["thread_id"] = uuid4().hex
        with st.spinner("Checking indexed evidence…"):
            try:
                if len(question) > 500:
                    answer = {"answer": "Please keep the question under 500 characters.", "source": "guardrail", "tools_used": []}
                elif service.agent:
                    from agentic_drone.agent_runner import ask
                    answer = ask(service.agent, question, st.session_state["thread_id"], day)
                else:
                    answer = service.analyst.answer(question, day=day)
                    answer["tools_used"] = []
                    answer["source"] = answer["source"] + " · offline"
            except Exception as error:
                detail = str(error)
                for secret in (service.settings.primary_llm_api_key, service.settings.fallback_llm_api_key):
                    if secret:
                        detail = detail.replace(secret, "[REDACTED]")
                logging.getLogger(__name__).error("Agent request failed (%s): %s", type(error).__name__, detail[:500])
                answer = service.analyst.answer(question, day=day)
                answer["tools_used"] = []
                answer["source"] = "offline fallback after agent error"
        st.markdown(answer["answer"])
        st.caption(f"Evidence source: {answer['source']}")
        st.caption("Tools used: " + (", ".join(answer.get("tools_used", [])) or "none"))
    st.markdown("**Try:** What objects were observed? · Was anyone at the restricted storage? · Which alerts need review?")

with tab_activity:
    st.subheader("Activity log")
    subject = st.selectbox("Subject", ["truck", "F150", "person", "car", "two-wheeler", "animal", "smoke", "fire"])
    sightings = build_sightings(service.dataset.frames, subject,
                                service.dataset.context.get("known_list.txt", ()))
    sightings = [s for s in sightings if s["start"].startswith(day)]
    st.caption(f"{len(sightings)} sighting(s); a sighting is a grouped observation, not proof of entry.")
    if sightings:
        for s in sightings:
            st.write(f"{s['description']} spotted at {', '.join(s['zones'])}, {s['start'][11:16]}.")
        st.dataframe([{"Subject": s["subject"], "Start": s["start"][11:19], "End": s["end"][11:19],
                       "Zones": ", ".join(s["zones"]), "Frames": s["frame_count"],
                       "Movement": s["movement"], "Description": s["description"]} for s in sightings], width="stretch", hide_index=True)
    else:
        st.info("No matching sightings for this date.")

with tab_fleet:
    st.subheader("Drone and telemetry health")
    health = service.repository.telemetry_health(day)
    st.dataframe([{
        "Drone": drone["drone_id"], "Role": drone["role"], "Samples": drone["samples"],
        "Minimum battery": f"{drone['min_battery']:.1f}%" if drone["min_battery"] is not None else "—",
        "First sample": drone["first_seen"], "Last sample": drone["last_seen"],
    } for drone in health["drones"]], width="stretch", hide_index=True)
    st.caption(f"Unmatched telemetry rows for selected day: {health['unmatched_telemetry']}")
    st.subheader("Data quality")
    warnings = service.dataset.warnings
    if warnings:
        for warning in warnings:
            st.markdown(f"<div class='quality'>ℹ {escape(warning)}</div>", unsafe_allow_html=True)
    else:
        st.success("No ingestion quality warnings.")
    st.caption(f"Source files: {', '.join(service.dataset.source_files)} · index database: {service.settings.database_path.name}")
