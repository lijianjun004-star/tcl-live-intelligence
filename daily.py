"""One authorized daily/shift-close refresh. No background worker or scheduler."""
from __future__ import annotations
import argparse,hashlib,json,os,sqlite3,tempfile
from pathlib import Path
from datetime import timedelta
from collections import defaultdict
import 经营核算 as core
import room_link
from roster_readonly import stamp,require,parse_roster,fetch_sheet,Blocked
from approved_exports import attach
from sales_feed import load_drop
import safety_gate
from feishu_target import MemorySheet,demo_target,sync,HEADER,IDENTITY,FIELDS,COL

def digest(item):
    return hashlib.sha256(json.dumps(item,sort_keys=True,ensure_ascii=False,default=str,
                                     separators=(",",":")).encode()).hexdigest()

def text_json(path):
    require(path.is_file() and path.stat().st_size<=16*1024*1024,"INVALID_INPUT")
    return core.strict_json(path.read_text(encoding="utf-8-sig"))

def compare(old,new):
    old={x["shift_id"]:x for x in old}
    new={x["shift_id"]:x for x in new}
    changes=[]
    for sid in sorted(set(new)|set(old)):
        a,b=old.get(sid),new.get(sid)
        if a==b:continue
        kind=("新增" if not a else "撤销" if not b else "换人" if a["person_key"]!=b["person_key"]
              else "调岗" if a["role"]!=b["role"] else "调整时间")
        changes.append(dict(kind=kind,shift=sid,before=a,after=b))
    return changes

def plan_facts(plans):
    return sorted([{k:x[k] for k in ("shift_id","person_key","role","business_date","planned_start","planned_end")}
                   for x in plans],key=lambda x:x["shift_id"])

def ledger(path):
    db=sqlite3.connect(path,timeout=8)
    db.execute("CREATE TABLE IF NOT EXISTS daily(slot TEXT PRIMARY KEY, revision INTEGER, signature TEXT, cutoff TEXT, body TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS changes(slot TEXT,revision INTEGER,shift TEXT,kind TEXT,batch TEXT,body TEXT,PRIMARY KEY(slot,revision,shift))")
    return db

def follow(db,binding,revision,plans,asof,mode):
    # Never mix rehearsals, archived extracts and the authorized read path.
    db.execute("CREATE TABLE IF NOT EXISTS environment(mode TEXT PRIMARY KEY)")
    db.execute("INSERT OR IGNORE INTO environment VALUES (?)",(mode,))
    require(db.execute("SELECT mode FROM environment").fetchall()==[(mode,)],"STATE_MODE_CONFLICT")
    slot=digest([binding[k] for k in ("platform","shop","account","room")])
    scope=digest(binding)
    facts=plan_facts(plans)
    previous=db.execute("SELECT revision,signature,cutoff,body FROM daily WHERE slot=?",(slot,)).fetchone()
    if previous:
        rev,old_scope,clock,old=previous
        require(stamp(asof)>=stamp(clock),"STALE_BATCH")
        require(scope==old_scope,"SCOPE_CHANGED_RESET_REQUIRED")
        require(revision>=rev,"STALE_REVISION")
        require(revision!=rev or facts==json.loads(old),"REVISION_CONFLICT")
        diff=compare(json.loads(old),facts)
    else:
        diff=[]
    db.execute("INSERT OR REPLACE INTO daily VALUES (?,?,?,?,?)",
               (slot,revision,scope,asof,json.dumps(facts,ensure_ascii=False)))
    for x in diff:
        if x["before"]:
            v=x["before"]
            x["check_previous_key"]=core.key_id(binding["platform"],binding["shop"],binding["room"],
                v["business_date"],v["shift_id"],"主播" if v["role"]=="host" else "助播",v["person_key"])
            x["previous_action"]="REVIEW_ONLY_NEVER_DELETE"
        db.execute("INSERT INTO changes VALUES(?,?,?,?,?,?)",
                   (slot,revision,x["shift"],x["kind"],asof,json.dumps(x,ensure_ascii=False)))
    log=[json.loads(x[0])|{"revision":x[1],"observed":x[2]} for x in db.execute(
        "SELECT body,revision,batch FROM changes WHERE slot=? ORDER BY revision DESC,shift LIMIT 100",(slot,))]
    return {"first":not previous,"revision":revision,"changes":diff,"recent":log}

def collision_rows(rows):
    return [{"room":r["room"],"shop":r["shop"],"row_key":r["row_key"],"person_key":r["person_key"],
             "role":"host" if r["role"]=="主播" else "assistant","actual_start":r["actual_start"],
             "actual_end":r["actual_end"],"sessions":r["sessions"],"gmv":r["gmv"]} for r in rows]

def interval_alerts(rows):
    candidates=collision_rows(rows)
    for r,p in zip(rows,candidates):
        p.update(actual_start=r["planned_start"],actual_end=r["planned_end"],gmv=None)
    return safety_gate.check(candidates)

def follow_up(rows,cutoff):
    # Yesterday's unresolved shifts and overnight work remain visible.
    now=stamp(cutoff)
    start=now.replace(hour=0,minute=0,second=0,microsecond=0)
    end=start+timedelta(days=1)
    result=[]
    for r in rows:
        a,b=stamp(r["planned_start"]),stamp(r["planned_end"])
        if a>=end:continue
        carry=b<=start
        if carry and r["actual_seconds"] is not None and not r["blocked"]:continue
        state=("核对撞班" if "PERSON_OVERLAP" in r["blocked"] or "HOST_OVERLAP" in r["blocked"]
               else "核对排班" if r["plan_alerts"] else "已核实交" if r["actual_seconds"] is not None
               else "计划未到" if now<a else "待补实交" if now>=b else "计划班中，待核实交")
        result.append(dict(row_key=r["row_key"],person=r["person_key"],role=r["role"],
            start=r["planned_start"],end=r["planned_end"],status=state,carry=carry))
    return sorted(result,key=lambda v:stamp(v["start"]))

def evaluate(db,entries,mode):
    require(mode in ("synthetic","historical","authorized_observations") and entries,"RUN_MODE")
    require(mode=="synthetic" or len(entries)==1,"ONE_APPROVED_ROOM_ONLY")
    seen=set(); groups=[]; allrows=[]; snapshots=[]
    for item in entries:
        doc=item["doc"]
        require(doc["mode"]==mode,"MIXED_INPUT")
        b,_=room_link.binding_gate(doc)
        require(item["approved_binding"]==digest(b),"RECONFIRM_BINDING")
        identity=(b["shop"],b["room"])
        require(identity not in seen,"DUPLICATE_ROOM")
        seen.add(identity)
        snapshot=item.get("online")
        raw=snapshot if snapshot is not None else doc["roster"]
        plans=parse_roster(b,raw)
        report,rows=room_link.build(doc,snapshot)
        changes=follow(db,b,raw["revision"],plans,doc["as_of"],mode)
        groups.append(dict(shop=b["shop"],room=b["room"],label=b["roster_label"],
            mode=mode,cutoff=doc["as_of"],rows=rows,roster=changes,plan=plan_facts(plans),
            clock_status=[s["status"] for s in report["snapshots"]],source=report["source_check"],
            sessions=[{k:s.get(k) for k in ("session","start","end")} for s in doc["sessions"]],
            feed=doc.get("source_receipt"),sheet_mode="simulation" if mode=="synthetic" else "disabled"))
        allrows.extend(rows)
        snapshots.append((b,doc,plans,rows))
    conflicts=safety_gate.check(collision_rows(allrows))
    for r in allrows:
        if not r["sessions"] and any(r[f] is not None for f in ("gmv","followers","spend")):
            k=r["row_key"]
            conflicts[k]=sorted(set(conflicts.get(k,[]))|{"NO_SESSION"})
    planned=interval_alerts(allrows)
    # Check confirmed starts even if a missing closure forced the full row to stay blank.
    opens=defaultdict(list)
    for b,doc,plans,rows in snapshots:
        actual=room_link.collect_handoffs(doc,b,plans,stamp(doc["as_of"]))
        by_id={r["shift"]:r for r in rows}
        for p in actual:
            if p.get("actual_start"):
                opens[b["shop"],p["person_key"]].append((stamp(p["actual_start"]),
                    stamp(p["actual_end"]) if p.get("actual_end") else None,by_id[p["shift_id"]]["row_key"]))
    for events in opens.values():
        for i,(a,b,u) in enumerate(events):
            for c,d,v in events[i+1:]:
                if (b is None or c<b) and (d is None or a<d):
                    for ref in (u,v):
                        conflicts[ref]=sorted(set(conflicts.get(ref,[]))|{"PERSON_OVERLAP"})
    for g in groups:
        ok=[]
        for r in g["rows"]:
            k=r["row_key"]
            r["plan_alerts"]=planned.get(k,[])
            r["blocked"]=conflicts.get(k,[])
            if r["blocked"]:
                for field in ("actual_start","actual_end","actual_seconds","on_air_seconds","gmv","followers","spend"):
                    r[field]=None
                r.update(status="PENDING",write_allowed=False)
            elif not r["plan_alerts"] and (r["role"]=="助播" or r["on_air_seconds"] is not None):
                ok.append(r)
        g["follow_up"]=follow_up(g["rows"],g["cutoff"])
        g["receipts"]=[]
        g["second_pass"]=[]
        if mode=="synthetic" and ok:
            target=demo_target(ok)
            sheet=MemorySheet(target)
            g["receipts"]=sync(ok,target,sheet)
            g["second_pass"]=sync(ok,target,sheet)
            require(not any(r["written"] for r in g["second_pass"]),"SIM_DUPLICATION")
    return {"mode":mode,"rooms":groups,"real_write_count":0,"schedule_enabled":False}

def checked_path(root,name):
    require(isinstance(name,str) and not Path(name).is_absolute(),"INVALID_FILE")
    p=(root/name).resolve()
    require(p.is_relative_to(root.resolve()),"OUTSIDE_SOURCE")
    return p

def resolve(source,online=False,*,reader=None,expected_pin=None):
    cfg=text_json(source)
    require(cfg.get("version")==1 and cfg.get("write_allowed") is False,"NO_PRODUCTION")
    entries=[]
    require(cfg["mode"]=="synthetic" or len(cfg["rooms"])==1,"ONE_APPROVED_ROOM_ONLY")
    if expected_pin is not None:
        require(len(cfg["rooms"])==1 and cfg["rooms"][0]["approved_binding"]==expected_pin
                and cfg["mode"]!="synthetic","RECONFIRM_BINDING")
    for spec in cfg["rooms"]:
        p=checked_path(source.parent,spec["input"])
        doc=text_json(p)
        b=doc["binding"]
        require(digest(b)==spec["approved_binding"],"RECONFIRM_BINDING")
        require(doc["mode"]==cfg["mode"],"MIXED_INPUT")
        room_link.binding_gate(doc)
        if "drop" in spec:
            require(not set(("observations","coverage","sessions","channels")).intersection(doc),"TWO_METRIC_SOURCES")
            patch=load_drop(checked_path(source.parent,spec["drop"]),b,doc["as_of"])
            require(patch["source_receipt"]["mode"]==doc["mode"],"FEED_MODE_MISMATCH")
            doc.update(patch)
        if "exports" in doc:
            attach(doc,checked_path(source.parent,spec["exports"]))
        snapshot=None
        if "roster" not in doc:
            require(online and cfg["mode"]!="synthetic","READ_NOT_APPROVED")
            snapshot=(reader or fetch_sheet)(b["sheet"])
        entries.append(dict(doc=doc,online=snapshot,approved_binding=spec["approved_binding"]))
    return entries,cfg["mode"]

def fill_plan(data):
    """Field-level readback plan. No spreadsheet identifiers or addresses until approved."""
    plan={"mode":data["mode"],"write_allowed":False,"target":None,"headers":HEADER,"rooms":[]}
    for g in data["rooms"]:
        oldkeys=sorted({item["check_previous_key"] for item in g["roster"]["recent"]
                        if "check_previous_key" in item})
        room=dict(room=g["room"],rows=[],previous_keys_to_review=oldkeys)
        for r in g["rows"]:
            fields=FIELDS[:2] if r["role"]=="助播" else FIELDS
            ready=not r["blocked"] and not r["plan_alerts"] and r["actual_seconds"] is not None
            row=dict(identity={k:r[k] for k in IDENTITY},fields=[],hold=not ready,
                     pending_fields=[k for k in fields if r[k] is None])
            for k in fields:
                if not ready or r[k] is None:continue
                if k in ("gmv","followers","spend") and r["on_air_seconds"] is None:continue
                row["fields"].append(dict(column=COL[k],field=k,value=r[k],
                    field_key=core.key_id(r["row_key"],k),require_empty=True,formula_allowed=False))
            room["rows"].append(row)
        plan["rooms"].append(room)
    return plan

def run(config,state,out,online=False):
    from board import render
    entries,mode=resolve(config,online)
    require(not out.exists(),"OUTPUT_EXISTS")
    db=ledger(state)
    try:
        with db,tempfile.TemporaryDirectory(dir=out.parent) as tmp:
            db.execute("BEGIN IMMEDIATE")
            data=evaluate(db,entries,mode)
            folder=Path(tmp)/"report"
            folder.mkdir()
            (folder/"batch.json").write_text(json.dumps(data,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
            render(data,folder/"看板.html")
            (folder/"飞书待填.json").write_text(json.dumps(fill_plan(data),ensure_ascii=False,indent=2),encoding="utf-8")
            todos=[dict(房间=g["room"],人员代号=x["person"],岗位=x["role"],计划开始=x["start"],
                 计划结束=x["end"],跟进=x["status"],往日未结="是" if x["carry"] else "否")
                 for g in data["rooms"] for x in g["follow_up"]]
            core.csv_write(folder/"每日跟进.csv",todos,("房间","人员代号","岗位","计划开始","计划结束","跟进","往日未结"))
            rows=[r for g in data["rooms"] for r in g["rows"]]
            core.csv_write(folder/"逐班预览.csv",rows,(*room_link.COLUMNS,"plan_alerts","blocked"))
            folder.rename(out)
    finally:
        db.close()

if __name__=="__main__":
    os.umask(0o077)
    p=argparse.ArgumentParser()
    for arg in ("config","state","out"):p.add_argument("--"+arg,type=Path,required=True)
    p.add_argument("--feishu-read",action="store_true")
    a=p.parse_args()
    try:run(a.config,a.state,a.out,a.feishu_read)
    except Blocked as exc:p.exit(2,"Stopped: "+str(exc)+"\n")
    except Exception:p.exit(2,"Stopped: check private inputs and destination. No remote writes.\n")
    print("One pass complete. No remote writes. Scheduled execution off.")
