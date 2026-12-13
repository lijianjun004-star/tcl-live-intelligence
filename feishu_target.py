"""Offline Feishu Sheets v2 contract rehearsal. No HTTP client or production mode."""
from __future__ import annotations
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from threading import RLock
import json
import re

IDENTITY = ("row_key", "shop", "room", "business_date", "shift", "role", "person_key")
FIELDS = ("planned_seconds", "actual_seconds", "on_air_seconds", "gmv", "followers", "spend")
HEADER = ("登记键", "店铺键", "房间键", "业务日", "班次键", "岗位", "人员键",
          "计划秒", "实交秒", "在播秒", "本班成交元", "本班增粉", "本班消耗元", "公式保留")
COL = dict(zip(FIELDS, "HIJKLM"))


def _identity(r):
    return tuple(r.get(k) for k in IDENTITY)


def _valid_identity(row):
    parts = _identity(row)
    if any(not isinstance(x, str) or not x for x in parts):
        return False
    _, shop, room, day, shift, role, person = parts
    if role not in ("主播", "助播") or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}", x)
                                    for x in (shop, room, shift, person)):
        return False
    try:
        if date.fromisoformat(day).isoformat() != day:
            return False
    except ValueError:
        return False
    raw = json.dumps(("douyin", *parts[1:]), ensure_ascii=False, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()[:24] == parts[0]


def demo_target(rows):
    """Explicit simulated approval and fixed slots. Never derive actual approvals from inputs."""
    if not rows or not all(_valid_identity(x) for x in rows):
        raise ValueError("DEMO_IDENTITIES_REQUIRED")
    if any(x.get("status") not in ("DEMO_REVIEW_ONLY", "DEMO_PENDING") or
           x.get("write_allowed") is not False for x in rows):
        raise ValueError("SIMULATION_ONLY")
    if len({(x["shop"],x["room"]) for x in rows}) != 1:
        raise ValueError("SINGLE_ROOM_ONLY")
    if len(rows) != len({x["row_key"] for x in rows}):
        raise ValueError("SLOT_COLLISION")
    return {"kind":"memory_test_copy", "book":"SIMBOOK", "tab":"SIMTAB",
            "source_book":"SIMSOURCE", "approval":"SIMULATED_ONLY",
            "columns":dict(COL), "slots":tuple(sorted(_identity(r) for r in rows))}


class MemorySheet:
    """In-memory test double with an independently provisioned header and reserved slots."""
    def __init__(self, target):
        # Reconstruct the only acceptable test target; caller cannot substitute a real one.
        demo = [dict(zip(IDENTITY, p), status="DEMO_PENDING", write_allowed=False)
                for p in target["slots"]]
        if target != demo_target(demo):
            raise ValueError("UNAPPROVED_TEST_SCHEMA")
        self._target = deepcopy(target)
        self._lock = RLock()
        self.cells = {chr(65+i)+"1": v for i,v in enumerate(HEADER)}
        self.slots = {slot[0]:i for i,slot in enumerate(target["slots"],2)}
        for i, slot in enumerate(target["slots"],2):
            self.cells.update({chr(65+j)+str(i): v for j,v in enumerate(slot)})
            self.cells["N"+str(i)] = f'=IFERROR(K{i}/M{i},"")'
        self.write_count = 0
        self.requests = []
        self._journal = {}
        self.fail_next = None  # test faults: before_put, after_put, bad_readback, bad_receipt

    def _get(self, address):
        scope = "SIMTAB!" + address
        path = "/open-apis/sheets/v2/spreadsheets/SIMBOOK/values/" + scope
        self.requests.append(("GET", path+"?valueRenderOption=Formula"))
        left, _, right = address.partition(":")
        last = right or left
        assert left[1:] == last[1:]
        values = [self.cells.get(chr(j)+left[1:]) for j in range(ord(left[0]),ord(last[0])+1)]
        return {"code":0, "data":{"spreadsheetToken":"SIMBOOK","revision":self.write_count,
                "valueRange":{"majorDimension":"ROWS","range":scope,"values":[values]}}}

    def _put(self, body):
        scope = body["valueRange"]["range"]
        value = body["valueRange"]["values"][0][0]
        if not re.fullmatch(r"SIMTAB![H-M][1-9][0-9]*", scope):
            raise ValueError("NON_TARGET_CELL")
        addr = scope.split("!")[1]
        if int(addr[1:]) not in self.slots.values() or self.cells.get(addr) is not None:
            raise ValueError("NOT_EMPTY_OR_NOT_RESERVED")
        self.requests.append(("PUT","/open-apis/sheets/v2/spreadsheets/SIMBOOK/values"))
        fault, self.fail_next = self.fail_next, None
        if fault == "before_put":
            raise TimeoutError
        self.cells[addr] = value
        self._journal[addr] = value
        self.write_count += 1
        if fault == "after_put":
            raise TimeoutError
        if fault == "bad_readback":
            self.cells[addr] = "MANUAL_CHANGE"
        return {"code":0, "data":{"spreadsheetToken":"SIMBOOK",
                "updatedRange":scope if fault!="bad_receipt" else "SIMTAB!A1",
                "updatedCells":1,"updatedRows":1,"updatedColumns":1}}


def _read(sheet, address):
    response = sheet._get(address)
    data = response["data"]
    source = data["valueRange"]
    if (response.get("code") != 0 or data["spreadsheetToken"]!="SIMBOOK" or
            source["range"]!="SIMTAB!"+address or source["majorDimension"]!="ROWS"
            or len(source["values"])!=1):
        raise ValueError("READ_SCOPE")
    return source["values"][0]


def _seconds(r, prefix):
    a, b = r.get(prefix+"_start"), r.get(prefix+"_end")
    if a is None and b is None:
        return None
    start, end = datetime.fromisoformat(a), datetime.fromisoformat(b)
    if not start.tzinfo or not end.tzinfo or end<=start or start.microsecond or end.microsecond:
        raise ValueError("TIME")
    return int((end-start).total_seconds())


def _candidate(r):
    if (not _valid_identity(r) or r.get("status") not in ("DEMO_REVIEW_ONLY","DEMO_PENDING")
            or r.get("write_allowed") is not False):
        raise ValueError("SCOPE")
    keys = FIELDS if r["role"]=="主播" else FIELDS[:2]
    if any(r.get(k) is not None for k in set(FIELDS)-set(keys)):
        raise ValueError("ROLE")
    values = {k:r.get(k) for k in keys}
    if _seconds(r,"planned") != values["planned_seconds"] or values["planned_seconds"] is None:
        raise ValueError("PLAN")
    actual, air = values["actual_seconds"], values.get("on_air_seconds")
    if _seconds(r,"actual")!=actual:
        raise ValueError("HANDOVER")
    if air is not None and (not actual or air>actual or not r.get("sessions")):
        raise ValueError("NO_AIR")
    for k,v in values.items():
        if v is None:
            continue
        if k in FIELDS[3:] and not air:
            raise ValueError("NO_BASIS")
        if k in ("gmv","spend"):
            if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?",str(v)):
                raise ValueError("MONEY")
            n = float(Decimal(str(v)))
            if Decimal(str(n)) != Decimal(str(v)):
                raise ValueError("LOSSY_MONEY")
            values[k]=n
        elif type(v) is not int or v<0:
            raise ValueError("INTEGER")
    warnings=r.get("warnings")
    if not isinstance(warnings,list) or (warnings and r["status"]=="DEMO_REVIEW_ONLY"):
        raise ValueError("UNREVIEWED")
    for warning in warnings:
        # Only a missing field may be skipped. Cross-person or session conflicts stop the row.
        name, _, reason = warning.partition(":")
        if name not in FIELDS[3:] or not reason or values.get(name) is not None:
            raise ValueError("UNRESOLVED")
    return values


def _apply(row, sheet, receipt):
    number = sheet.slots.get(row["row_key"])
    if number is None:
        return "BLOCKED"
    try:
        values = _candidate(row)
    except (ValueError, TypeError, InvalidOperation, AttributeError):
        return "BLOCKED"
    receipt["missing"]=[k for k,v in values.items() if v is None]
    before = _read(sheet, f"A{number}:N{number}")
    if tuple(before[:7]) != _identity(row) or len(before)!=len(HEADER):
        return "CONFLICT"
    pending=[]
    # Full preflight first. Never overwrite a formula, an unknown owner, or a correction.
    for j, k in enumerate(FIELDS, 7):
        addr=COL[k]+str(number)
        old=before[j]
        new=values.get(k)
        if old is None and addr not in sheet._journal:
            if new is not None:
                pending.append((addr,new))
        elif (addr not in sheet._journal or old is None or type(old) is not type(new)
              or old != sheet._journal[addr] or old != new):
            return "CONFLICT"
    for addr, value in pending:
        scope = "SIMTAB!"+addr
        result=sheet._put({"valueRange":{"range":scope,"values":[[value]]}})
        d=result["data"]
        if (result["code"]!=0 or d["updatedRange"]!=scope or d["spreadsheetToken"]!="SIMBOOK"
                or any(d[k]!=1 for k in ("updatedCells","updatedRows","updatedColumns"))):
            return "READBACK_FAILED"
        if _read(sheet, addr)!=[value]:
            return "READBACK_FAILED"
    after=_read(sheet,f"A{number}:N{number}")
    if tuple(after[:7])!=_identity(row) or after[7:13]!=[values.get(k) for k in FIELDS]:
        return "READBACK_FAILED"
    return "VERIFIED" if pending else "UNCHANGED"


def sync(rows, target, transport):
    """Rehearse a single batch. Only VERIFIED and UNCHANGED have successful mock readback."""
    rows=list(rows)
    result=[dict(row_key=x.get("row_key"),status="BLOCKED",simulated=True,
                 written=0,missing=[],remote_writes=0) for x in rows]
    if type(transport) is not MemorySheet or target!=transport._target:
        return result
    with transport._lock:
        if (not all(_valid_identity(r) for r in rows)
                or len({x["row_key"] for x in rows})!=len(rows)
                or any(r["row_key"] not in transport.slots for r in rows)
                or any(r.get("status") not in ("DEMO_REVIEW_ONLY","DEMO_PENDING")
                       or r.get("write_allowed") is not False for r in rows)
                or tuple(_read(transport,"A1:N1"))!=HEADER):
            return result
        for row, receipt in zip(rows,result):
            old_count=transport.write_count
            try:
                receipt["status"]=_apply(row,transport,receipt)
            except TimeoutError:
                receipt["status"]="RETRY"
            except (KeyError,IndexError,ValueError,TypeError):
                receipt["status"]="READBACK_FAILED"
            receipt["written"]=transport.write_count-old_count
            if receipt["status"] not in ("VERIFIED","UNCHANGED"):
                break
    return result
