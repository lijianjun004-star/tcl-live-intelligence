"""Independent cross-check for the final interval gate. Intervals are half open."""
from datetime import datetime
from collections import defaultdict

def check(rows):
    errors=defaultdict(set)
    keys=set()
    by_shop=defaultdict(list)
    for r in rows:
        k=r['row_key']
        if not k or not k.strip() or k in keys:
            raise ValueError("ROW_KEY")
        keys.add(k)
        if r.get("gmv") is not None:
            if r["role"]=="assistant":errors[k].add("ASSISTANT_CREDIT")
            if not r["sessions"]:errors[k].add("NO_SESSION")
        if not r.get("actual_start") or not r.get("actual_end"):
            errors[k].add("MISSING_HANDOVER")
            continue
        try:
            a,b=(datetime.fromisoformat(r["actual_"+t]) for t in ("start","end"))
            if not a.tzinfo or not b.tzinfo or a>=b:raise ValueError
        except (ValueError,TypeError):
            errors[k].add("BAD_TIME")
            continue
        by_shop[r["shop"]].append((a,b,k,r))
    for group in by_shop.values():
        active=[]
        for a,b,k,r in sorted(group):
            active=[v for v in active if v[0]>a]
            for _,ref,x in active:
                if x["person_key"]==r["person_key"]:
                    errors[k].add("PERSON_OVERLAP")
                    errors[ref].add("PERSON_OVERLAP")
                if x["room"]==r["room"] and x["role"]==r["role"]=="host":
                    errors[k].add("HOST_OVERLAP")
                    errors[ref].add("HOST_OVERLAP")
            active.append((b,k,r))
    return {k:sorted(v) for k,v in errors.items()}
