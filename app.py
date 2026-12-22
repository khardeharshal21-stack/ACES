from __future__ import annotations

import pandas as pd
import streamlit as st

import db
import parser
import solver

st.set_page_config(page_title="ClassRescue", page_icon="🛟", layout="wide")


def _inject_styles() -> None:
    st.markdown(
        """
        <style>
        .block-container {
            padding-top: 1.5rem;
            padding-bottom: 2.5rem;
            max-width: 1200px;
        }
        .cr-hero {
            background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 60%, #2563eb 100%);
            border-radius: 14px;
            padding: 1.25rem 1.5rem;
            color: #f8fafc;
            box-shadow: 0 4px 14px rgba(15, 23, 42, 0.12);
            margin-bottom: 0.25rem;
        }
        .cr-hero-badge {
            display: inline-block;
            background: rgba(255, 255, 255, 0.16);
            color: #e0e7ff;
            border: 1px solid rgba(255, 255, 255, 0.24);
            border-radius: 999px;
            padding: 0.2rem 0.65rem;
            font-size: 0.75rem;
            font-weight: 600;
            letter-spacing: 0.03em;
            margin-bottom: 0.45rem;
        }
        .cr-hero-title {
            margin: 0;
            font-size: 1.85rem;
            font-weight: 700;
            line-height: 1.2;
            color: #ffffff;
        }
        .cr-hero-sub {
            margin: 0.35rem 0 0 0;
            font-size: 0.95rem;
            color: #dbeafe;
        }
        .cr-section-head {
            display: flex;
            align-items: center;
            justify-content: space-between;
            flex-wrap: wrap;
            gap: 0.5rem;
            border-bottom: 1px solid rgba(148, 163, 184, 0.25);
            padding-bottom: 0.65rem;
            margin-bottom: 0.9rem;
        }
        .cr-section-title {
            margin: 0;
            font-size: 1.15rem;
            font-weight: 700;
            border-left: 4px solid #2563eb;
            padding-left: 0.6rem;
            line-height: 1.3;
        }
        .cr-section-sub {
            margin: 0.25rem 0 0.75rem 0;
            font-size: 0.88rem;
            opacity: 0.8;
        }
        .cr-pills {
            display: flex;
            align-items: center;
            flex-wrap: wrap;
            gap: 0.45rem;
        }
        .cr-pill {
            display: inline-block;
            border-radius: 999px;
            padding: 0.2rem 0.65rem;
            font-size: 0.78rem;
            font-weight: 600;
            border: 1px solid transparent;
        }
        .cr-pill-changed {
            background-color: #dcfce7;
            color: #166534;
            border-color: #86efac;
        }
        .cr-pill-unfixed {
            background-color: #fee2e2;
            color: #991b1b;
            border-color: #fca5a5;
        }
        .cr-pill-scheduled {
            background-color: #f1f5f9;
            color: #334155;
            border-color: #cbd5e1;
        }
        [data-testid="stVerticalBlockBorderWrapper"] {
            border-radius: 14px !important;
            border-color: rgba(148, 163, 184, 0.3) !important;
            box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
        }
        button[kind="primary"] {
            background-color: #2563eb !important;
            border-color: #2563eb !important;
            color: #ffffff !important;
            border-radius: 8px !important;
            font-weight: 600 !important;
        }
        button[kind="primary"]:hover {
            background-color: #1d4ed8 !important;
            border-color: #1d4ed8 !important;
        }
        button[kind="secondary"] {
            border-radius: 8px !important;
            font-weight: 600 !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _section_header(title: str, badges_html: str = "") -> None:
    st.markdown(
        f'<div class="cr-section-head">'
        f'<h3 class="cr-section-title">{title}</h3>'
        f"{badges_html}"
        f"</div>",
        unsafe_allow_html=True,
    )


def _style_timetable(df: pd.DataFrame):
    def highlight_row(row: pd.Series) -> list[str]:
        status = row.get("Status", "")
        if status == "CHANGED":
            style = "background-color: #dcfce7; color: #166534; font-weight: 500;"
        elif status == "UNFIXED":
            style = "background-color: #fee2e2; color: #991b1b; font-weight: 600;"
        else:
            style = ""
        return [style] * len(row)

    return df.style.apply(highlight_row, axis=1)


def _run_solver_and_store(
    resource_type: str,
    resource_name: str,
    from_hr: int,
    to_hr: int,
    raw_message: str,
) -> None:
    with db.get_connection() as conn:
        result = solver.apply_disruption(
            conn,
            resource_type=resource_type,
            resource_name=resource_name,
            from_hr=from_hr,
            to_hr=to_hr,
            message=raw_message,
        )
    st.session_state["last_result"] = result
    st.session_state["clarify_msg"] = None
    st.session_state["llm_failed"] = False
    st.session_state["confirmed_move_notice"] = None


def _render_header() -> None:
    col_title, col_reset = st.columns([5.2, 1.1], vertical_alignment="center")
    with col_title:
        st.markdown(
            """
            <div class="cr-hero">
                <div class="cr-hero-badge">LIVE SCHEDULE &amp; CLASH GUARD</div>
                <h1 class="cr-hero-title">🛟 ClassRescue</h1>
                <p class="cr-hero-sub">
                    AI-assisted timetable repair with deterministic clash checking
                </p>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with col_reset:
        if st.button("🔄 Reset", width="stretch", help="Reset timetable to initial schedule"):
            db.reset_db()
            for key in (
                "last_result",
                "clarify_msg",
                "llm_failed",
                "confirmed_move_notice",
            ):
                st.session_state.pop(key, None)
            st.rerun()


def _render_timetable(rows: list[dict], free_slots: dict[str, list[dict]]) -> None:
    has_changes = any(r["status"] != "SCHEDULED" for r in rows)
    heading = "📅 Updated Timetable" if has_changes else "📅 Today's Timetable"

    changed_cnt = sum(1 for r in rows if r["status"] == "CHANGED")
    unfixed_cnt = sum(1 for r in rows if r["status"] == "UNFIXED")
    scheduled_cnt = len(rows) - changed_cnt - unfixed_cnt

    badges_html = ""
    if rows:
        badges_html = (
            '<div class="cr-pills">'
            f'<span class="cr-pill cr-pill-changed">Changed: {changed_cnt}</span>'
            f'<span class="cr-pill cr-pill-unfixed">Unfixed: {unfixed_cnt}</span>'
            f'<span class="cr-pill cr-pill-scheduled">Scheduled: {scheduled_cnt}</span>'
            "</div>"
        )

    with st.container(border=True):
        _section_header(heading, badges_html=badges_html)

        if rows:
            df = pd.DataFrame(
                [
                    {
                        "Time": r["time_slot"],
                        "Class": r["class_name"],
                        "Subject": r["subject"],
                        "Type": r["session_type"],
                        "Teacher": r["teacher_name"],
                        "Room": r["room_name"],
                        "Status": r["status"],
                    }
                    for r in rows
                ]
            )
            st.dataframe(_style_timetable(df), width="stretch", hide_index=True)

            if changed_cnt or unfixed_cnt:
                st.caption(
                    f"🟢 Changed: {changed_cnt}  |  🔴 Unfixed: {unfixed_cnt}  |  "
                    f"⚪ Scheduled: {scheduled_cnt}"
                )
        else:
            st.info("No timetable entries found.")

        with st.expander("📋 Listed Free Resources"):
            c1, c2 = st.columns(2, gap="medium")
            with c1:
                st.markdown("**👩‍🏫 Free Teachers**")
                t_rows = [
                    {"Teacher": r["name"], "Time": r["time_slot"]}
                    for r in free_slots["teachers"]
                ]
                st.dataframe(t_rows, width="stretch", hide_index=True)
            with c2:
                st.markdown("**🏫 Free Rooms**")
                r_rows = [
                    {"Room": r["name"], "Type": r["room_type"], "Time": r["time_slot"]}
                    for r in free_slots["rooms"]
                ]
                st.dataframe(r_rows, width="stretch", hide_index=True)


def _render_disruption_input(teachers: list[dict], rooms: list[dict]) -> None:
    with st.container(border=True):
        _section_header("💬 Report a Disruption")
        st.markdown(
            '<p class="cr-section-sub">'
            "Describe a teacher absence or room outage in plain language, or use the manual fallback."
            "</p>",
            unsafe_allow_html=True,
        )

        with st.form("disruption_form", clear_on_submit=False):
            msg = st.text_input(
                "What went wrong?",
                placeholder="e.g., Patil sir is on leave after 11  |  Lab 2 PCs are down today",
            )
            submitted = st.form_submit_button(
                "🛠️ Fix Timetable",
                type="primary",
                width="content",
            )

        if submitted:
            try:
                parsed = parser.parse_disruption_message(msg, teachers, rooms)
            except parser.ParserError as exc:
                st.session_state["llm_failed"] = True
                st.session_state["clarify_msg"] = None
                st.error(f"⚠️ Gemini parser unavailable: {exc}. Use the Manual Fallback below.")
            else:
                if parsed.clarify:
                    st.session_state["clarify_msg"] = parsed.clarify
                    st.session_state["llm_failed"] = False
                elif (
                    parsed.resource_type
                    and parsed.name
                    and parsed.from_hr is not None
                    and parsed.to_hr is not None
                ):
                    try:
                        _run_solver_and_store(
                            parsed.resource_type,
                            parsed.name,
                            parsed.from_hr,
                            parsed.to_hr,
                            msg.strip(),
                        )
                        st.rerun()
                    except (solver.ClashError, ValueError) as exc:
                        st.error(f"❌ Could not apply fix: {exc}")

        if st.session_state.get("clarify_msg"):
            st.warning(f"❓ {st.session_state['clarify_msg']}")

        expand_manual = bool(st.session_state.get("llm_failed", False))
        with st.expander("🧰 Manual Fallback (Use if Gemini fails)", expanded=expand_manual):
            c_type, c_name, c_time = st.columns([1.1, 1.4, 1.5], gap="medium")
            with c_type:
                rtype = st.radio(
                    "Resource Type",
                    options=["TEACHER", "ROOM"],
                    horizontal=True,
                    key="manual_rtype",
                )
            with c_name:
                names = (
                    [t["name"] for t in teachers]
                    if rtype == "TEACHER"
                    else [r["name"] for r in rooms]
                )
                selected_name = st.selectbox("Select Resource", options=names, key="manual_name")
            with c_time:
                preset = st.selectbox(
                    "Unavailable Time",
                    options=[
                        "Whole day (0-24)",
                        "From 11 onwards (11-24)",
                        "From 12 onwards (12-24)",
                        "10-11",
                        "11-12",
                        "12-1 (12-13)",
                        "Custom hours",
                    ],
                    key="manual_preset",
                )

            preset_map = {
                "Whole day (0-24)": (0, 24),
                "From 11 onwards (11-24)": (11, 24),
                "From 12 onwards (12-24)": (12, 24),
                "10-11": (10, 11),
                "11-12": (11, 12),
                "12-1 (12-13)": (12, 13),
            }
            if preset in preset_map:
                from_hr, to_hr = preset_map[preset]
            else:
                c1, c2 = st.columns(2)
                with c1:
                    from_hr = int(
                        st.number_input("From hour (24h)", min_value=0, max_value=23, value=11)
                    )
                with c2:
                    to_hr = int(
                        st.number_input("To hour (24h)", min_value=1, max_value=24, value=24)
                    )

            if st.button("⚡ Apply Manual Fix", type="primary", width="content"):
                if from_hr >= to_hr:
                    st.error("⚠️ 'From hour' must be smaller than 'To hour'.")
                else:
                    try:
                        _run_solver_and_store(
                            rtype,
                            selected_name,
                            from_hr,
                            to_hr,
                            f"{selected_name} unavailable ({from_hr}-{to_hr})",
                        )
                        st.rerun()
                    except (solver.ClashError, ValueError) as exc:
                        st.error(f"❌ Could not apply fix: {exc}")


def _render_results(pending_proposals: list[solver.MoveProposal]) -> None:
    result: solver.SolveResult | None = st.session_state.get("last_result")
    confirmed_notice: str | None = st.session_state.get("confirmed_move_notice")

    if result is None and not pending_proposals:
        return

    if result is not None:
        c_aff, c_sug = st.columns(2, gap="medium")

        with c_aff:
            with st.container(border=True):
                _section_header("📌 Affected Classes")
                if result.broken_fixes:
                    for bf in result.broken_fixes:
                        st.warning(f"⚠️ {bf}")

                if result.affected:
                    aff_rows = [
                        {
                            "Time": a.time_slot,
                            "Class": a.class_name,
                            "Subject": a.subject,
                            "Previous Teacher": a.teacher_name,
                            "Previous Room": a.room_name,
                        }
                        for a in result.affected
                    ]
                    st.dataframe(aff_rows, width="stretch", hide_index=True)
                else:
                    st.info("No scheduled classes were affected.")

        with c_sug:
            with st.container(border=True):
                _section_header("💡 Suggestions & Reasons")
                if result.changes:
                    for ch in result.changes:
                        if ch.action == "UNFIXED":
                            st.error(
                                f"🔴 **UNFIXED — {ch.class_name} {ch.subject} ({ch.time_slot})**: "
                                f"{ch.reason}"
                            )
                        else:
                            st.success(
                                f"✅ **{ch.class_name} {ch.subject} ({ch.time_slot})**: "
                                f"{ch.old_value} → **{ch.new_value}**  \n"
                                f"_Reason: {ch.reason}_"
                            )
                else:
                    st.info("No timetable changes needed.")

    if pending_proposals:
        with st.container(border=True):
            _section_header("🔀 Proposed Reschedule (Confirmation Required)")
            for prop in pending_proposals:
                with st.container(border=True):
                    col_info, col_btn = st.columns([4, 1.5], vertical_alignment="center")
                    with col_info:
                        st.markdown(
                            f"**{prop.class_name} {prop.subject}** "
                            f"(`{prop.from_time_slot}` → **`{prop.to_time_slot}`** in **{prop.room_name}** "
                            f"with **{prop.teacher_name}**)  \n"
                            f"_Reason: {prop.reason}_"
                        )
                    with col_btn:
                        if st.button(
                            "✅ Confirm Move",
                            key=f"confirm_move_{prop.entry_id}_{prop.to_period_id}",
                            type="primary",
                            width="stretch",
                        ):
                            try:
                                with db.get_connection() as conn:
                                    move_change = solver.apply_move_proposal(conn, prop)
                                st.session_state["confirmed_move_notice"] = (
                                    f"{move_change.class_name} {move_change.subject}: "
                                    f"Moved from {prop.from_time_slot} to {prop.to_time_slot} "
                                    f"in {prop.room_name} with {prop.teacher_name}."
                                )
                                st.rerun()
                            except solver.ClashError as exc:
                                st.error(f"❌ Move rejected: {exc}")

    notice_text = confirmed_notice or (result.notice if result else "")
    if notice_text:
        with st.container(border=True):
            _section_header("📢 Student Notice (Click Copy)")
            st.code(notice_text, language=None)


def _render_history(history: list[dict]) -> None:
    if not history:
        return
    with st.container(border=True):
        _section_header("📜 Change History")
        with st.expander("View applied timetable changes", expanded=False):
            h_rows = [
                {
                    "Disruption": h["disruption_message"],
                    "Class": h["class_name"],
                    "Subject": h["subject"],
                    "Field": h["field"],
                    "Old": h["old_value"],
                    "New": h["new_value"],
                    "Reason": h["reason"],
                }
                for h in history
            ]
            st.dataframe(h_rows, width="stretch", hide_index=True)


def main() -> None:
    _inject_styles()
    db.init_db()
    _render_header()

    with db.get_connection() as conn:
        rows = db.get_timetable(conn)
        free_slots = db.get_free_slots(conn)
        teachers = db.get_teachers(conn)
        rooms = db.get_rooms(conn)
        pending_proposals = solver.get_unfixed_move_proposals(conn)
        history = solver.get_change_history(conn)

    _render_timetable(rows, free_slots)
    _render_disruption_input(teachers, rooms)
    _render_results(pending_proposals)
    _render_history(history)


if __name__ == "__main__":
    main()
