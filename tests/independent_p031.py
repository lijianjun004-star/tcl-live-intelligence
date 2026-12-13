"""Independent audit, synthetic inputs only. Run with Python -B and pass a candidate source directory."""
import sys, pathlib, json, copy
from datetime import datetime, timedelta
from decimal import Decimal
sys.path.insert(0,str(pathlib.Path(sys.argv[1]).resolve()))
import 经营核算 as e

BASE=datetime.fromisoformat('2032-02-28T20:00:00+08:00')
def t(m):
    return (BASE+timedelta(minutes=m)).isoformat()
addr={'shop':'SIM','room':'R'}
ch={**addr,'metric':'gmv','source':'demo','scope':'cumulative-room','unit':'元','fresh_seconds':120}
def shift(i,a,b,role='host',person=None):
    return dict(addr,shift_id=i,person_key=person or 'anon'+i,role=role,business_date=t(a)[:10],
                planned_start=t(a),planned_end=t(b),actual_start=t(a),actual_end=t(b),start_evidence='start_'+i,end_evidence='end_'+i)
def session(s,a,b):
    return dict(addr,session=s,start=t(a),end=t(b) if b!=None else None,evidence='demo_'+s)
def obs(s,m,value,c=ch):
    return dict(c,session=s,kind='historical',s=t(m),c=t(m),d=t(m),evidence='demo_%s_%s'%(s,m),
                boundary_basis='instant',precision='second',value=value)
def inp():
    return dict(schema_version=1,mode='synthetic',rooms=[dict(addr,label='Room',verified=True,evidence='demo',timeline_complete=True,timeline_evidence='demo')],
                channels=[ch.copy()],sessions=[session('S1',0,120)],shifts=[shift('A',0,60),shift('B',60,120)],
                observations=[obs('S1',0,0),obs('S1',60,100),obs('S1',120,220)])
def run(x,asof=480):
    return e.calculate(x,e.parse_time(t(asof)))
def row(r,field,k):
    return next(i for i in r[field] if i['shift']==k)
def amt(r,k):
    v=row(r,'draft',k)['value']
    return Decimal(v) if v is not None else None
cases=[]
def check(k,ok,**x):
    item=dict(case=k,passed=bool(ok),**x)
    cases.append(item)
    print(json.dumps(item,ensure_ascii=False,sort_keys=True),flush=True)

d=inp(); r=run(d)
check('01_clean_split',amt(r,'A')==100 and amt(r,'B')==120 and len(r['draft'])==2)
d=inp(); d['shifts'][0].update(start_evidence=None,end_evidence=None);r=run(d)
a=row(r,'draft','A');b=row(r,'shift_times','A')
check('02_no_unconfirmed_actual_in_draft',a['actual_start']==a['actual_end']==None,
      actual_present=bool(a['actual_start'] or a['actual_end']),duration_present=b['actual_seconds']!=None,
      metric_present=a['value']!=None,warnings=a['warnings'])
d=inp();d['shifts'][1]=shift('B',75,120);d['observations']=[obs('S1',0,0),obs('S1',60,100),obs('S1',75,20),obs('S1',120,120)];r=run(d)
check('03_counter_drop_between_shifts',amt(r,'B') is None,unflagged_assignments=sum(bool(x['value']) and not x['warnings'] for x in r['draft']),exceeds_final_cumulative=sum(amt(r,k) or 0 for k in ['A','B'])>120,session_warnings=r['session_totals'][0]['warnings'])
d=inp();d['shifts'].append(shift('H',0,60,'assistant','anonA'));r=run(d);a=row(r,'draft','A')
check('04_same_person_two_roles',amt(r,'A') is None and a['actual_start']==a['actual_end']==None and all(row(r,'shift_times',k)['actual_seconds'] is None for k in ['A','H']), draft_has_actual=bool(a['actual_start']),warnings=a['warnings'])
d=inp();d['rooms'][0]['verified']=False;r=run(d)
check('05_unverified_room',all(x['actual_start'] is None and x['value'] is None for x in r['draft']),draft_has_actual=bool(r['draft'][0]['actual_start']),session_has_total=bool(r['session_totals'][0]['total']))
from zipfile import ZipFile
from io import BytesIO
from xml.etree import ElementTree as ET
import trial_xlsx
def cells(r,which=1):
    blob=trial_xlsx.make_trial(r,shop='SIM',room='R')
    with ZipFile(BytesIO(blob)) as book:
        root=ET.fromstring(book.read('xl/worksheets/sheet%s.xml'%which))
    return {z.get('r'):''.join(z.itertext()) for z in root.findall('.//{*}c')}
d=inp();d['shifts'][0].update(start_evidence='',end_evidence='');r=run(d);x=cells(r);y=cells(r,4)
check('06_blank_unproved_in_xlsx',all(not x.get(k) for k in ['K4','L4','H4']) and all(not y.get(k) for k in ['H4','I4','L4','M4']),
      draft_has_actual=bool(x.get('K4') or x.get('L4')),time_sheet_has_actual=bool(y.get('L4') or y.get('M4')))
d=inp();d['observations'][1]['value']=None;r=run(d)
check('07_missing_shared_boundary',amt(r,'A') is None and amt(r,'B') is None and all(x['actual_seconds']==3600 and x['on_air_seconds']==3600 for x in r['shift_times']))
d=inp();d['observations'][1]['value']=0;r=run(d)
check('08_measured_zero',amt(r,'A')==0 and amt(r,'B')==220)
d=inp();d['observations']+=copy.deepcopy(d['observations']);r=run(d)
check('09_repeated_reads_idempotent',len(r['draft'])==2 and len({z['row_key'] for z in r['draft']})==2 and r['draft']==run(inp())['draft'])
d=inp();d['observations'].append(obs('S1',60,99));r=run(d)
check('10_conflicting_read',all(x['value'] is None for x in r['draft']) and any(x['code']=='EVIDENCE_CONFLICT' for x in r['issues']))
d=inp();d['shifts']=[shift('A',190,275)];d['sessions']=[session('S1',180,300)];d['observations']=[obs('S1',i,i-180) for i in [180,190,275,300]];r=run(d);a=r['shift_times'][0]
check('11_midnight_one_session',len(r['session_totals'])==len(r['draft'])==len(r['draft'][0]['segments'])==1 and a['actual_seconds']==a['planned_seconds']==a['on_air_seconds']==5100 and a['business_date']=='2032-02-28' and amt(r,'A')==85)
def restarts():
    d=inp()
    d['sessions']=[session('S1',0,80),session('S2',90,100),session('S3',105,180)]
    d['shifts'].append(shift('C',120,180))
    d['shifts'][1].update(planned_start=t(65),planned_end=t(116))
    d['observations']=[obs(s,m,v) for s,points in [('S1',[(0,0),(60,100),(80,116)]),('S2',[(90,0),(100,14)]),('S3',[(105,0),(120,29),(180,55)])] for m,v in points]
    return d
d=restarts();r=run(d);b=row(r,'shift_times','B')
check('12_two_restarts_three_clocks',len(row(r,'draft','B')['segments'])==3 and amt(r,'A')==100 and amt(r,'B')==59 and amt(r,'C')==26 and (b['planned_seconds'],b['actual_seconds'],b['on_air_seconds'])==(3060,3600,2700))
d=restarts();d['observations']=[i for i in d['observations'] if i['s']!=t(100)];r=run(d)
check('13_restart_incomplete_endpoint',amt(r,'A')==100 and amt(r,'B') is None and amt(r,'C')==26 and row(r,'shift_times','B')['on_air_seconds']==2700 and not cells(r).get('H5'))
d=restarts();d['rooms'][0]['timeline_complete']=False;r=run(d);b=row(r,'shift_times','B')
check('14_unproven_gap',b['actual_seconds']==3600 and b['on_air_seconds'] is None and amt(r,'B') is None and amt(r,'C')==26)
d=inp();d['sessions'][0]['end']=None;r=run(d);a=row(r,'shift_times','A')
check('15_unclosed_session_airtime_unknown',a['actual_seconds']==3600 and a['on_air_seconds'] is None and 'SESSION_NOT_CLOSED_IN_EVIDENCE' in a['air_warnings'])
d=inp();d['shifts'].extend([shift('M1',0,60,'assistant'),shift('M2',0,60,'assistant')]);r=run(d)
check('16_two_assistants_no_gmv',all(row(r,'shift_times',k)['actual_seconds']==3600 and row(r,'shift_times',k)['on_air_seconds'] is None for k in ['M1','M2']) and len(r['draft'])==2 and amt(r,'A')==100)
d=inp();d['shifts'].append(shift('N',60,120,'assistant','anonA'));r=run(d)
check('17_adjacent_role_change',len(r['draft'])==2 and amt(r,'A')==100 and all(x['actual_seconds']==3600 for x in r['shift_times']))
d=inp();d['shifts'][1].update(actual_start=t(53));r=run(d)
check('18_overlapping_hosts',all(x['actual_seconds'] is None for x in r['shift_times']) and all(x['value'] is None for x in r['draft']))
d=inp();d['sessions'].append(session('S2',55,79));r=run(d)
check('19_overlapping_sessions',all(x['actual_seconds']==3600 and x['on_air_seconds'] is None for x in r['shift_times']) and all(x['value'] is None for x in r['draft']))
d=inp();d['shifts'][1].update(actual_start=None,actual_end=None,start_evidence=None,end_evidence=None);r=run(d,70)
check('20_no_actual_from_plan',r['current'][0]['actual_host'] is None and row(r,'shift_times','B')['actual_seconds']==None and amt(r,'B')==None and row(r,'shift_times','B')['planned_seconds']==3600)
d=inp();r=run(d,60)
check('21_exactly_on_handoff',r['current'][0]['actual_host']=='anonB' and amt(r,'A')==100 and amt(r,'B') is None and row(r,'shift_times','B')['actual_seconds'] is None)
d=inp();d['observations'][1]['boundary_basis']='unknown';r=run(d)
check('22_no_nearest_fill',all(z['value'] is None for z in r['draft']))
d=inp();d['sessions']=[];d['observations']=[];r=run(d)
check('23_no_broadcast_data',all(z['actual_seconds']==3600 and z['on_air_seconds'] is None for z in r['shift_times']) and all(z['value'] is None for z in r['draft']))
d=inp();d['shifts'][0]['actual_end']=t(69);d['shifts'][1]['actual_start']=t(69);d['observations'].append(obs('S1',69,108));r=run(d)
check('24_actual_differs_from_plan',amt(r,'A')==108 and amt(r,'B')==112 and row(r,'shift_times','A')['planned_seconds']==3600 and row(r,'shift_times','A')['actual_seconds']==4140 and row(r,'shift_times','B')['on_air_seconds']==3060)
d=inp();d['shifts'][1]=shift('B',75,120);f=dict(ch,metric='followers',unit='人');d['channels'].append(f);d['observations']=[obs('S1',i,v) for i,v in [(0,0),(60,100),(75,20),(120,120)]]+[obs('S1',i,v,f) for i,v in [(0,0),(60,2),(75,2),(120,3)]];r=run(d)
check('25_independent_metric_survives_gmv_drop',sum(x['value'] for x in r['draft'] if x['metric']=='followers' and x['value'] is not None)==3)
d=restarts();d['observations'][2]['value']=25;r=run(d)
check('26_confirmed_restart_clears_drop',amt(r,'B') is None and amt(r,'C')==26)
d=inp();d['shifts'].reverse();d['observations'].reverse();r=run(d)
check('27_order_invariant',sorted(r['draft'],key=lambda z:z['row_key'])==sorted(run(inp())['draft'],key=lambda z:z['row_key']))
d=inp();d['shifts'][1]['end_evidence']='';r=run(d)
check('28_missing_end_proof',not row(r,'draft','B')['actual_end'] and row(r,'shift_times','B')['actual_seconds'] is None and amt(r,'B') is None)
d=inp();d['shifts'][1]['start_evidence']='';r=run(d)
check('29_missing_start_proof',not row(r,'draft','B')['actual_start'] and row(r,'shift_times','B')['actual_seconds'] is None and amt(r,'B') is None)
d=inp();d['observations'].append(dict(obs('S1',60,99),evidence='alternative'));r=run(d)
check('30_conflicting_evidence_at_same_second',all(z['value'] is None for z in r['draft']))
print('RESULT',sum(x['passed'] for x in cases),len(cases))
sys.exit(1 if not all(x['passed'] for x in cases) else 0)
