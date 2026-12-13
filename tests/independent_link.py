"""Single room adapter probes with synthetic fixtures only."""
from pathlib import Path
import sys,json,copy
SRC=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(SRC))
import room_link as link
from roster_readonly import Blocked
def fresh():
    d=json.loads((SRC/'examples/one-room.synthetic.json').read_text())
    assert d['mode']=='synthetic'
    return d
def grid():
    d=fresh()
    s=d['binding']['sheet']
    s.update(layout='grid_07',month='2032-04',month_ref='demo:month',range='A1:E28')
    d['binding']['valid_from']='2032-04-01T00:00:00+08:00'
    g=[[d['binding']['roster_label'],'','','',''],['日期','4月1日','4月1日','4月2日','4月2日'],['星期','星期四','星期四','星期五','星期五'],['人员','主播','场控','主播','场控']]
    for h in range(24):
        g.append([f'{(7+h)%24:02}:00-{(8+h)%24:02}:00','','','',''])
    g[4][1]=g[4][3]=d['binding']['people'][0]['alias']
    d['roster'].update(range=s['range'],values=g)
    for k in ['handoffs','sessions','observations']:
        d[k]=[]
    d.pop('coverage')
    return d
def calc(d):
    r,rows=link.build(d)
    return r,{x['shift']:x for x in rows}
checks=[]
def check(case,d,validate=None,*,allow_block=True):
    try:
        r,rows=calc(d)
        ok=bool(validate(r,rows)) if validate is not None else False
        props={'accepted':True,'plans':len(rows),'has_any_gmv':any(x['gmv'] is not None for x in rows.values())}
    except Blocked as err:
        ok=allow_block
        props={'accepted':False,'code':str(err)}
    checks.append(ok)
    print(json.dumps(dict(case=case,passed=ok,**props),ensure_ascii=False,sort_keys=True),flush=True)
def end():
    print('RESULT',sum(checks),len(checks))
    sys.exit(int(not all(checks)))
check('01_grid_positive',grid(),lambda r,rows:len(rows)==2,allow_block=False)
d=grid(); d['roster']['values'][0][3]='DEMO_OTHER_ROOM'
check('02_grid_other_room_in_header',d,lambda r,rows:len(rows)==1)
d=fresh()
v=d['roster']['values'][1]
v[1]=d['handoffs'][0]['business_date']='2032-04-28'
v[5]=v[5].replace('04-30','04-28');v[6]=v[6].replace('04-30','04-28')
check('03_actual_two_days_after_assigned_business_date',d,lambda r,rows:rows['S0']['actual_seconds'] is None and rows['S0']['gmv'] is None)
d=fresh();d['handoffs'][3].update(actual_start='2032-04-28T20:00:00+08:00',start_ref='demo:earlier')
check('04_assistant_53h_starting_two_days_early',d,lambda r,rows:rows['S3']['actual_seconds'] is None)
d=fresh();d['roster']['values'][2]=d['roster']['values'][1].copy();d['roster']['values'][2][0]='S1';d['handoffs'].pop(1)
check('05_duplicate_plan_two_ids',d,lambda r,rows:len(rows)<4 or any('PLAN' in w for x in rows.values() for w in x['warnings']))
d=fresh();d['roster'].pop('read_ref'); d['roster']['source']='feishu_get'
check('06_file_replay_claims_network_read',d,lambda r,rows:r['source_check']['roster_source']!='feishu_get')
d=fresh();d['handoffs'][3].update(actual_start='2032-04-30T20:59:00+08:00',start_ref='demo:one_minute_early')
check('07_assistant_starts_preopening_host_coverage_intact',d,lambda r,rows: rows['S1']['on_air_seconds']==6300 and rows['S1']['gmv'] is not None,allow_block=False)
d=fresh();d['channels']=[];d['observations']=[]
check('08_no_metrics_still_match_sessions',d,lambda r,rows: rows['S1']['on_air_seconds']==6300 and set(rows['S1']['sessions'])=={'first','restart'} and rows['S1']['gmv'] is None,allow_block=False)
d=fresh();d['handoffs']=[]
check('09_warning_does_not_nest_metrics',d,lambda r,rows:not any(w.count(':')>1 for z in rows.values() for w in z['warnings']),allow_block=False)
d=fresh();d['handoffs'][0].update(actual_start='2032-04-30T20:59:00+08:00',start_ref='demo:one_minute_early')
check('10_host_preopening_does_not_break_later_covered_shift',d,lambda r,rows: rows['S1']['on_air_seconds']==6300 and rows['S1']['gmv'] is not None,allow_block=False)
from decimal import Decimal
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from xml.etree import ElementTree as ET
from hashlib import sha256
def ok_baseline(r,p):
    return (len(p)==4 and p['S1']['planned_seconds']==7200 and p['S1']['actual_seconds']==6900
            and p['S1']['on_air_seconds']==6300 and set(p['S1']['sessions'])=={'first','restart'}
            and p['S3']['role']=='助播' and p['S3']['raw_role']=='场控' and p['S3']['actual_seconds']==14400
            and p['S3']['on_air_seconds']==p['S3']['gmv']==None and p['S1']['spend']==p['S2']['spend']==None
            and Decimal(p['S0']['spend'])==0 and [Decimal(p[k]['gmv']) for k in ('S0','S1','S2')]==[20,320,110]
            and all(row['write_allowed'] is False for row in p.values()))
def exports(r,p):
    with TemporaryDirectory(dir=Path(__file__).resolve().parent) as root:
        out=Path(root)/'preview'
        link.publish(out,r,list(p.values()),'0'*64)
        doc=json.loads((out/'本地字段清单.json').read_text())
        with ZipFile(out/'本地试填.xlsx') as z:
            data=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
        numeric=[x for x in data.findall('.//{*}c') if x.get('r').startswith('H') and x.get('t')=='n']
        byrow={z['row_key']:z for z in p.values()}
        return (len(numeric)==7 and len(doc['cells'])==len({x['cell_key'] for x in doc['cells']})==20
            and doc['remote_writes']==0 and doc['write_allowed'] is False
            and all(x['write_allowed'] is False and byrow[x['row_key']][x['field']]==x['value'] for x in doc['cells']))
check('11_valid_three_clocks_split_overnight_zero_and_null',fresh(),ok_baseline,allow_block=False)
check('12_published_xlsx_and_unique_cells',fresh(),exports,allow_block=False)
d=fresh();d['observations']+=copy.deepcopy(d['observations']);d['sessions']+=copy.deepcopy(d['sessions']);d['handoffs']+=copy.deepcopy(d['handoffs'])
check('13_idempotent_replay',d,ok_baseline,allow_block=False)
for i,field in enumerate(('handoffs','sessions','observations','channels'),14):
    d=fresh();d[field][0]['account']='OTHER'
    check(f'{i}_other_account_{field}',d)
d=fresh();d['coverage']['room']='OTHER'
check('18_coverage_different_room',d)
d=fresh();d['channels'].append(dict(d['channels'][0],source='compass'))
check('19_do_not_duplicate_field_by_changing_source',d)
d=fresh();d['channels'][2]['source']='compass'
check('20_spend_only_from_approved_source',d)
d=fresh();d['handoffs'][1]['source']='planned_schedule'
check('21_plan_is_not_actual',d)
d=fresh();del d['handoffs'][0]['end_ref']
check('22_incomplete_handoff',d,lambda r,p: p['S0']['actual_seconds']==p['S0']['gmv']==p['S0']['on_air_seconds']==None and p['S0']['planned_seconds']==3600,allow_block=False)
d=fresh();d['sessions'][1].pop('close_ref')
check('23_no_closure_proof',d,lambda r,p:p['S2']['on_air_seconds']==None and p['S2']['gmv']==None)
d=fresh();d['sessions'][1].pop('close_ref');d['sessions'][1].pop('end');d['coverage']['through']=d['as_of']
check('24_open_session_no_final_airtime_or_score',d,lambda r,p:p['S2']['on_air_seconds']==None and p['S2']['gmv']==None and p['S2']['actual_seconds']==3600,allow_block=False)
d=fresh();d['observations'][1]['kind']='manual'
check('25_manual_read_not_credited',d,lambda r,p:p['S0']['gmv']==p['S1']['gmv']==None and p['S2']['gmv'] is not None)
d=fresh();d['observations'][1]['s']='2032-04-30T22:05:01+08:00'
check('26_no_nearest_boundary',d,lambda r,p:p['S0']['gmv']==p['S1']['gmv']==None and p['S2']['gmv'] is not None)
d=fresh();d['write_allowed']=True
check('27_preview_only',d)
d=fresh();d['observations'][0]['kind']='live'
check('28_synthetic_cannot_be_live',d)
d=fresh();d['roster']['values'][1][4]='场控'
check('29_role_mismatch',d)
d=fresh();d['roster']['values'][1][2]='OTHER'
check('30_unexpected_room_in_rows',d)
d=grid();d['roster']['values'][4][2]='/'.join(x['alias'] for x in d['binding']['people'][1:3])
check('31_unverified_double_assistant',d)
d['binding']['sheet']['shared_assistant_cells']=[{'cell':'C5','person_keys':['P1','P2'],'ref':'demo:consent'}]
check('32_two_verified_assistants',d,lambda r,p:len([x for x in p.values() if x['role']=='助播' and x['planned_seconds']==3600 and x['gmv'] is None])==2,allow_block=False)
d=fresh();d['observations'][9]['value']=None
check('33_missing_restart_baseline',d,lambda r,p:p['S1']['gmv'] is None and p['S2']['gmv'] is not None,allow_block=False)
d=fresh();d['observations'][9]['value']=215
check('34_equal_cumulative_zero_delta',d,lambda r,p:Decimal(p['S1']['gmv'])==105,allow_block=False)
d=fresh();d['observations'].append(dict(d['observations'][1],value=999,evidence='demo:other'))
check('35_conflicting_capture_freezes_only_one_session_metric',d,lambda r,p:p['S0']['gmv']==p['S1']['gmv']==None and p['S0']['followers'] is not None and p['S2']['gmv'] is not None)
d=fresh();d['roster']['values'][3][3]=d['roster']['values'][4][3];d['handoffs'][2]['person_key']='P3'
check('36_concurrent_two_roles_same_person',d,lambda r,p:p['S2']['gmv']==p['S2']['actual_seconds']==p['S3']['actual_seconds']==None)
d=fresh();d['roster']['revision']+=1;d['roster']['values'][1:]=d['roster']['values'][:0:-1]
d['channels'][0]['source']='compass'
for x in d['observations']:
    if x['metric']=='gmv':x['source']='compass'
check('37_idempotent_targets_across_source_change',d,lambda r,p:{k:v['row_key'] for k,v in p.items()}=={k:v['row_key'] for k,v in calc(fresh())[1].items()},allow_block=False)
d=grid();d['roster']['values'][4][1]='';d['roster']['values'][4][3]='';d['roster']['values'][20][1]=d['roster']['values'][21][1]=d['binding']['people'][0]['alias']
check('38_overnight_assignment_not_split',d,lambda r,p:len(p)==1 and next(iter(p.values()))['planned_seconds']==7200,allow_block=False)
end()
