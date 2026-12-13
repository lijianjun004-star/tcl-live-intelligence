import copy
from datetime import timedelta
from 经营核算 import parse_time, fmt

def fixture(mode="synthetic"):
    a="2026-12-13T";b="2026-12-14T"
    def h(x):return (b if x in ("00:00","00:40","01:00") else a)+x+":00+08:00"
    rooms=[
        {"shop":"演示店","room":"A","label":"演示：家电店 A 房","verified":True,"evidence":"模拟房间核验-A",
         "timeline_complete":True,"timeline_evidence":"模拟确认22:30至22:40停播"},
        {"shop":"另一个演示店","room":"A","label":"演示：同名房号，另一个店","verified":True,"evidence":"模拟房间核验-B"}]
    defs=[("gmv","虚构罗盘导出","同场累计成交","元"),("followers","虚构罗盘导出","同场累计新增粉丝","人"),
          ("spend","虚构千川手工记录","同帐号同场累计","元")]
    r=lambda i:{k:rooms[i][k] for k in ("shop","room")}
    ch=lambda c,i=0:dict(zip(("metric","source","scope","unit"),defs[c]),**r(i),fresh_seconds=60)
    sessions=[
      {**r(0),"session":"OLD","start":h("20:00"),"end":h("22:30"),"evidence":"模拟开关播-01"},
      {**r(0),"session":"NEW","start":h("22:40"),"end":h("00:40"),"evidence":"模拟开关播-02"},
      {**r(1),"session":"NEW","start":h("22:40"),"end":h("00:40"),"evidence":"模拟开关播-03"}]
    def shift(key,u,t0,t1,role="host",room=0):
        return {**r(room),"shift_id":key,"person_key":u,"role":role,"business_date":"2026-12-13",
                "planned_start":h(t0),"planned_end":h(t1),"actual_start":h(t0),"actual_end":h(t1),
                "start_evidence":"模拟交接："+t0,"end_evidence":"模拟交接："+t1}
    sh=[shift("A1","主播甲","20:00","21:00"),shift("A2","主播乙","21:00","23:00"),
        shift("A3","主播丙","23:00","00:40"),shift("助1","助播甲","23:30","00:40","assistant"),
        shift("A3","主播丙","22:40","00:40",room=1)]
    # 注：演示里的 22:30-22:40 是有证据的停播空档，不等于无来源数据。
    grid=[("OLD","20:00",0,0,0),("OLD","21:00",500,10,0),("OLD","22:00",550,12,35),
          ("OLD","22:30",650,15,40),("NEW","22:40",0,0,0),("NEW","23:00",180,3,None),
          ("NEW","00:00",310,5,33),("NEW","00:40",420,7,50)]
    obs=[]
    for sid,at,*metric in grid:
        for ci,v in enumerate(metric):
            t=parse_time(h(at))
            obs.append({**{k:v for k,v in ch(ci).items() if k!="fresh_seconds"},"session":sid,"s":fmt(t),
                "c":fmt(t+timedelta(seconds=4)),"d":fmt(t+timedelta(seconds=7)),"value":v,
                "precision":"minute","boundary_basis":"instant","kind":"historical","evidence":f"模拟-{sid}-{at}-{ci}"})
    for at,value in (("22:40",90),("00:40",123)):
        t=parse_time(h(at))
        obs.append({**{k:v for k,v in ch(0,1).items() if k!="fresh_seconds"},"session":"NEW","s":fmt(t),
                    "c":fmt(t+timedelta(seconds=4)),"d":fmt(t+timedelta(seconds=7)),"value":value,
                    "precision":"minute","boundary_basis":"instant","kind":"historical","evidence":"异店模拟-"+at})
    return {"schema_version":1,"mode":mode,"rooms":rooms,"channels":[ch(i) for i in range(3)]+[ch(0,1)],
            "sessions":sessions,"shifts":sh,"observations":obs}
