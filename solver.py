from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any

import db


class ClashError(Exception):
    """Raised when a timetable update violates clash or constraint rules."""


@dataclass
class DisruptionInput:
    resource_type: str  # 'TEACHER' or 'ROOM'
    resource_id: int
    resource_name: str
    from_hr: int
    to_hr: int
    message: str


@dataclass
class AffectedEntry:
    entry_id: int
    period_id: int
    time_slot: str
    class_id: int
    class_name: str
    subject: str
    session_type: str
    teacher_id: int
    teacher_name: str
    room_id: int
    room_name: str
    was_earlier_fix: bool = False


@dataclass
class ChangeItem:
    entry_id: int
    class_name: str
    subject: str
    time_slot: str
    action: str  # 'REASSIGNED', 'MOVED', 'UNFIXED'
    field: str
    old_value: str
    new_value: str
    reason: str


@dataclass
class MoveProposal:
    entry_id: int
    class_id: int
    class_name: str
    subject: str
    session_type: str
    from_period_id: int
    from_time_slot: str
    to_period_id: int
    to_time_slot: str
    teacher_id: int
    teacher_name: str
    room_id: int
    room_name: str
    reason: str


@dataclass
class SolveResult:
    disruption_id: int
    disruption: DisruptionInput
    affected: list[AffectedEntry] = field(default_factory=list)
    broken_fixes: list[str] = field(default_factory=list)
    changes: list[ChangeItem] = field(default_factory=list)
    unfixed: list[AffectedEntry] = field(default_factory=list)
    move_proposals: list[MoveProposal] = field(default_factory=list)
    notice: str = ""


def periods_overlap(start_hr: int, end_hr: int, from_hr: int, to_hr: int) -> bool:
    """Return True when period [start_hr, end_hr) overlaps disruption [from_hr, to_hr)."""
    return start_hr < to_hr and end_hr > from_hr


def _load_disruptions(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT disruption_id, resource_type, resource_id, from_hr, to_hr FROM disruptions;"
    ).fetchall()
    return [dict(r) for r in rows]


def _is_resource_disrupted(
    disruptions: list[dict[str, Any]],
    resource_type: str,
    resource_id: int,
    start_hr: int,
    end_hr: int,
) -> bool:
    return any(
        d["resource_type"] == resource_type
        and d["resource_id"] == resource_id
        and periods_overlap(start_hr, end_hr, d["from_hr"], d["to_hr"])
        for d in disruptions
    )


def _booked_in_period(
    conn: sqlite3.Connection, period_id: int, exclude_entry_id: int | None = None
) -> tuple[set[int], set[int], set[int]]:
    """Return (teacher_ids, class_ids, room_ids) currently booked in period_id."""
    if exclude_entry_id is None:
        rows = conn.execute(
            "SELECT teacher_id, class_id, room_id FROM timetable WHERE period_id = ?;",
            (period_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT teacher_id, class_id, room_id
            FROM timetable
            WHERE period_id = ? AND entry_id != ?;
            """,
            (period_id, exclude_entry_id),
        ).fetchall()
    teachers = {r["teacher_id"] for r in rows}
    classes = {r["class_id"] for r in rows}
    rooms = {r["room_id"] for r in rows}
    return teachers, classes, rooms


def _candidate_teachers_for_period(
    conn: sqlite3.Connection,
    period: dict[str, Any],
    class_id: int,
    disruptions: list[dict[str, Any]],
    exclude_entry_id: int | None = None,
) -> list[tuple[int, str, bool, str]]:
    """Return valid free teachers ordered so teachers already teaching class_id come first."""
    booked_teachers, _, _ = _booked_in_period(conn, period["period_id"], exclude_entry_id)
    free_rows = conn.execute(
        """
        SELECT te.teacher_id, te.name
        FROM teacher_free tf
        JOIN teachers te ON tf.teacher_id = te.teacher_id
        WHERE tf.period_id = ?
        ORDER BY te.teacher_id;
        """,
        (period["period_id"],),
    ).fetchall()

    class_teachers = {
        r["teacher_id"]
        for r in conn.execute(
            """
            SELECT DISTINCT teacher_id
            FROM timetable
            WHERE class_id = ? AND status != 'UNFIXED' AND entry_id != ?;
            """,
            (class_id, exclude_entry_id or -1),
        ).fetchall()
    }

    candidates: list[tuple[int, str, bool, str]] = []
    for row in free_rows:
        tid = row["teacher_id"]
        tname = row["name"]
        if tid in booked_teachers:
            continue
        if _is_resource_disrupted(
            disruptions, "TEACHER", tid, period["start_hr"], period["end_hr"]
        ):
            continue
        already_teaches = tid in class_teachers
        if already_teaches:
            reason = f"{tname} is free in {period['time_slot']} and already teaches this class"
        else:
            reason = f"{tname} is free in {period['time_slot']} with no clashes"
        candidates.append((tid, tname, already_teaches, reason))

    candidates.sort(key=lambda item: (not item[2], item[0]))
    return candidates


def _candidate_rooms_for_period(
    conn: sqlite3.Connection,
    period: dict[str, Any],
    session_type: str,
    disruptions: list[dict[str, Any]],
    exclude_entry_id: int | None = None,
) -> list[tuple[int, str, str]]:
    """Return valid free rooms suitable for session_type in period."""
    _, _, booked_rooms = _booked_in_period(conn, period["period_id"], exclude_entry_id)
    free_rows = conn.execute(
        """
        SELECT r.room_id, r.name, r.room_type
        FROM room_free rf
        JOIN rooms r ON rf.room_id = r.room_id
        WHERE rf.period_id = ?
        ORDER BY r.room_id;
        """,
        (period["period_id"],),
    ).fetchall()

    candidates: list[tuple[int, str, str, int]] = []
    for row in free_rows:
        rid = row["room_id"]
        rname = row["name"]
        rtype = row["room_type"]
        if rid in booked_rooms:
            continue
        if session_type == "LAB" and rtype != "LAB":
            continue
        if _is_resource_disrupted(
            disruptions, "ROOM", rid, period["start_hr"], period["end_hr"]
        ):
            continue
        pref_rank = 0 if (session_type == "LAB" or rtype == "CLASSROOM") else 1
        reason = f"{rname} ({rtype}) is free in {period['time_slot']}"
        candidates.append((rid, rname, reason, pref_rank))

    candidates.sort(key=lambda item: (item[3], item[0]))
    return [(rid, rname, reason) for rid, rname, reason, _ in candidates]


def validate_no_clashes(conn: sqlite3.Connection) -> None:
    """Explicitly check all clash and lab-room rules in Python before committing."""
    rows = conn.execute(
        """
        SELECT t.entry_id, t.period_id, t.class_id, t.teacher_id, t.room_id,
               t.session_type, t.status, r.room_type
        FROM timetable t
        JOIN rooms r ON t.room_id = r.room_id;
        """
    ).fetchall()

    seen_teacher: set[tuple[int, int]] = set()
    seen_class: set[tuple[int, int]] = set()
    seen_room: set[tuple[int, int]] = set()

    for row in rows:
        pid = row["period_id"]
        tk = (pid, row["teacher_id"])
        ck = (pid, row["class_id"])
        rk = (pid, row["room_id"])
        if tk in seen_teacher:
            raise ClashError(f"Teacher clash detected in period {pid}.")
        if ck in seen_class:
            raise ClashError(f"Class clash detected in period {pid}.")
        if rk in seen_room:
            raise ClashError(f"Room clash detected in period {pid}.")
        seen_teacher.add(tk)
        seen_class.add(ck)
        seen_room.add(rk)

        if row["status"] != "UNFIXED" and row["session_type"] == "LAB" and row["room_type"] != "LAB":
            raise ClashError(
                f"Lab session (entry {row['entry_id']}) cannot use non-lab room {row['room_id']}."
            )


def _find_move_proposal(
    conn: sqlite3.Connection,
    entry: dict[str, Any],
    disruptions: list[dict[str, Any]],
) -> MoveProposal | None:
    """Search other periods where class, teacher, and suitable room are all free."""
    periods = db.get_periods(conn)
    for period in periods:
        pid = period["period_id"]
        if pid == entry["period_id"]:
            continue

        booked_teachers, booked_classes, _ = _booked_in_period(conn, pid)
        if entry["class_id"] in booked_classes:
            continue

        rooms = _candidate_rooms_for_period(
            conn, period, entry["session_type"], disruptions
        )
        if not rooms:
            continue

        # Prefer keeping the original teacher if listed free and available in this period
        orig_tid = entry["teacher_id"]
        orig_tname = entry["teacher_name"]
        chosen_teacher: tuple[int, str, str] | None = None

        orig_free = conn.execute(
            "SELECT 1 FROM teacher_free WHERE teacher_id = ? AND period_id = ?;",
            (orig_tid, pid),
        ).fetchone()
        if (
            orig_free is not None
            and orig_tid not in booked_teachers
            and not _is_resource_disrupted(
                disruptions, "TEACHER", orig_tid, period["start_hr"], period["end_hr"]
            )
        ):
            chosen_teacher = (orig_tid, orig_tname, f"{orig_tname} is free in {period['time_slot']}")
        else:
            teacher_cands = _candidate_teachers_for_period(
                conn, period, entry["class_id"], disruptions
            )
            if teacher_cands:
                tid, tname, _, treason = teacher_cands[0]
                chosen_teacher = (tid, tname, treason)

        if chosen_teacher is None:
            continue

        rid, rname, _ = rooms[0]
        tid, tname, _ = chosen_teacher
        return MoveProposal(
            entry_id=entry["entry_id"],
            class_id=entry["class_id"],
            class_name=entry["class_name"],
            subject=entry["subject"],
            session_type=entry["session_type"],
            from_period_id=entry["period_id"],
            from_time_slot=entry["time_slot"],
            to_period_id=pid,
            to_time_slot=period["time_slot"],
            teacher_id=tid,
            teacher_name=tname,
            room_id=rid,
            room_name=rname,
            reason=(
                f"{entry['class_name']}, {tname}, and {rname} are all free "
                f"in {period['time_slot']}"
            ),
        )
    return None


def _build_notice(
    changes: list[ChangeItem],
    unfixed: list[AffectedEntry],
    move_proposals: list[MoveProposal],
) -> str:
    """Create a concise student-facing notice."""
    lines: list[str] = []
    proposal_by_entry = {p.entry_id: p for p in move_proposals}

    for ch in changes:
        if ch.action == "REASSIGNED":
            if ch.field == "teacher":
                lines.append(
                    f"{ch.class_name} {ch.subject} ({ch.time_slot}): "
                    f"New teacher {ch.new_value}."
                )
            elif ch.field == "room":
                lines.append(
                    f"{ch.class_name} {ch.subject} ({ch.time_slot}): "
                    f"Shifted to Room {ch.new_value}."
                )
            else:
                lines.append(
                    f"{ch.class_name} {ch.subject} ({ch.time_slot}): {ch.new_value}."
                )
        elif ch.action == "MOVED":
            lines.append(
                f"{ch.class_name} {ch.subject}: Moved from {ch.old_value} to {ch.new_value}."
            )

    for uf in unfixed:
        prop = proposal_by_entry.get(uf.entry_id)
        if prop is not None:
            lines.append(
                f"{uf.class_name} {uf.subject} ({uf.time_slot}) is paused; "
                f"proposed reschedule to {prop.to_time_slot} in {prop.room_name} "
                f"with {prop.teacher_name} (awaiting confirmation)."
            )
        else:
            lines.append(
                f"{uf.class_name} {uf.subject} ({uf.time_slot}) could not be rescheduled yet."
            )

    if not lines:
        return "No classes are affected; today's timetable remains unchanged."
    return " ".join(lines)


def _lookup_resource(
    conn: sqlite3.Connection, resource_type: str, resource_name: str
) -> tuple[int, str]:
    if resource_type == "TEACHER":
        row = conn.execute(
            "SELECT teacher_id AS id, name FROM teachers WHERE LOWER(name) = LOWER(?);",
            (resource_name,),
        ).fetchone()
    elif resource_type == "ROOM":
        row = conn.execute(
            "SELECT room_id AS id, name FROM rooms WHERE LOWER(name) = LOWER(?);",
            (resource_name,),
        ).fetchone()
    else:
        raise ValueError(f"Unsupported resource_type: {resource_type}")

    if row is None:
        raise ValueError(f"{resource_type} '{resource_name}' not found in database.")
    return row["id"], row["name"]


def apply_disruption(
    conn: sqlite3.Connection,
    resource_type: str,
    resource_name: str,
    from_hr: int,
    to_hr: int,
    message: str = "",
) -> SolveResult:
    """Record a disruption and repair the current timetable inside an atomic transaction."""
    resource_id, canonical_name = _lookup_resource(conn, resource_type, resource_name)
    disruption_input = DisruptionInput(
        resource_type=resource_type,
        resource_id=resource_id,
        resource_name=canonical_name,
        from_hr=from_hr,
        to_hr=to_hr,
        message=message or f"{canonical_name} unavailable {from_hr}-{to_hr}",
    )

    try:
        conn.execute("BEGIN;")
        cur = conn.execute(
            """
            INSERT INTO disruptions (message, resource_type, resource_id, from_hr, to_hr)
            VALUES (?, ?, ?, ?, ?);
            """,
            (
                disruption_input.message,
                resource_type,
                resource_id,
                from_hr,
                to_hr,
            ),
        )
        disruption_id = int(cur.lastrowid)

        all_disruptions = _load_disruptions(conn)
        current_rows = db.get_timetable(conn)

        affected_rows = [
            row
            for row in current_rows
            if periods_overlap(row["start_hr"], row["end_hr"], from_hr, to_hr)
            and (
                (resource_type == "TEACHER" and row["teacher_id"] == resource_id)
                or (resource_type == "ROOM" and row["room_id"] == resource_id)
            )
        ]

        affected_list: list[AffectedEntry] = []
        broken_fixes: list[str] = []
        changes: list[ChangeItem] = []
        unfixed: list[AffectedEntry] = []
        move_proposals: list[MoveProposal] = []

        for row in affected_rows:
            was_fix = row["status"] == "CHANGED"
            aff = AffectedEntry(
                entry_id=row["entry_id"],
                period_id=row["period_id"],
                time_slot=row["time_slot"],
                class_id=row["class_id"],
                class_name=row["class_name"],
                subject=row["subject"],
                session_type=row["session_type"],
                teacher_id=row["teacher_id"],
                teacher_name=row["teacher_name"],
                room_id=row["room_id"],
                room_name=row["room_name"],
                was_earlier_fix=was_fix,
            )
            affected_list.append(aff)

            if was_fix:
                who_broke = (
                    row["teacher_name"] if resource_type == "TEACHER" else row["room_name"]
                )
                broken_fixes.append(
                    f"Earlier fix broke: {row['class_name']} {row['subject']} "
                    f"({row['time_slot']}) relied on {who_broke}."
                )

            period_info = {
                "period_id": row["period_id"],
                "start_hr": row["start_hr"],
                "end_hr": row["end_hr"],
                "time_slot": row["time_slot"],
            }

            teacher_broken = _is_resource_disrupted(
                all_disruptions, "TEACHER", row["teacher_id"], row["start_hr"], row["end_hr"]
            )
            room_broken = _is_resource_disrupted(
                all_disruptions, "ROOM", row["room_id"], row["start_hr"], row["end_hr"]
            )

            fixed_same_period = False
            if teacher_broken and not room_broken:
                cands = _candidate_teachers_for_period(
                    conn, period_info, row["class_id"], all_disruptions, exclude_entry_id=row["entry_id"]
                )
                if cands:
                    new_tid, new_tname, _, reason = cands[0]
                    conn.execute(
                        "UPDATE timetable SET teacher_id = ?, status = 'CHANGED' WHERE entry_id = ?;",
                        (new_tid, row["entry_id"]),
                    )
                    conn.execute(
                        """
                        INSERT INTO change_log (disruption_id, entry_id, field, old_value, new_value, reason)
                        VALUES (?, ?, 'teacher', ?, ?, ?);
                        """,
                        (disruption_id, row["entry_id"], row["teacher_name"], new_tname, reason),
                    )
                    changes.append(
                        ChangeItem(
                            entry_id=row["entry_id"],
                            class_name=row["class_name"],
                            subject=row["subject"],
                            time_slot=row["time_slot"],
                            action="REASSIGNED",
                            field="teacher",
                            old_value=row["teacher_name"],
                            new_value=new_tname,
                            reason=reason,
                        )
                    )
                    fixed_same_period = True

            elif room_broken and not teacher_broken:
                rcands = _candidate_rooms_for_period(
                    conn, period_info, row["session_type"], all_disruptions, exclude_entry_id=row["entry_id"]
                )
                if rcands:
                    new_rid, new_rname, reason = rcands[0]
                    conn.execute(
                        "UPDATE timetable SET room_id = ?, status = 'CHANGED' WHERE entry_id = ?;",
                        (new_rid, row["entry_id"]),
                    )
                    conn.execute(
                        """
                        INSERT INTO change_log (disruption_id, entry_id, field, old_value, new_value, reason)
                        VALUES (?, ?, 'room', ?, ?, ?);
                        """,
                        (disruption_id, row["entry_id"], row["room_name"], new_rname, reason),
                    )
                    changes.append(
                        ChangeItem(
                            entry_id=row["entry_id"],
                            class_name=row["class_name"],
                            subject=row["subject"],
                            time_slot=row["time_slot"],
                            action="REASSIGNED",
                            field="room",
                            old_value=row["room_name"],
                            new_value=new_rname,
                            reason=reason,
                        )
                    )
                    fixed_same_period = True

            else:
                # Both teacher and room are disrupted in this period
                tcands = _candidate_teachers_for_period(
                    conn, period_info, row["class_id"], all_disruptions, exclude_entry_id=row["entry_id"]
                )
                rcands = _candidate_rooms_for_period(
                    conn, period_info, row["session_type"], all_disruptions, exclude_entry_id=row["entry_id"]
                )
                if tcands and rcands:
                    new_tid, new_tname, _, treason = tcands[0]
                    new_rid, new_rname, rreason = rcands[0]
                    reason = f"{treason}; {rreason}"
                    conn.execute(
                        """
                        UPDATE timetable
                        SET teacher_id = ?, room_id = ?, status = 'CHANGED'
                        WHERE entry_id = ?;
                        """,
                        (new_tid, new_rid, row["entry_id"]),
                    )
                    conn.execute(
                        """
                        INSERT INTO change_log (disruption_id, entry_id, field, old_value, new_value, reason)
                        VALUES (?, ?, 'teacher_room', ?, ?, ?);
                        """,
                        (
                            disruption_id,
                            row["entry_id"],
                            f"{row['teacher_name']} / {row['room_name']}",
                            f"{new_tname} / {new_rname}",
                            reason,
                        ),
                    )
                    changes.append(
                        ChangeItem(
                            entry_id=row["entry_id"],
                            class_name=row["class_name"],
                            subject=row["subject"],
                            time_slot=row["time_slot"],
                            action="REASSIGNED",
                            field="teacher_room",
                            old_value=f"{row['teacher_name']} / {row['room_name']}",
                            new_value=f"{new_tname} / {new_rname}",
                            reason=reason,
                        )
                    )
                    fixed_same_period = True

            if not fixed_same_period:
                needed_type = "LAB room" if row["session_type"] == "LAB" else "replacement"
                unfix_reason = f"No suitable free {needed_type} available in {row['time_slot']}."
                conn.execute(
                    "UPDATE timetable SET status = 'UNFIXED' WHERE entry_id = ?;",
                    (row["entry_id"],),
                )
                conn.execute(
                    """
                    INSERT INTO change_log (disruption_id, entry_id, field, old_value, new_value, reason)
                    VALUES (?, ?, 'status', ?, 'UNFIXED', ?);
                    """,
                    (disruption_id, row["entry_id"], row["status"], unfix_reason),
                )
                unfixed.append(aff)
                changes.append(
                    ChangeItem(
                        entry_id=row["entry_id"],
                        class_name=row["class_name"],
                        subject=row["subject"],
                        time_slot=row["time_slot"],
                        action="UNFIXED",
                        field="status",
                        old_value=row["status"],
                        new_value="UNFIXED",
                        reason=unfix_reason,
                    )
                )
                proposal = _find_move_proposal(conn, row, all_disruptions)
                if proposal is not None:
                    move_proposals.append(proposal)

        validate_no_clashes(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    notice = _build_notice(changes, unfixed, move_proposals)
    return SolveResult(
        disruption_id=disruption_id,
        disruption=disruption_input,
        affected=affected_list,
        broken_fixes=broken_fixes,
        changes=changes,
        unfixed=unfixed,
        move_proposals=move_proposals,
        notice=notice,
    )


def apply_move_proposal(
    conn: sqlite3.Connection,
    proposal: MoveProposal,
    disruption_id: int | None = None,
) -> ChangeItem:
    """Apply a confirmed cross-period move proposal after re-checking availability and clashes."""
    try:
        conn.execute("BEGIN;")
        entry = conn.execute(
            """
            SELECT t.entry_id, t.period_id, t.class_id, t.subject, t.session_type,
                   c.name AS class_name, te.name AS teacher_name, r.name AS room_name
            FROM timetable t
            JOIN classes c ON t.class_id = c.class_id
            JOIN teachers te ON t.teacher_id = te.teacher_id
            JOIN rooms r ON t.room_id = r.room_id
            WHERE t.entry_id = ?;
            """,
            (proposal.entry_id,),
        ).fetchone()
        if entry is None:
            raise ClashError(f"Timetable entry {proposal.entry_id} no longer exists.")

        target_period = conn.execute(
            "SELECT period_id, start_hr, end_hr FROM periods WHERE period_id = ?;",
            (proposal.to_period_id,),
        ).fetchone()
        if target_period is None:
            raise ClashError(f"Target period {proposal.to_period_id} not found.")

        disruptions = _load_disruptions(conn)
        if _is_resource_disrupted(
            disruptions,
            "TEACHER",
            proposal.teacher_id,
            target_period["start_hr"],
            target_period["end_hr"],
        ):
            raise ClashError(f"{proposal.teacher_name} is disrupted in {proposal.to_time_slot}.")
        if _is_resource_disrupted(
            disruptions,
            "ROOM",
            proposal.room_id,
            target_period["start_hr"],
            target_period["end_hr"],
        ):
            raise ClashError(f"{proposal.room_name} is disrupted in {proposal.to_time_slot}.")

        booked_teachers, booked_classes, booked_rooms = _booked_in_period(
            conn, proposal.to_period_id, exclude_entry_id=proposal.entry_id
        )
        if proposal.class_id in booked_classes:
            raise ClashError(f"{proposal.class_name} is already booked in {proposal.to_time_slot}.")
        if proposal.teacher_id in booked_teachers:
            raise ClashError(f"{proposal.teacher_name} is already booked in {proposal.to_time_slot}.")
        if proposal.room_id in booked_rooms:
            raise ClashError(f"{proposal.room_name} is already booked in {proposal.to_time_slot}.")

        conn.execute(
            """
            UPDATE timetable
            SET period_id = ?, teacher_id = ?, room_id = ?, status = 'CHANGED'
            WHERE entry_id = ?;
            """,
            (proposal.to_period_id, proposal.teacher_id, proposal.room_id, proposal.entry_id),
        )

        if disruption_id is None:
            row = conn.execute(
                "SELECT MAX(disruption_id) AS did FROM disruptions;"
            ).fetchone()
            disruption_id = row["did"] if row and row["did"] is not None else None

        if disruption_id is not None:
            conn.execute(
                """
                INSERT INTO change_log (disruption_id, entry_id, field, old_value, new_value, reason)
                VALUES (?, ?, 'move', ?, ?, ?);
                """,
                (
                    disruption_id,
                    proposal.entry_id,
                    f"{proposal.from_time_slot} / {entry['room_name']}",
                    f"{proposal.to_time_slot} / {proposal.room_name} / {proposal.teacher_name}",
                    proposal.reason,
                ),
            )

        validate_no_clashes(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return ChangeItem(
        entry_id=proposal.entry_id,
        class_name=proposal.class_name,
        subject=proposal.subject,
        time_slot=proposal.to_time_slot,
        action="MOVED",
        field="move",
        old_value=f"{proposal.from_time_slot} ({entry['room_name']})",
        new_value=f"{proposal.to_time_slot} ({proposal.room_name}, {proposal.teacher_name})",
        reason=proposal.reason,
    )


def get_unfixed_move_proposals(conn: sqlite3.Connection) -> list[MoveProposal]:
    """Return valid cross-period move proposals for all currently UNFIXED entries."""
    disruptions = _load_disruptions(conn)
    proposals: list[MoveProposal] = []
    for row in db.get_timetable(conn):
        if row["status"] == "UNFIXED":
            prop = _find_move_proposal(conn, row, disruptions)
            if prop is not None:
                proposals.append(prop)
    return proposals


def get_change_history(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return audit log of applied timetable changes."""
    rows = conn.execute(
        """
        SELECT cl.change_id, d.message AS disruption_message, c.name AS class_name,
               t.subject, cl.field, cl.old_value, cl.new_value, cl.reason, d.created_at
        FROM change_log cl
        JOIN disruptions d ON cl.disruption_id = d.disruption_id
        JOIN timetable t ON cl.entry_id = t.entry_id
        JOIN classes c ON t.class_id = c.class_id
        ORDER BY cl.change_id DESC;
        """
    ).fetchall()
    return [dict(r) for r in rows]
