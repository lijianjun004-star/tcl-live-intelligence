"""Local synthetic checks of evidence timing for the one-room adapter. No network support."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import sys
SRC=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(SRC))
import room_link as link
from roster_readonly import Blocked
def fresh():
    doc=json.loads((SRC/'examples/one-room.synthetic.json').read_text())
    assert doc['mode']=='synthetic' and doc['write_allowed'] is False
    return doc
tests=[]
def check(ident,d,valid=None,*,reject=False):
    try:
        r,p=link.build(d)
        p={x['shift']:x for x in p}
        ok=valid is not None and bool(valid(r,p))
        props={'accepted':True,'first_credited':p['S0']['gmv'] is not None,
               'next_credited':p['S1']['gmv'] is not None,'first_status':p['S0']['status'],
               'issue_codes':sorted({x['code'] for x in r['issues']})}
    except Blocked as e:
        ok=reject
        props={'accepted':False,'code':str(e)}
    tests.append(ok)
    print(json.dumps(dict(case=ident,passed=ok,**props),sort_keys=True),flush=True)
def all_ok(r,p):
    return ([Decimal(p[k]['gmv']) for k in ('S0','S1','S2') if p[k]['gmv'] is not None]==[20,320,110]
            and p['S0']['status']=='DEMO_REVIEW_ONLY' and p['S0']['warnings']==[]
            and p['S1']['on_air_seconds']==6300 and p['S2']['on_air_seconds']==3600
            and all(x['write_allowed'] is False for x in p.values()))
def held(r,p):
    return (p['S0']['gmv'] is None and p['S1']['gmv'] is None and p['S0']['status']=='DEMO_PENDING'
            and p['S2']['gmv'] is not None and p['S0']['followers'] is not None)
check('T01_original_correct',fresh(),all_ok)
def duplicate(**params):
    d=fresh()
    d['observations'].append(dict(d['observations'][1],value=45,**params))
    return d
check('T02_same_reference_clock_inversion',duplicate(c='2032-04-30T22:04:59+08:00'),held,reject=True)
check('T03_same_reference_outside_session',duplicate(s='2032-04-30T20:59:59+08:00'),held,reject=True)
check('T04_marked_review_false_second_precision',duplicate(s='2032-04-30T22:05+08:00',evidence='demo:review',review=True),held,reject=True)
check('T05_marked_review_reverse_display_clock',duplicate(d='2032-04-30T22:05:59+08:00',evidence='demo:review',review=True),held,reject=True)
check('T06_ordinary_conflicting_value',duplicate(),held,reject=True)
d=fresh();d['observations'][1].update(c='2032-04-30T22:04:59+08:00')
check('T07_invalid_clock_without_duplicate',d,held,reject=True)
d=fresh();d['observations'][1].update(review=True)
check('T08_flagged_for_review',d,held,reject=True)
d=fresh();d['observations'][1].update(s='2032-04-30T14:05:00Z')
check('T09_time_zone_equivalence',d,all_ok)
d=fresh();d['observations'][1].update(s='2032-04-30T22:04:59+08:00')
check('T10_one_second_is_not_exact',d,held,reject=True)
d=fresh();d['observations'][1].update(d='2032-05-01T01:30:01+08:00')
check('T11_future_capture',d,held,reject=True)
d=fresh();d['observations'][1].update(boundary_basis='period_end')
check('T12_period_not_instant',d,held,reject=True)
d=fresh();d['coverage']['through']='2032-05-01T00:59:59+08:00'
check('T13_coverage_truncated_one_second',d,reject=True)
d=fresh();d['handoffs'][0].update(actual_start='2032-04-30T20:59:59+08:00',start_ref='demo:before')
check('T14_first_shift_exceeds_coverage_only',d,lambda r,p:p['S0']['actual_seconds']==3901 and p['S0']['on_air_seconds']==p['S0']['gmv']==None and p['S1']['on_air_seconds']==6300 and p['S1']['gmv'] is not None)
d=fresh();d.pop('coverage')
check('T15_unproven_gap_only',d,lambda r,p:p['S0']['gmv'] is not None and p['S1']['on_air_seconds']==p['S1']['gmv']==None and p['S1']['actual_seconds']==6900 and p['S2']['gmv'] is not None)
d=fresh();d['coverage']['session_ids'].pop()
check('T16_coverage_missing_session',d,reject=True)
d=fresh();d['handoffs'][0]['actual_start']='2032-04-30T21:00+08:00'
check('T17_imprecise_start',d,reject=True)
d=fresh();d['sessions'][0]['end']='2032-04-30T22:40+08:00'
check('T18_imprecise_close',d,reject=True)
d=fresh();d['handoffs'][2].update(actual_end='2032-05-01T01:30:01+08:00',end_ref='demo:future')
check('T19_unseen_end_cannot_be_credited',d,lambda r,p:p['S2']['actual_seconds']==p['S2']['on_air_seconds']==p['S2']['gmv']==None and p['S2']['status']=='DEMO_PENDING',reject=True)
d=fresh();d['sessions'].append(dict(d['sessions'][0],session='brief',start='2032-04-30T22:43:00+08:00',end='2032-04-30T22:48:00+08:00',open_ref='open:brief',close_ref='close:brief'))
d['coverage']['session_ids'].append('brief')
check('T20_middle_restart_missing_metrics',d,lambda r,p:p['S1']['on_air_seconds']==6600 and p['S1']['gmv'] is None and p['S1']['status']=='DEMO_PENDING' and p['S1']['sessions']==['first','brief','restart'])
for idx,t in enumerate([d['sessions'][2]['start'],d['sessions'][2]['end']]):
    d['observations'].append(dict(d['observations'][0],session='brief',s=t,c=t,d=t,evidence=f'demo:brief{idx}',value=idx*9))
check('T21_middle_restart_with_metrics',d,lambda r,p:Decimal(p['S1']['gmv'])==329 and p['S1']['on_air_seconds']==6600 and Decimal(p['S2']['gmv'])==110)
d=fresh();d['observations'][1].update(precision='minute',s='2032-04-30T22:05:01+08:00')
check('T22_false_minute',d,held,reject=True)
d=fresh();d['observations'][1].update(kind='manual',review=False)
check('T23_manual_endpoint_not_creditable',d,held,reject=True)
d=fresh();d['observations'][1].update(precision='second',s=None)
check('T24_absent_source_clock',d,held,reject=True)
print('RESULT',sum(tests),len(tests))
sys.exit(int(not all(tests)))
