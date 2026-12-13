from copy import deepcopy
import json
import unittest

import daily
import demo_day
from model_view import build_view


class ModelView(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.single, cls.multi = demo_day.rehearsal()

    def setUp(self):
        self.data = deepcopy(self.single)
        self.g = self.data['rooms'][0]
        self.rows = self.g['rows']

    def test_shift_totals_not_room_sales(self):
        before = deepcopy(self.data)
        view = build_view(self.data)
        self.assertEqual(before, self.data)
        self.assertEqual(view['summary'], dict(
            shift_count=4, host_count=3, assistant_count=1, review_count=2,
            planned_seconds=28800, actual_seconds=28800, host_actual_seconds=14400,
            on_air_seconds=13800, gmv='450.00', followers=12, spend=None))
        self.assertEqual(view['shifts'][2]['on_air_seconds'], 6300)
        self.assertEqual(view['shifts'][2]['actual_seconds'], 6900)
        self.assertEqual(view['shifts'][0]['spend'], '0.00')
        self.assertFalse(view['write_allowed'])
        self.assertFalse(view['live'])
        self.assertEqual(view['mode'], 'synthetic')

    def test_no_source_or_identity(self):
        marker = "DO_NOT_FORWARD"
        self.g.update(label=marker, operator=marker)
        self.g['source']['sheet_approval'] = marker
        self.rows[0].update(person_key=marker, raw_role=marker, user=marker,
                            row_key=marker, warnings=[marker])
        payload = json.dumps(build_view(self.data), ensure_ascii=False, allow_nan=False)
        for text in (marker, self.g['room'], self.g['shop'], 'demo:', 'P3', 'S2',
                     'restart', 'person_key', 'session_refs', 'role_id', 'sheet_id'):
            self.assertNotIn(text, payload)

    def test_duplicate_and_multi_room(self):
        with self.assertRaises(ValueError):
            build_view(self.multi)
        self.rows.append(deepcopy(self.rows[0]))
        with self.assertRaises(ValueError):
            build_view(self.data)

    def test_mode_conflict(self):
        for part in [self.g, self.g['source'], self.g['feed']]:
            part['mode'] = 'historical'
            with self.assertRaises(ValueError):
                build_view(self.data)
            part['mode'] = 'synthetic'

    def test_cannot_relabel_real_as_live(self):
        for mode in ('historical', 'authorized_observations'):
            for part in [self.data, self.g, self.g['source'], self.g['feed']]:
                part['mode'] = mode
            self.g['sheet_mode'] = 'disabled'
            view = build_view(self.data)
            self.assertEqual(view['mode'], mode)
            self.assertFalse(view['live'])

    def test_empty_and_partial(self):
        self.rows.pop()
        with self.assertRaises(ValueError):
            build_view(self.data)
        self.rows.clear()
        self.g['plan'] = []
        summary = build_view(self.data)['summary']
        for k in ('actual_seconds','on_air_seconds','gmv','followers','spend'):
            self.assertIsNone(summary[k])

    def test_assistant_even_zero_never_credited(self):
        self.rows[1]['gmv']='0.00'
        view = build_view(self.data)
        self.assertIsNone(view['shifts'][1]['gmv'])
        self.assertIn('ASSISTANT_CREDIT',view['shifts'][1]['review'])
        self.assertEqual(view['summary']['gmv'], '450.00')

    def test_missing_coverage_for_gap(self):
        self.g['source']['session_coverage_ref'] = None
        view = build_view(self.data)
        self.assertIsNone(view['shifts'][2]['on_air_seconds'])
        self.assertIsNone(view['summary']['gmv'])
        self.assertEqual(view['summary']['host_actual_seconds'],14400)

    def test_pending_field_held_even_if_nonempty(self):
        self.rows[2]['spend']='55.00'
        view = build_view(self.data)
        self.assertIsNone(view['shifts'][2]['spend'])
        self.assertIsNone(view['summary']['spend'])
        self.assertEqual(view['summary']['gmv'],'450.00')

    def test_conflicts_hold_metrics(self):
        for k in ('plan_alerts','blocked'):
            self.rows[0][k]=['HOLD']
            view = build_view(self.data)
            self.assertIsNone(view['summary']['actual_seconds'])
            self.assertIsNone(view['summary']['gmv'])
            self.rows[0][k]=[]

    def test_time_and_metric_failures(self):
        for k,v in (('on_air_seconds',True),('actual_seconds',-5),('gmv','NaN'),
                    ('gmv','10.001'),('followers',True),('spend','DO_NOT_FORWARD')):
            old = self.rows[0][k]
            self.rows[0][k]=v
            with self.assertRaisesRegex(ValueError, '^MODEL_VIEW_INPUT$'):
                build_view(self.data)
            self.rows[0][k]=old

    def test_missing_handover_proof(self):
        self.g['source']['references']['S1']['end']=None
        view = build_view(self.data)
        self.assertIsNone(view['summary']['actual_seconds'])
        self.assertIsNone(view['summary']['gmv'])
        self.assertIsNotNone(view['summary']['planned_seconds'])

    def test_overnight_plan_without_actual(self):
        db=daily.ledger(':memory:')
        self.addCleanup(db.close)
        old,_=demo_day.scenario()
        view=build_view(daily.evaluate(db,[demo_day.entry(old)],'synthetic'))
        self.assertIsNone(view['summary']['actual_seconds'])
        self.assertIsNone(view['summary']['gmv'])
        self.assertEqual(view['summary']['review_count'],4)

    def test_missing_metric_no_total(self):
        self.rows[0]['gmv'] = None
        summary = build_view(self.data)['summary']
        self.assertIsNone(summary['gmv'])
        self.assertEqual(summary['followers'], 12)

if __name__ == '__main__':
    unittest.main()
