"""Final safety gate for cross-room person overlap and duplicate credit checks."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

PERSON_OVERLAP = "PERSON_OVERLAP"
HOST_OVERLAP = "HOST_OVERLAP"
ASSISTANT_CREDIT = "ASSISTANT_CREDIT"
NO_SESSION = "NO_SESSION"
MISSING_HANDOVER = "MISSING_HANDOVER"
BAD_TIME = "BAD_TIME"

_VALID_ROLES = frozenset({"host", "assistant"})
_ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class _IntervalRow:
    row_key: str
    start: datetime
    end: datetime


def _require_non_empty_str(row: Mapping[str, Any], field: str) -> str:
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value


def _parse_role(row: Mapping[str, Any]) -> str:
    role = row.get("role")
    if not isinstance(role, str) or role not in _VALID_ROLES:
        raise ValueError(f"role must be one of {sorted(_VALID_ROLES)}")
    return role


def _parse_sessions(row: Mapping[str, Any]) -> bool:
    if "sessions" not in row:
        raise ValueError("sessions is required")
    raw = row["sessions"]
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        raise ValueError("sessions must be a list of strings")
    has_session = False
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("each session id must be a string")
        if item.strip():
            has_session = True
    return has_session


def _parse_gmv(row: Mapping[str, Any]) -> Decimal | None:
    raw = row.get("gmv")
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("gmv must be a numeric string or None")
    text = raw.strip()
    if not text:
        raise ValueError("gmv must be a numeric string or None")
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"invalid gmv numeric string: {raw!r}") from exc
    if not value.is_finite():
        raise ValueError(f"gmv must be finite: {raw!r}")
    return value


def _parse_aware_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return dt.astimezone(timezone.utc)


def _mark_overlaps(
    items: list[_IntervalRow],
    code: str,
    violations: dict[str, set[str]],
) -> None:
    if len(items) < 2:
        return
    ordered = sorted(items, key=lambda item: (item.start, item.end, item.row_key))
    active = ordered[0]
    for current in ordered[1:]:
        if current.start < active.end:
            violations[active.row_key].add(code)
            violations[current.row_key].add(code)
        if current.end > active.end:
            active = current


def check(rows: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    """Validate settlement rows and return blocked row_key -> sorted reason codes."""
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes, bytearray)):
        raise ValueError("rows must be a sequence of row dicts")

    seen_keys: set[str] = set()
    violations: dict[str, set[str]] = defaultdict(set)
    by_person: dict[tuple[str, str], list[_IntervalRow]] = defaultdict(list)
    by_room_host: dict[tuple[str, str], list[_IntervalRow]] = defaultdict(list)

    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("each row must be a mapping")

        row_key = _require_non_empty_str(row, "row_key")
        if row_key in seen_keys:
            raise ValueError(f"duplicate row_key: {row_key!r}")
        seen_keys.add(row_key)

        shop = _require_non_empty_str(row, "shop")
        room = _require_non_empty_str(row, "room")
        person_key = _require_non_empty_str(row, "person_key")
        role = _parse_role(row)
        has_session = _parse_sessions(row)
        gmv = _parse_gmv(row)

        if role == "assistant" and gmv is not None:
            violations[row_key].add(ASSISTANT_CREDIT)

        if gmv is not None and gmv != _ZERO and not has_session:
            violations[row_key].add(NO_SESSION)

        raw_start = row.get("actual_start")
        raw_end = row.get("actual_end")
        start_dt: datetime | None = None
        end_dt: datetime | None = None
        has_missing = False
        has_bad_time = False

        if raw_start is None:
            has_missing = True
        else:
            start_dt = _parse_aware_iso(raw_start)
            if start_dt is None:
                has_bad_time = True

        if raw_end is None:
            has_missing = True
        else:
            end_dt = _parse_aware_iso(raw_end)
            if end_dt is None:
                has_bad_time = True

        if has_missing:
            violations[row_key].add(MISSING_HANDOVER)

        if start_dt is not None and end_dt is not None:
            if end_dt <= start_dt:
                has_bad_time = True
            else:
                interval = _IntervalRow(row_key=row_key, start=start_dt, end=end_dt)
                by_person[(shop, person_key)].append(interval)
                if role == "host":
                    by_room_host[(shop, room)].append(interval)

        if has_bad_time:
            violations[row_key].add(BAD_TIME)

    for group in by_person.values():
        _mark_overlaps(group, PERSON_OVERLAP, violations)

    for group in by_room_host.values():
        _mark_overlaps(group, HOST_OVERLAP, violations)

    return {
        row_key: sorted(codes)
        for row_key, codes in violations.items()
        if codes
    }
