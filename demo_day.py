"""Two updates to the same fake plan. Complete a local one-room rehearsal with no web access."""
import sys
import json
from copy import deepcopy
from pathlib import Path
import daily, sales_feed
import room_link

def scenario():
    root=Path(room_link.__file__).parent
    doc=json.loads((root/"examples/one-room.synthetic.json").read_text())
    doc['binding']['roster_label']='演练 A · 换班与重开'
    for k in doc["roster"]["values"][1:]:
        k[2]=doc["binding"]["roster_label"]
    feed=root/"examples/feed_demo"
    doc.update(sales_feed.load_drop(feed,doc['binding'],doc['as_of']))
    doc["roster"]["revision"]=2
    earlier=deepcopy(doc)
    earlier["roster"]["revision"]=1
    values=earlier["roster"]["values"]
    values[1][-1]=values[2][-2]="2032-04-30T21:45:00+08:00"
    values[4][3]="演示乙"
    earlier["handoffs"]=[]
    earlier["coverage"]=None
    earlier["channels"],earlier["sessions"],earlier["observations"]=[],[],[]
    earlier.pop("source_receipt")
    earlier["as_of"]="2032-04-30T19:00:00+08:00"
    return earlier,doc

def entry(d):
    return {"doc":d,"approved_binding":daily.digest(d["binding"])}

def second(d,mixed=True):
    other=deepcopy(d)
    b=other['binding']
    b['roster_label']='演练 B · 跨房撞班'
    b['room']='DEMO_R2'
    b['sheet']['sheet_id']=other['roster']['sheet_id']='demoOther'
    b['sheet']['range']=other['roster']['range']='A1:G2'
    other['roster']['values']=other['roster']['values'][:2]
    other['roster']['values'][1][2]=b['roster_label']
    other['handoffs']=other['handoffs'][:1]
    other['handoffs'][0]['room']=b['room']
    if not mixed:
        b['people'][0]['person_key']=other['handoffs'][0]['person_key']='P9'
    other["coverage"]=None
    other["sessions"],other["channels"],other["observations"]=[],[],[]
    other.pop("source_receipt",None)
    return other

def rehearsal():
    old,d=scenario()
    db=daily.ledger(":memory:")
    try:
        with db:
            daily.evaluate(db,[entry(old)],"synthetic")
            a=daily.evaluate(db,[entry(d)],"synthetic")
            multi=daily.evaluate(db,[entry(d),entry(second(d))],"synthetic")
            assert multi["rooms"][1]["rows"][0]["blocked"]
            assert multi["rooms"][0]["rows"][0]["gmv"] is None
            return a,multi
    finally:db.close()

if __name__=="__main__":
    from board import html,view
    if len(sys.argv)!=2:raise SystemExit("Pass a new output directory.")
    out=Path(sys.argv[1])
    out.mkdir(mode=0o700,exist_ok=False)
    a,multi=rehearsal()
    (out/"single.json").write_text(json.dumps(a,ensure_ascii=False,indent=2),encoding='utf-8')
    (out/"collision.json").write_text(json.dumps(multi,ensure_ascii=False,indent=2),encoding='utf-8')
    html(view(a)+view(multi)[1:],out/"演练看板.html")
    print("PASS | simulated only | no network or production writes")
