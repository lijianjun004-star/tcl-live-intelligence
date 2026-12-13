import json
from pathlib import Path
import unittest
from 经营核算 import calculate, parse_time

ASOF = "2026-12-14T01:00:00+08:00"
FIXTURE = Path(__file__).resolve().parents[1] / "examples/demo-input.json"

class ShiftTime(unittest.TestCase):
    def setUp(self):
        self.d = json.loads(FIXTURE.read_text())
    def pick(self, shift, *, asof=ASOF, shop="演示店"):
        return next(x for x in calculate(self.d, parse_time(asof))["shift_times"]
                    if x["shop"] == shop and x["shift"] == shift)
    def test_planned_actual_and_on_air_are_distinct(self):
        x = self.pick("A2")
        self.assertEqual((x["planned_seconds"], x["actual_seconds"], x["on_air_seconds"]), (7200, 7200, 6600))
        self.assertFalse(x["write_allowed"])
    def test_cross_midnight_keeps_business_date(self):
        x = self.pick("A3")
        self.assertEqual(("2026-12-13", 6000, 6000, 6000),
                         (x["business_date"], x["planned_seconds"], x["actual_seconds"], x["on_air_seconds"]))
    def test_assistant_has_work_but_no_host_on_air(self):
        x = self.pick("助1")
        self.assertEqual((x["role"], x["actual_seconds"], x["on_air_seconds"], x["on_air_status"]),
                         ("助播", 4200, None, "NOT_APPLICABLE"))
    def test_missing_handoff_preserves_plan_but_never_fills_actual(self):
        self.d["shifts"][1]["end_evidence"] = ""
        x = self.pick("A2")
        self.assertEqual((x["planned_seconds"], x["actual_seconds"], x["on_air_seconds"]), (7200, None, None))
    def test_unverified_gap_keeps_on_air_blank(self):
        self.d["rooms"][0]["timeline_evidence"] = ""
        x = self.pick("A2")
        self.assertEqual(x["actual_seconds"], 7200)
        self.assertIsNone(x["on_air_seconds"])
        self.assertIn("SESSION_COVERAGE_UNVERIFIED", x["air_warnings"])
    def test_session_not_closed_has_no_proven_on_air(self):
        x = self.pick("A2", asof="2026-12-13T23:30:00+08:00")
        self.assertEqual(x["actual_seconds"], 7200)
        self.assertIsNone(x["on_air_seconds"])
        self.assertIn("SESSION_NOT_CLOSED_IN_EVIDENCE", x["air_warnings"])
    def test_room_identity_unverified_does_not_credit_work(self):
        self.d["rooms"][0]["evidence"] = ""
        x = self.pick("A2")
        self.assertIsNone(x["actual_seconds"])
        self.assertIsNone(x["on_air_seconds"])
        self.assertIn("ROOM_IDENTITY_NOT_VERIFIED", x["work_warnings"])
    def test_same_shop_same_person_overlapping_roles_not_double_counted(self):
        self.d["shifts"][3]["person_key"] = self.d["shifts"][2]["person_key"]
        self.assertIn("PERSON_ASSIGNMENT_OVERLAP", self.pick("A3")["work_warnings"])
        self.assertIsNone(self.pick("助1")["actual_seconds"])
    def test_overlapping_sessions_block_airtime_only(self):
        self.d["sessions"][1]["start"] = "2026-12-13T22:20:00+08:00"
        x = self.pick("A2")
        self.assertEqual(x["actual_seconds"], 7200)
        self.assertIsNone(x["on_air_seconds"])
        self.assertIn("SESSION_OVERLAP", x["air_warnings"])
    def test_same_short_room_id_and_alias_different_shops_stay_separate(self):
        self.assertEqual(self.pick("A3", shop="另一个演示店")["on_air_seconds"], 7200)
        self.assertEqual(self.pick("A3")["on_air_seconds"], 6000)

    def test_conflicting_actual_assignment_blocks_current_and_personal_metrics(self):
        self.d["shifts"][3]["person_key"] = self.d["shifts"][2]["person_key"]
        for remove_end_proof in (False, True):
            with self.subTest(remove_end_proof=remove_end_proof):
                if remove_end_proof:
                    self.d["shifts"][3]["end_evidence"] = ""
                r = calculate(self.d, parse_time(ASOF))
                blocked = [x for x in r["draft"] if x["shop"] == "演示店" and x["shift"] == "A3"]
                self.assertEqual(len(blocked), 3)
                self.assertTrue(all(x["value"] is None and "PERSON_ASSIGNMENT_OVERLAP" in x["warnings"] for x in blocked))
                current = calculate(self.d, parse_time("2026-12-14T00:30:00+08:00"))
                x = next(x for x in current["current"] if x["shop"] == "演示店")
                self.assertEqual(x["planned_candidates"], ["主播丙"])
                self.assertIsNone(x["actual_host"])
                self.assertIsNone(self.pick("A3")["actual_seconds"])

    def test_end_equal_next_start_is_not_an_overlap(self):
        a = self.d["shifts"][3]
        h = self.d["shifts"][2]
        a["person_key"] = h["person_key"]
        a["actual_start"] = "2026-12-13T22:59:00+08:00"
        a["actual_end"] = h["actual_start"]
        self.assertEqual(self.pick("A3")["on_air_seconds"], 6000)
        self.assertEqual(self.pick("助1")["actual_seconds"], 60)

    def test_later_overlap_does_not_poison_prior_shifts_or_current_outside_conflict(self):
        self.d["sessions"].append({"shop":"演示店","room":"A","session":"同房重叠",
            "start":"2026-12-13T23:39:00+08:00","end":"2026-12-13T23:41:00+08:00","evidence":"模拟重叠"})
        self.assertEqual(self.pick("A1")["on_air_seconds"], 3600)
        self.assertEqual(self.pick("A2")["on_air_seconds"], 6600)
        self.assertIsNone(self.pick("A3")["on_air_seconds"])
        r = calculate(self.d, parse_time(ASOF))
        got = {x["shift"]:x["value"] for x in r["draft"] if x["shop"]=="演示店" and x["metric"]=="gmv"}
        self.assertEqual(got, {"A1":"500.00", "A2":"330.00", "A3":None})
        for at,name in (("2026-12-13T23:40:00+08:00",None),("2026-12-14T00:30:00+08:00","主播丙")):
            r = calculate(self.d, parse_time(at))
            self.assertEqual(next(i for i in r["current"] if i["shop"]=="演示店")["actual_host"],name)
