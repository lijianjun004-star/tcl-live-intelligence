"""FS-20261214-01: 仅从核算报告新建本地试表。无源表路径、写回或网络接口。"""
import io
import json
import re
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

_MODES = {"synthetic": ("演示", "DEMO_CALCULATED"), "historical": ("历史副本", "HUMAN_REVIEW"),
          "authorized_observations": ("授权观测副本", "HUMAN_REVIEW")}
_METRICS = {"gmv": ("成交额", "元"), "spend": ("投放消耗", "元"), "followers": ("新增粉丝", "人")}
_REASON = {
    "MISSING_EXACT_SNAPSHOT": "缺少准确时点快照", "HOST_OVERLAP": "主播时段重叠",
    "ROOM_IDENTITY_NOT_VERIFIED": "直播间身份未确认", "SESSION_OVERLAP": "场次重叠",
    "ACTUAL_SHIFT_BOUNDARY_NOT_CONFIRMED": "实际交接未确认", "NO_SESSION_OVERLAP": "时段内未匹配场次",
    "SESSION_COVERAGE_UNVERIFIED": "断播区间未确认", "PERSON_ASSIGNMENT_OVERLAP": "人员岗位时段冲突",
    "SESSION_NOT_CLOSED_IN_EVIDENCE": "尚无场次结束证据"}
_NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_PKG = 'http://schemas.openxmlformats.org/package/2006/relationships'


def _txt(value):
    return str(value) if type(value) in (int, str, float) else ""


def _xml(value):
    # Inline strings never become executable formulas; quote literal OOXML escapes.
    s = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', '�', _txt(value))
    s = re.sub(r'_(?=[xX][\da-fA-F]{4}_)', '_x005F_', s)
    return escape(s if len(s) < 16000 else s[:15998] + "…")


def _num(value, unit):
    # JSON money may be a decimal string. Reject signs/exponents, excess precision and booleans.
    v = _txt(value)
    if not re.fullmatch(r'[0-9]{1,15}' + (r'(?:\.[0-9]{1,2})?' if unit == '元' else ''), v):
        return None
    if len(v.replace(".", "").lstrip("0")) > 15:
        return None
    return Decimal(v)


def _evaluate(r, mode, collision, readonly):
    why = []
    key, metric = _txt(r.get("row_key")), _txt(r.get("metric"))
    if not key.strip(): why.append("缺少行标识")
    if collision: why.append("同一行标识对应多份不同记录")
    if not readonly or r.get("write_allowed", False) is not False: why.append("报告非只读")
    if not all(isinstance(r.get(k),str) and r[k].strip() for k in ("shop","room")):
        why.append("店铺或直播间缺失")
    if mode not in _MODES or _MODES[mode][1] != r.get("status"):
        why.append("暂未完成核算" if r.get("status") == "PENDING" else "核算状态与模式不符")
    warnings = r.get("warnings")
    if not isinstance(warnings,list): why.append("缺少告警核验")
    elif warnings:
        why.extend(_REASON.get(_txt(w), _txt(w) or "异常告警") for w in warnings)
    unit = _METRICS.get(metric, (None,None))[1]
    if not unit or unit != r.get("unit"): why.append("指标与单位不符")
    n = _num(r.get("value"),unit)
    if n is None: why.append("数值缺失或无效")
    def proved(v):
        return isinstance(v,str) and bool(v.strip())
    def refs(v):
        return isinstance(v,list) and bool(v) and all(proved(item) for item in v)
    if not all(proved(r.get(k)) for k in ("actual_start","actual_end","start_evidence","end_evidence")):
        why.append("缺少实际交接时间或交接依据")
    segs = r.get("segments")
    if not isinstance(segs,list) or not segs or any(
            not isinstance(s,dict) or s.get("warnings") != [] or
            not refs(s.get("start_refs")) or not refs(s.get("end_refs")) for s in segs):
        why.append("分段证据不全或有告警")
    else:
        parts = [_num(s.get("value"),unit) for s in segs]
        if None in parts or sum(parts) != n:
            why.append("分段合计与班次不符")
    return (None if why else n), "；".join(dict.fromkeys(why))


def _styles():
    fonts = [(11,'263747',False),(13,'FFFFFF',True),(10,'27536B',False),(11,'FFFFFF',True),
             (11,'0C6759',True),(11,'9C4A10',True)]
    colors = ['14344D','E9F1F5','146A67','E6F6EE','FFF2D9']
    f = ''.join(f'<font>{"<b/>" if bold else ""}<sz val="{sz}"/><color rgb="FF{color}"/><name val="Microsoft YaHei"/></font>' for sz,color,bold in fonts)
    c = ''.join(f'<fill><patternFill patternType="solid"><fgColor rgb="FF{color}"/><bgColor indexed="64"/></patternFill></fill>' for color in colors)
    types = [(0,0,0),(1,2,0),(2,3,0),(3,4,0),(4,5,4),(4,5,3),(5,6,0),(4,5,0)]
    x = ''.join(f'<xf numFmtId="{fmt}" fontId="{font}" fillId="{fill}" borderId="0" xfId="0" applyNumberFormat="1" applyFill="1" applyFont="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>' for font,fill,fmt in types)
    return (f'<styleSheet xmlns="{_NS}"><fonts count="6">{f}</fonts><fills count="7">'
            '<fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
            f'{c}</fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="8">{x}</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def _sheet(widths, rows):
    end = chr(64+len(widths))
    cols = ''.join(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>' for i,width in enumerate(widths,1))
    out = [f'<worksheet xmlns="{_NS}"><sheetViews><sheetView workbookViewId="0" showGridLines="1"><pane ySplit="3" topLeftCell="A4" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>{cols}</cols><sheetData>']
    for j,row in enumerate(rows,1):
        out.append(f'<row r="{j}" ht="{32 if j <= 3 else 44}" customHeight="1">')
        for i,v in enumerate(row):
            addr = f'{chr(65+i)}{j}'
            if isinstance(v,Decimal):
                out.append(f'<c r="{addr}" t="n" s="{4 if row[i+1]=="元" else 5}"><v>{v:f}</v></c>')
            elif v is not None:
                style = j if j <= 3 else 6 if v=="待核" else 7 if v in ("试填·待审","演示试填") else 0
                out.append(f'<c r="{addr}" t="inlineStr" s="{style}"><is><t xml:space="preserve">{_xml(v)}</t></is></c>')
        out.append('</row>')
    out.append(f'</sheetData><autoFilter ref="A3:{end}{len(rows)}"/><mergeCells count="2"><mergeCell ref="A1:{end}1"/><mergeCell ref="A2:{end}2"/></mergeCells></worksheet>')
    return ''.join(out)


def _pack(sheets):
    buf = io.BytesIO()
    with ZipFile(buf,"w") as z:
        def put(path, xml):
            z.writestr(ZipInfo(path), ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'+xml).encode(),compress_type=ZIP_DEFLATED)
        put('_rels/.rels',f'<Relationships xmlns="{_PKG}"><Relationship Id="rId1" Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        listing,links,types = [],[],[]
        for i,(title,xml) in enumerate(sheets,1):
            path = f'worksheets/sheet{i}.xml'
            listing.append(f'<sheet name="{title}" sheetId="{i}" r:id="rId{i}"/>')
            links.append(f'<Relationship Id="rId{i}" Type="{_REL}/worksheet" Target="{path}"/>')
            types.append((path,"worksheet"))
            put("xl/"+path,xml)
        put("xl/workbook.xml",f'<workbook xmlns="{_NS}" xmlns:r="{_REL}"><sheets>{"".join(listing)}</sheets></workbook>')
        put("xl/styles.xml",_styles())
        put('xl/_rels/workbook.xml.rels',f'<Relationships xmlns="{_PKG}">{"".join(links)}<Relationship Id="s" Type="{_REL}/styles" Target="styles.xml"/></Relationships>')
        overrides = ''.join(f'<Override PartName="/xl/{file}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.{kind}+xml"/>' for file,kind in types+[("workbook.xml","sheet.main"),("styles.xml","styles")])
        put("[Content_Types].xml",f'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>{overrides}</Types>')
    return buf.getvalue()


def _instant(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
        return dt if dt.utcoffset() is not None and dt.microsecond == 0 else None
    except (ValueError, OverflowError):
        return None


def _duration(r, kind, cutoff=None):
    a, b = (_instant(r.get(kind + suffix)) for suffix in ("_start", "_end"))
    sec = r.get(kind + "_seconds")
    if type(sec) is not int or sec <= 0 or not a or not b or (b-a).total_seconds() != sec:
        return None
    if kind == "actual" and (cutoff is None or b > cutoff):
        return None
    return Decimal(sec)


def _shift_rows(report, mode, selection):
    source = report.get("shift_times", [])
    if not isinstance(source, list):
        raise ValueError("排班时长记录类型错误")
    groups = defaultdict(dict)
    for r in source:
        if not isinstance(r, dict):
            raise ValueError("排班时长行类型错误")
        if selection is not None and (r.get("shop"), r.get("room")) != selection:
            continue
        key = tuple(_txt(r.get(k)) for k in ("shop", "room", "business_date", "shift"))
        groups[key][json.dumps(r, sort_keys=True, ensure_ascii=False, separators=(',', ':'))] = r
    result = []
    cutoff = _instant(report.get("asof"))
    for key, variants in groups.items():
        for r in variants.values():
            role = _txt(r.get("role"))
            reasons = []
            if len(variants) > 1:
                reasons.append("同一班次存在冲突记录")
            if mode not in _MODES or report.get("write_allowed") is not False or r.get("write_allowed") is not False:
                reasons.append("只读模式未确认")
            if role not in ("主播", "助播") or not all(
                    isinstance(r.get(k), str) and r[k].strip() for k in ("shop","room","business_date","shift","person_key")):
                reasons.append("人员、岗位或班次信息不完整")
            planned = None if reasons else _duration(r, "planned")
            if planned is None:
                reasons.append("排班时间待核")
            def warn(field):
                flags = r.get(field)
                if not isinstance(flags, list):
                    return ["缺少告警核验"]
                return [_REASON.get(_txt(w), "待核异常") for w in flags]
            reasons += warn("work_warnings")
            actual = None if reasons else _duration(r, "actual", cutoff)
            if actual is None and not reasons:
                reasons.append("实际交接时间待核")
            air = None
            if role == "主播":
                reasons += warn("air_warnings")
                n = r.get("on_air_seconds")
                if (not reasons and r.get("on_air_status") == "EVIDENCE_AVAILABLE"
                        and type(n) is int and 0 < n <= actual):
                    air = Decimal(n)
                elif not reasons:
                    reasons.append("在播时段待核")
            state = "不适用" if role == "助播" else "有依据" if air is not None else "待核"
            result.append([*key, _txt(r.get("person_key")), role, planned, actual, air,
                           _txt(r.get("planned_start")), _txt(r.get("planned_end")),
                           _txt(r.get("actual_start")) if actual is not None else None,
                           _txt(r.get("actual_end")) if actual is not None else None,
                           "有依据" if actual is not None else "待核", state, "；".join(dict.fromkeys(reasons))])
    return result


def make_trial(report, *, shop=None, room=None) -> bytes:
    """Return a new in-memory workbook. Either specify both exact IDs or neither."""
    filtered = shop is not None or room is not None
    if filtered and not all(isinstance(x,str) and x.strip() for x in (shop,room)):
        raise ValueError("请同时指定店铺和直播间")
    if not isinstance(report,dict) or not isinstance(report.get("draft"),list):
        raise ValueError("核算报告缺少试填记录")
    mode = _txt(report.get("mode"))
    seen, unique = defaultdict(set), []
    for r in report["draft"]:
        if not isinstance(r,dict): raise ValueError("试填记录类型错误")
        k = _txt(r.get("row_key"))
        sig = json.dumps(r,sort_keys=True,ensure_ascii=False,separators=(',',':'))
        if k and sig in seen[k]: continue
        seen[k].add(sig)
        if not filtered or (shop,room)==(r.get("shop"),r.get("room")):
            unique.append((k,r))
    time_rows = _shift_rows(report, mode, (shop, room) if filtered else None)
    if filtered and not unique and not time_rows and not any(isinstance(c,dict) and (shop,room)==(c.get("shop"),c.get("room")) for c in report.get("current",[])):
        raise ValueError("未找到该店铺与直播间的组合")
    trial,review,proof = [],[],[]
    for i,(k,r) in enumerate(unique,4):
        def t(key): return _txt(r.get(key))
        value,why = _evaluate(r,mode, bool(k) and len(seen[k])>1,report.get("write_allowed",False) is False)
        label = _METRICS.get(t('metric'), (t('metric') or "未知",))[0]
        base = [str(i),t('shop'),t('room'),t('business_date'),t('shift'),t('host_key'),label]
        state = "待核" if why else ("演示试填" if mode=="synthetic" else "试填·待审")
        trial.append(base+[value,t("unit"),state,t("actual_start"),t("actual_end"),t("scope"),k])
        if why: review.append(base+[why,t("status"),k])
        segs = r.get("segments")
        for seg in (segs if isinstance(segs,list) and segs else [{}]):
            if not isinstance(seg,dict): seg={}
            def refs(which):
                items=seg.get(which)
                return " / ".join(map(_txt,items)) if isinstance(items,list) else ""
            proof.append([str(i),label,t('source'),t('scope'),_txt(seg.get('session')),_txt(seg.get('start')),
                          _txt(seg.get('end')),refs('start_refs'),refs('end_refs'),t('start_evidence'),t('end_evidence'),k])
    banner = f'新生成的本地试表  /  {_MODES.get(mode,("模式未核实",))[0]}  ·  不是飞书源表；不写回'
    meta = f'截至 {_txt(report.get("asof")) or "时间待核"}   ·   版本 {_txt(report.get("revision")) or "未标注"}   ·   试填 {len(trial)-len(review)} 条   ·   待核 {len(review)} 条'
    baseh = ["试表行","店铺","直播间","营业日","班次","主播标识","经营指标"]
    basew = [10,22,17,15,11,17,16]
    def tab(title,hint,widths,header,rows):
        return title,_sheet(widths,[[banner],[meta+"   ｜   "+hint],header]+rows)
    sheets = [
        tab("自动填表","仅供复核，空白不代表 0",basew+[17,9,15,28,28,26,32],baseh+["本班试填值","单位","状态","实际开始","实际结束","统计口径","行标识"],trial),
        tab("待核","按试表行定位，未计入部分金额",basew+[48,23,32],baseh+["留空原因","原状态","行标识"],review),
        tab("依据","同班跨场分行，数值仅见试表",[10,16,24,24,18,28,28,34,34,28,28,32],
            ["试表行","经营指标","来源","统计口径","场次","分段开始","分段结束","起点依据","终点依据","接班依据","交班依据","行标识"],proof)]
    if time_rows:
        sheets.append(("排班时长", _sheet(
            [22,17,15,12,17,10,15,15,15,28,28,28,28,13,13,40],
            [[banner], [f'截至 {_txt(report.get("asof")) or "时间待核"}  ·  版本 {_txt(report.get("revision")) or "未标注"}  ｜  时长单位为秒；待核留空；助播不计主播在播时长'],
             ["店铺","直播间","营业日","班次","人员标识","岗位","排班（秒）","实交（秒）","在播（秒）",
              "排班开始","排班结束","实际开始","实际结束","实交状态","在播状态","留空原因"]] + time_rows)))
    return _pack(sheets)
