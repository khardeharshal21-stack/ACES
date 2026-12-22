from __future__ import annotations

from pathlib import Path

import pytest

import db
import parser
import solver


@pytest.fixture()
def conn(tmp_path: Path):
    db_path = tmp_path / "test_classrescue.db"
    db.init_db(db_path=db_path, reset=True)
    c = db.get_connection(db_path)
    try:
        yield c
    finally:
        c.close()


def _timetable_by_subject(conn) -> dict[tuple[str, str], dict]:
    return {
        (row["class_name"], row["subject"]): row
        for row in db.get_timetable(conn)
    }


def test_a_patil_unavailable_from_11_assigns_sy_b_dsa_to_joshi(conn) -> None:
    res = solver.apply_disruption(
        conn,
        resource_type="TEACHER",
        resource_name="Patil",
        from_hr=11,
        to_hr=24,
        message="Patil sir is on leave after 11",
    )

    assert len(res.affected) == 1
    assert res.affected[0].class_name == "SY-B"
    assert res.affected[0].subject == "DSA"
    assert res.affected[0].time_slot == "11-12"

    assert len(res.changes) == 1
    assert res.changes[0].new_value == "Joshi"
    assert "already teaches" in res.changes[0].reason.lower()
    assert not res.unfixed

    tt = _timetable_by_subject(conn)
    assert tt[("SY-A", "DSA")]["teacher_name"] == "Patil"
    assert tt[("SY-A", "DSA")]["status"] == "SCHEDULED"
    assert tt[("SY-B", "DSA")]["teacher_name"] == "Joshi"
    assert tt[("SY-B", "DSA")]["status"] == "CHANGED"


def test_b_lab_2_down_marks_unfixed_and_proposes_12_1_lab_1(conn) -> None:
    # Step a first
    solver.apply_disruption(conn, "TEACHER", "Patil", 11, 24, "Patil unavailable from 11")

    # Step b: Lab 2 down whole day
    res = solver.apply_disruption(conn, "ROOM", "Lab 2", 0, 24, "Lab 2 PCs are down today")

    assert len(res.affected) == 1
    assert res.affected[0].class_name == "SY-A"
    assert res.affected[0].subject == "DBMS Lab"

    assert len(res.unfixed) == 1
    assert res.unfixed[0].class_name == "SY-A"
    assert res.unfixed[0].subject == "DBMS Lab"

    # Must NOT have moved yet before confirmation
    tt_before = _timetable_by_subject(conn)
    assert tt_before[("SY-A", "DBMS Lab")]["status"] == "UNFIXED"
    assert tt_before[("SY-A", "DBMS Lab")]["time_slot"] == "11-12"

    # Proposes 12-1 in Lab 1
    assert len(res.move_proposals) == 1
    prop = res.move_proposals[0]
    assert prop.to_time_slot == "12-1"
    assert prop.room_name == "Lab 1"
    assert prop.teacher_name == "Kulkarni"

    # Apply after user confirmation
    move_change = solver.apply_move_proposal(conn, prop, disruption_id=res.disruption_id)
    assert move_change.action == "MOVED"

    tt_after = _timetable_by_subject(conn)
    assert tt_after[("SY-A", "DBMS Lab")]["time_slot"] == "12-1"
    assert tt_after[("SY-A", "DBMS Lab")]["room_name"] == "Lab 1"
    assert tt_after[("SY-A", "DBMS Lab")]["teacher_name"] == "Kulkarni"
    assert tt_after[("SY-A", "DBMS Lab")]["status"] == "CHANGED"


def test_c_joshi_unavailable_from_11_breaks_earlier_fix_and_deshmukh_takes_both(conn) -> None:
    # Step a
    solver.apply_disruption(conn, "TEACHER", "Patil", 11, 24, "Patil unavailable from 11")
    # Step b + confirm move
    res_b = solver.apply_disruption(conn, "ROOM", "Lab 2", 0, 24, "Lab 2 down")
    solver.apply_move_proposal(conn, res_b.move_proposals[0], disruption_id=res_b.disruption_id)

    # Step c: Joshi unavailable from 11
    res_c = solver.apply_disruption(conn, "TEACHER", "Joshi", 11, 24, "Joshi unavailable from 11")

    assert any("SY-B DSA" in msg for msg in res_c.broken_fixes)
    assert not res_c.unfixed

    tt = _timetable_by_subject(conn)
    assert tt[("SY-B", "DSA")]["teacher_name"] == "Deshmukh"
    assert tt[("SY-B", "DSA")]["status"] == "CHANGED"
    assert tt[("SY-B", "Maths")]["teacher_name"] == "Deshmukh"
    assert tt[("SY-B", "Maths")]["status"] == "CHANGED"

    # Earlier fix from step b remains valid
    assert tt[("SY-A", "DBMS Lab")]["time_slot"] == "12-1"
    assert tt[("SY-A", "DBMS Lab")]["room_name"] == "Lab 1"


def test_d_parser_sir_is_not_coming_asks_which_teacher(conn) -> None:
    teachers = db.get_teachers(conn)
    rooms = db.get_rooms(conn)

    # Case 1: LLM returns clarify with null name
    parsed_null = parser.parse_disruption_message(
        "Sir is not coming",
        teachers,
        rooms,
        llm_fn=lambda msg, t, r: {
            "resource_type": "TEACHER",
            "name": None,
            "from_hr": 0,
            "to_hr": 24,
            "clarify": "Which teacher is not coming?",
        },
    )
    assert parsed_null.clarify is not None
    assert "teacher" in parsed_null.clarify.lower()

    # Case 2: LLM mistakenly outputs "Sir" without clarify -> Python rejects non-DB name
    parsed_sir = parser.parse_disruption_message(
        "Sir is not coming",
        teachers,
        rooms,
        llm_fn=lambda msg, t, r: {
            "resource_type": "TEACHER",
            "name": "Sir",
            "from_hr": 0,
            "to_hr": 24,
            "clarify": None,
        },
    )
    assert parsed_sir.clarify is not None
    assert "teacher" in parsed_sir.clarify.lower()
    assert parsed_sir.name is None

    # Case 3: Unknown name not in DB is rejected
    parsed_unknown = parser.parse_disruption_message(
        "Sharma sir is on leave",
        teachers,
        rooms,
        llm_fn=lambda msg, t, r: {
            "resource_type": "TEACHER",
            "name": "Sharma",
            "from_hr": 0,
            "to_hr": 24,
            "clarify": None,
        },
    )
    assert parsed_unknown.clarify is not None
    assert parsed_unknown.name is None

    # Case 4: Valid 12-1 range normalizes to 12-13
    parsed_valid = parser.parse_disruption_message(
        "Joshi unavailable 12-1",
        teachers,
        rooms,
        llm_fn=lambda msg, t, r: {
            "resource_type": "TEACHER",
            "name": "Joshi",
            "from_hr": 12,
            "to_hr": 1,
            "clarify": None,
        },
    )
    assert parsed_valid.clarify is None
    assert parsed_valid.name == "Joshi"
    assert parsed_valid.from_hr == 12
    assert parsed_valid.to_hr == 13


def test_rollback_on_clash_error(conn) -> None:
    # Try moving SY-A DBMS Lab into 12-1 where SY-B Maths already uses Joshi,
    # forcing a teacher clash that must raise ClashError and roll back cleanly.
    bad_proposal = solver.MoveProposal(
        entry_id=2,
        class_id=1,
        class_name="SY-A",
        subject="DBMS Lab",
        session_type="LAB",
        from_period_id=2,
        from_time_slot="11-12",
        to_period_id=3,
        to_time_slot="12-1",
        teacher_id=3,  # Joshi is already booked in period 3
        teacher_name="Joshi",
        room_id=4,
        room_name="Lab 1",
        reason="Test clash",
    )
    with pytest.raises(solver.ClashError):
        solver.apply_move_proposal(conn, bad_proposal)

    tt = _timetable_by_subject(conn)
    assert tt[("SY-A", "DBMS Lab")]["time_slot"] == "11-12"
    assert tt[("SY-A", "DBMS Lab")]["room_name"] == "Lab 2"

