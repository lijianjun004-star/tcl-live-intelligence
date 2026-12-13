#!/usr/bin/env python3
"""只读导入、对齐交班、逐场核算、生成本地待审结果。无联网或写回能力。"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re

from shift_time import duration_rows, has_session_overlap, person_assignment_conflicts, timeline_proved

VERSION = "FS-20261214-01-P03.1"
BJ = timezone(timedelta(hours=8))
METRIC_NAMES = {"gmv": "累计成交额", "followers": "累计新增粉丝", "spend": "累计投放消耗"}
ROLE = {"host", "assistant"}
ALLOWED_MODES = {"synthetic", "historical", "authorized_observations"}

class InputError(ValueError):
    pass

def required(row, key):
    v = row.get(key)
    if not isinstance(v, str) or not v.strip():
        raise InputError(f"缺少或无效字段：{key}")
    return v.strip()

def proof(value):
    return value.strip() if isinstance(value,str) else ""

def parse_time(v, *, optional=False):
    if v is None or v == "":
        if optional:
            return None
        raise InputError("缺少时间，要求 ISO 8601 并带时区")
    if not isinstance(v, str) or ("T" not in v and " " not in v):
        raise InputError("时间格式无效")
    try:
        t = datetime.fromisoformat(v[:-1] + "+00:00" if v.endswith("Z") else v)
        if t.utcoffset() is None or t.microsecond:
            raise ValueError
        return t.astimezone(BJ)
    except (ValueError, OverflowError) as e:
        raise InputError("时间须带时区且精确到秒或分钟，无小数秒") from e

def fmt(t):
    return t.isoformat(timespec="seconds") if t is not None else None

def delta_s(a,b):
    return int((a-b).total_seconds()) if a is not None and b is not None else None

def number(v, unit):
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise InputError("布尔值不能当作数值")
    try:
        raw = format(v, "f") if isinstance(v, Decimal) and v.is_finite() and -50<=v.adjusted()<=15 else str(v)
        if len(raw)>24 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", raw):
            raise ValueError
        n = Decimal(raw)
    except (InvalidOperation, ValueError) as e:
        raise InputError("数值格式无效") from e
    if not n.is_finite() or n < 0 or n > Decimal("1e15"):
        raise InputError("累计数值必须是有界非负数")
    if unit == "人":
        if n != n.to_integral_value():
            raise InputError("人数须为整数")
    elif unit == "元":
        if n * 100 != (n * 100).to_integral_value():
            raise InputError("金额最多两位小数")
    else:
        raise InputError("本程序只接受已声明的人或元")
    return n

def shown(n,unit):
    if n is None:
        return None
    return format(n.quantize(Decimal("0.01")),"f") if unit=="元" else int(n)

def strict_json(text):
    def pairs(p):
        out = {}
        for k,v in p:
            if k in out:
                raise InputError(f"JSON 键重复：{k}")
            out[k] = v
        return out
    return json.loads(text,object_pairs_hook=pairs,parse_float=Decimal,
                      parse_constant=lambda _: (_ for _ in ()).throw(InputError("不接受非有限数")))

def items(data,key):
    value = data.get(key)
    if not isinstance(value,list) or not all(isinstance(r,dict) for r in value):
        raise InputError(f"{key} 须为对象数组")
    return value

def rkey(r):
    return required(r,"shop"),required(r,"room")

def keyof(r):
    return tuple(required(r,k) for k in ("metric","source","scope","unit"))

def key_id(*parts):
    return hashlib.sha256(json.dumps(parts,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()[:24]

def effective_precision(row,value):
    if not isinstance(value,str) or not value:
        return None
    prec = row.get("precision")
    if prec not in ("minute","second"):
        return None
    # 不能把只显示分钟的源伪造成秒级；非整分的分钟记录也不允许参与核算。
    raw = value.split("T",1)[-1] if "T" in value else value.split(" ",1)[-1]
    if prec=="second" and (len(raw)<8 or raw[5:6]!=":"):
        return None
    if prec=="minute" and len(raw)>=8 and raw[5:6]==":" and raw[6:8]!="00":
        return None
    return prec

def calculate(data, asof):
    if not isinstance(data,dict) or data.get("schema_version") != 1:
        raise InputError("输入 schema_version 必须为 1")
    mode = required(data,"mode")
    if mode not in ALLOWED_MODES:
        raise InputError("无法识别的运行模式")
    issues, rooms, sessions, sessions_by_room, shifts, shifts_by_room = [], {}, {}, defaultdict(list), {}, defaultdict(list)
    channels = defaultdict(dict)
    points = defaultdict(lambda:defaultdict(list))
    observations = defaultdict(list)
    def issue(code,r,detail=""):
        issues.append({"code":code,"shop":r[0],"room":r[1],"detail":detail})
    for r in items(data,"rooms"):
        k=rkey(r)
        if k in rooms: raise InputError("房间键重复")
        rooms[k]={"label":required(r,"label"),"verified":r.get("verified") is True and bool(proof(r.get("evidence"))),
                  "timeline_start":parse_time(r.get("timeline_start"),optional=True),
                  "timeline_end":parse_time(r.get("timeline_end"),optional=True),
                  "timeline_verified":r.get("timeline_complete") is True and bool(proof(r.get("timeline_evidence")))}
    if not rooms: raise InputError("没有房间映射")
    for r in items(data,"channels"):
        k,c=rkey(r),keyof(r)
        if k not in rooms or c in channels[k]: raise InputError("监测口径重复或房间未映射")
        if c[0] not in METRIC_NAMES or c[3] != ("人" if c[0]=="followers" else "元"):
            raise InputError("指标与单位不匹配")
        freshness=r.get("fresh_seconds")
        if freshness is not None and (type(freshness) is not int or freshness<1):
            raise InputError("fresh_seconds 须为已验证的正整数或空")
        channels[k][c]=freshness
    for r in items(data,"sessions"):
        k, sid = rkey(r), required(r,"session")
        if k not in rooms or (k,sid) in sessions: raise InputError("场次重复或房间未映射")
        start, end = parse_time(r.get("start")), parse_time(r.get("end"),optional=True)
        if end is not None and end <= start: raise InputError("场次结束必须晚于开播")
        s={"key":sid,"start":start,"end":end,"evidence":required(r,"evidence")}
        sessions[k,sid]=s
        sessions_by_room[k].append(s)
    overlaps = set()
    for k, ss in sessions_by_room.items():
        ss.sort(key=lambda s:s["start"])
        visible=[s for s in ss if s["start"]<=asof]
        for a,b in zip(visible,visible[1:]):
            if a["end"] is None or a["end"]>b["start"]:
                overlaps.add(k)
                issue("SESSION_OVERLAP",k,a["key"]+" / "+b["key"])
    for r in items(data,"shifts"):
        k, sid = rkey(r), required(r,"shift_id")
        if k not in rooms or (k,sid) in shifts: raise InputError("班次重复或房间未映射")
        role=required(r,"role")
        if role not in ROLE: raise InputError("角色应为 host 或 assistant")
        p0,p1=parse_time(r.get("planned_start")),parse_time(r.get("planned_end"))
        a0,a1=parse_time(r.get("actual_start"),optional=True),parse_time(r.get("actual_end"),optional=True)
        if p1<=p0 or (a1 is not None and (a0 is None or a1<=a0)):
            raise InputError("班次时间顺序无效")
        try: day=date.fromisoformat(required(r,"business_date")).isoformat()
        except ValueError as e: raise InputError("business_date 不是日期") from e
        proof0=proof(r.get("start_evidence"))
        proof1=proof(r.get("end_evidence"))
        if not a0 or a0>asof: a0,proof0=None,""
        if not a1 or a1>asof: a1,proof1=None,""
        x={"id":sid,"role":role,"day":day,"host":required(r,"person_key"),"p0":p0,"p1":p1,
           "a0":a0,"a1":a1,"proof0":proof0,"proof1":proof1}
        shifts[k,sid]=x
        shifts_by_room[k].append(x)
    conflicts=defaultdict(set)
    for k, xs in shifts_by_room.items():
        known=sorted((x for x in xs if x["role"]=="host" and x["a0"] and x["proof0"] and x["a0"]<=asof),
                     key=lambda x:x["a0"])
        active=[]
        for b in known:
            active=[a for a in active if not (a["a1"] and a["proof1"] and a["a1"]<=b["a0"])]
            for a in active:
                conflicts[k].update((a["id"],b["id"]))
                issue("HOST_OVERLAP",k,a["id"]+" / "+b["id"])
            active.append(b)

    person_conflicts=person_assignment_conflicts(shifts_by_room)
    refs={}
    invalid_refs=set()
    conflict_times=defaultdict(set)
    for r in items(data,"observations"):
        k,sid,c = rkey(r), required(r,"session"), keyof(r)
        if (k,sid) not in sessions or c not in channels.get(k,{}):
            issue("UNBOUND_OBSERVATION",k,sid)
            continue
        ref=required(r,"evidence")
        kind=required(r,"kind")
        if kind not in ("live","historical","manual"):
            raise InputError("读数 kind 只能是 live / historical / manual")
        s=parse_time(r.get("s"),optional=True)
        cp=parse_time(r.get("c"),optional=True)
        disp=parse_time(r.get("d"),optional=True)
        prec=effective_precision(r,r.get("s"))
        v=number(r.get("value"),c[3])
        scope=k,sid,c
        if any(t is not None and t>asof for t in (s,cp,disp)): continue
        if (s and cp and s>cp) or (cp and disp and cp>disp) or (s and disp and s>disp):
            issue("CLOCK_ORDER",k,ref)
            continue
        if s and (s<sessions[k,sid]["start"] or (sessions[k,sid]["end"] and s>sessions[k,sid]["end"])):
            issue("OUTSIDE_SESSION",k,ref)
            continue
        if r.get("review") is not None and type(r["review"]) is not bool:
            raise InputError("review 只能是布尔值或空")
        review = r.get("review") is True
        boundary = r.get("boundary_basis") == "instant"
        unique=(scope,ref)
        sig=(s,cp,disp,v,kind,prec,review,boundary)
        if unique in refs:
            if refs[unique] != sig:
                invalid_refs.add(unique)
                for tt in (refs[unique][0],s):
                    if tt is not None: conflict_times[scope].add(tt)
                issue("EVIDENCE_CONFLICT",k,ref)
            continue
        refs[unique]=sig
        rec={"s":s,"c":cp,"d":disp,"v":v,"kind":kind,"precision":prec,"ref":ref,"review":review,"boundary":boundary}
        observations[scope].append(rec)
    for scope,rs in list(observations.items()):
        k,sid,c=scope
        observations[scope]=[r for r in rs if (scope,r["ref"]) not in invalid_refs]
        for r in observations[scope]:
            if r["s"] and r["precision"] and r["boundary"]:
                points[scope][r["s"]].append(r)

    def endpoint(scope,t):
        if t in conflict_times[scope]:return None,"BOUNDARY_CONFLICT",[]
        rs=points[scope].get(t,[])
        nonnull=[r for r in rs if r["v"] is not None]
        if any(r["review"] for r in rs) or len({r["v"] for r in nonnull})>1:
            return None, "BOUNDARY_CONFLICT", []
        if not nonnull:
            return None,"MISSING_EXACT_SNAPSHOT",[]
        return nonnull[0]["v"],"OK",sorted({r["ref"] for r in nonnull})

    # Once a source counter is inconsistent, a later increasing pair in the
    # same session cannot re-establish a trustworthy baseline on its own.
    frozen = {}
    for scope in set(points) | set(conflict_times):
        prev = None
        for t in sorted(set(points[scope]) | conflict_times[scope]):
            value, state, _ = endpoint(scope,t)
            if state == "BOUNDARY_CONFLICT":
                frozen[scope] = t, "PRIOR_COUNTER_CONFLICT"
                break
            if value is not None:
                if prev is not None and value < prev:
                    frozen[scope] = t, "CUMULATIVE_DECREASE"
                    break
                prev = value

    def block_delta(scope,t0,t1):
        lo,sl,lrefs=endpoint(scope,t0)
        hi,sh,hrefs=endpoint(scope,t1)
        if lo is None or hi is None: return None, sorted(set(x for x in (sl,sh) if x!="OK")),lrefs,hrefs
        if scope in frozen and frozen[scope][0] <= t0:
            return None,[frozen[scope][1]],lrefs,hrefs
        prev = lo
        for t in sorted(t for t in set(points[scope]) | conflict_times[scope] if t0<t<=t1):
            val,state,_ = endpoint(scope,t)
            if state=="BOUNDARY_CONFLICT": return None,["INTERIOR_CONFLICT"],lrefs,hrefs
            if val is not None:
                if val<prev: return None,["CUMULATIVE_DECREASE"],lrefs,hrefs
                prev=val
        return hi-lo,[],lrefs,hrefs

    samples=[]; totals=[]; hours=[]
    for (k,sid), sess in sorted(sessions.items()):
        if sess["start"]>asof: continue
        for c,fresh in channels[k].items():
            scope=k,sid,c
            raw=observations[scope]
            obs=sorted((r for r in raw if r["kind"]=="live" and r["c"] and r["d"]
                        and (sess["end"] is None or r["c"]<=sess["end"])),
                       key=lambda r:(r["c"],r["d"],r["ref"]))
            eligible=[r for r in obs if r["s"] and r["precision"] and r["v"] is not None
                      and not r["review"] and r["boundary"] and endpoint(scope,r["s"])[0] == r["v"]]
            # Only strictly later acquisition/display and a newly advancing S count as a new row.
            advancing=[]
            for r in eligible:
                if not advancing or (r["s"]>advancing[-1]["s"] and r["c"]>advancing[-1]["c"]
                                      and r["d"]>advancing[-1]["d"]):
                    advancing.append(r)
            live_proof=len(advancing)>=3 and mode=="authorized_observations" and rooms[k]["verified"] and k not in overlaps
            last=next((r for r in sorted(raw,key=lambda r:(r["s"] or datetime.min.replace(tzinfo=BJ),
                       r["d"] or r["c"] or datetime.min.replace(tzinfo=BJ)),reverse=True)
                       if r["s"] and r["precision"] and r["v"] is not None and not r["review"] and r["boundary"]
                       and endpoint(scope,r["s"])[0] == r["v"]),None)
            vals=[endpoint(scope,t)[0] for t in sorted(points[scope])]
            vals=[v for v in vals if v is not None]
            drop=any(b<a for a,b in zip(vals,vals[1:]))
            metric_conflict=(drop or bool(conflict_times[scope]) or
                any(endpoint(scope,t)[1]=="BOUNDARY_CONFLICT" for t in points[scope]))
            if drop: issue("SERIES_CUMULATIVE_DECREASE",k,sid+" / "+c[0])
            last_live=advancing[-1] if advancing else None
            age=delta_s(asof,last["s"]) if last else None
            live_age=delta_s(asof,last_live["s"]) if last_live else None
            samples.append({"shop":k[0],"room":k[1],"session":sid,"metric":c[0],"source":c[1],"scope":c[2],"unit":c[3],
                "observed":len(raw),"live_observed":len(obs),"count_with_advancing_s":len(advancing),
                "source_advances":max(0,len(advancing)-1),"freshness_limit_s":fresh,
                "status":("SYNTHETIC" if mode=="synthetic" else "METRIC_REVIEW" if metric_conflict else
                    "LIVE_READBACK_CONFIRMED" if live_proof else "NOT_VERIFIED"),
                "latest_value":shown(last["v"],c[3]) if last else None,
                "latest_source_time":fmt(last["s"]) if last else None,"age_s":age,
                "latest_live_source_time":fmt(last_live["s"]) if last_live else None,
                "latest_live_value":shown(last_live["v"],c[3]) if last_live else None,"live_age_s":live_age,
                "metric_review":metric_conflict,
                "current_status":("ENDED" if sess["end"] and sess["end"]<=asof else "END_NOT_RECORDED"),
                "freshness":("ENDED" if sess["end"] and sess["end"]<=asof else
                    "REVIEW" if metric_conflict else "UNKNOWN" if live_age is None or fresh is None or not live_proof else
                    "STALE" if live_age>fresh else "WITHIN_WINDOW"),
                "evidence":[{"s":fmt(r["s"]),"c":fmt(r["c"]),"d":fmt(r["d"]),"precision":r["precision"],
                    "d_minus_s_seconds":delta_s(r["d"],r["s"]) if r["precision"]=="second" else None,
                    "c_minus_s_seconds":delta_s(r["c"],r["s"]) if r["precision"]=="second" else None,
                    "d_minus_reported_minute_boundary_s":delta_s(r["d"],r["s"]) if r["precision"]=="minute" else None,
                    "d_minus_c_seconds":delta_s(r["d"],r["c"]),
                    "value":shown(r["v"],c[3]),"ref":r["ref"]} for r in advancing]})
            target=sess["end"]
            val,reasons,_,_=(None,["SESSION_END_NOT_CONFIRMED"],[],[])
            if target and target<=asof:
                val,reasons,_,_=block_delta(scope,sess["start"],target)
            totals.append({"shop":k[0],"room":k[1],"session":sid,"start":fmt(sess["start"]),"end":fmt(target) if target and target<=asof else None,
                "metric":c[0],"source":c[1],"scope":c[2],"unit":c[3],"total":shown(val,c[3]),"warnings":reasons})
            t=sess["start"].replace(minute=0,second=0)
            if t<sess["start"]: t+=timedelta(hours=1)
            last_hour=min(asof,target or asof)
            while t<=last_hour:
                if len(hours)>=25000: raise InputError("整点结果过大，请缩小日期范围")
                x,st,e=endpoint(scope,t)
                hours.append({"shop":k[0],"room":k[1],"session":sid,"metric":c[0],"source":c[1],"scope":c[2],
                              "unit":c[3],"at":fmt(t),"value":shown(x,c[3]),"status":st,"evidence":e})
                t+=timedelta(hours=1)

    times=duration_rows(rooms, shifts_by_room, sessions_by_room, conflicts, person_conflicts, asof, fmt, delta_s)
    confirmed={(r["shop"],r["room"],r["shift"]):r for r in times}
    draft=[]; curr=[]
    for k,xs in sorted(shifts_by_room.items()):
        for x in xs:
            if x["role"]!="host": continue
            s0,s1=x["a0"],x["a1"]
            work=confirmed[(*k,x["id"])]
            why=list(work["work_warnings"])
            sections=[]
            if not why:
                for s in sessions_by_room[k]:
                    a=max(s0,s["start"])
                    b=min(s1,s["end"] or s1)
                    if a<b: sections.append((s["key"],a,b))
                if not sections: why.append("NO_SESSION_OVERLAP")
                elif has_session_overlap(sections):
                    why.append("SESSION_OVERLAP")
                    sections=[]
                elif not timeline_proved(rooms[k],s0,s1) and (sections[0][1]>s0 or sections[-1][2]<s1 or
                    any(a[2]<b[1] for a,b in zip(sections,sections[1:]))):
                    why.append("SESSION_COVERAGE_UNVERIFIED")
            for c in channels[k]:
                segs=[]; amount=Decimal(0); reasons=list(why)
                for sid,a,b in sections:
                    val,st,left,right=block_delta((k,sid,c),a,b)
                    segs.append({"session":sid,"start":fmt(a),"end":fmt(b),"value":shown(val,c[3]),
                        "warnings":st,"start_refs":left,"end_refs":right})
                    if st: reasons.extend(st)
                    if val is not None: amount+=val
                complete=bool(segs) and not reasons
                draft.append({"row_key":key_id("抖音",*k,x["day"],x["id"],x["host"],*c),
                    "shop":k[0],"room":k[1],"business_date":x["day"],"shift":x["id"],"host_key":x["host"],
                    "plan_start":fmt(x["p0"]),"plan_end":fmt(x["p1"]),"actual_start":work["actual_start"],"actual_end":work["actual_end"],
                    "start_evidence":x["proof0"] or None,"end_evidence":x["proof1"] or None,
                    "metric":c[0],"source":c[1],"scope":c[2],"unit":c[3],"value":shown(amount,c[3]) if complete else None,
                    "known_partial_amount":shown(amount,c[3]) if any(z["value"] is not None for z in segs) and not complete else None,
                    "status":("DEMO_CALCULATED" if mode=="synthetic" else "HUMAN_REVIEW") if complete else "PENDING",
                    "warnings":sorted(set(reasons)),"segments":segs,"write_allowed":False})
    for k in sorted(rooms):
        xs=[x for x in shifts_by_room[k] if x["role"]=="host"]
        planned=[x["host"] for x in xs if x["p0"]<=asof<x["p1"]]
        ongoing=[x for x in xs if x["a0"] and x["proof0"] and x["a0"]<=asof and
                 (x["a1"] is None or not x["proof1"] or asof<x["a1"])]
        # An open-ended switch is not treated as current forever; its plan end or any next plan start
        # after this actual start is a conservative point beyond which the current role is unverified.
        def open_limit(x):
            f=[y["p0"] for y in xs if y["p0"]>x["a0"] and y["id"]!=x["id"]]
            # A late but evidenced handoff belongs to the new host until its own next boundary.
            return min([max(x["p1"],x["a0"])]+f)
        enough=[x for x in ongoing if asof<open_limit(x)]
        actual=next(iter(enough)) if len(ongoing)==len(enough)==1 else None
        if not rooms[k]["verified"] or (actual and (actual["id"] in conflicts[k] or id(actual) in person_conflicts)): actual=None
        cur_session=[s["key"] for s in sessions_by_room[k] if s["start"]<=asof and (not s["end"] or asof<s["end"])]
        active_session=cur_session[0] if len(cur_session)==1 else None
        curr.append({"shop":k[0],"room":k[1],"label":rooms[k]["label"],"planned_candidates":planned,
                     "actual_host":actual["host"] if actual and active_session else None,
                     "session":active_session,
                     "status":"HOST_EVIDENCE_AVAILABLE" if actual and active_session else "PENDING",
                     "session_status":"OPEN_INTERVAL_IN_INPUT" if active_session else "NOT_CONFIRMED",
                     "mode":mode})
    return {"receipt":VERSION,"mode":mode,"asof":fmt(asof),"write_allowed":False,
            "current":curr,"shift_times":times,
            "snapshots":samples,"hourly":hours,"session_totals":totals,"draft":draft,"issues":issues}

def safe_csv(x):
    if x is None:return ""
    if isinstance(x,bool):return "FALSE" if not x else "TRUE"
    if isinstance(x,(list,dict)):x=json.dumps(x,ensure_ascii=False,separators=(",",":"))
    if isinstance(x,str) and x.lstrip().startswith(("=","+","-","@")):return "'"+x
    return x

def csv_write(path, data, fields):
    with path.open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore")
        w.writeheader()
        for row in data:
            w.writerow({k:safe_csv(row.get(k)) for k in fields})

def html_report(report):
    esc=lambda x:html.escape(str("待核" if x is None else x))
    mode_label={"synthetic":"全模拟演示","historical":"历史回放，不是实时","authorized_observations":"授权读数文件核算，不是后台直连"}
    def table(items, spec, empty="无记录"):
        head="".join("<th>"+esc(name)+"</th>" for _,name in spec)
        body="".join("<tr>"+"".join("<td>"+esc(row.get(k))+"</td>" for k,_ in spec)+"</tr>" for row in items)
        if not body:body=f'<tr><td colspan="{len(spec)}">{esc(empty)}</td></tr>'
        return '<div class="scroll"><table><thead><tr>'+head+'</tr></thead><tbody>'+body+"</tbody></table></div>"
    cards=[]
    for x in report["current"]:
        cards.append("<section class=card><h2>"+esc(x["label"])+"</h2><p>交接凭证对应主播 <b>"+esc(x["actual_host"])+
            "</b></p><p>排班候选 "+esc(" / ".join(x["planned_candidates"]) or None)+
            "</p><p>输入中的当前场次 "+esc(x["session"])+"</p></section>")
    time_cols=[("shop","店铺"),("room","房间"),("person_key","人员代号"),("role","岗位"),
        ("business_date","业务日期"),("planned_seconds","排班（秒）"),("actual_seconds","实交（秒）"),("on_air_seconds","主播在播（秒）")]
    time_rows=[{**r,"on_air_seconds": "不适用" if r["on_air_status"]=="NOT_APPLICABLE" else r["on_air_seconds"]}
               for r in report.get("shift_times",[])]
    loc=[("room","房间"),("session","场次"),("metric","指标")]
    dr=[{**x,"metric":METRIC_NAMES[x["metric"]],"segments_count":len(x["segments"]),"warnings":" / ".join(x["warnings"]) or "—"}
        for x in report["draft"]]
    sn=[{**x,"metric":METRIC_NAMES[x["metric"]]} for x in report["snapshots"]]
    totals=[{**x,"metric":METRIC_NAMES[x["metric"]]} for x in report["session_totals"]]
    a=[{**x,"metric":METRIC_NAMES[x["metric"]]} for x in report["hourly"]]
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>主播交班与经营核对</title><style>
    :root{{color-scheme:light;--ink:#132742;--muted:#536a86;--blue:#1d519a;--line:#dce5f1}}*{{box-sizing:border-box}}body{{margin:0;background:#f3f7fc;font:16px/1.5 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;color:var(--ink)}}main{{max-width:1088px;margin:auto;padding:20px 14px 48px}}header{{background:#102942;color:white;border-radius:16px;padding:18px;margin-bottom:16px}}h1{{font-size:clamp(25px,5.5vw,40px);margin:8px 0}}h2{{font-size:20px;margin:12px 0 6px}}p{{margin:5px 0}}small{{color:#bfd5f2}}.chip{{display:inline-block;background:#eff7ff;color:#17395a;border-radius:100px;padding:4px 12px;font-size:14px;font-weight:700}}.grid{{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr))}}.card,article{{background:white;border:1px solid var(--line);border-radius:14px;padding:14px}}article{{margin:12px 0}}.card h2{{margin-top:0}}.scroll{{overflow:auto}}table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:14px}}td,th{{text-align:left;border-bottom:1px solid var(--line);padding:8px 10px;min-width:65px}}th{{background:#eff5fd;white-space:nowrap}}td{{white-space:nowrap}}.note{{color:var(--muted);font-size:14px}}a{{color:var(--blue)}} </style></head><body><main><header><span class="chip">{esc(mode_label[report['mode']])}</span><h1>主播交班与经营核对</h1><p>回看基准：{esc(report['asof'])}（北京）</p><small>{esc(report['receipt'])} · 只读输出，不写回飞书</small></header>
    <div class="grid">{''.join(cards)}</div>
    <article><h2>排班与实际时长</h2><p class="note">排班、实交和主播在播时长分开。无证据留待核；助播不计主播在播时长。</p>{table(time_rows,time_cols)}</article>
    <article><h2>各班待审金额</h2><p class="note">按真实交接证据逐场切开。没有精确边界就留空；整场总额不再叠加至个人金额。</p>{table(dr,[("room","房间"),("shift","班次"),("host_key","主播代号"),("metric","指标"),("value","完整金额/人数"),("unit","单位"),("segments_count","分段"),("warnings","待核原因")])}</article>
    <article><h2>整场总额</h2>{table(totals,loc+[("total","总额/人数"),("unit","单位"),("end","已知结束")])}</article>
    <article><h2>来源与时效</h2><p class="note">统计截至时点不明，不能计算时效。缺数与明确 0 分开。</p>{table(sn,loc+[("source","来源"),("scope","口径"),("latest_value","最近累计"),("latest_source_time","最近有效截至"),("latest_live_source_time","最后实时截至"),("source_advances","源时点推进"),("freshness","时效")])}</article>
    <article><h2>整点读数 · 不挪用相邻分钟</h2>{table(a,loc+[("at","整点"),("value","累计"),("status","状态")])}</article>
    <article><h2>异常</h2>{table(report['issues'],[("room","房间"),("code","类型"),("detail","证据代号")])}</article></main></body></html>"""

def write_report(dest, report, digest):
    dest.mkdir(parents=True,exist_ok=False)
    report["input_sha256"]=digest
    (dest/"核算与证据.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    csv_write(dest/"飞书待审.csv",report["draft"],("row_key","shop","room","business_date","shift","host_key","plan_start","plan_end",
        "actual_start","actual_end","metric","source","scope","unit","value","known_partial_amount","status","warnings","write_allowed"))
    csv_write(dest/"整点快照.csv",report["hourly"],("shop","room","session","metric","source","scope","unit","at","value","status","evidence"))
    csv_write(dest/"排班与开播时长.csv",report["shift_times"],("shop","room","shift","person_key","role","business_date",
        "planned_start","planned_end","planned_seconds","actual_start","actual_end","actual_seconds","on_air_seconds",
        "on_air_status","work_warnings","air_warnings","write_allowed"))
    (dest/"手机看板.html").write_text(html_report(report),encoding="utf-8")

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input",type=Path,required=True,help="授权数据副本的本地 JSON")
    p.add_argument("--as-of",required=True,help='明确的回看时间，如 2026-12-14T00:30:00+08:00')
    p.add_argument("--out",type=Path,required=True,help="尚不存在的本地输出目录")
    a=p.parse_args(argv)
    try:
        raw=a.input.read_bytes()
        if len(raw)>16*1024*1024: raise InputError("输入太大，请按房间和日期拆分")
        data=strict_json(raw.decode("utf-8-sig"))
        r=calculate(data,parse_time(a.as_of))
        write_report(a.out,r,hashlib.sha256(raw).hexdigest())
        print(f'{VERSION} | {r["mode"]} | {len(r["draft"])} 项待审记录 | 不写回')
    except (OSError,UnicodeError,ValueError) as e:
        p.exit(2,f"未完成：{e}\n")
    return 0

if __name__=="__main__":
    raise SystemExit(main())
