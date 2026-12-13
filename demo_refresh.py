#!/usr/bin/env python3
"""主动切换本地模拟文件，演示界面自动刷新。禁止覆盖非演示文件。"""
import argparse
import io
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime, timedelta
HERE=Path(__file__).resolve().parent
MARK="TCL-P02-local-demo-refresh"
def make(p,name):
 d=json.loads((HERE/"examples"/"demo-input.json").read_text())
 d["as_of"]="2026-12-14T01:00:00+08:00"
 d["tool_marker"]=MARK
 d["demo_step"]=name
 if name=="B":
    for r in d["observations"]:
      if r["metric"]=="gmv" and r["shop"]=="演示店" and r["session"]=="NEW" and r["s"][11:16]=="23:00":
        r["value"]=200
        r["evidence"]="模拟二次读数-23点"
 if p.exists():
    previous=json.loads(p.read_text())
    if not isinstance(previous,dict) or previous.get("tool_marker")!=MARK or previous.get("mode")!="synthetic":
      raise SystemExit("拒绝：文件不是本程序创建的模拟副本。")
 p.parent.mkdir(parents=True,exist_ok=True)
 with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=p.parent,prefix=".demo-",delete=False) as f:
    f.write(json.dumps(d,ensure_ascii=False,indent=2)+"\n")
    temp=Path(f.name)
 try: os.replace(temp,p)
 finally: temp.unlink(missing_ok=True)
 print(f"本地模拟阶段 {name}，记录已保存，非真实经营数据。")
def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument("step",choices=["A","B"])
 p.add_argument("--file",type=Path,default=HERE/"examples"/"动态模拟.json")
 a=p.parse_args();make(a.file,a.step)
if __name__=="__main__":main()
