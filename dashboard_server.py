#!/usr/bin/env python3
"""P02 本机看板：只读一份本地数据文件，运行中刷新；不访问运营平台或写飞书。"""
from __future__ import annotations
import argparse
import hashlib
import io
import json
import re
import threading
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from 经营核算 import BJ, calculate, fmt, parse_time, strict_json

HERE = Path(__file__).resolve().parent
CAP = 8 * 1024 * 1024
MODES = {"synthetic","historical","authorized_observations"}
REPORT_ARRAYS = {"current","draft","issues","session_totals","snapshots","hourly"}

def now():
    return datetime.now(BJ).replace(microsecond=0)

def encode(doc):
    return json.dumps(doc,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()

def stable_read(path):
    # Reads only the selected file. No glob, backup scanning, symlink traversal from user HTTP requests,
    # automatic archive unpack, template macros, or remote I/O.
    with path.open("rb") as f:
        a=f.read(CAP+1)
    if len(a)>CAP:
        raise ValueError("文件大于 8 MiB，请拆成每店/日期")
    return a

def validate_report(r):
    if not isinstance(r,dict) or r.get("mode") not in MODES or r.get("write_allowed") is not False:
        raise ValueError("不是 P01 只读报告")
    if not all(isinstance(r.get(k),list) and all(isinstance(x,dict) for x in r[k]) for k in REPORT_ARRAYS):
        raise ValueError("报告结构与 P01 不兼容")
    if any(len(r[k])>25000 for k in REPORT_ARRAYS):
        raise ValueError("报告行数超过上限")
    parse_time(r.get("asof"))
    for x in r["current"]+r["draft"]:
        if any(not isinstance(x.get(k),str) or not x[k].strip() for k in ("shop","room")):
            raise ValueError("报告缺失房间身份")
    return r

def historical_view(blob):
    # Narrow output from R02 only. Keep business data attached to its historical mode; never
    # read source files, upload analytics or copy personal identifiers into a simulated fixture.
    p=blob.get("p01")
    if blob.get("mode")!="historical_only" or not isinstance(p,dict) or p.get("mode")!="historical":
        raise ValueError("原始回放标识与 P01 结果不一致")
    report=validate_report(p)
    j=blob.get("sessions",[])
    t=blob.get("totals",{})
    if not isinstance(j,list) or not all(isinstance(x,dict) for x in j) or not isinstance(t,dict):
        raise ValueError("回放结构损坏")
    limits=("session","start","end","work_status","detail_gmv_yuan","viewers_detail","detail_followers","minute_count",
            "hour_count","followers_difference","last_minute_label","missing_minute_labels","cross_midnight")
    # Fill room only from the already verified P01 occupancy map, not from fuzzy matching.
    base=report["current"][0] if len(report["current"])==1 else None
    if base is None:
        raise ValueError("回放房间不唯一")
    history={"room":base.get("room"),"shop":base.get("shop"),"label":base.get("label"),
             "source_receipt":blob.get("source_id"),"checked_until":blob.get("work_checked_until"),
             "totals":{k:t.get(k) for k in ("closed_session_count","all_session_count","closed_gmv_yuan","minute_label_count","hour_bucket_count")},
             "sessions":[{k:x.get(k) for k in limits} for x in j],
             "gap":blob.get("j10_boundary_review",[]) if isinstance(blob.get("j10_boundary_review"),list) else []}
    return report,history

class Store:
    def __init__(self,path,explicit_asof=None):
        self.path=Path(path)
        self.explicit_asof=explicit_asof
        self.lock=threading.Lock()
        self.last_good=None
        self.last_try=None
        self.last_failure=None

    def _decode(self,b):
        obj=json.loads(b.decode("utf-8-sig"))
        if not isinstance(obj,dict):
            raise ValueError("根应是 JSON 对象")
        if obj.get("schema_version")==1:
            raw=strict_json(b.decode("utf-8-sig"))
            given=self.explicit_asof or raw.get("as_of")
            bound=parse_time(given) if given else None
            if raw.get("mode")!="authorized_observations" and not bound:
                raise ValueError("历史与模拟输入必须提供固定 as_of")
            if bound and raw.get("mode")=="authorized_observations" and bound>now():
                raise ValueError("回看时间不能在未来")
            report=calculate(raw,bound or now())
            return validate_report(report),None
        if obj.get("mode")=="historical_only":
            return historical_view(obj)
        return validate_report(obj),None

    def _envelope(self):
        stamp=now()
        if not self.last_good:
            return {"ok":False,"revision":None,"loaded_at":None,"checked_at":fmt(stamp),
                 "status":"error","message":self.last_failure or "还没有有效的读数文件","report":None,
                 "history":None,"trial_available":False,"input_kind":"local_file"}
        baseline=self.last_good
        report=baseline["report"]
        usable=self.last_failure is None
        visible=[]
        for snap in report["snapshots"]:
            age=None
            state="NOT_VERIFIED"
            cutoff=snap.get("latest_live_source_time")
            limit=snap.get("freshness_limit_s")
            if report.get("mode")=="authorized_observations" and isinstance(cutoff,str):
                try: age=int((stamp-parse_time(cutoff)).total_seconds())
                except ValueError: pass
            if not usable:
                state="CACHED"
            elif snap.get("current_status")=="ENDED":
                state="ENDED"
            elif snap.get("metric_review"):
                state="REVIEW"
            elif age is not None and age<0:
                state="CLOCK_REVIEW"
            elif age is not None and type(limit) is int and limit>0 and snap.get("status")=="LIVE_READBACK_CONFIRMED":
                state="STALE" if age>limit else "WITHIN_WINDOW"
            visible.append({**snap,"freshness_now":state,"live_age_s_now":age})
        return {**baseline,"report":{**report,"snapshots":visible},"ok":True,"checked_at":fmt(stamp),
                "status":"ready" if usable else "cached",
                "message":("已读本机授权副本；未直连平台" if usable else self.last_failure+"；停在上次有效结果，不生成试表"),
                "trial_available":usable,"input_kind":"local_file",
                "direct_platform_connection":False,
                "source_unchanged_seconds":max(0,int((stamp-parse_time(baseline["loaded_at"])).total_seconds()))}

    def poll(self):
        with self.lock:
            try:
                b=stable_read(self.path)
                sig=hashlib.sha256(b).hexdigest()
            except (OSError,ValueError) as e:
                self.last_try=None
                self.last_failure=str(e) if isinstance(e,ValueError) else "所选读数文件暂不可用"
                return self._envelope()
            if self.last_good and sig==self.last_good["input_sha256"]:
                self.last_try=sig
                self.last_failure=None
                return self._envelope()
            if sig==self.last_try and self.last_failure:
                return self._envelope()
            self.last_try=sig
            try:
                report,hist=self._decode(b)
                # Validate JSON serialization up front. Reject NaN and other invalid values.
                encode(report)
                if hist is not None:encode(hist)
            except (ValueError,TypeError,OverflowError,KeyError) as ex:
                self.last_failure="读数文件格式无效" if not str(ex) else "读数文件未通过校验"
                return self._envelope()
            self.last_failure=None
            self.last_good={"revision":sig[:20],"input_sha256":sig,"report":report,"history":hist,"loaded_at":fmt(now())}
            return self._envelope()

def handler_for(store,page):
    class Handler(BaseHTTPRequestHandler):
        protocol_version="HTTP/1.1"
        def log_message(self,*a):return

        def reply(self,status,data,ctype="application/json; charset=utf-8",filename=None):
            self.send_response(status)
            self.send_header("Content-Type",ctype)
            self.send_header("Content-Length",str(len(data)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("X-Frame-Options","DENY")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Security-Policy","default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'")
            if filename:self.send_header("Content-Disposition",'attachment; filename="'+filename+'"')
            self.end_headers()
            if self.command!="HEAD":
                try:self.wfile.write(data)
                except (BrokenPipeError,ConnectionResetError):pass

        def _error(self, status, reason):
            self.reply(status,encode({"ok":False,"error":reason}))

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            port=self.server.server_address[1]
            host=self.headers.get("Host","").lower()
            origin=self.headers.get("Origin")
            allowed={f"localhost:{port}",f"127.0.0.1:{port}"}
            if host not in allowed or (origin and origin not in {"http://"+a for a in allowed}):
                self._error(HTTPStatus.FORBIDDEN,"仅允许本机同源访问")
                return
            try: url=urlsplit(self.path)
            except ValueError:
                self._error(HTTPStatus.BAD_REQUEST,"无效路径");return
            if url.path in ("/","/index.html") and not url.query:
                try:self.reply(HTTPStatus.OK,page.read_bytes(),"text/html; charset=utf-8")
                except OSError:self._error(HTTPStatus.NOT_FOUND,"看板文件不可用")
                return
            if url.path=="/api/state" and not url.query:
                self.reply(HTTPStatus.OK,encode(store.poll()))
                return
            if url.path=="/api/trial.xlsx":
                try:
                    q=parse_qs(url.query,keep_blank_values=True,strict_parsing=True,max_num_fields=2)
                    if set(q) not in (set(),{"shop","room"}) or any(len(v)!=1 or not v[0].strip() or len(v[0])>160 for v in q.values()):
                        raise ValueError
                except ValueError:
                    self._error(HTTPStatus.BAD_REQUEST,"请指定同一房间的 shop 和 room，或不筛选")
                    return
                state=store.poll()
                if not state.get("trial_available"):
                    self._error(HTTPStatus.CONFLICT,"只允许用当前通过校验的一份快照生成本地试表")
                    return
                sh=q.get("shop",[None])[0]
                rm=q.get("room",[None])[0]
                if sh is not None and not any((x.get("shop"),x.get("room"))==(sh,rm)
                                              for x in state["report"]["current"]+state["report"]["draft"]):
                    self._error(HTTPStatus.NOT_FOUND,"房间未找到")
                    return
                try:
                    from trial_xlsx import make_trial
                    workbook=make_trial({**state["report"],"revision":state["revision"]},shop=sh,room=rm)
                except (ImportError,TypeError,ValueError):
                    self._error(HTTPStatus.UNPROCESSABLE_ENTITY,"本地试表未生成，检查房间和草稿数据")
                    return
                self.reply(HTTPStatus.OK,workbook,"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           filename="TCL-local-trial-"+state["revision"]+".xlsx")
                return
            self._error(HTTPStatus.NOT_FOUND,"路径不存在")

        def do_POST(self):
            self._error(HTTPStatus.METHOD_NOT_ALLOWED,"看板服务器仅供只读，不接收写入")
    return Handler

def server(path,port=8765,as_of=None,page=None):
    # Never bind a public address. An external site or another device cannot access this process.
    return ThreadingHTTPServer(("127.0.0.1",port),handler_for(Store(path,as_of),page or HERE/"index.html"))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--file",type=Path,default=HERE/"examples"/"demo-report.json",help="一个本地 P01 输入/报告或 R02 回放 JSON")
    p.add_argument("--port",type=int,default=8765,help="仅 127.0.0.1；不支持公网绑定")
    p.add_argument("--as-of",help="历史/模拟固定回看时刻，例如 2026-12-14T01:00:00+08:00")
    args=p.parse_args()
    with server(args.file,args.port,args.as_of) as s:
        print(f"打开 http://127.0.0.1:{s.server_address[1]} · 本机只读看板，Ctrl+C 停止",flush=True)
        try:s.serve_forever()
        except KeyboardInterrupt:pass

if __name__=="__main__":main()
