"""Synthetic private-copy contract. No third-party clients, no live credentials."""
import csv
import json
import tempfile
from hashlib import sha256
from pathlib import Path
import unittest

import approved_exports as ae
import room_link
from roster_readonly import Blocked

DEMO=Path(__file__).resolve().parents[1]/"examples"/"one-room.synthetic.json"

class ExportFolder(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.obj=json.loads(DEMO.read_text())
        self.obj["exports"]={}
        for table in ae.TABLES:
            rows=self.obj.pop(table)
            path=self.root/(table+".csv")
            mapping={k:"原始列"+str(i) for i,k in enumerate(rows[0])}
            with path.open("w",encoding="utf-8-sig",newline="") as f:
                out=csv.writer(f)
                out.writerow(mapping.values())
                for r in rows:
                    out.writerow(r[k] for k in mapping)
            self.obj["exports"][table]=dict(sha256=sha256(path.read_bytes()).hexdigest(),columns=mapping,
                              approval_ref="demo:file",read_approved=True)

    def run_file(self):
        path=self.root/"run.json"
        path.write_text(json.dumps(self.obj))
        room_link.run(path,self.root/"from_csv",exports=self.root)

    def test_matches_json(self):
        self.run_file()
        room_link.run(DEMO,self.root/"from_json")
        for name in ["飞书逐班预览.csv","飞书待审.csv","本地字段清单.json","排班与开播时长.csv","整点快照.csv"]:
            self.assertEqual((self.root/"from_csv"/name).read_bytes(),(self.root/"from_json"/name).read_bytes())
        evidence=json.loads((self.root/"from_csv"/"核算与证据.json").read_text())["source_check"]["export_refs"]
        self.assertEqual(set(evidence),set(ae.TABLES))

    def test_approval_required(self):
        self.obj["exports"]["handoffs"]["read_approved"]=False
        with self.assertRaisesRegex(Blocked,"NOT_APPROVED"):
            self.run_file()
        self.assertFalse((self.root/"from_csv").exists())

    def test_modified_file_rejected(self):
        (self.root/"observations.csv").write_text("unrelated")
        with self.assertRaisesRegex(Blocked,"CHANGED"):
            self.run_file()

    def test_header_change_rejected(self):
        self.obj["exports"]["sessions"]["columns"]["start"]="新字段"
        with self.assertRaisesRegex(Blocked,"HEADER_CHANGED"):
            self.run_file()

    def test_dual_input_rejected(self):
        self.obj["sessions"]=[]
        with self.assertRaisesRegex(Blocked,"DUPLICATE_TABLE"):
            self.run_file()

    def test_unapproved_fields(self):
        self.obj["exports"]["handoffs"]["columns"]["extra_field"]="备注"
        with self.assertRaisesRegex(Blocked,"COLUMN_MAP"):
            self.run_file()

    def test_no_input_implicit(self):
        with self.assertRaisesRegex(Blocked,"EXPORT_ARGUMENT"):
            room_link.run(DEMO,self.root/"result",exports=self.root)

    def test_dual_clocks(self):
        x=self.obj["exports"]["observations"]
        p=self.root/"observations.csv"
        with p.open(encoding="utf-8-sig") as f:
            rows=list(csv.reader(f))
        i=rows[0].index(x["columns"]["c"])
        rows[1][i]="2032-04-30T20:59:59+08:00"
        with p.open("w",encoding="utf-8",newline="") as f:
            csv.writer(f).writerows(rows)
        x["sha256"]=sha256(p.read_bytes()).hexdigest()
        with self.assertRaisesRegex(Blocked,"CLOCK_ORDER"):
            self.run_file()
