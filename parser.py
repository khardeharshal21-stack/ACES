from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Callable


class ParserError(Exception):
    """Raised when the Gemini API call fails or returns unusable output."""


@dataclass
class ParsedDisruption:
    resource_type: str | None
    name: str | None
    from_hr: int | None
    to_hr: int | None
    clarify: str | None = None


LLMCallable = Callable[[str, list[str], list[str]], dict[str, Any] | str]


def get_llm_config() -> tuple[str | None, str]:
    """Read LLM_API_KEY and LLM_MODEL from Streamlit secrets or environment variables."""
    api_key = os.environ.get("LLM_API_KEY")
    model = os.environ.get("LLM_MODEL")

    try:
        import streamlit as st

        if not api_key and "LLM_API_KEY" in st.secrets:
            api_key = str(st.secrets["LLM_API_KEY"])
        if not model and "LLM_MODEL" in st.secrets:
            model = str(st.secrets["LLM_MODEL"])
    except Exception:
        pass

    return (api_key.strip() if api_key else None), (model.strip() if model else "gemini-3.5-flash-lite")


def _call_gemini(
    message: str,
    teacher_names: list[str],
    room_names: list[str],
) -> dict[str, Any]:
    api_key, model = get_llm_config()
    if not api_key:
        raise ParserError("LLM_API_KEY is not configured in Streamlit secrets or environment.")

    try:
        from google import genai
        from google.genai import types
    except Exception as exc:
        raise ParserError(f"google-genai SDK unavailable: {exc}") from exc

    prompt = (
        "Extract timetable disruption details from the user message into strict JSON with keys:\n"
        '  "resource_type": "TEACHER" or "ROOM" or null,\n'
        '  "name": string or null,\n'
        '  "from_hr": integer (0-24) or null,\n'
        '  "to_hr": integer (0-24) or null,\n'
        '  "clarify": string or null.\n\n'
        "Rules:\n"
        f"- Known teachers: {', '.join(teacher_names)}\n"
        f"- Known rooms: {', '.join(room_names)}\n"
        "- Use 24-hour integers (e.g., 12-1 means from_hr=12, to_hr=13; after 11 / from 11 means from_hr=11, to_hr=24).\n"
        '- "today" or whole-day outage with no specific hours means from_hr=0, to_hr=24.\n'
        "- If the teacher/room name or meaning is unclear or missing (e.g., 'Sir is not coming'), "
        'set "clarify" to a short question for the user and do not guess.\n'
        "- Return JSON only.\n\n"
        f"User message: {message}"
    )

    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.0,
            ),
        )
        text = (response.text or "").strip()
        if not text:
            raise ParserError("Empty response from Gemini.")
        return json.loads(text)
    except ParserError:
        raise
    except Exception as exc:
        raise ParserError(f"Gemini request failed: {exc}") from exc


def _match_db_name(
    raw_name: str,
    resource_type: str | None,
    teacher_names: list[str],
    room_names: list[str],
) -> tuple[str | None, str | None]:
    """Match raw_name against DB names only; return (matched_type, canonical_name) or (None, None)."""
    cleaned = raw_name.strip()
    if not cleaned:
        return None, None

    teacher_map = {t.lower(): t for t in teacher_names}
    room_map = {r.lower(): r for r in room_names}

    def match_teacher(candidate: str) -> str | None:
        low = candidate.lower().strip()
        if low in teacher_map:
            return teacher_map[low]
        stripped = re.sub(r"\b(sir|madam|ma'am|prof\.?|mr\.?|mrs\.?|ms\.?)\b", "", low).strip()
        if stripped and stripped in teacher_map:
            return teacher_map[stripped]
        return None

    def match_room(candidate: str) -> str | None:
        low = candidate.lower().strip()
        if low in room_map:
            return room_map[low]
        stripped = re.sub(r"^room\s+", "", low).strip()
        if stripped and stripped in room_map:
            return room_map[stripped]
        return None

    if resource_type == "TEACHER":
        matched = match_teacher(cleaned)
        return ("TEACHER", matched) if matched else (None, None)

    if resource_type == "ROOM":
        matched = match_room(cleaned)
        return ("ROOM", matched) if matched else (None, None)

    matched_t = match_teacher(cleaned)
    if matched_t:
        return "TEACHER", matched_t
    matched_r = match_room(cleaned)
    if matched_r:
        return "ROOM", matched_r
    return None, None


def validate_parsed_payload(
    raw: dict[str, Any] | str,
    teacher_names: list[str],
    room_names: list[str],
) -> ParsedDisruption:
    """Validate LLM JSON strictly in Python and reject unknown names."""
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ParserError(f"Invalid JSON from parser: {exc}") from exc
    elif isinstance(raw, dict):
        data = raw
    else:
        raise ParserError("Parser output must be a JSON object.")

    clarify_text = data.get("clarify")
    if isinstance(clarify_text, str) and clarify_text.strip():
        return ParsedDisruption(
            resource_type=data.get("resource_type"),
            name=data.get("name"),
            from_hr=data.get("from_hr"),
            to_hr=data.get("to_hr"),
            clarify=clarify_text.strip(),
        )

    rtype = data.get("resource_type")
    if isinstance(rtype, str):
        rtype = rtype.strip().upper()
    if rtype not in ("TEACHER", "ROOM", None, ""):
        return ParsedDisruption(
            resource_type=None,
            name=None,
            from_hr=None,
            to_hr=None,
            clarify="Please clarify whether a teacher or a room is unavailable.",
        )
    if rtype == "":
        rtype = None

    raw_name = data.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        if rtype == "TEACHER":
            msg = f"Which teacher is unavailable? Teachers: {', '.join(teacher_names)}."
        elif rtype == "ROOM":
            msg = f"Which room is unavailable? Rooms: {', '.join(room_names)}."
        else:
            msg = "Please specify which teacher or room is unavailable."
        return ParsedDisruption(rtype, None, None, None, clarify=msg)

    matched_type, canonical_name = _match_db_name(raw_name, rtype, teacher_names, room_names)
    if canonical_name is None or matched_type is None:
        if rtype == "TEACHER":
            msg = (
                f"'{raw_name.strip()}' is not in the teachers database. "
                f"Which teacher is unavailable? ({', '.join(teacher_names)})"
            )
        elif rtype == "ROOM":
            msg = (
                f"'{raw_name.strip()}' is not in the rooms database. "
                f"Which room is unavailable? ({', '.join(room_names)})"
            )
        else:
            msg = (
                f"'{raw_name.strip()}' was not found in the database. "
                "Please name a valid teacher or room."
            )
        return ParsedDisruption(rtype, None, None, None, clarify=msg)

    from_hr = data.get("from_hr")
    to_hr = data.get("to_hr")

    if from_hr is None and to_hr is None:
        return ParsedDisruption(
            matched_type,
            canonical_name,
            None,
            None,
            clarify=f"From what time is {canonical_name} unavailable? (e.g., 'from 11', '12-1', or 'today')",
        )

    try:
        from_int = int(from_hr) if from_hr is not None else 0
        to_int = int(to_hr) if to_hr is not None else 24
    except (TypeError, ValueError):
        return ParsedDisruption(
            matched_type,
            canonical_name,
            None,
            None,
            clarify=f"Could not understand the time range for {canonical_name}. Please specify hours (e.g. 11-12 or after 11).",
        )

    if 1 <= to_int <= 7 and from_int >= 8:
        to_int += 12
    if 1 <= from_int <= 7 and to_int >= 13:
        from_int += 12

    if not (0 <= from_int < to_int <= 24):
        return ParsedDisruption(
            matched_type,
            canonical_name,
            None,
            None,
            clarify=f"Time range {from_int}-{to_int} is unclear. Please specify start and end hours.",
        )

    return ParsedDisruption(
        resource_type=matched_type,
        name=canonical_name,
        from_hr=from_int,
        to_hr=to_int,
        clarify=None,
    )


def parse_disruption_message(
    message: str,
    teachers: list[dict[str, Any]],
    rooms: list[dict[str, Any]],
    llm_fn: LLMCallable | None = None,
) -> ParsedDisruption:
    """Convert natural language disruption message into a validated ParsedDisruption."""
    text = (message or "").strip()
    if not text:
        return ParsedDisruption(None, None, None, None, clarify="Please enter a disruption message.")

    teacher_names = [t["name"] for t in teachers]
    room_names = [r["name"] for r in rooms]

    caller = llm_fn or _call_gemini
    raw = caller(text, teacher_names, room_names)
    return validate_parsed_payload(raw, teacher_names, room_names)
