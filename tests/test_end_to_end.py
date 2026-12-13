import csv, json, subprocess, sys, tempfile, unittest
from pathlib import Path
from copy import deepcopy
from datetime import timedelta
from 经营核算 import calculate, parse_time, fmt, strict_json, InputError, safe_csv, html_report, number
from 导入授权副本 import import_csv
from demo_fixture import fixture

ROOT=Path(__file__).resolve().parents[1]
CUT=parse_time("2026-12-14T01:00:00+08:00")
class Test(unittest.TestCase):
    def setUp(self): self.src=fixture()
    def run_calc(self,t=CUT):return calculate(self.src,t)
    def row(self,report=None,shift="A2",metric="gmv",shop="演示店"):
        return next(x for x in (report or self.run_calc())["draft"] if (x["shift"],x["metric"],x["shop"])==(shift,metric,shop))
    def pick(self,sid,tail,metric="gmv"):
        return next(x for x in self.src["observations"] if x["shop"]=="演示店" and x["session"]==sid and x["s"][11:16]==tail and x["metric"]==metric)
    def test_01_restart(self):
        r=self.row();self.assertEqual(r["value"],"330.00")
        self.assertEqual([x["value"] for x in r["segments"]],["150.00","180.00"])
    def test_02_midnight(self):
        r=self.row(shift="A3");self.assertEqual(len(r["segments"]),1)
        self.assertEqual(r["segments"][0]["session"],"NEW")
        self.assertEqual(r["value"],"240.00")
        self.assertEqual(r["business_date"],"2026-12-13")
    def test_03_same_name_room_other_store(self):
        self.assertEqual(self.row(shift="A3",shop="另一个演示店")["value"],"33.00")
    def test_04_missing_metric_other_metric_can_pass(self):
        self.assertIsNone(self.row(metric="spend")["value"])
        self.assertEqual(self.row(metric="spend")["known_partial_amount"],"40.00")
        self.assertEqual(self.row(metric="followers")["value"],8)
    def test_05_observed_zero(self):
        self.assertEqual(self.row(shift="A1",metric="spend")["value"],"0.00")
    def test_06_no_zero_at_missing_reset(self):
        self.pick("NEW","22:40")["value"]=None
        self.assertIsNone(self.row()["value"])
        self.assertEqual(self.row()["known_partial_amount"],"150.00")
    def test_07_adjacent_snapshot_not_substitute(self):
        self.pick("NEW","23:00")["s"]="2026-12-13T22:59:00+08:00"
        self.assertIn("MISSING_EXACT_SNAPSHOT",self.row()["warnings"])
    def test_08_no_actual_no_attribution(self):
        self.src["shifts"][1]["actual_end"]=None
        self.src["shifts"][1]["end_evidence"]=None
        self.assertIn("ACTUAL_SHIFT_BOUNDARY_NOT_CONFIRMED",self.row()["warnings"])
    def test_09_assistant_not_host(self):
        self.assertFalse(any(r["shift"]=="助1" for r in self.run_calc()["draft"]))
        self.assertEqual(self.row(shift="A3")["value"],"240.00")
    def test_10_repeated_identical_no_double(self):
        self.src["observations"].append(deepcopy(self.pick("NEW","23:00")))
        self.assertEqual(self.row()["value"],"330.00")
    def test_11_distinct_refs_conflicting_value(self):
        x=deepcopy(self.pick("NEW","23:00"));x.update(evidence="另证",value=181)
        self.src["observations"].append(x);self.assertIsNone(self.row()["value"])
        self.assertIn("BOUNDARY_CONFLICT",self.row()["warnings"])
    def test_12_conflicting_reused_evidence(self):
        x=deepcopy(self.pick("NEW","23:00"));x["value"]=181;self.src["observations"].append(x)
        r=self.run_calc();self.assertIsNone(self.row(r)["value"])
        self.assertTrue(any(z["code"]=="EVIDENCE_CONFLICT" for z in r["issues"]))
    def test_13_cumulative_drop_then_recovery(self):
        self.pick("OLD","22:00")["value"]=499
        self.assertIn("CUMULATIVE_DECREASE",self.row()["warnings"])
    def test_14_overlap_session(self):
        self.src["sessions"][1]["start"]="2026-12-13T22:15:00+08:00"
        self.assertIn("SESSION_OVERLAP",self.row()["warnings"])
    def test_15_unverified_gap_keeps_partial(self):
        self.src["rooms"][0]["timeline_complete"]=False
        x=self.row();self.assertIsNone(x["value"]);self.assertEqual(x["known_partial_amount"],"330.00")
        self.assertIn("SESSION_COVERAGE_UNVERIFIED",x["warnings"])
    def test_16_nonexact_hour_no_rounding(self):
        self.pick("NEW","00:00")["s"]="2026-12-14T00:01:00+08:00"
        x=next(z for z in self.run_calc()["hourly"] if z["shop"]=="演示店" and z["session"]=="NEW"
               and z["at"].endswith("T00:00:00+08:00") and z["metric"]=="gmv")
        self.assertEqual((x["value"],x["status"]),(None,"MISSING_EXACT_SNAPSHOT"))
    def test_17_current_does_not_invent_end_cut(self):
        self.src["shifts"][2]["actual_start"]=None;self.src["shifts"][2]["actual_end"]=None
        z=self.run_calc(parse_time("2026-12-13T23:05:00+08:00"))["current"]
        x=next(r for r in z if r["shop"]=="演示店")
        self.assertIsNone(x["actual_host"]);self.assertEqual(x["planned_candidates"],["主播丙"])
    def test_18_actual_host_at_midnight(self):
        z=self.run_calc(parse_time("2026-12-14T00:00:00+08:00"))["current"]
        self.assertEqual(next(r for r in z if r["shop"]=="演示店")["actual_host"],"主播丙")
    def test_19_denies_cross_store_as_same(self):
        x=deepcopy(self.pick("OLD","21:00"));x.update(shop="另一个演示店",value=9999)
        self.src["observations"].append(x)
        r=self.run_calc(); self.assertEqual(self.row(r)["value"],"330.00")
        self.assertTrue(any(z["code"]=="UNBOUND_OBSERVATION" for z in r["issues"]))
    def test_20_live_three_advances(self):
        self.src["mode"]="authorized_observations"
        for at in ("20:00","21:00","22:00"):self.pick("OLD",at)["kind"]="live"
        s=next(x for x in self.run_calc()["snapshots"] if x["session"]=="OLD" and x["metric"]=="gmv")
        self.assertEqual((s["status"],s["source_advances"]),("LIVE_READBACK_CONFIRMED",2))
        self.assertIsNone(s["evidence"][1]["d_minus_s_seconds"])
        self.assertEqual(s["evidence"][1]["d_minus_reported_minute_boundary_s"],7)
    def test_21_same_source_time_not_fresh(self):
        self.src["mode"]="authorized_observations"
        q=self.pick("OLD","21:00")
        q["kind"]="live"
        for i in (10,20):
            x=deepcopy(q);x["evidence"]=str(i);x["c"]=fmt(parse_time(q["c"])+timedelta(seconds=i));x["d"]=fmt(parse_time(q["d"])+timedelta(seconds=i))
            self.src["observations"].append(x)
        s=next(x for x in self.run_calc()["snapshots"] if x["session"]=="OLD" and x["metric"]=="gmv")
        self.assertEqual((s["status"],s["live_observed"],s["source_advances"]),("NOT_VERIFIED",3,0))
    def test_22_unstamped_browser_text_not_source_time(self):
        self.pick("NEW","23:00")["s"]=None
        self.assertIsNone(self.row()["value"])
    def test_23_clock_error(self):
        self.pick("NEW","23:00")["c"]="2026-12-13T22:59:59+08:00"
        r=self.run_calc();self.assertIsNone(self.row(r)["value"])
        self.assertIn("CLOCK_ORDER",[z["code"] for z in r["issues"]])
    def test_24_duplicate_json_keys(self):
        with self.assertRaises(InputError):strict_json('{"key":1,"key":2}')
    def test_25_decimal_integrity(self):
        for v in (True,"1.12345678901234567890","-0.01","nan","100000000000000000"):
            with self.subTest(v=v),self.assertRaises(InputError):number(v,"元")
    def test_26_time_zone(self):
        self.assertEqual(parse_time("2026-12-13T16:00:00Z"),parse_time("2026-12-14T00:00:00+08:00"))
        with self.assertRaises(InputError):parse_time("2026-12-13T16:00:00")
    def test_27_no_planned_financial_write(self):
        self.assertFalse(self.run_calc()["write_allowed"])
        self.assertTrue(all(not x["write_allowed"] for x in self.run_calc()["draft"]))
    def test_28_html_escape_csv_injection(self):
        self.src["rooms"][0]["label"]="<script>bad()</script>"
        h=html_report(self.run_calc());self.assertNotIn("<script>bad()",h);self.assertIn("&lt;script&gt;",h)
        self.assertTrue(safe_csv(' =HYPERLINK("file://x")').startswith("'"))
    def test_29_cli_and_immutable_output(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            inp=p/"in.json";inp.write_text(json.dumps(self.src,ensure_ascii=False),encoding="utf-8");raw=inp.read_bytes()
            out=p/"out"
            cmd=[sys.executable,"-B",str(ROOT/"经营核算.py"),"--input",str(inp),"--out",str(out),"--as-of",fmt(CUT)]
            self.assertEqual(subprocess.run(cmd,capture_output=True).returncode,0)
            self.assertEqual(inp.read_bytes(),raw)
            report=json.loads((out/"核算与证据.json").read_bytes())
            self.assertEqual(self.row(report)["value"],"330.00")
            # P03.1 adds a fifth artifact, the independent duration file.
            self.assertEqual({p.name for p in out.iterdir()},
                {"核算与证据.json","飞书待审.csv","整点快照.csv","排班与开播时长.csv","手机看板.html"})
            self.assertEqual(subprocess.run(cmd,capture_output=True).returncode,2)
    def test_30_csv_adapter_matches_json(self):
        j,d=import_csv(ROOT/"examples"/"五张CSV","synthetic")
        r=calculate(j,CUT)
        self.assertEqual(self.row(r)["value"],"330.00")
        self.assertEqual(len(d),64)
    def test_31_minute_precision_no_fake_second(self):
        self.pick("NEW","23:00")["s"]="2026-12-13T23:00:23+08:00"
        self.assertIsNone(self.row()["value"])
    def test_32_gap_no_anchor_score(self):
        self.src["rooms"][0]["verified"]=False
        self.assertIn("ROOM_IDENTITY_NOT_VERIFIED",self.row()["warnings"])
    def test_33_aggregate_minute_is_not_cutoff(self):
        self.pick("NEW","23:00")["boundary_basis"]="bucket"
        self.assertIsNone(self.row()["value"])
    def test_34_second_precision_can_compute_latency(self):
        self.src["mode"]="authorized_observations"
        for at in ("20:00","21:00","22:00"):
            z=self.pick("OLD",at);z["kind"]="live";z["precision"]="second"
        x=next(r for r in self.run_calc()["snapshots"] if r["session"]=="OLD" and r["metric"]=="gmv")
        self.assertEqual(x["evidence"][1]["d_minus_s_seconds"],7)
    def test_35_conflicting_inner_point_is_not_dropped_and_forgotten(self):
        x=deepcopy(self.pick("OLD","22:00"));x["value"]=9;self.src["observations"].append(x)
        self.assertIn("INTERIOR_CONFLICT",self.row()["warnings"])
    def test_36_manual_not_refresh(self):
        self.src["mode"]="authorized_observations"
        self.src["sessions"][0]["end"]=None
        self.src["sessions"]=self.src["sessions"][:1]
        for at in ("20:00","21:00","22:00"):self.pick("OLD",at)["kind"]="live"
        self.pick("OLD","22:30")["kind"]="manual"
        r=self.run_calc(parse_time("2026-12-13T22:30:09+08:00"))
        x=next(x for x in r["snapshots"] if x["metric"]=="gmv")
        self.assertEqual(x["freshness"],"STALE")
        self.assertEqual((x["age_s"],x["live_age_s"]),(9,1809))
    def test_37_forward_clock_no_future_actual_leak(self):
        r=self.run_calc(parse_time("2026-12-13T22:00:12+08:00"))
        x=self.row(r)
        self.assertIsNone(x["actual_end"]);self.assertIsNone(x["end_evidence"])
        self.assertNotIn("NEW",[z["session"] for z in r["session_totals"] if z["shop"]=="演示店"])
        self.assertIsNone(next(z for z in r["session_totals"] if z["session"]=="OLD")["end"])
    def test_38_empty_late_duplicate_not_preferred(self):
        x=deepcopy(self.pick("OLD","22:30"));x.update(evidence="后来的空白",value=None,
              d="2026-12-13T22:31:00+08:00")
        self.src["observations"].append(x)
        r=self.run_calc(); z=next(a for a in r["snapshots"] if a["session"]=="OLD" and a["metric"]=="gmv")
        self.assertEqual(z["latest_value"],"650.00")
    def test_39_blank_boolean_proofs_fail(self):
        self.src["rooms"][0]["evidence"]="   ";self.src["shifts"][1]["start_evidence"]=True
        self.assertIn("ROOM_IDENTITY_NOT_VERIFIED",self.row()["warnings"])
        self.assertIn("ACTUAL_SHIFT_BOUNDARY_NOT_CONFIRMED",self.row()["warnings"])
    def test_40_live_clock_pass_not_a_metric_pass_if_drop(self):
        self.src["mode"]="authorized_observations"
        for at in ("20:00","21:00","22:00"):self.pick("OLD",at)["kind"]="live"
        self.pick("OLD","22:00")["value"]=50
        x=next(a for a in self.run_calc()["snapshots"] if a["session"]=="OLD" and a["metric"]=="gmv")
        self.assertEqual(x["status"],"METRIC_REVIEW")
        self.assertEqual(x["source_advances"],2)
    def test_41_readout_cannot_borrow_manual_point(self):
        self.src["mode"]="authorized_observations"
        for at in ("20:00","21:00","22:00"):
            x=deepcopy(self.pick("OLD",at));x.update(value=999999,kind="live",boundary_basis="bucket",evidence=at+"恶劣")
            self.src["observations"].append(x)
        x=next(a for a in self.run_calc()["snapshots"] if a["session"]=="OLD" and a["metric"]=="gmv")
        self.assertEqual((x["count_with_advancing_s"],x["latest_value"]),(0,"650.00"))
    def test_42_future_sessions_cannot_contaminate_snapshot(self):
        self.src["sessions"][1]["start"]="2026-12-13T22:20:00+08:00"
        r=self.run_calc(parse_time("2026-12-13T21:00:07+08:00"))
        self.assertNotIn("SESSION_OVERLAP",[z["code"] for z in r["issues"]])
        self.assertNotIn("NEW",[x["session"] for x in r["session_totals"]])
    def test_43_orphan_evidence_is_hidden(self):
        self.src["shifts"][1]["actual_end"]=None
        self.assertIsNone(self.row()["end_evidence"])
if __name__=="__main__":unittest.main()
