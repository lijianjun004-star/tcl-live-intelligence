#!/usr/bin/env python3
"""生成独立 XLSX 试表；不打开、修改或写回源工作表。"""
from pathlib import Path
import argparse
from dashboard_server import Store
from trial_xlsx import make_trial
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--file",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--shop")
    p.add_argument("--room")
    p.add_argument("--as-of")
    a=p.parse_args()
    if a.out.suffix.lower()!=".xlsx":p.error("输出文件后缀必须是 .xlsx")
    current=Store(a.file,a.as_of).poll()
    if not current["ok"] or not current["trial_available"]:p.exit(2,"没有可以生成试表的已核对输入\n")
    try:
        report={**current["report"],"revision":current["revision"]}
        b=make_trial(report,shop=a.shop,room=a.room)
        with a.out.open("xb") as f:f.write(b)
    except (OSError,ValueError):p.exit(2,"没有生成：输入不匹配或输出已存在\n")
    print(f"已生成本地试表：{a.out.name} · 版本 {current['revision']} · 未写飞书")
if __name__=="__main__":main()
