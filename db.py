from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
SCHEMA_PATH = BASE_DIR / "schema.sql"
DEFAULT_DB_PATH = BASE_DIR / "classrescue.db"

_DROP_ORDER = (
    "change_log",
    "disruptions",
    "room_free",
    "teacher_free",
    "timetable",
    "periods",
    "rooms",
    "classes",
    "teachers",
)


def format_hour(hr: int) -> int:
    """Convert 24-hour integer to 12-hour clock display (e.g. 13 -> 1)."""
    if hr == 0:
        return 12
    return hr if hr <= 12 else hr - 12


def format_period(start_hr: int, end_hr: int) -> str:
    """Format a period range for display (e.g. 12, 13 -> '12-1')."""
    return f"{format_hour(start_hr)}-{format_hour(end_hr)}"


def get_connection(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys enabled and Row factory."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | Path = DEFAULT_DB_PATH, reset: bool = False) -> None:
    """Initialize SQLite database from schema.sql if missing or when reset=True."""
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with get_connection(db_path) as conn:
        if reset:
            conn.execute("PRAGMA foreign_keys = OFF;")
            for table in _DROP_ORDER:
                conn.execute(f"DROP TABLE IF EXISTS {table};")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.executescript(schema_sql)
            return

        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='timetable';"
        ).fetchone()
        if row is None:
            conn.executescript(schema_sql)


def reset_db(db_path: str | Path = DEFAULT_DB_PATH) -> None:
    """Reset database back to the initial state defined in schema.sql."""
    init_db(db_path=db_path, reset=True)


def get_timetable(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return today's full timetable joined with period, class, teacher, and room details."""
    rows = conn.execute(
        """
        SELECT
            t.entry_id,
            t.period_id,
            p.start_hr,
            p.end_hr,
            t.class_id,
            c.name AS class_name,
            t.subject,
            t.session_type,
            t.teacher_id,
            te.name AS teacher_name,
            t.room_id,
            r.name AS room_name,
            r.room_type,
            t.status
        FROM timetable t
        JOIN periods p  ON t.period_id = p.period_id
        JOIN classes c  ON t.class_id = c.class_id
        JOIN teachers te ON t.teacher_id = te.teacher_id
        JOIN rooms r    ON t.room_id = r.room_id
        ORDER BY p.start_hr, c.name;
        """
    ).fetchall()
    result: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["time_slot"] = format_period(item["start_hr"], item["end_hr"])
        result.append(item)
    return result


def get_teachers(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT teacher_id, name FROM teachers ORDER BY teacher_id;"
    ).fetchall()
    return [dict(r) for r in rows]


def get_rooms(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT room_id, name, room_type FROM rooms ORDER BY room_id;"
    ).fetchall()
    return [dict(r) for r in rows]


def get_classes(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT class_id, name FROM classes ORDER BY class_id;"
    ).fetchall()
    return [dict(r) for r in rows]


def get_periods(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT period_id, start_hr, end_hr FROM periods ORDER BY start_hr;"
    ).fetchall()
    result: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["time_slot"] = format_period(item["start_hr"], item["end_hr"])
        result.append(item)
    return result


def get_free_slots(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    """Return listed free periods for teachers and rooms."""
    teacher_rows = conn.execute(
        """
        SELECT te.teacher_id, te.name, p.period_id, p.start_hr, p.end_hr
        FROM teacher_free tf
        JOIN teachers te ON tf.teacher_id = te.teacher_id
        JOIN periods p   ON tf.period_id = p.period_id
        ORDER BY te.name, p.start_hr;
        """
    ).fetchall()
    room_rows = conn.execute(
        """
        SELECT r.room_id, r.name, r.room_type, p.period_id, p.start_hr, p.end_hr
        FROM room_free rf
        JOIN rooms r   ON rf.room_id = r.room_id
        JOIN periods p ON rf.period_id = p.period_id
        ORDER BY r.name, p.start_hr;
        """
    ).fetchall()
    return {
        "teachers": [
            {**dict(r), "time_slot": format_period(r["start_hr"], r["end_hr"])}
            for r in teacher_rows
        ],
        "rooms": [
            {**dict(r), "time_slot": format_period(r["start_hr"], r["end_hr"])}
            for r in room_rows
        ],
    }
