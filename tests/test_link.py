"""End-to-end synthetic checks. No real user credentials and no network."""
from datetime import datetime,timedelta
import copy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch,Mock
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import room_link as link
import roster_readonly as feed
from roster_readonly import Blocked

EX=Path(__file__).resolve().parents[1]/"examples"/"one-room.synthetic.json"
def fixture():
    return json.loads(EX.read_text())

def t(m):
    return (datetime.fromisoformat("2032-04-30T21:00:00+08:00")+timedelta(minutes=m)).isoformat()

def grid():
    doc=fixture()
    x=doc["binding"]
    s=x["sheet"]
    s.update(layout="grid_07",month="2032-04",month_ref="checked-month",range="A9:C36",paired_header_ref="hdr")
    x.update(valid_from="2032-04-01T00:00:00+08:00",valid_until="2032-05-10T00:00:00+08:00")
    lines=[[x["roster_label"],None,None],["日期","4月1日",None],["星期","星期四",None],["人员","主播","场控"]]
    for i in range(24):
        lines.append([f"{(i+7)%24:02d}:00-{(i+8)%24:02d}:00",None,None])
    lines[4][1]="演示甲"
    lines[5][1]="演示甲"
    lines[6][2]="演示丁"
    lines[20][1]=lines[21][1]="演示丙"
    doc["roster"].update(values=lines,range=s["range"])
    doc.update(handoffs=[],sessions=[],observations=[],coverage=None)
    return doc

class Join(unittest.TestCase):
    def setUp(self):
        self.d=fixture()
    def rows(self):
        self.report,rows=link.build(self.d)
        return {r["shift"]:r for r in rows}
    def blocked(self,code):
        with self.assertRaisesRegex(Blocked,code):
            self.rows()

    def test_01_time_separation(self):
        r=self.rows()["S1"]
        self.assertEqual((r["planned_seconds"],r["actual_seconds"],r["on_air_seconds"]),(7200,6900,6300))
        self.assertEqual(r["gmv"],"320.00")
        self.assertEqual(r["sessions"],["first","restart"])

    def test_02_cross_midnight(self):
        r=self.rows()
        self.assertEqual(len(self.report["session_totals"]),6)
        self.assertEqual(r["S2"]["business_date"],"2032-04-30")
        self.assertEqual(r["S2"]["sessions"],["restart"])
        self.assertEqual(r["S2"]["gmv"],"110.00")

    def test_03_assistant_no_credit(self):
        r=self.rows()["S3"]
        self.assertEqual((r["role"],r["raw_role"],r["actual_seconds"]),("助播","场控",14400))
        self.assertTrue(all(r[x] is None for x in ("on_air_seconds","gmv","followers","spend")))
        self.assertEqual(len(self.report["draft"]),9)

    def test_04_zero_vs_missing(self):
        r=self.rows()
        self.assertEqual(r["S0"]["spend"],"0.00")
        self.assertIsNone(r["S1"]["spend"])
        self.assertIsNone(r["S2"]["spend"])

    def test_05_no_actual(self):
        self.d["handoffs"]=[]
        r=self.rows()
        self.assertTrue(all(x["planned_seconds"] and all(x[k] is None for k in
                 ("actual_start","actual_end","actual_seconds","on_air_seconds","gmv")) for x in r.values()))
        self.assertTrue(all(not j["actual_start"] for j in self.report["draft"]))

    def test_06_wrong_room(self):
        self.d["sessions"][0]["room"]="R2"
        self.blocked("FOREIGN_ROOM")

    def test_07_wrong_account(self):
        self.d["observations"][0]["account"]="account.other"
        self.blocked("FOREIGN_ROOM")

    def test_08_wrong_handoff(self):
        self.d["handoffs"][0]["person_key"]="P2"
        self.blocked("IDENTITY_CONFLICT")

    def test_09_no_assumed_handoff(self):
        self.d["handoffs"][0]["source"]="schedule"
        self.blocked("HANDOVER_SOURCE")

    def test_10_unconfirmed_end(self):
        self.d["handoffs"][2]["end_ref"]=None
        r=self.rows()["S2"]
        self.assertTrue(all(r[k] is None for k in ("actual_start","actual_seconds","gmv")))

    def test_11_unverified_restart_gap(self):
        self.d["coverage"]=None
        r=self.rows()
        self.assertIsNone(r["S1"]["on_air_seconds"])
        self.assertIsNone(r["S1"]["gmv"])
        self.assertEqual(r["S2"]["gmv"],"110.00")

    def test_12_open_session(self):
        self.d["sessions"][-1].update(end=None,close_ref=None)
        self.d["coverage"]=None
        r=self.rows()
        self.assertIsNone(r["S2"]["on_air_seconds"])
        self.assertIsNone(r["S2"]["gmv"])
        self.assertTrue(all(x["value"] is None for x in self.report["draft"] if x["shift"]=="S2"))

    def test_13_same_field_two_sources(self):
        self.d["channels"].append(dict(self.d["channels"][0],source="compass"))
        self.blocked("MULTIPLE_TARGET_SOURCES")

    def test_14_source_change_preserves_target(self):
        a=self.rows()
        orig=[x["row_key"] for x in self.report["draft"]]
        self.d["channels"][0]["source"]="compass"
        for x in self.d["observations"]:
            if x["metric"]=="gmv":
                x["source"]="compass"
        self.assertEqual(a,self.rows())
        self.assertEqual(orig,[x["row_key"] for x in self.report["draft"]])

    def test_15_manual_not_live(self):
        self.d["observations"][0].update(kind="manual")
        self.assertIsNone(self.rows()["S0"]["gmv"])

    def test_16_trend_not_cumulative(self):
        self.d["observations"][0].update(boundary_basis="interval")
        self.assertIsNone(self.rows()["S0"]["gmv"])

    def test_17_missing_baseline_on_restart(self):
        next(x for x in self.d["observations"] if x["metric"]=="gmv" and x["s"]==t(110))["value"]=None
        r=self.rows()
        self.assertIsNone(r["S1"]["gmv"])
        self.assertEqual(r["S2"]["gmv"],"110.00")

    def test_18_same_shift_different_actual(self):
        self.d["handoffs"].append(dict(self.d["handoffs"][0],actual_end=t(56)))
        self.blocked("HANDOVER_CONFLICT")

    def test_19_unproved_domain(self):
        self.d["binding"]["verified"]=False
        self.blocked("ROOM_UNVERIFIED")

    def test_20_roster_key_collision(self):
        self.d["roster"]["values"][1][0]="S1"
        self.blocked("DUPLICATE_PLAN")

    def test_21_date_scope(self):
        self.d["binding"]["valid_from"]=t(1)
        self.blocked("BINDING_OUT_OF_DATE")

    def test_22_unknown_person(self):
        self.d["roster"]["values"][1][3]="未核代号"
        self.blocked("UNKNOWN_ALIAS")

    def test_23_alias_collision(self):
        self.d["binding"]["people"].append(dict(self.d["binding"]["people"][0],person_key="P1"))
        self.blocked("ALIAS_COLLISION")

    def test_24_partial_conflict(self):
        self.d["observations"].append(dict(self.d["observations"][1],value=40,evidence="OTHER"))
        r=self.rows()
        self.assertIsNone(r["S0"]["gmv"])
        self.assertIsNone(r["S1"]["gmv"])
        self.assertEqual(r["S2"]["gmv"],"110.00")

    def test_25_clock_proof(self):
        self.d["observations"][0]["s"]=None
        self.assertIsNone(self.rows()["S0"]["gmv"])

    def test_26_truncated(self):
        self.d["roster"]["values"].pop()
        self.blocked("INCOMPLETE_RANGE")

    def test_27_wrong_tab(self):
        self.d["roster"]["sheet_id"]="wrong"
        self.blocked("ROSTER_SCOPE_MISMATCH")

    def test_28_drop_and_restart(self):
        self.d["observations"][1]["value"]=300
        r=self.rows()
        self.assertIsNone(r["S1"]["gmv"])
        self.assertEqual(r["S2"]["gmv"],"110.00")
        self.assertEqual(r["S1"]["followers"],4)

    def test_29_multiple_restarts(self):
        self.d["coverage"]["session_ids"].append("third")
        self.d["sessions"][1]["end"]=t(130)
        self.d["sessions"].append(dict(self.d["sessions"][1],session="third",start=t(145),end=t(240),
                 open_ref="thirdOpen",close_ref="thirdClose"))
        for row in self.d["observations"]:
            if row["s"] in (t(180),t(240)):
                row["session"]="third"
        base=next(r for r in self.d["observations"] if r["s"]==t(110) and r["metric"]=="gmv")
        for sid,minute,value in (("restart",130,35),("third",145,0)):
            self.d["observations"].append(dict(base,session=sid,s=t(minute),c=t(minute+1),
                  d=t(minute+2),evidence="edge"+str(minute),value=value))
        r=self.rows()
        self.assertEqual(r["S1"]["sessions"],["first","restart","third"])
        self.assertEqual(r["S1"]["on_air_seconds"],5400)
        self.assertEqual(r["S1"]["gmv"],"355.00")
        self.assertEqual(r["S2"]["gmv"],"110.00")

    def test_30_rerun_duplicates_identical(self):
        r=self.rows()
        for k in ("observations","sessions","handoffs"):
            self.d[k]+=copy.deepcopy(self.d[k])
        self.assertEqual(r,self.rows())
        self.assertEqual(len({d["row_key"] for d in self.report["draft"]}),9)

    def test_31_future_not_current(self):
        self.d["observations"][-1]["d"]=t(480)
        self.blocked("FUTURE_SNAPSHOT")

    def test_32_no_write_switch(self):
        self.d["write_allowed"]=True
        self.blocked("PREVIEW_ONLY")

    def test_33_synthetic_cannot_be_promoted(self):
        self.d["mode"]="authorized_observations"
        self.blocked("SINGLE_SHOP_ONLY")

    def test_34_revision_shift(self):
        self.d["roster"]["revision"]=None
        self.blocked("NO_SHEET_REVISION")

    def test_35_closure_proof(self):
        self.d["sessions"][1]["close_ref"]=None
        self.blocked("NO_CLOSE_PROOF")

    def test_36_grid_midnight(self):
        self.d=grid()
        r=list(self.rows().values())
        self.assertEqual(len(r),3)
        self.assertEqual(r[-1]["planned_seconds"],7200)
        self.assertEqual(r[-1]["business_date"],"2032-04-01")
        self.assertEqual(r[-1]["planned_end"][:10],"2032-04-02")
        self.assertIsNone(r[-1]["actual_seconds"])

    def test_37_grid_slash_ambiguous(self):
        self.d=grid()
        self.d["roster"]["values"][6][2]="演示丁/演示乙"
        self.blocked("AMBIGUOUS_SHARED_CELL")

    def test_38_grid_shared_cell_evidence(self):
        self.d=grid()
        self.d["roster"]["values"][6][2]="演示丁/演示乙"
        self.d["binding"]["sheet"]["shared_assistant_cells"]=[dict(cell="C15",ref="proof",person_keys=["P3","P1"])]
        r=self.rows()
        self.assertEqual(sum(z["role"]=="助播" for z in r.values()),2)
        self.assertTrue(all(z["gmv"] is None for z in r.values()))

    def test_39_grid_wrong_weekday(self):
        self.d=grid()
        self.d["roster"]["values"][2][1]="星期三"
        self.blocked("UNVERIFIED_DATE")

    def test_40_grid_wrong_role(self):
        self.d=grid()
        self.d["roster"]["values"][3][2]="主播"
        self.blocked("ROLE_PAIR_CHANGED")

    def test_41_grid_wrong_time(self):
        self.d=grid()
        self.d["roster"]["values"][5][0]="12:00-13:00"
        self.blocked("HOUR_ROW_CHANGED")

    def test_42_wrong_label(self):
        self.d=grid()
        self.d["roster"]["values"][0][0]="演示工作点2"
        self.blocked("GRID_MISMATCH")

    def test_43_local_dedup_export_multiple_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            a,b=Path(folder)/"a",Path(folder)/"b"
            link.run(EX,a)
            link.run(EX,b)
            with self.assertRaises(Blocked):
                link.run(EX,a)
            for filename in ("飞书逐班预览.csv","本地字段清单.json","飞书待审.csv","核算与证据.json","本地试填.xlsx"):
                self.assertEqual((a/filename).read_bytes(),(b/filename).read_bytes())
            obj=json.loads((a/"本地字段清单.json").read_text())
            self.assertEqual(len(obj["cells"]),20)
            self.assertEqual(len(set(x["cell_key"] for x in obj["cells"])),20)
            self.assertTrue(all(x["write_allowed"] is False for x in obj["cells"]))
            self.assertFalse(any(x["value"] is not None for x in obj["cells"] if x["field"]=="spend" and x["value"]!="0.00"))
            with ZipFile(a/"本地试填.xlsx") as z:
                self.assertIsNone(z.testzip())
                xml=ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
                self.assertEqual(len(xml.findall(".//{*}row")),12)

    def test_44_cli_redaction(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"bad.json"
            self.d["roster"]["values"][1][3]="demo-pii-literal-do-not-log"
            path.write_text(json.dumps(self.d))
            out=Path(folder)/"out"
            p=subprocess.run([sys.executable,"-B",str(EX.parents[1]/"room_link.py"),
                            "--input",str(path),"--out",str(out)],capture_output=True,text=True)
            self.assertEqual(p.returncode,2)
            self.assertNotIn("demo-pii-literal-do-not-log",p.stderr+p.stdout)
            self.assertFalse(out.exists())

    def test_45_http_stub_no_post(self):
        sheet=self.d["binding"]["sheet"]
        book="fictitiousBook"
        sheet["book_sha256"]=sha256(book.encode()).hexdigest()
        conn=Mock()
        def answer(obj):
            res=Mock(status=200)
            res.read.return_value=json.dumps({"code":0,"data":obj}).encode()
            return res
        fake={"spreadsheetToken":book,"revision":1,"valueRange":{"range":"demoSheet!A1:G5",
              "values":self.d["roster"]["values"],"majorDimension":"ROWS","revision":1}}
        conn.getresponse.side_effect=[
            answer({"sheet":{"sheet_id":"demoSheet","title":sheet["title"]}}),answer(fake)]
        with patch.dict(os.environ,{"FS_ROSTER_BOOK":book,"FS_ROSTER_USER_ACCESS_TOKEN":"synthetic"}),\
             patch("roster_readonly.HTTPSConnection",return_value=conn) as stub:
            result=feed.fetch_sheet(sheet)
        self.assertEqual(len(stub.call_args_list),2)
        self.assertTrue(all(c.args[0]=="open.feishu.cn" for c in stub.call_args_list))
        self.assertTrue(all(c.args[0]=="GET" for c in conn.request.call_args_list))
        self.assertNotIn(book,json.dumps(result))
        self.assertEqual(len(link.build(self.d,result)[1]),4)

    def test_46_unauthorized_no_network(self):
        sheet=self.d["binding"]["sheet"]
        sheet["read_approved"]=False
        with patch("roster_readonly.HTTPSConnection") as stub:
            with self.assertRaises(Blocked):
                feed.fetch_sheet(sheet)
            stub.assert_not_called()

    def test_47_no_redirect(self):
        conn=Mock()
        conn.getresponse.return_value=Mock(status=302)
        with patch("roster_readonly.HTTPSConnection",return_value=conn):
            with self.assertRaises(Blocked):
                feed._get_json("/synthetic","synthetic")
        self.assertEqual(conn.request.call_count,1)

    def test_48_replay_not_write(self):
        self.d["handoffs"][0].update(end_ref=None)
        self.rows()
        d=[x for x in self.report["draft"] if x["shift"]=="S0"]
        self.assertTrue(all(r["actual_end"] is None and r["actual_start"] is None and
                            r["value"] is None and r["write_allowed"] is False for r in d))

    def test_49_archive_source_provenance(self):
        self.rows()
        src=self.report["source_check"]
        self.assertEqual(src["roster_read_ref"],self.d["roster"]["read_ref"])
        self.assertEqual(src["valid_until"],self.d["binding"]["valid_until"])
        self.assertEqual(src["coverage_from"],self.d["coverage"]["start"])
        self.assertNotIn(self.d["binding"]["people"][0]["alias"],json.dumps(src,ensure_ascii=False))

    def test_50_forged_get(self):
        self.d["roster"].update(source="feishu_get")
        self.blocked("SOURCE_PATH_MISMATCH")
