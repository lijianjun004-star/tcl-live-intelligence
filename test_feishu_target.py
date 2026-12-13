"""All inputs come from a committed, synthetic P03.1 sample."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import unittest
import room_link
from feishu_target import demo_target, MemorySheet, sync


class SheetTest(unittest.TestCase):
    def setUp(self):
        source = Path(room_link.__file__).parent / "examples" / "one-room.synthetic.json"
        data = json.loads(source.read_text(encoding="utf-8"))
        self.assertEqual(data["mode"], "synthetic")
        self.rows = room_link.build(data)[1]
        self.target = demo_target(self.rows)
        self.sheet = MemorySheet(self.target)
        self.first = self.rows[0]
        self.n = str(self.sheet.slots[self.first["row_key"]])

    def run_batch(self):
        return sync(self.rows, self.target, self.sheet)

    def test_first_and_second(self):
        initial = deepcopy(self.rows)
        rows = self.run_batch()
        self.assertEqual([x["status"] for x in rows],["VERIFIED"]*4)
        self.assertEqual(sum(x["written"] for x in rows),18)
        self.assertEqual(sum(x["missing"]==["spend"] for x in rows),2)
        self.assertTrue(all(x["simulated"] and x["remote_writes"]==0 for x in rows))
        retry = sync(self.rows[::-1], self.target, self.sheet)
        self.assertEqual([x["status"] for x in retry],["UNCHANGED"]*4)
        self.assertEqual(self.sheet.write_count,18)
        self.assertEqual(initial,self.rows)

    def test_missing_zero_and_assistant(self):
        self.run_batch()
        for row in self.rows:
            n=str(self.sheet.slots[row["row_key"]])
            if row["spend"] is None:
                self.assertNotIn("M"+n,self.sheet.cells)
            else:
                self.assertEqual(self.sheet.cells["M"+n],0)
            if row["role"]=="助播":
                self.assertTrue(all(c+n not in self.sheet.cells for c in "JKLM"))

    def test_headers(self):
        self.sheet.cells["K1"]="累计成交"
        self.assertTrue(all(x["status"]=="BLOCKED" for x in self.run_batch()))
        self.assertEqual(self.sheet.write_count,0)

    def test_formula_in_late_column_blocks_before_first_write(self):
        self.sheet.cells["M"+self.n]="=1+1"
        self.assertEqual(self.run_batch()[0]["status"],"CONFLICT")
        self.assertEqual(self.sheet.write_count,0)

    def test_separate_formula_survives(self):
        before=self.sheet.cells["N"+self.n]
        self.run_batch()
        self.assertEqual(self.sheet.cells["N"+self.n],before)

    def test_nonblank_unknown_owner_even_its_value_matches(self):
        self.sheet.cells["H"+self.n]=self.first["planned_seconds"]
        self.assertEqual(self.run_batch()[0]["status"],"CONFLICT")
        self.assertEqual(self.sheet.write_count,0)

    def test_row_moved(self):
        self.sheet.cells["A"+self.n]="new-row"
        self.assertEqual(self.run_batch()[0]["status"],"CONFLICT")

    def test_real_transport_not_invoked(self):
        class Network:
            def _put(self, body):
                raise AssertionError("Unexpected call")
        self.assertEqual(sync(self.rows,self.target,Network())[0]["status"],"BLOCKED")

    def test_no_real_data(self):
        self.first["status"]="REVIEW_ONLY"
        self.assertEqual(self.run_batch()[0]["status"],"BLOCKED")
        with self.assertRaises(ValueError):
            demo_target(self.rows)

    def test_cannot_enable_write_switch(self):
        self.first["write_allowed"]=True
        self.assertEqual(self.run_batch()[0]["status"],"BLOCKED")

    def test_target_changes(self):
        for k,v in (("book","OTHER"),("tab","SECOND"),("source_book","SIMBOOK"),
                     ("columns",{}),("kind","production"),("approval",None)):
            with self.subTest(k=k):
                other=dict(self.target,**{k:v})
                self.assertEqual(sync(self.rows,other,self.sheet)[0]["status"],"BLOCKED")
                with self.assertRaises(ValueError):
                    MemorySheet(other)
        self.assertEqual(self.sheet.write_count,0)

    def test_account_or_room_changed(self):
        self.rows[-1]["room"]="other"
        self.assertEqual(self.run_batch()[0]["status"],"BLOCKED")
        self.assertEqual(self.sheet.write_count,0)

    def test_ambiguous_batch(self):
        self.rows.append(dict(self.first))
        self.assertEqual(self.run_batch()[0]["status"],"BLOCKED")
        self.assertEqual(self.sheet.write_count,0)

    def test_negative_nonfinite_precision(self):
        for n in ("1.001","-1","NaN",True,"=SUM(C1:C4)"):
            self.first["gmv"]=n
            self.assertEqual(self.run_batch()[0]["status"],"BLOCKED")
        self.assertEqual(self.sheet.write_count,0)

    def test_missing_actual_with_credit(self):
        self.first["actual_start"]=None
        self.assertEqual(self.run_batch()[0]["status"],"BLOCKED")

    def test_assistant_with_credit(self):
        assist=next(x for x in self.rows if x["role"]=="助播")
        assist["gmv"]="0.00"
        self.assertEqual(sync([assist],self.target,self.sheet)[0]["status"],"BLOCKED")

    def test_lost_response(self):
        self.sheet.fail_next="after_put"
        first=self.run_batch()
        self.assertEqual(first[0]["status"],"RETRY")
        self.assertEqual(self.sheet.write_count,1)
        self.assertEqual(sum(x["written"] for x in self.run_batch()),17)
        self.assertEqual(self.sheet.write_count,18)

    def test_timeout_before_write(self):
        self.sheet.fail_next="before_put"
        self.assertEqual(self.run_batch()[0]["status"],"RETRY")
        self.assertEqual(self.sheet.write_count,0)
        self.assertEqual(sum(x["written"] for x in self.run_batch()),18)

    def test_bad_receipt(self):
        self.sheet.fail_next="bad_receipt"
        self.assertEqual(self.run_batch()[0]["status"],"READBACK_FAILED")
        self.assertEqual(self.sheet.write_count,1)
        self.run_batch()
        self.assertEqual(self.sheet.write_count,18)

    def test_recheck_after_conflict(self):
        self.sheet.fail_next="bad_readback"
        self.assertEqual(self.run_batch()[0]["status"],"READBACK_FAILED")
        self.assertEqual(self.run_batch()[0]["status"],"CONFLICT")
        self.assertEqual(self.sheet.write_count,1)

    def test_previously_persisted_value_was_deleted(self):
        self.run_batch()
        del self.sheet.cells["K"+self.n]
        self.assertEqual(self.run_batch()[0]["status"],"CONFLICT")
        self.assertNotIn("K"+self.n,self.sheet.cells)

    def test_changed_measure_not_overwritten(self):
        self.run_batch()
        self.first["gmv"]="10.01"
        self.assertEqual(self.run_batch()[0]["status"],"CONFLICT")
        self.assertEqual(self.sheet.write_count,18)

    def test_supplement_missing_field(self):
        self.run_batch()
        row=next(x for x in self.rows if x["warnings"])
        row.update(spend="7.00",warnings=[],status="DEMO_REVIEW_ONLY")
        self.assertEqual(sum(x["written"] for x in self.run_batch()),1)
        self.assertEqual(self.sheet.write_count,19)

    def test_serialized_two_workers(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda _:self.run_batch(),range(2)))
        self.assertEqual(self.sheet.write_count,18)
        self.assertEqual(sorted(sum(x["written"] for x in worker) for worker in responses),[0,18])


if __name__ == "__main__":
    unittest.main()
