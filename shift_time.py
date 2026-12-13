"""Calculate evidence-gated shift and on-air durations; no remote side effects."""
from collections import defaultdict

def person_assignment_conflicts(shifts):
    """A proven start without a proven end is open for conflict detection."""
    grouped = defaultdict(list)
    for (shop, _), xs in shifts.items():
        for x in xs:
            if x["a0"] and x["proof0"]:
                grouped[shop, x["host"]].append(x)
    # A person key is guaranteed unique only inside the same shop for this input.
    double_booked = set()
    for xs in grouped.values():
        open_intervals = []
        for x in sorted(xs, key=lambda v: v["a0"]):
            open_intervals = [v for v in open_intervals if not v["a1"] or not v["proof1"] or v["a1"] > x["a0"]]
            if open_intervals:
                double_booked.add(id(x))
                double_booked.update(id(v) for v in open_intervals)
            open_intervals.append(x)
    return double_booked

def has_session_overlap(windows):
    """Windows are sorted by start and already clipped to the requested time."""
    return any(prev[2] > nex[1] for prev, nex in zip(windows, windows[1:]))

def timeline_proved(room, start, end):
    """A verified gap only counts inside the evidenced session list's window."""
    a, b = room.get("timeline_start"), room.get("timeline_end")
    return room["timeline_verified"] and (
        (a is None and b is None) or (a is not None and b is not None and a <= start < end <= b)
    )

def duration_rows(rooms, shifts, sessions, host_conflicts, double_booked, asof, fmt, seconds):
    out = []
    for k, xs in sorted(shifts.items()):
        for x in sorted(xs, key=lambda v: (v["p0"], v["id"])):
            a, b = x["a0"], x["a1"]
            work_warnings, air_warnings = [], []
            if not rooms[k]["verified"]:
                work_warnings.append("ROOM_IDENTITY_NOT_VERIFIED")
            if a is None or b is None or b > asof or not x["proof0"] or not x["proof1"]:
                work_warnings.append("ACTUAL_SHIFT_BOUNDARY_NOT_CONFIRMED")
            if id(x) in double_booked:
                work_warnings.append("PERSON_ASSIGNMENT_OVERLAP")
            if x["role"] == "host" and x["id"] in host_conflicts.get(k, ()):
                work_warnings.append("HOST_OVERLAP")
            airtime = None
            if x["role"] == "host" and not work_warnings:
                windows = []
                for s in sessions.get(k, ()):
                    left, right = max(a, s["start"]), min(b, s["end"] or b)
                    if left >= right:
                        continue
                    if not s["end"] or s["end"] > asof:
                        air_warnings.append("SESSION_NOT_CLOSED_IN_EVIDENCE")
                    windows.append((s["key"], left, right))
                if not windows:
                    air_warnings.append("NO_SESSION_OVERLAP")
                elif has_session_overlap(windows):
                    air_warnings.append("SESSION_OVERLAP")
                elif not timeline_proved(rooms[k], a, b) and (
                    windows[0][1] > a or windows[-1][2] < b or
                    any(prev[2] < nex[1] for prev, nex in zip(windows, windows[1:]))
                ):
                    air_warnings.append("SESSION_COVERAGE_UNVERIFIED")
                if not air_warnings:
                    airtime = sum(seconds(end, start) for _, start, end in windows)
            out.append({
                "shop": k[0], "room": k[1], "shift": x["id"], "person_key": x["host"],
                "role": "主播" if x["role"] == "host" else "助播", "business_date": x["day"],
                "planned_start": fmt(x["p0"]), "planned_end": fmt(x["p1"]),
                "planned_seconds": seconds(x["p1"], x["p0"]),
                "actual_start": fmt(a) if not work_warnings else None,
                "actual_end": fmt(b) if not work_warnings else None,
                "actual_seconds": seconds(b, a) if not work_warnings else None,
                "on_air_seconds": airtime,
                "on_air_status": "NOT_APPLICABLE" if x["role"] != "host" else
                    "EVIDENCE_AVAILABLE" if airtime is not None else "PENDING",
                "work_warnings": work_warnings, "air_warnings": sorted(set(air_warnings)),
                "write_allowed": False,
            })
    return out
