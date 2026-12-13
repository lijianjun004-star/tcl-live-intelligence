import json,random,unittest,tempfile,shutil
from copy import deepcopy
from pathlib import Path
from datetime import datetime,timedelta,timezone
import board, daily, room_link, interval_check, safety_gate
from demo_day import scenario,entry,second
from roster_readonly import Blocked

class Workflow(unittest.TestCase):
    def setUp(self):
        self.db=daily.ledger(":memory:")
        self.addCleanup(self.db.close)
        self.old,self.d=scenario()
    def go(self,*docs):
        with self.db:
            return daily.evaluate(self.db,[entry(d) for d in docs],"synthetic")["rooms"]
    def test_change_history_and_no_duplicate(self):
        first=self.go(self.old)[0]
        self.assertTrue(first["roster"]["first"])
        self.assertTrue(all(x["actual_seconds"] is None for x in first["rows"]))
        x=self.go(self.d)[0]
        self.assertCountEqual([v["kind"] for v in x["roster"]["changes"]],["换人","调整时间","调整时间"])
        ids={r["row_key"] for r in first["rows"]}
        self.assertTrue(all(v["check_previous_key"] in ids for v in x["roster"]["changes"]))
        y=self.go(self.d)[0]
        self.assertFalse(y["roster"]["changes"])
        self.assertEqual(x["roster"]["recent"],y["roster"]["recent"])
    def test_add_cancel_and_role_change(self):
        a=[dict(shift_id="s",role="host",person_key="A")]
        b=[dict(shift_id="z",role="host",person_key="A")]
        self.assertCountEqual([d["kind"] for d in daily.compare(a,b)],["新增","撤销"])
        self.assertEqual(daily.compare(a,[a[0]|{"role":"assistant"}])[0]["kind"],"调岗")
    def test_same_revision_rejected(self):
        self.go(self.old)
        self.d["roster"]["revision"]=1
        with self.assertRaisesRegex(Blocked,"REVISION_CONFLICT"):self.go(self.d)
    def test_older_time_rejected(self):
        self.go(self.d)
        with self.assertRaisesRegex(Blocked,"STALE_BATCH"):self.go(self.old)
    def test_older_revision_rejected(self):
        self.go(self.d)
        self.d["roster"]["revision"]=1
        with self.assertRaisesRegex(Blocked,"STALE_REVISION"):self.go(self.d)
    def test_changed_scope_rejected(self):
        self.go(self.old)
        self.d["binding"]["sheet"]["approval_ref"]="demo:changed"
        with self.assertRaisesRegex(Blocked,"SCOPE_CHANGED"):self.go(self.d)
    def test_unapproved_pin(self):
        item=entry(self.d)
        self.d["binding"]["account"]="DEMO_OTHER"
        with self.assertRaisesRegex(Blocked,"RECONFIRM_BINDING"):daily.evaluate(self.db,[item],"synthetic")
    def test_room_not_accepted_twice(self):
        with self.assertRaisesRegex(Blocked,"DUPLICATE_ROOM"):self.go(self.d,self.d)
        self.assertTrue(self.go(self.d)[0]["roster"]["first"])
    def test_conflicting_person_no_sales(self):
        x,y=self.go(self.d,second(self.d))
        for g in [x,y]:
            r=g["rows"][0]
            self.assertIn("PERSON_OVERLAP",r["blocked"])
            self.assertIsNone(r["gmv"])
            self.assertIsNone(r["actual_seconds"])
            self.assertNotIn(r["row_key"],[z["row_key"] for z in g["receipts"]])
    def test_missing_close_cross_room(self):
        d=second(self.d)
        d["handoffs"][0].pop("end_ref")
        x,y=self.go(self.d,d)
        self.assertIn("PERSON_OVERLAP",x["rows"][0]["blocked"])
        self.assertIsNone(x["rows"][0]["gmv"])
    def test_different_person(self):
        x,y=self.go(self.d,second(self.d,False))
        self.assertEqual(x["rows"][0]["gmv"],"20.00")
        self.assertIsNone(y["rows"][0]["gmv"])
    def test_cash_balance_across_restart(self):
        x=self.go(self.d)[0]
        self.assertEqual([v["gmv"] for v in x["rows"] if v["role"]=="主播"],["20.00","320.00","110.00"])
        self.assertEqual([v["gmv"] for v in x["rows"] if v["role"]=="助播"],[None])
        self.assertEqual([sum(t["written"] for t in x[k]) for k in ("receipts","second_pass")],[18,0])
        self.assertEqual(sum(len(i["missing"]) for i in x["receipts"]),2)
    def test_past_shifts_carried_next_day(self):
        self.d["handoffs"]=[]
        x=self.go(self.d)[0]
        self.assertEqual(len(x["follow_up"]),4)
        self.assertEqual(sum(r["carry"] for r in x["follow_up"]),2)
        self.assertTrue(all(t['status']=='待补实交' for t in x["follow_up"]))
        self.assertFalse(x["receipts"])
    def test_future_not_attendance(self):
        self.old["roster"]["values"][4][3]="演示丁"
        x=self.go(self.old)[0]
        self.assertTrue(all(t['status']=='计划未到' for t in x["follow_up"]))
        self.assertFalse(x["receipts"])
    def test_simulation_only(self):
        with self.assertRaisesRegex(Blocked,"MIXED_INPUT"):daily.evaluate(self.db,[entry(self.d)],"historical")
        with self.assertRaisesRegex(Blocked,"ONE_APPROVED_ROOM_ONLY"):
            daily.evaluate(self.db,[entry(self.d)]*2,"authorized_observations")
    def test_cannot_implicitly_read(self):
        del self.d["roster"]
        with tempfile.TemporaryDirectory() as td:
            cfg=self.config(Path(td))
            with self.assertRaisesRegex(Blocked,"READ_NOT_APPROVED"):daily.resolve(cfg,True)
    def config(self,p,**extra):
        (p/"day.json").write_text(json.dumps(self.d))
        cfg=p/"settings.json"
        spec=dict(input="day.json",approved_binding=entry(self.d)["approved_binding"],**extra)
        cfg.write_text(json.dumps(dict(version=1,mode="synthetic",write_allowed=False,rooms=[spec])))
        return cfg
    def test_two_sources_block(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(Blocked,"TWO_METRIC_SOURCES"):daily.resolve(self.config(Path(td),drop="drop"))
    def test_local_files_reload(self):
        for k in ("sessions","channels","observations","coverage","source_receipt"):self.d.pop(k)
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            root=Path(room_link.__file__).parent
            feed=root/"examples/feed_demo"
            shutil.copytree(feed,p/"drop")
            cfg=self.config(p,drop="drop")
            for run in ("a","b"):
                daily.run(cfg,p/"state.db",p/run)
                v=json.loads((p/run/"batch.json").read_text())
                self.assertEqual(v["real_write_count"],0)
                self.assertFalse(v["schedule_enabled"])
                self.assertEqual(v["rooms"][0]["roster"]["first"],run=="a")
                self.assertTrue((p/run/"看板.html").is_file())
                self.assertTrue((p/run/"逐班预览.csv").is_file())
            with self.assertRaisesRegex(Blocked,"OUTPUT_EXISTS"):daily.run(cfg,p/"state.db",p/run)
    def test_write_plan_excludes_formulas_and_missing(self):
        group=self.go(self.d)[0]
        plan=daily.fill_plan({"mode":"synthetic","rooms":[group]})
        self.assertIsNone(plan["target"])
        self.assertIs(plan["write_allowed"],False)
        fields=[f for r in plan["rooms"][0]["rows"] for f in r["fields"]]
        self.assertEqual(len({x["field_key"] for x in fields}),18)
        self.assertTrue(all(x["column"] in "HIJKLM" and x["value"] is not None for x in fields))
        self.assertEqual(len([f for f in fields if f["field"]=="spend"]),1)
    def test_open_and_plan_only_not_ready(self):
        x=self.go(self.old)[0]
        plan=daily.fill_plan({"mode":"synthetic","rooms":[x]})
        self.assertTrue(all(r["hold"] and not r["fields"] for r in plan["rooms"][0]["rows"]))
    def test_gate_agreement_over_200_batches(self):
        rng=random.Random(8822)
        def t(n):return (datetime(2032,4,30,21,tzinfo=timezone.utc)+timedelta(minutes=10*n)).isoformat()
        for _ in range(200):
            a=[]
            for i in range(17):
                n=rng.randrange(45)
                a.append(dict(row_key=str(i),shop=str(rng.randrange(2)),room=str(rng.randrange(4)),
                    person_key=str(rng.randrange(7)),role=rng.choice(["host","assistant"]),
                    actual_start=t(n),actual_end=t(n+rng.randrange(-1,16)) if rng.random()>.07 else None,
                    sessions=rng.choice([[],["s"]]),gmv=rng.choice(["1.01",None])))
            self.assertEqual(safety_gate.check(a),interval_check.check(a))
