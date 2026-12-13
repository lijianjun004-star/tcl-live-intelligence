"""Single, pre-approved Feishu Sheets range. No browser, no mutation methods."""
from __future__ import annotations
from collections import defaultdict
from datetime import date,datetime,timedelta
from hashlib import sha256
from http.client import HTTPSConnection
from urllib.parse import quote
import os
import re
import unicodedata

import 经营核算 as core

ROLE={"主播":"host","助播":"assistant","场控":"assistant"}
NO_PERSON={"","停播","关播","休播","不开播","无","—","-","下播"}
ROLE_FIELDS=("shift_id","business_date","room","person","role","planned_start","planned_end")
LIMIT=10*1024*1024

class Blocked(ValueError):
    """Contains only a fixed reason code. Never include input text."""
def require(ok,code):
    if not ok:
        raise Blocked(code)

def key(value, reason="ID_INVALID"):
    require(isinstance(value,str) and re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}",value)
            and value.casefold() not in {"unknown","none","null","pending","tbd","todo","n.a.","unverified"},reason)
    return value

def stamp(value):
    require(isinstance(value,str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:\d\d)",value),
            "ISO_TIMESTAMP_REQUIRED")
    return core.parse_time(value)

def column(n):
    s=""
    while n:
        n,r=divmod(n-1,26)
        s=chr(r+65)+s
    return s

def bounds(area):
    m=re.fullmatch(r"A([1-9]\d{0,5}):([A-Z]{1,3})([1-9]\d{0,5})",area or "")
    require(m,"BOUNDED_A1_REQUIRED")
    first,letters,end=m.groups()
    n=0
    for c in letters:
        n=n*26+ord(c)-64
    height=int(end)-int(first)+1
    require(2<=height<=2500 and 2<=n<=100 and n*height<=50000,"RANGE_SIZE")
    return int(first),height,n

def validate_sheet(spec):
    require(spec.get("purpose")=="roster" and spec.get("read_approved") is True,"NO_APPROVED_ROSTER")
    key(spec.get("approval_ref"),"NO_READ_REFERENCE")
    require(re.fullmatch(r"[a-f0-9]{64}",spec.get("book_sha256","")),"BOOK_NOT_PINNED")
    require(re.fullmatch(r"[A-Za-z0-9_-]{1,64}",spec.get("sheet_id","")),"TAB_NOT_PINNED")
    require(isinstance(spec.get("title"),str) and spec["title"].strip(),"TITLE_NOT_PINNED")
    require(spec.get("layout") in ("rows","grid_07"),"LAYOUT_UNKNOWN")
    return bounds(spec.get("range"))

def _get_json(path,token):
    conn=HTTPSConnection("open.feishu.cn",timeout=15)
    try:
        conn.request("GET",path,headers={"Authorization":"Bearer "+token,"Accept":"application/json"})
        res=conn.getresponse()
        require(res.status==200,"FEISHU_HTTP_DENIED")
        body=res.read(LIMIT+1)
        require(len(body)<=LIMIT,"FEISHU_RESPONSE_LIMIT")
        obj=core.strict_json(body.decode("utf-8"))
        require(obj.get("code")==0 and isinstance(obj.get("data"),dict),"FEISHU_API_DENIED")
        return obj["data"]
    finally:
        conn.close()

def fetch_sheet(spec):
    """Only called from an explicit --feishu-read invocation. Never store the bearer or book token."""
    validate_sheet(spec)
    book=os.environ.get("FS_ROSTER_BOOK","")
    token=os.environ.get("FS_ROSTER_USER_ACCESS_TOKEN","")
    require(re.fullmatch("[A-Za-z0-9_-]{8,128}",book) and
            sha256(book.encode()).hexdigest()==spec["book_sha256"],"BOOK_ID_MISMATCH")
    require(token and not any(c.isspace() for c in token),"NO_ROSTER_AUTHORIZATION")
    tab=spec["sheet_id"]
    sheet=_get_json(f"/open-apis/sheets/v3/spreadsheets/{book}/sheets/{tab}",token)["sheet"]
    require(sheet.get("sheet_id")==tab and sheet.get("title")==spec["title"]
            and not sheet.get("hidden"),"UNEXPECTED_SHEET")
    cell_range=tab+"!"+spec["range"]
    url=(f"/open-apis/sheets/v2/spreadsheets/{book}/values/"+quote(cell_range,safe="!:")
         +"?valueRenderOption=FormattedValue&dateTimeRenderOption=FormattedString")
    data=_get_json(url,token)
    v=data["valueRange"]
    require(data.get("spreadsheetToken")==book and v.get("range")==cell_range
            and v.get("majorDimension","ROWS")=="ROWS","UNEXPECTED_REPLY_RANGE")
    revision=v.get("revision",data.get("revision"))
    require(data.get("revision",revision)==revision,"SHEET_REVISION_DRIFT")
    return {**{k:spec[k] for k in ("book_sha256","sheet_id","title","range")},
            "values":v["values"],"revision":revision,"source":"feishu_get"}

def normalize(value):
    require(isinstance(value,str),"UNSUPPORTED_CELL_TYPE")
    return unicodedata.normalize("NFKC",value).strip()

def alias_index(binding):
    index={}
    for person in core.items(binding,"people"):
        key(person.get("identity_ref"),"UNCONFIRMED_PERSON")
        name=normalize(person["alias"])
        ident=key(person["person_key"])
        require(name and name not in NO_PERSON and name not in index,"ALIAS_COLLISION")
        require("/" not in name and all(c not in name for c in "\n,、;"),"INVALID_ALIAS")
        index[name]=ident
    return index

def validate_span(binding,begin,end,day):
    require(stamp(binding["valid_from"])<=begin<end<=stamp(binding["valid_until"]),"BINDING_OUT_OF_DATE")
    require(begin.date() in (day,day+timedelta(days=1)) and end-begin<=timedelta(days=1),"PLAN_DATE_MISMATCH")

def read_rows(values, binding, first):
    names=alias_index(binding)
    fields=binding["sheet"]["columns"]
    require(set(fields)==set(ROLE_FIELDS) and len(set(fields.values()))==len(fields),"COLUMN_SPEC")
    header=values[0]
    require(len(header)==len(set(header)) and set(header)==set(fields.values()),"UNVERIFIED_HEADER")
    for number,line in enumerate(values[1:],first+1):
        if not any(line):
            continue
        row={f:line[header.index(h)] for f,h in fields.items()}
        require(row["room"]==binding["roster_label"],"OTHER_ROOM_IN_RANGE")
        who=names.get(normalize(row["person"]))
        require(who is not None and row["role"] in ROLE,"UNKNOWN_ALIAS_OR_ROLE")
        day=date.fromisoformat(row["business_date"])
        a,b=stamp(row["planned_start"]),stamp(row["planned_end"])
        validate_span(binding,a,b,day)
        yield {"shift_id":key(row["shift_id"]),"person_key":who,"role":ROLE[row["role"]],
               "business_date":day.isoformat(),"planned_start":core.fmt(a),"planned_end":core.fmt(b),
               "raw_role":row["role"],"cells":[str(number)]}

def read_grid(values,binding,first):
    """One room block. No unverified fill-down of people or cross-day concatenation."""
    sheet=binding["sheet"]
    key(sheet.get("month_ref"),"NO_YEAR_EVIDENCE")
    month=datetime.strptime(sheet["month"],"%Y-%m").date()
    require(len(values)==28 and len(values[0])%2==1 and values[0][0]==binding["roster_label"]
            and all(name in ("",binding["roster_label"]) for name in values[0])
            and [r[0] for r in values[1:4]]==["日期","星期","人员"],"GRID_MISMATCH")
    people=alias_index(binding)
    approved_groups={}
    for pair in sheet.get("shared_assistant_cells",[]):
        cell=key(pair.get("cell"))
        key(pair.get("ref"),"NO_SHARED_CELL_PROOF")
        require(cell not in approved_groups,"DUPLICATE_CELL_PROOF")
        approved_groups[cell]=pair["person_keys"]
    for h,r in enumerate(values[4:]):
        label=re.sub(r"\s+","",normalize(r[0]))
        label=re.sub("[至~–—]","-",label)
        require(label==f"{(7+h)%24:02}:00-{(8+h)%24:02}:00","HOUR_ROW_CHANGED")
    groups=defaultdict(list)
    for col in range(1,len(values[0]),2):
        day=month+timedelta(days=(col-1)//2)
        require(day.month==month.month,"MONTH_OVERFLOW")
        cols=(col,col+1)
        for j in cols:
            label=values[1][j]
            wd=values[2][j]
            # A merged day pair may have an empty second date/weekday only with proof of that merge.
            if j==col+1 and (not label or not wd):
                key(sheet.get("paired_header_ref"),"UNVERIFIED_MERGED_HEADER")
                label=label or values[1][col]
                wd=wd or values[2][col]
            require(label in (f"{day.month}月{day.day}日",day.isoformat())
                    and wd=="星期"+"一二三四五六日"[day.weekday()],"UNVERIFIED_DATE")
        require({ROLE.get(values[3][j]) for j in cols}=={"host","assistant"},"ROLE_PAIR_CHANGED")
        for j in cols:
            raw=values[3][j]
            role=ROLE[raw]
            for h,r in enumerate(values[4:]):
                txt=normalize(r[j])
                if txt in NO_PERSON:
                    continue
                ref=column(j+1)+str(first+4+h)
                aliases=[normalize(s) for s in txt.split("/")]
                ids=[people.get(a) for a in aliases]
                require(all(ids) and len(ids)==len(set(ids)),"UNKNOWN_GRID_PERSON")
                if len(ids)>1:
                    require(role=="assistant" and approved_groups.get(ref)==ids,"AMBIGUOUS_SHARED_CELL")
                for pid in ids:
                    groups[day,pid,role,raw].append((h,ref))
    for (day,who,role,raw),pieces in sorted(groups.items()):
        blocks=[]
        for h,ref in pieces:
            if not blocks or h!=blocks[-1][-1][0]+1:
                blocks.append([])
            blocks[-1].append((h,ref))
        for block in blocks:
            start=datetime.combine(day,datetime.min.time(),tzinfo=core.BJ)+timedelta(hours=7+block[0][0])
            end=start+timedelta(hours=len(block))
            validate_span(binding,start,end,day)
            identifier=core.key_id("grid",sheet["book_sha256"],sheet["sheet_id"],binding["room"],
                                   day.isoformat(),who,role,block[0][1])
            yield {"shift_id":identifier,"person_key":who,"role":role,"raw_role":raw,
                   "business_date":day.isoformat(),"planned_start":core.fmt(start),"planned_end":core.fmt(end),
                   "cells":[c for _,c in block]}

def parse_roster(binding,snapshot):
    spec=binding["sheet"]
    first,rows,cols=validate_sheet(spec)
    require(all(snapshot.get(k)==spec[k] for k in ("book_sha256","sheet_id","title","range")),"ROSTER_SCOPE_MISMATCH")
    rev=snapshot.get("revision")
    require(type(rev) is int and rev>=0,"NO_SHEET_REVISION")
    require(snapshot.get("source") in ("feishu_get","authorized_copy"),"NO_SOURCE_PROVENANCE")
    if snapshot["source"]=="authorized_copy":
        key(snapshot.get("read_ref"),"NO_COPY_PROOF")
    values=snapshot["values"]
    require(isinstance(values,list) and len(values)==rows and all(isinstance(row,list) and len(row)==cols
            for row in values),"INCOMPLETE_RANGE")
    values=[["" if cell is None else normalize(cell) for cell in r] for r in values]
    parse=read_grid if spec["layout"]=="grid_07" else read_rows
    shifts=list(parse(values,binding,first))
    require(len({r["shift_id"] for r in shifts})==len(shifts),"DUPLICATE_PLAN")
    seen=set()
    for row in shifts:
        signature=tuple(row[k] for k in ("person_key","role","planned_start","planned_end"))
        require(signature not in seen,"DUPLICATE_PLAN_INTERVAL")
        seen.add(signature)
    return shifts
