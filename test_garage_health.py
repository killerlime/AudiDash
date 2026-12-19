import json
import sqlite3
import unittest
from unittest.mock import patch

import garage_health as health


class HealthReportTests(unittest.TestCase):
    def setUp(self):
        self.conn=sqlite3.connect(':memory:')
        self.conn.row_factory=sqlite3.Row
        self.conn.executescript("""
        CREATE TABLE sessions(id INTEGER PRIMARY KEY,name TEXT,started_at TEXT,
            imported_at TEXT,duration_s REAL,status TEXT);
        CREATE TABLE samples(id INTEGER PRIMARY KEY,session_id INTEGER,
            sensor_key TEXT,label TEXT,unit TEXT,elapsed REAL,value REAL);
        CREATE INDEX sample_key_time ON samples(session_id,sensor_key,elapsed,id);
        """)
    def tearDown(self):
        self.conn.close()
    def session(self,sid=1,date='2026-12-01',status='completed'):
        self.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)',(sid,f'Log {sid}',
            date+'T12:00:00+00:00' if date else None,'2026-12-17T21:00:00+00:00',30,status))
    def signal(self,sid,key,unit,vals,label=None):
        if label is None:label=key
        self.conn.executemany('INSERT INTO samples(session_id,sensor_key,label,unit,elapsed,value) VALUES(?,?,?,?,?,?)',
                              [(sid,key,label,unit,t,v) for t,v in vals])
    def flat(self,sid,key,unit,value,n=24,step=.5,label=None,offset=0):
        self.signal(sid,key,unit,[(i*step+offset,value) for i in range(n)],label)
    def check(self,r,key):
        return next(c for c in r['checks'] if c['key']==key)
    def test_empty_report_archive_status_and_json(self):
        self.session(1,status='pending_decode')
        r=health.health_report(self.conn)
        self.assertEqual(r['scope']['total_sessions'],1)
        self.assertEqual(r['scope']['analyzed_sessions'],0)
        self.assertEqual(r['coverage']['checks_insufficient'],r['coverage']['checks_total'])
        self.assertFalse(r['events'])
        self.assertIn('disabled',self.check(r,'boost_tracking')['detail'])
        json.dumps(r,allow_nan=False)
    def test_parked_and_unknown_units_not_observed(self):
        self.session()
        self.flat(1,'rpm','rpm',0)
        self.flat(1,'load','%',100)
        self.flat(1,'boost_gauge','psi',-84.6)
        self.flat(1,'rail_actual','psi',500)
        self.flat(1,'rail_target','psi',2000)
        self.flat(1,'lambda_actual','lambda',1.2)
        self.flat(1,'lambda_target','lambda',.8)
        self.flat(1,'oil_temp','',250)
        r=health.health_report(self.conn)
        self.assertFalse(r['events'])
        self.assertTrue(all(c['status']=='insufficient' for c in r['checks']))
    def test_qualified_persistent_mismatches_events_exact_keys(self):
        self.session()
        self.flat(1,'rpm','rpm',3000)
        self.flat(1,'load','%',90)
        self.flat(1,'rail_actual','psi',1600)
        self.flat(1,'rail_target','psi',2000,offset=.1)
        self.flat(1,'lpfp_actual','psi',40)
        self.flat(1,'lpfp_target','psi',60)
        self.flat(1,'lambda_actual','lambda',.95)
        self.flat(1,'lambda_target','lambda',.8)
        self.flat(1,'knock_3','°',-4)
        r=health.health_report(self.conn)
        self.assertEqual(self.check(r,'rail_tracking')['status'],'review')
        self.assertEqual(self.check(r,'rail_tracking')['latest']['value'],20)
        self.assertEqual(self.check(r,'lambda_tracking')['status'],'review')
        self.assertEqual(self.check(r,'knock_3')['latest']['value'],4)
        self.assertEqual(self.check(r,'low_side_tracking')['status'],'review')
        e=next(e for e in r['events'] if e['key']=='rail_tracking')
        self.assertEqual(e['session_id'],1)
        self.assertGreaterEqual(e['duration_s'],1.5)
        self.assertEqual(set(e['source_keys']),{'rail_actual','rail_target','rpm','load'})
        self.assertTrue(e['recorded_at'].startswith('2026-12-01'))
    def test_no_pair_across_gaps_or_reused_or_conflicting_target(self):
        self.session()
        self.flat(1,'rpm','rpm',3000)
        self.flat(1,'pedal','%',90)
        self.flat(1,'rail_actual','psi',1600,step=.5)
        # Poorly aligned target samples; targets are not interpolated.
        self.flat(1,'rail_target','psi',2000,step=.5,offset=4.28,n=4)
        # Conflict each pair's timestamp, dropping every target timestamp.
        self.flat(1,'rail_target','psi',1000,step=.5,offset=4.28,n=4)
        self.flat(1,'lambda_actual','lambda',.98)
        self.flat(1,'lambda_target','lambda',.8,n=1)
        r=health.health_report(self.conn)
        self.assertEqual(self.check(r,'rail_tracking')['status'],'insufficient')
        self.assertEqual(self.check(r,'lambda_tracking')['status'],'insufficient')
        self.assertFalse(r['events'])
    def test_identical_rail_targets_allow_only_bounded_rounding(self):
        self.session()
        self.flat(1,'rpm','rpm',3000)
        self.flat(1,'load','%',90)
        self.flat(1,'rail_actual','psi',1600)
        self.flat(1,'rail_target','psi',2000)
        self.flat(1,'rail_target','psi',2000.00000075)
        # No round-off allowance for other sensor keys.
        self.flat(1,'lambda_actual','lambda',.95)
        self.flat(1,'lambda_target','lambda',.8)
        self.flat(1,'lambda_target','lambda',.80000075)
        r=health.health_report(self.conn)
        rail=self.check(r,'rail_tracking')
        self.assertEqual(rail['status'],'review')
        self.assertEqual(rail['latest']['samples'],24)
        self.assertEqual(rail['latest']['value'],20)
        self.assertEqual(self.check(r,'lambda_tracking')['status'],'insufficient')
        # If any value at a timestamp materially conflicts, discard the
        # entire timestamp even if two duplicates agree.
        self.flat(1,'rail_target','psi',2000.00002)
        r=health.health_report(self.conn)
        self.assertEqual(self.check(r,'rail_tracking')['status'],'insufficient')
    def test_demand_and_unit_guard_preserve_descriptive_observation(self):
        self.session()
        self.flat(1,'rpm','rpm',700)
        self.flat(1,'pedal','%',10)
        self.flat(1,'rail_actual','psi',100)
        self.flat(1,'rail_target','psi',2000)
        self.flat(1,'boost_gauge','psi',.3)
        self.flat(1,'oil_temp','°F',95)
        self.signal(1,'oil_temp','°C',[(5.25,50)])
        self.flat(1,'ethanol','%',75)
        r=health.health_report(self.conn)
        self.assertEqual(self.check(r,'rail_tracking')['status'],'insufficient')
        self.assertEqual(self.check(r,'oil_peak')['status'],'insufficient')
        self.assertEqual(self.check(r,'boost_peak')['latest']['value'],.3)
        self.assertEqual(self.check(r,'ethanol')['latest']['value'],75)
        self.assertFalse(r['events'])
    def test_misfire_snapshot_semantics(self):
        self.session()
        self.flat(1,'rpm','rpm',900)
        self.flat(1,'misfire_rate_3','',5,label='Cylinder 3 misfires per 1,000 revolutions')
        self.flat(1,'misfire_rate_1','',2,label='Cylinder 1 misfires per 1,000 revolutions')
        self.signal(1,'misfire_total','count',[(i*.5,v) for i,v in enumerate([2,2,2,3,3,3,1,1,1,1])])
        r=health.health_report(self.conn)
        c=self.check(r,'misfire_rate')
        self.assertEqual(c['latest']['value'],5) # not summed
        self.assertEqual(c['latest']['unit'],'misfires/1000 rev')
        self.assertEqual(len(c['latest']['channels']),2)
        e=next(e for e in r['events'] if e['title'].startswith('Cylinder 3'))
        self.assertEqual(e['source_keys'],['misfire_rate_3','rpm'])
        self.assertEqual(self.check(r,'misfire_total')['latest']['value'],3)
        self.assertEqual(next(e for e in r['events'] if e['key']=='misfire_total')['severity'],'info')
    def warm_trim(self,idx,date,value):
        self.session(idx,date)
        self.flat(idx,'rpm','rpm',1500)
        self.flat(idx,'load','%',20)
        self.flat(idx,'coolant_temp','°F',180)
        self.flat(idx,'stft','%',value)
    def test_baseline_requires_prior_independent_days(self):
        for i in range(1,6):
            self.warm_trim(i,f'2026-12-0{i}',2)
        self.warm_trim(6,'2026-12-06',15)
        r=health.health_report(self.conn)
        c=self.check(r,'short_trim')
        self.assertEqual(c['baseline']['status'],'ready')
        self.assertEqual(c['baseline']['prior_days'],5)
        self.assertEqual(c['baseline']['reference'],2)
        self.assertEqual(c['latest']['value'],15)
        self.assertEqual(c['status'],'review')
        e=next(e for e in r['events'] if e['key']=='short_trim')
        self.assertEqual(e['duration_s'],0)
        self.assertEqual(e['samples'],24)
        self.assertEqual(e['session_id'],6)
        self.assertTrue({'stft','rpm','coolant_temp','load'}<=set(e['source_keys']))
        json.dumps(r,allow_nan=False)
    def test_same_day_undated_and_sparse_not_independent(self):
        for i in range(1,7):self.warm_trim(i,'2026-12-01',2)
        self.warm_trim(7,None,2)
        self.conn.execute("UPDATE sessions SET imported_at='2026-12-04T12:00:00+00:00' WHERE id=7")
        self.warm_trim(8,'2026-12-06',15)
        r=health.health_report(self.conn)
        c=self.check(r,'short_trim')
        self.assertEqual(c['baseline']['status'],'collecting')
        self.assertEqual(c['baseline']['prior_days'],1)
        self.assertFalse(r['events'])
    def test_large_recordings_skip_not_partial(self):
        self.session()
        self.flat(1,'rpm','rpm',900)
        self.flat(1,'boost_gauge','psi',.2)
        with patch.object(health,'SESSION_ROW_LIMIT',10):
            r=health.health_report(self.conn)
        self.assertEqual(r['scope']['skipped_sessions'],1)
        self.assertEqual(r['scope']['analyzed_sessions'],0)
        self.assertEqual(self.check(r,'boost_peak')['status'],'insufficient')


if __name__=='__main__':
    unittest.main()
