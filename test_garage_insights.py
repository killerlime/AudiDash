import sqlite3, tempfile, unittest
from pathlib import Path

from server import Store
from garage_insights import insights_report

class InsightsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.tmp.name))
        self.conn=sqlite3.connect(self.store.db)
        self.conn.row_factory=sqlite3.Row

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def session(self, ident, signals=None, duration=60, start='2026-12-16T10:00:00-06:00', status='completed'):
        ts='2026-12-16T17:00:00+00:00'
        self.conn.execute('INSERT INTO raw_files(id,sha256,filename,path,size_bytes,imported_at) VALUES(?,?,?,?,?,?)',
            (ident,str(ident),'test.brc',str(ident),10,ts))
        self.conn.execute('''INSERT INTO sessions(id,raw_file_id,name,source,status,started_at,duration_s,filename,imported_at)
            VALUES(?,?,?,?,?,?,?,?,?)''',(ident,ident,'Log '+str(ident),'test',status,start,duration,'test.brc',ts))
        for key,label,unit,points in signals or []:
            self.conn.executemany('INSERT INTO samples(session_id,sensor_key,label,unit,elapsed,value) VALUES(?,?,?,?,?,?)',
                                  ((ident,key,label,unit,t,v) for t,v in points))
        self.conn.commit()

    def get(self, **options):
        return insights_report(self.conn,**options)

    def test_empty(self):
        report=self.get(vehicle={'odometer_estimated':True})
        self.assertEqual(report['total'],0)
        self.assertIsNone(report['summary']['metrics']['engine_on_s'])
        self.assertTrue(any('odometer' in m['title'] for m in report['maintenance']))
        self.assertEqual(report['periods']['daily'],[])

    def test_movement_engine_on_boost_temp(self):
        times=range(5)
        self.session(1,[
          ('rpm','Engine RPM','rpm',[(t,2500) for t in times]),
          ('speed','Vehicle speed','km/h',[(t,36) for t in times]),
          ('boost_gauge','Gauge boost','psi',[(t,6) for t in times]),
          ('coolant_temp','Coolant temperature','°C',[(t,90+t) for t in times]),
        ],duration=4)
        s=self.get()['sessions'][0];m=s['metrics']
        self.assertAlmostEqual(m['distance_mi'],4*36*.621371192/3600,5)
        self.assertEqual(m['engine_on_s'],4)
        self.assertEqual(m['idle_s'],0)
        self.assertEqual(m['boost_s'],4)
        self.assertAlmostEqual(m['max_coolant_f'],201.2)
        self.assertEqual(s['context'],'movement_observed')
        self.assertEqual(s['coverage_s']['distance_mi'],4)
        self.assertIsNone(m['cold_starts'])

    def test_partial_logs_and_unknown_units_no_inference(self):
        self.session(1,[
            ('rpm','Engine RPM','rpm',[(0,0),(1,0),(2,0)]),
            ('speed','Vehicle speed','',[(0,0),(1,0),(2,0)]),
            ('boost_gauge','Gauge boost','psi',[(0,-84),(1,-84),(2,-84)]),
            ('raw_instant_engine_power_based_on_fuel_consumption','Instant engine power based on fuel consumption','',[(0,0),(1,0)])],
            duration=2)
        self.session(2,status='pending_decode',duration=None,start=None)
        report=self.get()
        s=next(x for x in report['sessions'] if x['id']==1)
        self.assertEqual(s['context'],'engine_off_observed')
        self.assertEqual(s['metrics']['engine_on_s'],0)
        for k in ('distance_mi','idle_s','boost_s','fuel_gal','fuel_economy_mpg','cold_starts'):
            self.assertIsNone(s['metrics'][k],k)
        pending=next(x for x in report['sessions'] if x['id']==2)
        self.assertTrue(all(v is None for v in pending['metrics'].values()))
        self.assertEqual(report['summary']['counts']['engine_on_s'],1)
        self.assertEqual(report['summary']['aggregated_recordings'],1)

    def test_gap_and_conflicting_samples_are_barriers(self):
        self.session(1,[
            ('rpm','Engine RPM','rpm',[(t,650) for t in [0,1,2,3,10,11,12]]),
            ('speed','Vehicle speed','mph',[(0,36),(1,36),(2,36),(2,0),(3,36),(10,36),(11,36),(12,36)]),
            ('boost_gauge','Gauge boost','psi',[(0,2),(1,2),(2,-84),(3,2),(10,2),(11,2),(12,2)]),
        ],duration=12)
        m=self.get()['sessions'][0]
        self.assertEqual(m['coverage_s']['distance_mi'],3)
        self.assertAlmostEqual(m['metrics']['distance_mi'],.03)
        self.assertEqual(m['metrics']['engine_on_s'],5)
        self.assertEqual(m['metrics']['boost_s'],3)
        self.assertEqual(m['coverage_s']['boost_s'],3)

    def test_unaligned_no_idle_boost(self):
        self.session(1,[
            ('rpm','Engine RPM','rpm',[(t,650) for t in range(4)]),
            ('speed','Vehicle speed','mph',[(t+.5,0) for t in range(4)]),
            ('boost_gauge','Gauge boost','psi',[(t+.5,2) for t in range(4)])],
            duration=4)
        m=self.get()['sessions'][0]['metrics']
        self.assertEqual(m['engine_on_s'],3)
        self.assertEqual(m['distance_mi'],0)
        self.assertIsNone(m['idle_s'])
        self.assertIsNone(m['boost_s'])

    def test_cold_start_only_qualified(self):
        self.session(1,[
            ('rpm','Engine RPM','rpm',[(0,0),(1,0),(2,240),(3,700),(4,720),(5,720)]),
            ('coolant_temp','Coolant temperature','°F',[(2.9,85),(4,86),(5,88)]),
            ('speed','Vehicle speed','mph',[(t,0) for t in range(6)])],duration=5)
        s=self.get()['sessions'][0]
        self.assertEqual(s['metrics']['cold_starts'],1)
        self.assertEqual(s['metrics']['engine_on_s'],2)
        self.assertEqual(s['metrics']['idle_s'],2)
        self.assertEqual(s['starts_with_coolant_evidence'],1)
        self.assertEqual(s['context'],'stationary_engine_running_observed')

    def test_no_cold_start_guessed_from_running_start(self):
        self.session(1,[('rpm','Engine RPM','rpm',[(0,700),(1,700),(2,700)]),
                        ('coolant_temp','Coolant temperature','°F',[(0,60),(1,60),(2,70)])],duration=2)
        self.assertIsNone(self.get()['sessions'][0]['metrics']['cold_starts'])

    def test_fuel_integrates_only_explicit_rate_same_coverage(self):
        times=range(21)
        self.session(1,[
            ('rpm','Engine RPM','rpm',[(t,1500) for t in times]),
            ('speed','Vehicle speed','mph',[(t,60) for t in times]),
            ('raw_engine_fuel_rate','Engine fuel rate','L/h',[(t,2*3.785411784) for t in times])],
            duration=20)
        report=self.get()
        s=report['sessions'][0];m=s['metrics']
        self.assertAlmostEqual(m['fuel_gal'],20*2/3600,5)
        self.assertEqual(m['fuel_economy_mpg'],30)
        self.assertEqual(report['summary']['metrics']['fuel_economy_mpg'],30)
        self.assertEqual(s['coverage_s']['fuel_economy_mpg'],20)

    def test_gallon_unit_ambiguous(self):
        self.session(1,[('raw_engine_fuel_rate','Engine fuel rate','gal/h',[(0,10),(2,10)])],duration=2)
        self.assertIsNone(self.get()['sessions'][0]['metrics']['fuel_gal'])

    def test_overlaps_and_calendar_groups(self):
        self.session(1,[('speed','Vehicle speed','mph',[(0,60),(1,60)])],duration=10,
                     start='2026-12-16T11:00:00-06:00')
        self.session(2,[('speed','Vehicle speed','mph',[(0,60),(1,60)])],duration=20,
                     start='2026-12-16T17:00:05+00:00')
        self.session(3,[('speed','Vehicle speed','mph',[(0,60),(1,60)])],duration=20,
                     start='2026-12-17T11:00:00-06:00')
        r=self.get()
        self.assertEqual(r['summary']['recordings'],3)
        self.assertEqual(r['summary']['aggregated_recordings'],2)
        self.assertEqual(r['summary']['overlapping_recordings_excluded'],[1])
        self.assertEqual(r['summary']['counts']['distance_mi'],2)
        self.assertEqual([p['period'] for p in r['periods']['daily']],['2026-12-17','2026-12-16'])
        self.assertEqual(r['periods']['monthly'][0]['recordings'],2)

    def test_large_recording_rejected_instead_of_partial_analytics(self):
        from unittest.mock import patch
        self.session(1,[('speed','Vehicle speed','mph',[(t,30) for t in range(8)])],duration=8)
        with patch('garage_insights.MAX_ROWS_PER_SESSION',3):
            report=self.get()
        s=report['sessions'][0]
        self.assertTrue(s['sample_budget_exceeded'])
        self.assertEqual(s['metrics']['recorded_s'],8)
        self.assertIsNone(s['metrics']['distance_mi'])
        self.assertEqual(report['summary']['sample_budget_exceeded_sessions'],1)

    def test_insights_use_health_evidence_not_diagnosis(self):
        health={'checks':[{'key':'rail','title':'Rail tracking','status':'review','detail':'Review a paired observation.',
                           'latest':{'session_id':1,'value':-101,'unit':'psi','label':'Pressure error'},
                           'source_keys':['rail_actual','rail_target']}], 'events':[{'severity':'review',
                           'title':'Rail pressure','detail':'Observed tracking deviation.','session_id':1,'source_keys':['rail_actual']}]}
        r=self.get(health=health,due=[{'service':'Engine oil & filter','status':'due_soon',
                                     'status_label':'Estimated due soon','detail':'Approximate mileage.'}])
        q=r['questions'][0]
        self.assertIn('-101 psi',q['answer'])
        self.assertIn('not a confirmed',q['answer'])
        self.assertEqual(q['session_id'],1)
        self.assertEqual(q['chart_keys'],['rail_actual','rail_target'])
        self.assertIn('Estimated due soon',r['questions'][-1]['answer'])
        self.assertTrue(any('Estimated due soon' in x['detail'] for x in r['maintenance']))
        self.assertIn('deterministic',r['notes'][-1])

if __name__=='__main__':unittest.main()
