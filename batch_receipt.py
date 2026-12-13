"""Validate the fixed offline fixture and print counts, never business rows."""
import csv
import json
from pathlib import Path
import sys
from zipfile import ZipFile
from xml.etree import ElementTree as ET

work = Path(sys.argv[1])
with (work / "result/核算与证据.json").open() as f:
    r = json.load(f)
assert r["mode"] == "synthetic" and r["write_allowed"] is False
assert all(x["write_allowed"] is False for x in r["shift_times"] + r["draft"])
with (work / "result/排班与开播时长.csv").open(encoding="utf-8-sig", newline="") as f:
    rows = list(csv.DictReader(f))
x = next(x for x in rows if x["shop"] == "演示店" and x["shift"] == "A2")
assert (x["planned_seconds"], x["actual_seconds"], x["on_air_seconds"]) == ("7200", "7200", "6600")
assert len(rows) == 5
assert "排班与实际时长" in (work / "result/手机看板.html").read_text()
with ZipFile(work / "trial.xlsx") as z:
    assert z.testzip() is None
    tree = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
    book = ET.fromstring(z.read("xl/workbook.xml"))
    times = ET.fromstring(z.read("xl/worksheets/sheet4.xml"))
ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
assert [s.get("name") for s in book.findall(".//s:sheet", ns)] == ["自动填表","待核","依据","排班时长"]
records = [{cell.get("r")[0]: (cell.get("t"), "".join(cell.itertext())) for cell in item.findall("s:c", ns)}
           for item in times.findall(".//s:row", ns)[3:]]
assert len(records) == len(rows) == 5
for x, record in zip(rows, records):
    assert [record[k][1] for k in "ABCDEF"] == [x[k] for k in ("shop", "room", "business_date", "shift", "person_key", "role")]
    for column, field in zip("GHI", ("planned_seconds", "actual_seconds", "on_air_seconds")):
        assert record.get(column) == (("n", x[field]) if x[field] else None)
    if x["role"] == "助播":
        assert "I" not in record and record["O"][1] == "不适用"
assert not times.findall(".//s:f", ns)
cells = [e.find("s:v", ns).text for e in tree.findall(".//s:c[@t='n']", ns)]
assert len(cells) == 8 and "330.00" in cells and "0.00" in cells
assert sum(row["value"] is None for row in r["draft"]) == 2
print("FS-20261214-01-P03.1 | synthetic only | 5 shifts | 8 numeric trial cells | 2 pending | Feishu writes: 0")
