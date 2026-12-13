"""One-shot, single-room source adapter for the existing P03.1 calculation service."""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
import argparse
import json
import os
import tempfile

import 经营核算 as core
from roster_readonly import Blocked,fetch_sheet,key,parse_roster,require,stamp
from trial_xlsx import make_trial
from approved_exports import attach

TARGET="2e9e30019a4be95f9460f446930a37d9664a0aa2a4f2ffa58472d9ee71961a13"
SOURCES={"gmv":{"buyin_detail","compass","live_board"},"followers":{"buyin_detail","compass","live_board"},
         "spend":{"qianchuan"}}
METRICS=("gmv","followers","spend")
COLUMNS=("row_key","shop","room","business_date","shift","role","person_key","raw_role","planned_start",
         "planned_end","planned_seconds","actual_start","actual_end","actual_seconds","on_air_seconds",
         "gmv","followers","spend","sessions","warnings","status","write_allowed")

def binding_gate(doc,now=None):
    require(doc.get("version")==1 and doc.get("write_allowed") is False,"PREVIEW_ONLY")
    mode=doc.get("mode")
    require(mode in core.ALLOWED_MODES,"INVALID_MODE")
    b=doc["binding"]
    require(b.get("platform")=="douyin" and b.get("verified") is True,"ROOM_UNVERIFIED")
    require(b.get("roster_label") and b.get("shop_label"),"MISSING_LABEL")
    for field in ("shop","room","account","room_ref","roster_ref","account_ref"):
        key(b.get(field),"UNVERIFIED_ROOM_OR_ACCOUNT")
    asof=stamp(doc["as_of"])
    require(stamp(b["valid_from"])<=asof<=stamp(b["valid_until"]),"ASOF_OUTSIDE_BINDING")
    if mode!="synthetic":
        require(sha256(b["shop_label"].encode()).hexdigest()==TARGET,"SINGLE_SHOP_ONLY")
        require(all(not b[k].lower().startswith(("demo","sim","test")) for k in
                    ("shop","account","room","room_ref","roster_ref","account_ref")),"PLACEHOLDER_IDENTITY")
        require(asof<=(now or datetime.now(core.BJ)),"FUTURE_READ")
    return b,asof

def scoped(b,row):
    require(all(row.get(k)==b[k] for k in ("shop","account","room")),"FOREIGN_ROOM_OR_ACCOUNT")
    return {"shop":b["shop"],"room":b["room"]}

def collect_handoffs(doc,b,plans,asof):
    """The interval is never copied from a plan, form registration, or session."""
    by_id={r["shift_id"]:r for r in plans}
    seen={}
    refs={}
    for x in core.items(doc,"handoffs"):
        scoped(b,x)
        sid=key(x["shift_id"])
        require(sid in by_id,"UNPLANNED_OR_CHANGED_SHIFT")
        plan=by_id[sid]
        require(x.get("source") in ("confirmed_handover","verified_duty_record"),"HANDOVER_SOURCE_REQUIRED")
        require(x.get("role")==plan["role"] and x.get("person_key")==plan["person_key"]
                and x.get("business_date")==plan["business_date"],"HANDOVER_IDENTITY_CONFLICT")
        require(sid not in seen or x==seen[sid],"HANDOVER_CONFLICT")
        seen[sid]=x
        if x.get("actual_start") and x.get("start_ref"):
            actual=stamp(x["actual_start"])
            start,end=stamp(plan["planned_start"]),stamp(plan["planned_end"])
            last=stamp(x["actual_end"]) if x.get("actual_end") and x.get("end_ref") else None
            # A demonstrated shift may start early or run late. Entirely different
            # windows need a separate documented exception, never a name-only join.
            if actual>=end or (last and (last<=start or last-actual>timedelta(days=1))) or start-actual>timedelta(days=1):
                key(x.get("exception_ref"),"UNLINKED_HANDOVER_WINDOW")
                plan["exception_ref"]=x["exception_ref"]
        for side in ("start","end"):
            when=x.get("actual_"+side)
            proof=x.get(side+"_ref")
            if when in (None,"") or not proof:
                continue
            t=stamp(when)
            key(proof,"BAD_HANDOVER_REF")
            require(x.get("precision")=="second" and core.effective_precision(x,when)=="second",
                    "HANDOVER_PRECISION_UNCONFIRMED")
            require(stamp(b["valid_from"])<=t<=stamp(b["valid_until"]),"HANDOVER_OUTSIDE_BINDING")
            # An outgoing host's end may also serve as an incoming host's start, at the same instant.
            require(proof not in refs or refs[proof]==t,"REUSED_HANDOVER_REF")
            refs[proof]=t
            if t<=asof:
                plan["actual_"+side]=core.fmt(t)
                plan[side+"_evidence"]=proof
    for p in plans:
        if not p.get("actual_start"):
            p.pop("actual_end",None)
            p.pop("end_evidence",None)
        if p.get("actual_start") and p.get("actual_end"):
            require(stamp(p["actual_start"])<stamp(p["actual_end"]),"REVERSED_SHIFT")
    return plans

def read_sessions(doc,b,asof):
    out={}
    for row in core.items(doc,"sessions"):
        addr=scoped(b,row)
        require(row.get("source") in ("buyin_detail","compass") and row.get("precision")=="second",
                "PRECISE_SESSION_PROOF_REQUIRED")
        sid=key(row["session"])
        start,end=row["start"],row.get("end") or None
        require(core.effective_precision(row,start)=="second" and
                (not end or core.effective_precision(row,end)=="second"),"SESSION_PRECISION")
        a,z=stamp(start),stamp(end) if end else None
        require(stamp(b["valid_from"])<=a<=asof and (z is None or a<z<=asof),"SESSION_OUTSIDE_CUTOFF")
        proof=key(row.get("open_ref"),"NO_OPEN_PROOF")
        if end:
            proof+="/"+key(row.get("close_ref"),"NO_CLOSE_PROOF")
        item={**addr,"session":sid,"start":start,"end":end,"evidence":proof,"source":row["source"]}
        require(sid not in out or item==out[sid],"SESSION_CONFLICT")
        out[sid]=item
    return out

def timeline(doc,b,sessions,asof):
    proof=doc.get("coverage")
    if not proof:
        return None
    scoped(b,proof)
    require(proof.get("source") in ("buyin_detail","compass") and proof.get("complete") is True,
            "UNPROVED_COVERAGE")
    a,z=stamp(proof["start"]),stamp(proof["through"])
    require(stamp(b["valid_from"])<=a<z<=asof and
            sorted(proof["session_ids"])==sorted(sessions),"COVERAGE_INCONSISTENT")
    require(all(stamp(x["start"])>=a and stamp(x["end"] or core.fmt(asof))<=z for x in sessions.values()),
            "COVERAGE_INCONSISTENT")
    return key(proof["ref"])

def collect_points(doc,b,sessions,asof):
    channels={}
    for r in core.items(doc,"channels"):
        addr=scoped(b,r)
        metric=r["metric"]
        require(metric not in channels,"MULTIPLE_TARGET_SOURCES")
        require(r["source"] in SOURCES.get(metric,set()) and r.get("scope")=="session_cumulative",
                "INCOMPATIBLE_MEASURE")
        key(r["measure_ref"])
        channels[metric]={**addr,**{k:r[k] for k in ("metric","source","scope","unit")},
                          "fresh_seconds":r.get("fresh_seconds")}
    points=[]
    ref_index={}
    for row in core.items(doc,"observations"):
        scoped(b,row)
        ch=channels.get(row.get("metric"))
        require(row["session"] in sessions and ch is not None and
                all(row.get(k)==ch[k] for k in ("source","scope","unit")),"METRIC_SCOPE_MISMATCH")
        key(row.get("evidence"),"MISSING_READING_PROOF")
        require(row.get("kind") in ("live","historical","manual") and
                (row["kind"]!="live" or doc["mode"]=="authorized_observations"),"WRONG_OBSERVATION_MODE")
        item={k:row.get(k) for k in ("session","s","c","d","precision","value","review",
                                     "kind","boundary_basis","evidence")}
        ref=(row["session"],row["metric"],row["evidence"])
        require(ref not in ref_index or ref_index[ref]==item,"CONFLICTING_SOURCE_REFERENCE")
        ref_index[ref]=item
        clocks=[stamp(item[k]) for k in ("s","c","d") if item[k]]
        require(clocks==sorted(clocks),"CLOCK_ORDER")
        session=sessions[row["session"]]
        if item["s"]:
            moment=stamp(item["s"])
            require(stamp(session["start"])<=moment<=stamp(session["end"] or core.fmt(asof)),
                    "SOURCE_OUTSIDE_SESSION")
            if item["boundary_basis"]=="instant":
                require(core.effective_precision(item,item["s"]) is not None,"INVALID_SOURCE_PRECISION")
        if item["kind"]=="manual" or item["boundary_basis"]!="instant":
            item["boundary_basis"]="non_creditable"
        if item["kind"]=="live" and not all(item[k] for k in ("s","c","d")):
            item["boundary_basis"]="non_creditable"
        for t in ("s","c","d"):
            if item[t]:
                require(stamp(item[t])<=asof,"FUTURE_SNAPSHOT")
        points.append({**ch,**item})
    return list(channels.values()),points

def target_row_key(b,t):
    # Provenance and measured values may change. The target cell must not.
    return core.key_id(b["platform"],b["shop"],b["room"],t["business_date"],
                       t["shift"],t["role"],t["person_key"])

def preview(report,plans,b,sessions):
    index={s["shift_id"]:s for s in plans}
    rows={}
    issues=defaultdict(set)
    timing={}
    for t in report["shift_times"]:
        sid=t["shift"]
        row={k:t.get(k) for k in COLUMNS}
        row.update(row_key=target_row_key(b,t),raw_role=index[sid]["raw_role"],
                   sessions=[],status="REVIEW_ONLY",write_allowed=False)
        rows[sid]=row
        timing[sid]=set(t["work_warnings"]+t["air_warnings"])
        issues[sid].update(timing[sid])
        if t["role"]=="主播" and t["actual_seconds"] is not None:
            a,z=stamp(t["actual_start"]),stamp(t["actual_end"])
            row["sessions"]=[s["session"] for s in sorted(sessions.values(),key=lambda x:stamp(x["start"]))
                 if stamp(s["start"]) < z and (not s["end"] or a < stamp(s["end"]))]
    for d in report["draft"]:
        sid,m=d["shift"],d["metric"]
        row=rows[sid]
        if row["on_air_seconds"] is None:
            # A partial reading cannot become an attributed field, including in XLSX.
            d["value"]=None
            d["status"]="PENDING"
            d["warnings"]=sorted(set(d["warnings"])|timing[sid])
        d["row_key"]=core.key_id(row["row_key"],m)
        row[m]=d["value"]
        for seg in d["segments"]:
            if seg["session"] not in row["sessions"]:
                row["sessions"].append(seg["session"])
        issues[sid].update(m+":"+w for w in d["warnings"])
    keys=set()
    for sid,r in rows.items():
        require(r["row_key"] not in keys,"DUPLICATE_TARGET")
        keys.add(r["row_key"])
        if r["role"]=="主播":
            issues[sid].update(m+":MISSING_OR_UNVERIFIED" for m in METRICS if r[m] is None)
        r["warnings"]=sorted(issues[sid])
        if issues[sid]:
            r["status"]="PENDING"
        if report["mode"]=="synthetic":
            r["status"]="DEMO_"+r["status"]
    return list(rows.values())

def build(doc,snapshot=None,now=None):
    b,asof=binding_gate(doc,now)
    raw=snapshot if snapshot is not None else doc["roster"]
    expected="authorized_copy" if snapshot is None else "feishu_get"
    require(raw.get("source")==expected,"SOURCE_PATH_MISMATCH")
    plans=parse_roster(b,raw)
    collect_handoffs(doc,b,plans,asof)
    sessions=read_sessions(doc,b,asof)
    ref=timeline(doc,b,sessions,asof)
    channels,points=collect_points(doc,b,sessions,asof)
    addr={"shop":b["shop"],"room":b["room"]}
    payload={"schema_version":1,"mode":doc["mode"],"rooms":[{**addr,"label":b["shop_label"],
          "verified":True,"evidence":b["room_ref"],"timeline_complete":ref is not None,"timeline_evidence":ref,
          "timeline_start":doc["coverage"]["start"] if ref else None,
          "timeline_end":doc["coverage"]["through"] if ref else None}],
          "sessions":list(sessions.values()),"shifts":[{**p,**addr} for p in plans],
          "channels":channels,"observations":points}
    report=core.calculate(payload,asof)
    rows=preview(report,plans,b,sessions)
    report["source_check"]={"mode":doc["mode"],"revision":raw["revision"],"roster_source":raw["source"],
         "roster_read_ref":raw.get("read_ref") if raw["source"]=="authorized_copy" else None,
         "valid_from":b["valid_from"],"valid_until":b["valid_until"],
         "coverage_from":doc["coverage"]["start"] if ref else None,
         "coverage_through":doc["coverage"]["through"] if ref else None,
         "mapping_ref":b["room_ref"],"plan_ref":b["roster_ref"],"account_ref":b["account_ref"],
         "sheet_approval":b["sheet"]["approval_ref"],"session_coverage_ref":ref,
         "references":{p["shift_id"]:{"cells":p["cells"],"raw_role":p["raw_role"],
                                     "start":p.get("start_evidence"),"end":p.get("end_evidence"),"exception":p.get("exception_ref")} for p in plans},
         "session_refs":{k:s["evidence"] for k,s in sessions.items()},
         "export_refs":{table:{"sha256":v["sha256"],"approval_ref":v["approval_ref"]} for table,v in doc.get("exports",{}).items()},
         "field_mapping_refs":{ch["metric"]:ch["measure_ref"] for ch in doc["channels"]},
         "write_allowed":False}
    return report,rows

def publish(out,report,rows,digest):
    require(not out.exists(),"OUTPUT_EXISTS")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        stage=Path(tmp)/"preview"
        core.write_report(stage,report,digest)
        core.csv_write(stage/"飞书逐班预览.csv",rows,COLUMNS)
        fields=[{"row_key":row["row_key"],"field":f,"cell_key":core.key_id(row["row_key"],f),
                 "value":row[f],"write_allowed":False} for row in rows
                 for f in (("planned_seconds","actual_seconds","on_air_seconds",*METRICS)
                           if row["role"]=="主播" else ("planned_seconds","actual_seconds"))]
        require(len(fields)==len({v["cell_key"] for v in fields}),"DUPLICATE_TARGET")
        plan={"mode":report["mode"],"write_allowed":False,"remote_writes":0,"cells":fields}
        (stage/"本地字段清单.json").write_text(json.dumps(plan,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        (stage/"本地试填.xlsx").write_bytes(make_trial(report))
        stage.rename(out)

def run(path,out,network=False,exports=None):
    require(not out.exists(),"OUTPUT_EXISTS")
    require(path.stat().st_size<=16*1024*1024,"TOO_LARGE")
    raw=path.read_bytes()
    doc=core.strict_json(raw.decode("utf-8-sig"))
    b,_=binding_gate(doc)
    require(("exports" in doc)==(exports is not None),"EXPORT_ARGUMENT_MISMATCH")
    if exports is not None:
        attach(doc,exports)
    snap=None
    digest=sha256(raw)
    if network:
        require("roster" not in doc and doc["mode"]!="synthetic","DO_NOT_MIX_INPUTS")
        snap=fetch_sheet(b["sheet"])
        digest.update(json.dumps(snap,sort_keys=True,default=str).encode())
    report,rows=build(doc,snap)
    publish(out,report,rows,digest.hexdigest())

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description="One room | private local output | never writes to Feishu")
    p.add_argument("--input",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--exports",type=Path,help="Directory of authorized, hash-pinned CSV copies")
    p.add_argument("--feishu-read",action="store_true",help="GET one previously authorized and pinned sheet range")
    a=p.parse_args()
    try:
        run(a.input,a.out,a.feishu_read,a.exports)
    except Blocked as err:
        p.exit(2,"BLOCKED "+str(err)+" | no writeback\n")
    except Exception:
        p.exit(2,"BLOCKED | input, evidence, permissions, connection or destination invalid | no writeback\n")
    print("Preview saved locally | no business values logged | Feishu writes: 0")

if __name__=="__main__":
    main()
