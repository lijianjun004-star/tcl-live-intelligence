"""Offline tests for the trial workbook. openpyxl is an optional independent check."""
import copy
import io
import unittest
import xml.etree.ElementTree as XML
from zipfile import ZipFile
from trial_xlsx import make_trial

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def segment(value,session="场1"):
    return dict(session=session,warnings=[],value=value,start_refs=["起点"],end_refs=["终点"])


def row(**changes):
    return dict({"row_key":"k1","shop":"本店","room":"A","business_date":"2026-12-13",
                 "shift":"晚","host_key":"甲","source":"授权副本","scope":"同场累计",
                 "metric":"gmv","unit":"元","value":"123.50","status":"DEMO_CALCULATED",
                 "actual_start":"2026-12-13T22:00:00+08:00","actual_end":"2026-12-14T00:00:00+08:00",
                 "start_evidence":"接班记录","end_evidence":"交班记录",
                 "segments":[segment(changes.get("value","123.50"))],
                 "warnings":[],"write_allowed":False}, **changes)


def report(*rows,mode="synthetic"):
    return {"mode":mode,"write_allowed":False,"revision":"r-42","draft":list(rows)}


def read(data):
    with ZipFile(io.BytesIO(data)) as z:
        assert z.testzip() is None
        return {name:XML.fromstring(z.read(name)) for name in z.namelist()}


def sheet(data,i=1):
    return read(data)["xl/worksheets/sheet%d.xml"%i]


def nums(data):
    return [c.find(NS+"v").text for c in sheet(data).iter(NS+"c") if c.get("t")=="n"]


def duration(**changes):
    base = dict(shop="本店", room="A", business_date="2026-12-13", shift="晚", person_key="甲",
                role="主播", planned_start="2026-12-13T22:00:00+08:00", planned_end="2026-12-14T00:00:00+08:00",
                actual_start="2026-12-13T22:10:00+08:00", actual_end="2026-12-14T00:00:00+08:00",
                planned_seconds=7200, actual_seconds=6600, on_air_seconds=6000, on_air_status="EVIDENCE_AVAILABLE",
                work_warnings=[], air_warnings=[], write_allowed=False)
    return dict(base, **changes)


def shift_book(*rows, **extra):
    return dict(report(), asof="2026-12-14T01:00:00+08:00", shift_times=list(rows)) | extra


def shift_cells(data):
    return {c.get("r"):(c.get("t"),"".join(c.itertext())) for c in sheet(data,4).iter(NS+"c")}


class ShiftSheet(unittest.TestCase):
    def test_durations_numeric_and_legacy_unchanged(self):
        data=make_trial(shift_book(duration()))
        names=[s.get("name") for s in read(data)["xl/workbook.xml"].iter(NS+"sheet")]
        self.assertEqual(names,["自动填表","待核","依据","排班时长"])
        cells=shift_cells(data)
        self.assertEqual([cells[k+"4"] for k in "GHI"],[("n","7200"),("n","6600"),("n","6000")])
        self.assertIn("不写回",cells["A1"][1])
        for d in (report(mode="historical"),shift_book()):
            self.assertNotIn("xl/worksheets/sheet4.xml",read(make_trial(d)))

    def test_airtime_blank_does_not_erase_work(self):
        for change in (dict(on_air_status="PENDING"),dict(air_warnings=["SESSION_COVERAGE_UNVERIFIED"]),
                       dict(air_warnings=None),dict(on_air_seconds=6601),dict(on_air_seconds=True),
                       dict(on_air_seconds="6000"),dict(on_air_seconds=0),dict(on_air_seconds=-5)):
            c=shift_cells(make_trial(shift_book(duration(**change))))
            self.assertEqual(c["H4"],("n","6600"))
            self.assertEqual(c["O4"][1],"待核")
            self.assertNotIn("I4",c)

    def test_assistant_never_credited_host_airtime(self):
        c=shift_cells(make_trial(shift_book(duration(role="助播"))))
        self.assertNotIn("I4",c)
        self.assertEqual(c["O4"][1],"不适用")
        self.assertEqual(c["H4"],("n","6600"))

    def test_mismatched_future_or_unproved_actual_blank(self):
        for change in (dict(work_warnings=["PERSON_ASSIGNMENT_OVERLAP"]),dict(work_warnings=None),
                       dict(actual_start=None),dict(actual_seconds=6200),dict(actual_start="invalid"),
                       dict(actual_end="2026-12-14T02:00:00+08:00",actual_seconds=13800)):
            c=shift_cells(make_trial(shift_book(duration(**change))))
            self.assertEqual(c["G4"],("n","7200"))
            self.assertFalse(set(c) & {"H4","I4","L4","M4"})
            self.assertEqual(c["N4"][1],"待核")

    def test_invalid_scope_or_report_no_numeric_output(self):
        for d in (shift_book(duration(write_allowed=True)),shift_book(duration(),write_allowed=True),
                  shift_book(duration(),mode="other"),shift_book(duration(role="其他")),
                  shift_book(duration(room="")),shift_book(duration(planned_seconds="=1+1"))):
            self.assertFalse(any(t=="n" for t,v in shift_cells(make_trial(d)).values()))

    def test_exact_room_isolation_and_assistant_only_room(self):
        d=shift_book(duration(shop="其他店",person_key="他店人员"), duration(room="B",person_key="他间人员"),
                     duration(role="助播"))
        data=make_trial(d,shop="本店",room="A")
        texts="".join(x for p in read(data).values() for x in p.itertext())
        for key in ("其他店","他店人员","他间人员"):
            self.assertNotIn(key,texts)
        self.assertEqual(shift_cells(data)["F4"][1],"助播")
        with self.assertRaises(ValueError): make_trial(d,shop="本店",room="a")

    def test_dedupe_and_collision(self):
        a=duration()
        self.assertEqual(make_trial(shift_book(a)),make_trial(shift_book(a,a)))
        c=shift_cells(make_trial(shift_book(a,duration(person_key="乙"))))
        self.assertFalse(any(t=="n" for t,v in c.values()))
        self.assertIn("冲突",c["P4"][1])

    def test_untrusted_duration_text_is_never_a_formula(self):
        data=make_trial(shift_book(duration(person_key="=1+1",shift="@A&B",shop="+1<2")))
        self.assertFalse(list(sheet(data,4).iter(NS+"f")))
        self.assertEqual(shift_cells(data)["E4"],("inlineStr","=1+1"))

    def test_optional_openpyxl_duration_sheet(self):
        try: from openpyxl import load_workbook
        except ImportError: self.skipTest("optional openpyxl not installed")
        w=load_workbook(io.BytesIO(make_trial(shift_book(duration(),duration(shift="助",role="助播")))))
        s=w["排班时长"]
        self.assertEqual([s[k+"4"].value for k in "GHI"],[7200,6600,6000])
        self.assertIsNone(s["I5"].value)
        self.assertEqual(s["O5"].value,"不适用")
        self.assertEqual(s.freeze_panes,"A4")
        w.close()


class Trial(unittest.TestCase):
    def test_valid_structure(self):
        files=read(make_trial(report(row())))
        self.assertEqual([s.get("name") for s in files["xl/workbook.xml"].iter(NS+"sheet")],["自动填表","待核","依据"])
        for i in range(1,4):
            content="".join(files[f"xl/worksheets/sheet{i}.xml"].itertext())
            for key in ("本地试表","不是飞书源表","不写回","演示","r-42"):
                self.assertIn(key,content)

    def test_zero_is_number(self):
        self.assertEqual(nums(make_trial(report(row(value="0.00"),row(row_key="b",unit="人",metric="followers",value=0)))),["0.00","0"])

    def test_missing_unusable_and_precisions(self):
        for v in (None, False, True, "", "1e3", "NaN", float("inf"), -1, "-1", "1.230", "=5+5", "1234567890123456"):
            with self.subTest(v=v):
                self.assertEqual(nums(make_trial(report(row(value=v)))),[])

    def test_metric_unit_guard(self):
        for metric,unit,value in [("ROI","元","3"),("followers","元","4"),("followers","人","0.3"),("spend","人",1)]:
            self.assertEqual(nums(make_trial(report(row(metric=metric,unit=unit,value=value)))),[])

    def test_mode_and_exact_status(self):
        for mode in ("synthetic","historical","authorized_observations","unknown"):
            for status in ("DEMO_CALCULATED","HUMAN_REVIEW","HUMAN_REVIEW ","PENDING"):
                eligible=(mode=="synthetic" and status=="DEMO_CALCULATED") or (mode in ("historical","authorized_observations") and status=="HUMAN_REVIEW")
                self.assertEqual(bool(nums(make_trial(report(row(status=status),mode=mode)))),eligible)

    def test_warnings_or_write_flags_block(self):
        for r in (row(warnings=["MISSING_EXACT_SNAPSHOT"]),row(warnings=None),row(write_allowed=True),row(row_key="")):
            self.assertEqual(nums(make_trial(report(r))),[])
        d=report(row()); d["write_allowed"]=True
        self.assertFalse(nums(make_trial(d)))

    def test_partial_never_copied(self):
        data=make_trial(report(row(status="PENDING",warnings=["MISSING_EXACT_SNAPSHOT"],known_partial_amount="859.44",value="999.99")))
        self.assertFalse(nums(data))
        self.assertIn("缺少准确时点快照","".join(sheet(data,2).itertext()))
        for part in read(data).values():
            self.assertNotIn("859.44","".join(part.itertext()))
            self.assertNotIn("999.99","".join(part.itertext()))

    def test_proof_missing(self):
        for key in ("actual_start","actual_end","start_evidence","end_evidence","segments"):
            for val in (None,False,"   ",[]):
                with self.subTest(key=key,val=val):
                    self.assertFalse(nums(make_trial(report(row(**{key:val})))))
            r=row()
            del r[key]
            self.assertFalse(nums(make_trial(report(r))))
        for key in ("start_refs","end_refs"):
            for val in (None,False,[],["   "],["有效",None],"不是数组"):
                with self.subTest(key=key,val=val):
                    segs=[segment("100.00"),segment("23.50","场2")]
                    segs[1][key]=val
                    self.assertFalse(nums(make_trial(report(row(segments=segs)))))
            r=row()
            del r["segments"][0][key]
            self.assertFalse(nums(make_trial(report(r))))

    def test_segments_consistency(self):
        s=[segment("100.00"),segment("23.50","场2")]
        self.assertEqual(nums(make_trial(report(row(segments=s)))),["123.50"])
        self.assertFalse(nums(make_trial(report(row(segments=s,value="120")))))
        s[0]["warnings"]=["缺样"]
        self.assertFalse(nums(make_trial(report(row(segments=s)))))

    def test_dedupe_is_deterministic(self):
        d=report(row(),dict(reversed(list(row().items()))))
        prior=copy.deepcopy(d)
        self.assertEqual(nums(make_trial(d)),["123.50"])
        self.assertEqual(make_trial(d),make_trial(d))
        self.assertEqual(prior,d)

    def test_conflict_all_copies_pending(self):
        d=make_trial(report(row(),row(),row(value=123),row(row_key="k2")))
        self.assertEqual(nums(d),["123.50"])
        self.assertEqual("".join(sheet(d,2).itertext()).count("同一行标识"),2)

    def test_scope_is_strict(self):
        d=report(row(),row(shop="无关B",row_key="b"),row(room="无关C",row_key="c"))
        for kw in [dict(room="A"),dict(shop="本店"),dict(shop="",room="A"),dict(shop="本店",room="a")]:
            with self.assertRaises(ValueError): make_trial(d,**kw)
        data=make_trial(d,shop="本店",room="A")
        self.assertEqual(nums(data),["123.50"])
        self.assertNotIn("无关","".join(x for p in read(data).values() for x in p.itertext()))

    def test_cross_store_key_collision_blocks_without_leak(self):
        data=make_trial(report(row(),row(shop="其他商店",host_key="乙")),shop="本店",room="A")
        self.assertEqual(nums(data),[])
        self.assertNotIn("其他商店","".join(x for p in read(data).values() for x in p.itertext()))

    def test_empty_and_no_draft_room(self):
        d=report(); d["current"]=[{"shop":"本店","room":"A"}]
        self.assertFalse(nums(make_trial(d,shop="本店",room="A")))
        self.assertFalse(nums(make_trial(d)))

    def test_untrusted_text_always_literal(self):
        data=make_trial(report(row(host_key="=2+2",start_evidence="+1\x00<bad>",scope="@x&<y>",source="-2")))
        files=read(data)
        for name,part in files.items():
            self.assertNotIn("vba",name.lower())
            self.assertFalse(list(part.iter(NS+"f")))
            self.assertFalse(any(el.get("TargetMode")=="External" for el in part.iter()))
        self.assertIn("=2+2","".join(sheet(data).itertext()))

    def test_optional_openpyxl(self):
        try: from openpyxl import load_workbook
        except ImportError: self.skipTest("optional openpyxl not installed")
        data=make_trial(report(row(value=0,host_key="=1+1"),row(row_key="b",status="PENDING")))
        w=load_workbook(io.BytesIO(data))
        self.assertEqual(w.sheetnames,["自动填表","待核","依据"])
        self.assertEqual(w.active["F4"].data_type,"s")
        self.assertEqual(w.active["H4"].data_type,"n")
        self.assertEqual(w.active["H4"].value,0)
        self.assertIsNone(w.active["H5"].value)
        self.assertEqual(w.active.freeze_panes,"A4")
        w.close()


if __name__=="__main__": unittest.main()
