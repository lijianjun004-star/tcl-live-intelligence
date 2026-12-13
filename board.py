"""Build one private offline report from the last validated pass. No requests from the HTML."""
import json
from pathlib import Path
from decimal import Decimal

def view(data):
    out=[]
    for room in data["rooms"]:
        rows=room["rows"]
        times=room["sessions"]
        roster=room['roster']
        entries=[]
        for r in rows:
            item={k:r[k] for k in ("person_key","role","shift","business_date","planned_start","planned_end",
                  "planned_seconds","actual_seconds","on_air_seconds","sessions","gmv","followers","spend","blocked","plan_alerts")}
            item["status"]=next((v["status"] for v in room["receipts"] if v["row_key"]==r["row_key"]),"PENDING")
            entries.append(item)
        out.append(dict(name=room["label"],kind=data["mode"],asof=room["cutoff"],rows=entries,
            records=[dict(id=x["session"],start=x["start"],end=x.get("end")) for x in times],
            revision=roster["revision"],changes=roster["recent"],follow=room["follow_up"],
            cells=sum(x["written"] for x in room["receipts"]),
            again=sum(x["written"] for x in room["second_pass"]),
            missing=sum(len(x["missing"]) for x in room["receipts"])))
    return out

def html(sources,dest):
    base=Path(__file__).with_name("board.html.in").read_text(encoding="utf-8")
    value=json.dumps(sources,ensure_ascii=False,allow_nan=False,separators=(",",":"),default=str)
    value=value.replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
    dest.write_text(base.replace("__ROOM_PAYLOAD__",value),encoding="utf-8")

def render(data,dest):
    html(view(data),dest)
