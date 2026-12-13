"""Explicit, hash-pinned private inputs. No guessed headers, time zones or source IDs."""
from __future__ import annotations
from csv import DictReader
from hashlib import sha256
from io import StringIO
from pathlib import Path

from roster_readonly import key,require

COMMON={"shop","account","room","source"}
TABLES={
    "handoffs":(COMMON|{"shift_id","role","person_key","business_date","precision","actual_start",
                          "actual_end","start_ref","end_ref"},{"exception_ref"}),
    "sessions":(COMMON|{"session","start","end","precision","open_ref","close_ref"},set()),
    "observations":(COMMON|{"session","metric","scope","unit","kind","s","c","d","precision",
                             "boundary_basis","value","evidence"},{"review"})
}

def load_csv(root,table,spec):
    """Each CSV has a fixed name. It must be an already authorized, minimized copy."""
    require(spec.get("read_approved") is True,"EXPORT_NOT_APPROVED")
    key(spec.get("approval_ref"),"EXPORT_APPROVAL_REQUIRED")
    path=Path(root)/(table+".csv")
    require(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=12*1024*1024,"EXPORT_UNAVAILABLE")
    raw=path.read_bytes()
    require(sha256(raw).hexdigest()==spec.get("sha256"),"EXPORT_CHANGED")
    cols,optional=TABLES[table]
    mapping=spec["columns"]
    require(cols<=set(mapping)<=cols|optional and len(set(mapping.values()))==len(mapping)
            and all(isinstance(x,str) and x.strip()==x and x for x in mapping.values()),"EXPORT_COLUMN_MAP")
    reader=DictReader(StringIO(raw.decode("utf-8-sig"),newline=""),strict=True)
    require(reader.fieldnames and set(reader.fieldnames)==set(mapping.values())
            and len(reader.fieldnames)==len(mapping),"EXPORT_HEADER_CHANGED")
    result=[]
    for row in reader:
        require(None not in row and None not in row.values(),"EXPORT_INCOMPLETE_ROW")
        if not any(x.strip() for x in row.values()):
            continue
        item={k:row[v].strip() or None for k,v in mapping.items()}
        if "review" in item:
            require(item["review"] in (None,"false","true"),"EXPORT_BOOLEAN_TYPE")
            item["review"]=item["review"]=="true"
        result.append(item)
    return result

def attach(doc,root):
    specs=doc.get("exports")
    require(isinstance(specs,dict) and specs and set(specs)<=set(TABLES),"EXPORT_SELECTION")
    for table,spec in specs.items():
        require(table not in doc,"DUPLICATE_TABLE_SOURCE")
        doc[table]=load_csv(root,table,spec)
    return doc
