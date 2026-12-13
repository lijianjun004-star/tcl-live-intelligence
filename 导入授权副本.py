#!/usr/bin/env python3
"""读取五份已经获授权且归一化的 CSV 副本；无网络或线上写回。"""
import argparse
import csv
import io
import hashlib
from pathlib import Path
from 经营核算 import InputError, calculate, parse_time, write_report

SCHEMA = {
 "rooms":("房间.csv","shop room label verified evidence","timeline_complete timeline_evidence"),
 "channels":("指标.csv","shop room metric source scope unit","fresh_seconds"),
 "sessions":("场次.csv","shop room session start end evidence",""),
 "shifts":("排班.csv","shop room shift_id person_key role business_date planned_start planned_end","actual_start actual_end start_evidence end_evidence"),
 "observations":("读数.csv","shop room session metric source scope unit value kind evidence","s c d precision boundary_basis review"),
}
BOOL = {"verified","timeline_complete","review"}

def import_csv(folder,mode):
    result={"schema_version":1,"mode":mode}
    fingerprint=hashlib.sha256()
    for key,(filename,required,optional) in SCHEMA.items():
        raw=(folder/filename).read_bytes()
        if len(raw)>12*1024*1024:raise InputError(f"{filename} 过大，请拆分房间或日期")
        fingerprint.update(filename.encode()+b"\0"+hashlib.sha256(raw).digest())
        rows=csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
        headers=rows.fieldnames or []
        if (len(set(headers))!=len(headers) or not set(required.split())<=set(headers)
                or not set(headers)<=set((required+" "+optional).split())):
            raise InputError(f"{filename} 表头不是随包模板的确切字段。请用明确字段对照，不猜列。")
        records=[]
        for i,row in enumerate(rows,2):
            if None in row or any(v is None for v in row.values()):
                raise InputError(f"{filename} 第 {i} 行的列数与表头不同")
            if not any(v.strip() for v in row.values()):continue
            canon={k:v.strip() or None for k,v in row.items()}
            for k in BOOL.intersection(canon):
                flag=(canon[k] or "").casefold()
                if flag not in ("","true","false","1","0"):
                    raise InputError(f"{filename} 第 {i} 行 {k} 须为 true、false 或空")
                canon[k]=flag in ("true","1")
            if canon.get("fresh_seconds"):
                try: canon["fresh_seconds"]=int(canon["fresh_seconds"])
                except ValueError as e: raise InputError(f"{filename} 第 {i} 行 fresh_seconds 应为正整数") from e
            records.append(canon)
        result[key]=records
    return result,fingerprint.hexdigest()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder",required=True,type=Path)
    p.add_argument("--as-of",required=True)
    p.add_argument("--out",required=True,type=Path)
    p.add_argument("--mode",choices=("synthetic","historical","authorized_observations"),default="historical")
    x=p.parse_args()
    try:
        payload,digest=import_csv(x.folder,x.mode)
        report=calculate(payload,parse_time(x.as_of))
        write_report(x.out,report,digest)
        print(f'{report["receipt"]} | {x.mode} | {len(report["draft"])} 项待审记录 | 不写回')
    except (OSError,UnicodeError,ValueError) as e:
        p.exit(2,f"未完成：{e}\n")
if __name__=="__main__":main()
