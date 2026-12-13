import copy
import csv
import hashlib
from http.client import HTTPConnection
import io
import json
import os
import sys
from pathlib import Path
import tempfile
import threading
from urllib.parse import urlencode
import unittest
from zipfile import ZipFile
from dashboard_server import Store, HERE, stable_read, validate_report, historical_view, server
from demo_refresh import make

def demo():
    return json.loads((HERE/"examples"/"demo-report.json").read_bytes())

def demo_input():
    result=json.loads((HERE/"examples"/"demo-input.json").read_bytes())
    result["as_of"]="2026-12-14T01:00:00+08:00"
    return result

def write(path,j):
    path.write_text(json.dumps(j,ensure_ascii=False),encoding="utf-8")
    
class TestState(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.file=self.root/"input.json"
        self.store=Store(self.file)
    def tearDown(self):self.tmp.cleanup()
    def test_missing_with_no_cache(self):
        r=self.store.poll();self.assertFalse(r["ok"]);self.assertEqual(r["status"],"error")
    def test_report(self):
        write(self.file,demo());r=self.store.poll()
        self.assertTrue(r["trial_available"]);self.assertEqual(r["report"]["mode"],"synthetic")
        self.assertFalse(r["direct_platform_connection"])
    def test_normalizer(self):
        write(self.file,demo_input());r=self.store.poll()
        self.assertEqual(next(x for x in r["report"]["draft"] if x["shop"]=="演示店" and x["shift"]=="A2" and x["metric"]=="gmv")["value"],"330.00")
    def test_same_data_keeps_revision(self):
        write(self.file,demo())
        r1=self.store.poll();r2=self.store.poll()
        self.assertEqual(r1["revision"],r2["revision"])
        self.assertEqual(r1["loaded_at"],r2["loaded_at"])
    def test_new_file_revision_and_new_gmv(self):
        make(self.file,"A");a=self.store.poll()
        make(self.file,"B");b=self.store.poll()
        def g(r):return next(x["value"] for x in r["report"]["draft"] if x["shop"]=="演示店" and x["shift"]=="A2" and x["metric"]=="gmv")
        self.assertNotEqual(a["revision"],b["revision"]);self.assertEqual((g(a),g(b)),("330.00","350.00"))
    def test_bad_file_retains_value_but_no_trial(self):
        write(self.file,demo())
        a=self.store.poll();self.file.write_text('{"part',encoding="utf-8")
        b=self.store.poll()
        self.assertEqual((b["status"],b["revision"]),("cached",a["revision"]))
        self.assertFalse(b["trial_available"]);self.assertEqual(a["report"]["draft"],b["report"]["draft"])
        self.assertTrue(all(x["freshness_now"]=="CACHED" for x in b["report"]["snapshots"]))
    def test_recover_cached_existing_content(self):
        write(self.file,demo());a=self.store.poll();self.file.unlink()
        self.assertEqual(self.store.poll()["status"],"cached")
        write(self.file,demo());b=self.store.poll()
        self.assertEqual((b["status"],b["revision"]),("ready",a["revision"]))
    def test_no_accept_report_authorized_to_write(self):
        d=demo();d["write_allowed"]=True;write(self.file,d)
        self.assertFalse(self.store.poll()["ok"])
    def test_requires_historical_asof(self):
        d=demo_input();d.pop("as_of");write(self.file,d)
        self.assertFalse(self.store.poll()["ok"])
    def test_historical_parse_and_room_binding(self):
        p=demo()
        p["mode"]="historical"
        p["current"]=p["current"][:1]
        r,h=historical_view({"mode":"historical_only","p01":p,"source_id":"FS-test","work_checked_until":p["asof"],
             "totals":{"closed_session_count":1},"sessions":[{"session":"A","detail_gmv_yuan":"19"}]})
        self.assertEqual((r["mode"],h["source_receipt"],h["totals"]["closed_session_count"]),("historical","FS-test",1))
        self.assertEqual(h["shop"],p["current"][0]["shop"])
    def test_no_stale_live_badge_for_old_capture(self):
        d=demo()
        d["mode"]="authorized_observations"
        x=d["snapshots"][0]
        x.update(current_status="END_NOT_RECORDED",status="LIVE_READBACK_CONFIRMED",
                 freshness_limit_s=30,latest_live_source_time="2025-01-01T12:00:00+08:00")
        write(self.file,d)
        a=self.store.poll()["report"]["snapshots"][0]
        self.assertEqual(a["freshness_now"],"STALE")
        self.assertGreater(a["live_age_s_now"],30)
    def test_file_size_is_bounded(self):
        self.file.write_bytes(b"x"*(8*1024*1024+1))
        self.assertFalse(self.store.poll()["ok"])
    def test_bad_top_array_rejected(self):
        write(self.file,[])
        self.assertFalse(self.store.poll()["ok"])
    def test_demo_replace_non_demo_refused(self):
        write(self.file,demo())
        with self.assertRaises(SystemExit):make(self.file,"B")
        self.assertEqual(json.loads(self.file.read_bytes())["mode"],"synthetic")

class TestHTTP(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        l=Path(self.tmp.name)
        self.file=l/"file.json";page=l/"index.html"
        page.write_text("<!doctype html><title>本地核对</title>")
        self.s=server(self.file,0,page=page)
        self.port=self.s.server_address[1]
        self.worker=threading.Thread(target=lambda:self.s.serve_forever(poll_interval=.01),daemon=True);self.worker.start()
    def tearDown(self):
        self.s.shutdown();self.s.server_close();self.worker.join();self.tmp.cleanup()
    def get(self,path,headers=None,method="GET"):
        with io.BytesIO() as out:
            c=HTTPConnection("127.0.0.1",self.port,timeout=4)
            try:
                c.request(method,path,headers=headers or {})
                r=c.getresponse();out.write(r.read())
                return r.status,out.getvalue(),dict(r.getheaders())
            finally:c.close()
    def test_state_get_returns_real_read_file(self):
        write(self.file,demo());c,v,h=self.get("/api/state")
        self.assertEqual(c,200);self.assertEqual(h["Cache-Control"],"no-store")
        self.assertEqual(json.loads(v)["report"]["asof"],demo()["asof"])
    def test_state_revision_changes_after_file(self):
        make(self.file,"A")
        a=json.loads(self.get("/api/state")[1])
        make(self.file,"B")
        b=json.loads(self.get("/api/state")[1])
        self.assertNotEqual(a["revision"],b["revision"])
        self.assertEqual(next(x["value"] for x in b["report"]["draft"] if x["shop"]=="演示店" and x["shift"]=="A2" and x["metric"]=="gmv"),"350.00")
    def test_loopback_only(self):
        self.assertEqual(self.s.server_address[0],"127.0.0.1")
        self.assertEqual(self.get("/api/state",headers={"Host":f"pretend.invalid:{self.port}"})[0],403)
        self.assertEqual(self.get("/api/state",headers={"Origin":"http://elsewhere.invalid"})[0],403)
    def test_no_directory_or_post(self):
        for url in ("/examples/demo-input.json","/../file.json","/%2e%2e/file.json","/api/state?foo=1"):
            self.assertEqual(self.get(url)[0],404)
        self.assertEqual(self.get("/api/state",method="POST")[0],405)
    def test_trial_conflict_caches_no_workbook(self):
        write(self.file,demo());self.get("/api/state")
        self.file.write_bytes(b"{")
        self.assertEqual(self.get("/api/trial.xlsx")[0],409)
    def test_trial_requires_matching_composite(self):
        write(self.file,demo())
        self.assertEqual(self.get("/api/trial.xlsx?room=A")[0],400)
        self.assertEqual(self.get("/api/trial.xlsx?shop=unknown&room=A")[0],404)
    def test_trial_binary_valid_and_scoped(self):
        write(self.file,demo())
        qs=urlencode({"shop":"演示店","room":"A"})
        c,b,h=self.get("/api/trial.xlsx?"+qs);self.assertEqual(c,200)
        self.assertIn("attachment",h["Content-Disposition"])
        with ZipFile(io.BytesIO(b)) as z:
            self.assertIsNone(z.testzip())
            xml=b"".join(z.read(n) for n in z.namelist() if n.endswith(".xml"))
            self.assertNotIn("另一个演示店".encode(),xml)
    def test_trial_reflects_new_local_snapshot(self):
        def values(b):
            with ZipFile(io.BytesIO(b)) as z:
                xml=z.read("xl/worksheets/sheet1.xml")
            return xml
        make(self.file,"A")
        a=self.get("/api/trial.xlsx")
        self.assertEqual(a[0],200)
        self.assertIn(b"<v>330.00</v>",values(a[1]))
        make(self.file,"B")
        b=self.get("/api/trial.xlsx")
        self.assertEqual(b[0],200)
        self.assertIn(b"<v>350.00</v>",values(b[1]))
        self.assertNotIn(b"<v>330.00</v>",values(b[1]))
        self.assertNotEqual(a[2]["Content-Disposition"],b[2]["Content-Disposition"])
    def test_no_mutation_on_export(self):
        write(self.file,demo());a=self.file.read_bytes()
        self.assertEqual(self.get("/api/trial.xlsx")[0],200)
        self.assertEqual(a,self.file.read_bytes())
    def test_html_security_headers(self):
        c,b,h=self.get("/")
        self.assertEqual(c,200);self.assertEqual(h["X-Frame-Options"],"DENY")
        self.assertIn("connect-src 'self'",h["Content-Security-Policy"])
        self.assertEqual(len(b),int(h["Content-Length"]))
if __name__=="__main__":unittest.main()
