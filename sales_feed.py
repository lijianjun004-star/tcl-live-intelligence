"""One immutable batch of approved cumulative exports. No network or writes."""
from __future__ import annotations
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import csv
import json

import approved_exports
import room_link
import 经营核算 as accounting
from roster_readonly import Blocked, key, require, stamp

FILES = ("sessions", "observations")
IDENTITY = ("shop", "account", "room")
UNITS = {"gmv": "元", "followers": "人", "spend": "元"}


def contract_sha256(manifest):
    """Fixed by the data owner on first review, not recomputed as approval at ingestion."""
    fixed = {k: manifest[k] for k in ("version", "mode", *IDENTITY, "approval_ref", "channels")}
    fixed["exports"] = {t: {f: manifest["exports"][t][f] for f in ("columns", "approval_ref")}
                        for t in FILES}
    blob = json.dumps(fixed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(blob.encode("utf-8")).hexdigest()


def _scope(feed, binding, cutoff):
    require(type(feed["version"]) is int and feed["version"] == 1, "FEED_VERSION")
    require(feed["mode"] in ("historical", "synthetic"), "FEED_MODE")
    require(feed["read_approved"] is True, "FEED_NOT_APPROVED")
    require(binding.get("verified") is True and binding.get("platform") == "douyin", "FEED_NOT_BOUND")
    room_link.scoped(binding, feed)
    key(feed["approval_ref"])
    key(feed["batch_ref"])
    require(set(feed["exports"]) == set(FILES), "FEED_TABLE_SELECTION")
    require(stamp(feed["as_of"]) == cutoff, "FEED_CUTOFF_MISMATCH")
    require(stamp(binding["valid_from"]) <= cutoff <= stamp(binding["valid_until"]), "FEED_EXPIRED")
    for field in IDENTITY:
        key(binding[field])
    if feed["mode"] == "synthetic":
        require(all(binding[f].startswith("DEMO_") for f in IDENTITY), "DEMO_SCOPE_ONLY")
    else:
        require(not any(binding[f].lower().startswith(("demo", "test", "sim")) for f in IDENTITY),
                "REAL_SCOPE_ONLY")
        require(cutoff <= datetime.now(accounting.BJ), "FEED_FUTURE")
    pin = contract_sha256(feed)
    if feed["mode"] != "synthetic" or "sales_feed_sha256" in binding:
        require(binding.get("sales_feed_sha256") == pin, "FEED_CONTRACT_REVIEW")
    return pin


def _validate(doc, binding, cutoff):
    sessions = room_link.read_sessions(doc, binding, cutoff)
    ordered = sorted(sessions.values(), key=lambda s: stamp(s["start"]))
    for previous, current in zip(ordered, ordered[1:]):
        require(previous["end"] and stamp(previous["end"]) <= stamp(current["start"]),
                "FEED_SESSION_OVERLAP")
    room_link.timeline(doc, binding, sessions, cutoff)
    for row in doc["sessions"]:
        require(bool(row["end"]) == bool(row["close_ref"]), "FEED_CLOSE_EVIDENCE")
    for ch in doc["channels"]:
        require(ch["metric"] in UNITS and UNITS[ch["metric"]] == ch["unit"], "FEED_UNIT")
        limit = ch.get("fresh_seconds")
        require(limit is None or (type(limit) is int and limit > 0), "FEED_FRESHNESS")
    for obs in doc["observations"]:
        require(obs["kind"] == "historical", "FEED_NOT_LIVE")
        require(obs["boundary_basis"] == "instant" and obs["scope"] == "session_cumulative",
                "FEED_NO_TREND_AS_COUNTER")
        # A recorded minute, a missing cutoff or a manual review flag is not a creditable second.
        if not obs["s"] or obs["precision"] != "second":
            obs["review"] = True
        if obs["value"] is not None:
            accounting.number(obs["value"], obs["unit"])
    room_link.collect_points(doc, binding, sessions, cutoff)


def load_drop(directory, binding, as_of):
    """Return a data patch for room_link.build. Leaves mode, people and handoffs untouched."""
    try:
        root = Path(directory)
        manifest_path = root / "feed.json"
        require(root.is_dir() and not root.is_symlink() and manifest_path.is_file()
                and not manifest_path.is_symlink() and 0 < manifest_path.stat().st_size <= 524288,
                "FEED_MANIFEST_MISSING")
        raw = manifest_path.read_bytes()
        feed = accounting.strict_json(raw.decode("utf-8-sig"))
        cutoff = stamp(as_of)
        pin = _scope(feed, binding, cutoff)
        patch = {"coverage": feed.get("coverage"), "channels": accounting.items(feed, "channels")}
        for table in FILES:
            patch[table] = approved_exports.load_csv(root, table, feed["exports"][table])
        _validate(patch, binding, cutoff)
        require(manifest_path.read_bytes() == raw, "FEED_MANIFEST_CHANGED")
        patch["source_receipt"] = {
            "mode": feed["mode"], "batch_ref": feed["batch_ref"], "approval_ref": feed["approval_ref"],
            "contract_sha256": pin, "manifest_sha256": sha256(raw).hexdigest(),
            "files": {table: feed["exports"][table]["sha256"] for table in FILES},
            "as_of": feed["as_of"], "write_allowed": False,
        }
        return patch
    except Blocked:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError, csv.Error,
            RecursionError, OverflowError):
        raise Blocked("FEED_INVALID") from None
