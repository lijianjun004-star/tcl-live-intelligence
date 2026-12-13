"""Internal, read-only projection of a single trusted daily.evaluate result.

Summaries cover assigned shifts in this batch, never all room sales. An ordinal
is local to one result and cannot be used as an identity or writeback key.
No model client, network, persistent storage, logging or input mutation.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re

_METRICS = ("gmv", "followers", "spend")
_AIR_WARNINGS = {
    "SESSION_NOT_CLOSED_IN_EVIDENCE", "NO_SESSION_OVERLAP",
    "SESSION_OVERLAP", "SESSION_COVERAGE_UNVERIFIED",
}
_BJ = timezone(timedelta(hours=8))


def _require(condition):
    if not condition:
        raise ValueError("MODEL_VIEW_INPUT")


def _stamp(text):
    _require(type(text) is str and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2})?(Z|[+-][0-9]{2}:[0-9]{2})", text))
    return datetime.fromisoformat(text).astimezone(_BJ)


def _duration(row, prefix):
    seconds = row.get(prefix + "_seconds")
    if seconds is None:
        return None
    _require(type(seconds) is int and 0 < seconds <= 86400)
    return seconds if (_stamp(row[prefix + "_end"]) - _stamp(row[prefix + "_start"])
                       == timedelta(seconds=seconds)) else None


def _metric(key, value):
    if value is None:
        return None
    if key == "followers":
        _require(type(value) is int and 0 <= value <= 10**15)
        return value
    _require(type(value) is str and re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,2})?", value))
    _require(Decimal(value) <= 10**15)
    return format(Decimal(value), ".2f")


def _air(row, group, actual, warnings):
    air = row.get("on_air_seconds")
    if actual is None or air is None or warnings & _AIR_WARNINGS:
        return None
    _require(type(air) is int and 0 <= air <= actual)
    sessions = row["sessions"]
    if not sessions or len(set(sessions)) != len(sessions):
        return None
    source = group["source"]
    if air < actual and not source.get("session_coverage_ref"):
        return None
    if not all(source["session_refs"].get(s) for s in sessions):
        return None
    return air


def _project(row, group, ordinal):
    role = row["role"]
    _require(role in ("主播", "助播") and row["write_allowed"] is False)
    _require(row["shop"] == group["shop"] and row["room"] == group["room"])
    _require(all(type(row[k]) is list for k in ("warnings", "blocked", "plan_alerts", "sessions")))
    review = []
    planned = _duration(row, "planned")
    warnings = set(row["warnings"])
    if row["blocked"]:
        review.append("BLOCKED")
    if row["plan_alerts"] or planned is None:
        review.append("PLAN_REVIEW")
    if any(w not in _AIR_WARNINGS and w.partition(":")[0] not in _METRICS for w in warnings):
        review.append("EVIDENCE_REVIEW")
    actual = None
    refs = group["source"]["references"].get(row["shift"], {})
    if not review and refs.get("start") and refs.get("end"):
        actual = _duration(row, "actual")
        if actual is not None and _stamp(row["actual_end"]) > _stamp(group["cutoff"]):
            actual = None
    if actual is None:
        review.append("HANDOVER_REVIEW")
    result = dict(ordinal=ordinal, role=role, planned_seconds=planned,
                  actual_seconds=actual, on_air_seconds=None, review=review,
                  gmv=None, followers=None, spend=None)
    if role == "助播":
        if any(row.get(k) is not None for k in (*_METRICS, "on_air_seconds")):
            review.append("ASSISTANT_CREDIT")
        return result
    air = result["on_air_seconds"] = _air(row, group, actual, warnings)
    if air is None:
        review.append("AIR_REVIEW")
    for k in _METRICS:
        if (air and group["source"]["field_mapping_refs"].get(k)
                and not any(w.partition(":")[0] == k for w in warnings)):
            result[k] = _metric(k, row.get(k))
        if result[k] is None:
            review.append(k.upper() + "_REVIEW")
    return result


def _sum(rows, key):
    values = [r[key] for r in rows]
    if not values or None in values:
        return None
    if key in ("gmv", "spend"):
        return format(sum(map(Decimal, values)), ".2f")
    return sum(values)


def _build(data):
    mode = data["mode"]
    _require(mode in ("synthetic", "historical", "authorized_observations"))
    _require(len(data["rooms"]) == 1 and data["real_write_count"] == 0)
    group = data["rooms"][0]
    _require(group["mode"] == group["source"]["mode"] == mode)
    _require(group["source"]["write_allowed"] is False)
    if group.get("feed") is not None:
        _require(group["feed"]["mode"] == mode)
    _require(group["sheet_mode"] == ("simulation" if mode == "synthetic" else "disabled"))
    rows = group["rows"]
    _require(len({r["row_key"] for r in rows}) == len(rows))
    _require(len(rows) == len(group["plan"]) == len({r["shift"] for r in rows}))
    _require({r["shift"] for r in rows} == {p["shift_id"] for p in group["plan"]})
    shifts = [_project(r, group, i) for i, r in enumerate(rows, 1)]
    hosts = [r for r in shifts if r["role"] == "主播"]
    summary = dict(shift_count=len(rows), host_count=len(hosts),
                   assistant_count=len(rows) - len(hosts),
                   review_count=sum(bool(r["review"]) for r in shifts),
                   planned_seconds=_sum(shifts, "planned_seconds"),
                   actual_seconds=_sum(shifts, "actual_seconds"),
                   host_actual_seconds=_sum(hosts, "actual_seconds"))
    for k in ("on_air_seconds", *_METRICS):
        summary[k] = _sum(hosts, k)
    return dict(schema_version=1, mode=mode, cutoff=_stamp(group["cutoff"]).isoformat(),
                live=False, write_allowed=False, summary=summary, shifts=shifts)


def build_view(data):
    """Accept server-generated results only. Never pass through diagnostic text."""
    try:
        return _build(data)
    except (LookupError, TypeError, ValueError, ArithmeticError, AttributeError):
        raise ValueError("MODEL_VIEW_INPUT") from None
