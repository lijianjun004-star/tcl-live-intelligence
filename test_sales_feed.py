"""Offline feed regression. Uses only synthetic, copied files."""
import csv
import json
import shutil
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

import room_link
import sales_feed as feed
from roster_readonly import Blocked

BASE = Path(room_link.__file__).resolve().parent
DEMO = BASE / "examples/feed_demo"


class Drop(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name) / "drop"
        shutil.copytree(DEMO, self.root)
        self.doc = json.loads((BASE / "examples" / "one-room.synthetic.json").read_text(encoding="utf-8"))
        self.meta = self.root / "feed.json"
        self.m = json.loads(self.meta.read_text(encoding="utf-8"))
        self.b = self.doc["binding"]

    def update(self, row_no=1, table="observations", **changes):
        file = self.root / (table + ".csv")
        spec = self.m["exports"][table]
        with file.open(encoding="utf-8-sig", newline="") as stream:
            body = list(csv.reader(stream))
        for field, value in changes.items():
            body[row_no][body[0].index(spec["columns"][field])] = value
        with file.open("w", encoding="utf-8-sig", newline="") as stream:
            csv.writer(stream).writerows(body)
        spec["sha256"] = sha256(file.read_bytes()).hexdigest()

    def load(self):
        self.meta.write_text(json.dumps(self.m, ensure_ascii=False), encoding="utf-8")
        return feed.load_drop(self.root, self.b, self.doc["as_of"])

    def rows(self):
        return {x["shift"]: x for x in room_link.build({**self.doc, **self.load()})[1]}

    def fail_code(self, code):
        with self.assertRaisesRegex(Blocked, "^"+code+"$"):
            self.load()

    def test_01_end_to_end(self):
        chunk = self.load()
        self.assertEqual(room_link.build({**self.doc, **chunk})[1], room_link.build(self.doc)[1])
        self.assertFalse(chunk["source_receipt"]["write_allowed"])
        self.assertEqual(self.rows()["S1"]["sessions"], ["first", "restart"])
        self.assertEqual(self.rows()["S2"]["sessions"], ["restart"])

    def test_02_missing_not_zero(self):
        self.assertEqual(self.rows()["S0"]["spend"], "0.00")
        self.assertIsNone(self.rows()["S1"]["spend"])
        self.update(value="")
        self.assertIsNone(self.rows()["S0"]["gmv"])

    def test_03_input_not_approved(self):
        self.m["exports"]["sessions"]["read_approved"] = False
        self.fail_code("EXPORT_NOT_APPROVED")

    def test_04_modified(self):
        (self.root/"sessions.csv").write_text("replaced", encoding="utf-8")
        self.fail_code("EXPORT_CHANGED")

    def test_05_header_drift(self):
        self.m["exports"]["sessions"]["columns"]["start"] = "开播"
        self.fail_code("EXPORT_HEADER_CHANGED")

    def test_06_foreign_room(self):
        self.update(room="OTHER")
        self.fail_code("FOREIGN_ROOM_OR_ACCOUNT")

    def test_07_recipe_pin(self):
        self.b["sales_feed_sha256"] = feed.contract_sha256(self.m)
        self.m["channels"][0]["measure_ref"] = "other"
        self.fail_code("FEED_CONTRACT_REVIEW")

    def test_08_closed_open_collision(self):
        self.update(1, "sessions", end="", close_ref="")
        self.fail_code("FEED_SESSION_OVERLAP")

    def test_09_fake_precision(self):
        self.update(1, "sessions", start="2032-04-30T21:00+08:00")
        self.fail_code("SESSION_PRECISION")

    def test_10_forbid_trend(self):
        self.update(boundary_basis="interval")
        self.fail_code("FEED_NO_TREND_AS_COUNTER")

    def test_11_metric_source(self):
        self.update(source="compass")
        self.fail_code("METRIC_SCOPE_MISMATCH")

    def test_12_stale_batch(self):
        self.m["as_of"] = "2032-05-01T01:00:00+08:00"
        self.fail_code("FEED_CUTOFF_MISMATCH")

    def test_13_reading_outside_own_session(self):
        self.update(session="restart")
        self.fail_code("SOURCE_OUTSIDE_SESSION")

    def test_14_unknown_source_cutoff(self):
        self.update(s="")
        self.assertIsNone(self.rows()["S0"]["gmv"])

    def test_15_no_inferred_seconds(self):
        self.update(precision="minute",s="2032-04-30T21:00+08:00")
        self.assertIsNone(self.rows()["S0"]["gmv"])

    def test_16_live_label(self):
        self.update(kind="live")
        self.fail_code("FEED_NOT_LIVE")

    def test_17_mask_error(self):
        self.update(value="synthetic-bad-value")
        self.fail_code("FEED_INVALID")

    def test_18_duplicate_counter(self):
        self.m["channels"].append(dict(self.m["channels"][0]))
        self.fail_code("MULTIPLE_TARGET_SOURCES")

    def test_19_missing_session_coverage(self):
        self.m["coverage"] = None
        rows = self.rows()
        self.assertIsNone(rows["S1"]["gmv"])
        self.assertIsNone(rows["S1"]["on_air_seconds"])
        self.assertEqual(rows["S1"]["actual_seconds"], 6900)

    def test_20_repeat_read(self):
        self.assertEqual(self.load(), self.load())

    def test_21_wrong_batch_for_room(self):
        self.m["account"] = "other"
        self.fail_code("FOREIGN_ROOM_OR_ACCOUNT")

    def test_22_synthetic_cannot_impersonate_real(self):
        self.m["mode"] = "historical"
        self.fail_code("REAL_SCOPE_ONLY")

    def test_23_partial_coverage(self):
        self.m["coverage"]["session_ids"].pop()
        self.fail_code("COVERAGE_INCONSISTENT")


if __name__ == "__main__":
    unittest.main()
