import http.client,hashlib,json,unittest,tempfile,threading
from unittest.mock import patch,Mock
from pathlib import Path
import operator_bridge as op
from roster_readonly import Blocked

class Operator(unittest.TestCase):
    def setUp(self):
        self.doc=op.demo_day.scenario()[1]
        self.sheet=self.doc["binding"]["sheet"]
        self.book="SYNTHETIC_BOOK"
        self.sheet["book_sha256"]=hashlib.sha256(self.book.encode()).hexdigest()
    def test_no_demo_as_real(self):
        with self.assertRaises(Blocked):op.Pilot(op.HERE/"examples/day.synthetic.json",":memory:")
    def test_real_needs_binding(self):
        p=op.Pilot()
        for a in ("issues","read","delete","write"):
            with self.assertRaises(Blocked):p.call(a)
        self.assertEqual(p.call("demo")["mode"],"synthetic")
        with self.assertRaises(Blocked):p.call("issues")
    def test_official_range(self):
        sheet=self.sheet
        values=self.doc["roster"]["values"]
        replies=[{"sheet":sheet},{"spreadsheetToken":self.book,"valueRange":{
            "range":sheet["sheet_id"]+"!"+sheet["range"],"revision":1,"values":values}}]
        with patch.object(op,'lark_get',side_effect=replies) as get:
            got=op.lark_sheet(sheet,"cli",self.book)
            self.assertIs(values,got["values"])
            self.assertEqual(get.call_count,2)
            self.assertEqual(got['source'],'feishu_get')
    def test_wrong_file_and_tab(self):
        with patch.object(op,'lark_get',return_value={"sheet":{}}) as get:
            with self.assertRaises(Blocked):op.lark_sheet(self.sheet,"cli","INCORRECT")
            get.assert_not_called()
            with self.assertRaises(Blocked):op.lark_sheet(self.sheet,"cli",self.book)
            self.assertEqual(get.call_count,1)
    def test_cli_reject_bot(self):
        with patch.object(op.subprocess,'run',return_value=Mock(returncode=0,stdout=b'{"ok":true,"identity":"bot","data":{}}')) as run:
            with self.assertRaises(Blocked):op.lark_get('cli','/path')
            self.assertEqual(run.call_args.args[0][1:3],["api","GET"])
    def test_approved_offline_batch(self):
        d=self.doc
        b=d['binding']
        d.update(mode='historical',as_of='2020-04-30T19:00:00+08:00',
            sessions=[],channels=[],observations=[],coverage=None,handoffs=[])
        d.pop("source_receipt")
        for k in ("shop","account","room","room_ref","account_ref","roster_ref"):
            b[k]="X"+k
        for k in ("valid_from","valid_until"):b[k]=b[k].replace("2032","2020")
        d['roster']['book_sha256']=self.sheet["book_sha256"]
        for r in d["roster"]["values"]:
            r[:]=[s.replace("2032","2020") for s in r]
        with tempfile.TemporaryDirectory() as td, patch.object(op.room_link,"TARGET",hashlib.sha256(b["shop_label"].encode()).hexdigest()):
            root=Path(td); cfg=root/"cfg.json"; doc=root/"room.json"
            cfg.write_text(json.dumps(dict(version=1,mode="historical",write_allowed=False,
                rooms=[dict(input=doc.name,approved_binding=op.daily.digest(b))])))
            snapshot=d.pop("roster")
            snapshot.update(source="feishu_get")
            doc.write_text(json.dumps(d))
            reader=Mock(return_value=snapshot)
            p=op.Pilot(cfg,root/'state.db',reader)
            v=p.call("read")
            reader.assert_called_once()
            self.assertTrue(v['workflow']['read'])
            self.assertIsNone(v["summary"]["gmv"])
            self.assertIsNone(v["summary"]["actual_seconds"])
            self.assertNotIn("person_key",json.dumps(v))
            self.assertEqual(set(p.call("issues")["shifts"][0]),{"ordinal","review"})
            d["binding"]["account"]="X2";doc.write_text(json.dumps(d))
            with self.assertRaises(Blocked):p.call("read")
            with self.assertRaises(Blocked):p.call("issues")
            reader.assert_called_once()
    def test_private_interface(self):
        s=op.Local(op.Pilot())
        t=threading.Thread(target=s.serve_forever,daemon=True);t.start()
        self.addCleanup(s.server_close);self.addCleanup(s.shutdown)
        def call(path,method='POST',body=b'',**headers):
            h={'Origin':'http://'+s.authority,'X-Pilot':'read-only',**headers}
            c=http.client.HTTPConnection(s.authority,timeout=5)
            try:
                c.request(method,path,body,headers=h)
                r=c.getresponse()
                return r.status,r.read()
            finally:c.close()
        self.assertEqual(call('/',"GET")[0],200)
        self.assertEqual(call('/api/demo',Origin='https://other.invalid')[0],403)
        self.assertEqual(call('/api/demo',Host='other.invalid')[0],403)
        self.assertEqual(call('/api/demo',body=b'{}')[0],400)
        self.assertEqual(call('/api/demo')[0],200)
        self.assertEqual(call('/api/read')[0],409)
        self.assertEqual(call('/api/issues')[0],409)
        self.assertEqual(call('/api/write')[0],404)
        self.assertEqual(call('/api/demo?data=0')[0],404)
        self.assertEqual(call('/api/read',"GET")[0],404)
    def test_issue_codes_only(self):
        v=op.issues_only(op.demo())
        s=json.dumps(v)
        for k in ('room','cutoff','spend','gmv','followers','seconds','person','account','source'):
            self.assertNotIn(k,s)
    def test_offline(self):
        html=op.Pilot().page(True).decode()
        self.assertNotIn('__INITIAL__',html)
        self.assertNotIn('type="password"',html)
        self.assertIn('rel="noopener noreferrer"',html)
