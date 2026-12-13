#!/usr/bin/env python3
# Synthetic tests for offline accounting. No network, file mutation, or account data.
from copy import deepcopy as cp
import sys,json,csv,io,hashlib
from pathlib import Path
from datetime import datetime,timedelta,timezone
if len(sys.argv)>1:sys.path.insert(0,str(Path(sys.argv[1]).resolve()))
import 经营核算 as m
import 导入授权副本 as adapter
print("SHA256",hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest())
tz=timezone(timedelta(hours=8));t0=datetime(2026,12,13,23,50,tzinfo=tz)
def T(n,plus=0):return (t0+timedelta(minutes=n,seconds=plus)).isoformat()
r={'shop':'S','room':'R'}
room=dict(r,label='demo',verified=True,evidence='id',timeline_complete=True,timeline_evidence='timeline')
ch=dict(r,metric='gmv',source='board',scope='cumul',unit='元')
def session(k,a,b):return dict(r,session=k,start=T(a),end=T(b) if b is not None else None,evidence='open'+k)
def shift(k,a,b,p=None,q=None):
 return dict(r,shift_id=k,person_key=k,role='host',business_date='2026-12-13',planned_start=T(a if p is None else p),planned_end=T(b if q is None else q),actual_start=T(a),actual_end=T(b),start_evidence='in'+k,end_evidence='out'+k)
def obs(k,i,v,kind='live',ref=None):
 return dict(ch,session=k,kind=kind,value=v,s=T(i),c=T(i,1),d=T(i,2),precision='second',boundary_basis='instant',evidence=ref or k+'-'+str(i))
def base():
 return dict(schema_version=1,mode='synthetic',rooms=[cp(room)],channels=[dict(ch,fresh_seconds=120)],sessions=[session('X',0,20),session('Y',25,45)],shifts=[shift('A',0,8,0,6),shift('B',8,35,6,35),shift('C',35,45)],observations=[obs('X',0,'0'),obs('X',8,'110.02'),obs('X',10,'120.03'),obs('X',20,'130.04'),obs('Y',25,'0'),obs('Y',35,'22.02'),obs('Y',45,'35.04')])
def run(a,t=46):return m.calculate(a,m.parse_time(T(t)))
out={}
def check(k,v):
 out[k]=bool(v)
 if not v: print('FAIL',k)
a=base();backup=cp(a);z=run(a)
check('same_session_midnight',len(z['session_totals'])==2 and z['session_totals'][0]['total']=='130.04' and z['hourly'][0]['value']=='120.03')
check('restart_and_next_host',[i['value'] for i in z['draft']]==['110.02','42.04','13.02'] and len(z['draft'][1]['segments'])==2)
check('input_and_read_only',a==backup and z['write_allowed'] is False and all(x['write_allowed'] is False for x in z['draft']))
check('synthetic_no_real_claim',all(x['status']!='LIVE_READBACK_CONFIRMED' for x in z['snapshots']))
check('actual_not_planned',run(a,8)['current'][0]['actual_host']=='B')
a=base();a['shifts'][1].update(actual_start=None,actual_end=None,start_evidence=None,end_evidence=None)
check('plan_unconfirmed',run(a,9)['current'][0]['actual_host'] is None and run(a)['draft'][1]['value'] is None)
a=base();a['observations'].pop(4);d=run(a)['draft'][1]
check('partial_no_assumed_zero',d['value'] is None and d['known_partial_amount']=='20.02')
a=base();a['observations'][5]['value']='0'
check('explicit_zero',run(a)['draft'][1]['segments'][1]['value']=='0.00')
a=base();a['observations'].append(cp(a['observations'][1]))
check('dedup_idempotent',run(a)['draft']==z['draft'] and run(a)['snapshots']==z['snapshots'])
a=base();a['observations'].append(obs('X',8,'112.02'))
check('boundary_conflict',all(x['value'] is None for x in run(a)['draft'][:2]))
a=base();a['observations'].append(obs('X',10,'50','live','alt'))
check('interior_same_time_two_refs',run(a)['draft'][1]['value'] is None)
a=base();a['observations'][2]['value']='50'
check('interior_value_drop',run(a)['draft'][1]['value'] is None)
a=base();a['observations'].append(obs('X',10,'50'))
j=run(a)
check('interior_conflicting_same_ref',j['draft'][1]['value'] is None)
print('interior conflict result',j['draft'][1]['value'],j['issues'])
a=base();a['mode']='authorized_observations';a['observations'].append(obs('X',15,'123','manual'))
j=run(a,16)['snapshots'][0]
check('manual_does_not_refresh_live_proof',j['freshness']!='WITHIN_WINDOW')
print('mixed source',j['freshness'],j['age_s'],(j['evidence'] or [{'s':None}])[-1]['s'],j['latest_source_time'])
a=base();a['observations'].append(dict(obs('X',10,None,ref='other'),c=T(10,3),d=T(10,4)))
j=run(a,11)['snapshots'][0]
check('same_S_null_keeps_valid_value',j['latest_value']=='120.03')
a=base();j=run(a,7)
check('future_boundaries_not_disclosed',j['session_totals'][0]['end'] is None and j['draft'][0]['actual_end'] is None and j['draft'][0].get('end_evidence') is None and j['draft'][1]['actual_start'] is None)
print('future info',j['session_totals'][0]['end'],j['draft'][0]['actual_end'],j['draft'][1].get('start_evidence'))
a=base();a['rooms'][0]['evidence']='   ';a['shifts'][0]['start_evidence']=True
try: check('valid_evidence_mandatory',run(a)['draft'][0]['value'] is None)
except m.InputError:check('valid_evidence_mandatory',True)
a=base();a['mode']='authorized_observations';a['observations'][2]['value']='50'
j=run(a,11)['snapshots'][0]
check('decline_not_fresh_unqualified',j['freshness']!='WITHIN_WINDOW' or bool(run(a,11)['issues']))
print('decline',j['status'],j['freshness'],run(a,11)['issues'])
a=base();a['mode']='authorized_observations'
j=run(a,11)['snapshots'][0]
check('advancing_S_live_proof_positive_control',j['status']=='LIVE_READBACK_CONFIRMED' and j['source_advances']==2 and j['freshness']=='WITHIN_WINDOW')
a=base();a['mode']='authorized_observations';a['observations'][1].update(s=T(0),value='0')
j=run(a,11)['snapshots'][0]
check('duplicate_source_clock_not_advance',j['source_advances']==1 and j['status']!='LIVE_READBACK_CONFIRMED')
a=base();a['mode']='historical';j=run(a,11)['snapshots'][0]
check('history_never_live',j['status']!='LIVE_READBACK_CONFIRMED' and j['freshness']!='WITHIN_WINDOW')
a=base();a['observations'][2].pop('boundary_basis')
j=run(a);check('ambiguous_boundary_not_hourly',j['hourly'][0]['value'] is None)
a=base();a['rooms'][0]['timeline_complete']=False
check('timeline_unverified_restart',run(a)['draft'][1]['value'] is None)
a=base();a['shifts'].append(dict(a['shifts'][0],shift_id='ASSIST',role='assistant'))
# P03.1 must flag a person with simultaneous assignments in two roles.
dual=run(a)
check('assistant_same_person_frozen',dual['draft'][0]['value'] is None and
      'PERSON_ASSIGNMENT_OVERLAP' in dual['draft'][0]['warnings'] and
      not any(x['shift']=='ASSIST' for x in dual['draft']))
a['shifts'][-1]['person_key']='assistant-other'
check('assistant_excluded',run(a)['draft']==z['draft'])
a=base();a['shifts'].append(dict(a['shifts'][0],shift_id='CONFLICT',person_key='person'))
check('different_host_overlap',run(a)['draft'][0]['value'] is None)
a=base();a['observations'][4]['s']=T(25,3)
j=run(a);check('clock_order_invalid',j['draft'][1]['value'] is None and any(i['code']=='CLOCK_ORDER' for i in j['issues']))
a=base();a['observations'][2].update(precision='minute')
j=run(a,11)['snapshots'][0]
check('minute_precision_no_false_seconds',j['evidence'][-1]['d_minus_s_seconds'] is None and j['evidence'][-1]['c_minus_s_seconds'] is None)
a=base();a['observations'][0]['value']='123.456'
try:run(a);check('fractional_fen_rejected',False)
except m.InputError:check('fractional_fen_rejected',True)
a=base();a['rooms'][0]['label']='<b>TEST</b>'
check('escape_labels','<b>TEST</b>' not in m.html_report(run(a)))
check('safe_csv',all(m.safe_csv(v).startswith("'") for v in ['=12',' +12','  -3','@a']))
class MemFS:
 def __init__(self,data):self.data=data
 def __truediv__(self,k):return type('MemFile',(),{'read_bytes':lambda i:self.data[k]})()
a=base();files={}
for key,(name,req,opt) in adapter.SCHEMA.items():
 h=(req+' '+opt).split()
 tmp=io.StringIO();w=csv.DictWriter(tmp,fieldnames=h);w.writeheader()
 for row in a[key]:w.writerow({k:str(v).lower() if isinstance(v,bool) else v for k,v in row.items()})
 files[name]=tmp.getvalue().encode('utf-8-sig')
saved=cp(files)
b,digest=adapter.import_csv(MemFS(files),'synthetic')
check('csv_round_trip',run(b)==run(a) and len(digest)==64 and saved==files)
a=base();a['sessions'].append(session('future',15,17))
j=run(a,5)
check('future_session_not_in_overlap',not any(i['code']=='SESSION_OVERLAP' for i in j['issues']) and j['current'][0]['actual_host']=='A')
a=base();a['mode']='authorized_observations'
for i in range(3):
 x=a['observations'][i]
 x.pop('boundary_basis')
 x['value']='999999'
 a['observations'].append(dict(x,boundary_basis='instant',kind='manual',value='20',evidence='e'+str(i)))
j=run(a,11)['snapshots'][0]
check('manual_point_not_sponsor_live_of_unknown_basis',j['status']!='LIVE_READBACK_CONFIRMED' and j.get('latest_live_value') is None and j['latest_value'] in ('20.00',None))
a=base();a['shifts'][1].update(actual_end=None,end_evidence='stray_future');a['shifts'][2].update(actual_start=None,actual_end=None)
j=run(a,15)
check('orphan_evidence_hidden',not j['draft'][1].get('end_evidence') and not j['draft'][2].get('start_evidence'))
print('PASS',sum(out.values()),'TOTAL',len(out))
if not all(out.values()):raise SystemExit(1)
