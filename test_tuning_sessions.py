"""Synthetic-only performance summary tests; production logs are never modified."""
import tempfile, unittest, json
from unittest.mock import patch
from server import Store
from tuning_sessions import tuning_sessions


class TuningSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=Store(self.temp.name)
        self.serial=0
    def tearDown(self):self.temp.cleanup()
    def add(self,rows,name=None):
        self.serial+=1;name=name or f'synthetic-{self.serial}.csv'
        body=('SECONDS;PID;VALUE;UNITS\n'+'\n'.join(';'.join(map(str,row)) for row in rows)).encode()
        result,code=self.store.import_bytes(body,name)
        self.assertEqual(result['status'],'completed',result)
        return result['session_id']
    def summaries(self):
        with self.store.connection() as conn:result=tuning_sessions(conn)
        json.dumps(result,allow_nan=False)
        return result
    def metrics(self,sid):
        s=next(s for s in self.summaries()['sessions'] if s['id']==sid)
        return s,{m['key']:m for m in s['metrics']}
    def test_empty(self):
        self.assertEqual(self.summaries()['sessions'],[])
        self.assertEqual(self.summaries()['total'],0)
    def test_synchronized_noncoincident_maxima(self):
        sid=self.add([
            (0,'Engine RPM',2000,'rpm'),(.1,'Engine torque',400,'lb-ft'),
            (1,'Engine RPM',3000,'rpm'),(1.1,'Engine torque',350,'lb-ft'),
            (2,'Engine RPM',5000,'rpm'),(2.1,'Engine torque',220,'lb-ft'),
            (0,'SQ5 Gauge Boost',15,'psi'),(1,'SQ5 Gauge Boost',19.5,'psi'),(2,'SQ5 Gauge Boost',18,'psi'),
            (0,'Accelerator pedal position',90,'%'),(1,'Accelerator pedal position',95,'%'),(2,'Accelerator pedal position',90,'%')])
        s,m=self.metrics(sid)
        self.assertEqual(s['context'],'high_demand_observed')
        self.assertEqual(m['peak_torque']['value'],400)
        self.assertEqual(m['peak_power_derived']['value'],209.4)
        self.assertEqual(m['peak_power_derived']['peak_torque_lb_ft'],220)
        self.assertEqual(m['peak_power_derived']['peak_rpm'],5000)
        self.assertEqual(m['peak_power_derived']['samples'],3)
        self.assertEqual(m['peak_power_derived']['max_pair_gap_s'],.1)
        self.assertIsNone(m['peak_power_derived']['recorded_at']) # relative times only
        self.assertEqual(m['peak_boost']['value'],19.5)
        self.assertEqual(m['peak_rpm']['value'],5000)
        self.assertIn('engine_torque',s['chart_keys'])
        self.assertIn('rpm',m['peak_power_derived']['source_keys'])
        traces={r['key']:r for r in s['traces']}
        self.assertEqual(traces['power_derived']['samples'],3)
        self.assertAlmostEqual(traces['power_derived']['points'][2][1],209.44,places=1)
        self.assertEqual(traces['torque']['points'][0],[2000,400,.1,None])
        self.assertEqual(traces['boost']['points'][1],[3000,19.5,1,None])
    def test_off_engine_and_unknown_rpm(self):
        sid=self.add([(t,'Engine RPM',0,'rpm') for t in range(3)]+[(t,'Engine torque',700,'lb-ft') for t in range(3)]+[(t,'SQ5 Gauge Boost',20,'psi') for t in range(3)])
        s,m=self.metrics(sid);self.assertEqual(m,{})
        self.assertEqual(s['context'],'unavailable')
        self.assertEqual(s['traces'],[])
        sid=self.add([(t,'Engine torque',300,'lb-ft') for t in range(3)])
        self.assertEqual(self.metrics(sid)[1],{})
    def test_invalid_labels_and_units_excluded(self):
        sid=self.add([(t,'Engine RPM',600,'rpm') for t in range(3)]+[(t,'Engine torque',50,'%') for t in range(3)]+
            [(t,'Engine torque requested',500,'lb-ft') for t in range(3)]+[(t,'Gearbox torque requested',500,'lb-ft') for t in range(3)]+
            [(t,'Instant engine power (based on fuel consumption)',0,'') for t in range(3)]+[(t,'SQ5 Gauge Boost',-84.6,'psi') for t in range(3)])
        s,m=self.metrics(sid);self.assertEqual(set(m),{'peak_rpm'})
        self.assertTrue(any('no verified power unit' in note for note in s['notes']))
        self.assertEqual(s['traces'],[])
    def test_stale_pairs_cross_sessions_duplicate(self):
        sid=self.add([(t,'Engine RPM',2100,'rpm') for t in range(3)]+[(t+.6,'Engine torque',300,'lb-ft') for t in range(3)])
        self.assertNotIn('peak_power_derived',self.metrics(sid)[1])
        sid2=self.add([(t,'Engine RPM',5000,'rpm') for t in range(3)])
        self.assertNotIn('peak_power_derived',self.metrics(sid2)[1])
        sid3=self.add([(0,'Engine RPM',3200,'rpm'),(1,'Engine RPM',3200,'rpm'),(2,'Engine RPM',3200,'rpm'),
                       (0,'Engine torque',200,'lb-ft'),(0,'Engine torque',200,'lb-ft'),(.1,'Engine torque',201,'lb-ft'),(.2,'Engine torque',202,'lb-ft')])
        self.assertNotIn('peak_power_derived',self.metrics(sid3)[1])
    def test_explicit_power_and_torque_units(self):
        sid=self.add([(t,'Engine RPM',600,'rpm') for t in range(3)]+[(t,'Engine torque',70,'N·m') for t in range(3)]+
            [(t,'Engine power',4,'kW') for t in range(3)]+[(t,'Instant engine power (based on fuel consumption)',5,'hp') for t in range(3)])
        s,m=self.metrics(sid)
        self.assertEqual(m['peak_torque']['value'],51.6)
        self.assertEqual(m['peak_power_derived']['value'],5.9)
        self.assertEqual(m['peak_power_reported']['value'],5.4)
        self.assertEqual(m['peak_power_fuel_model']['value'],5)
        self.assertIn('unvalidated',m['peak_power_fuel_model']['notes'].replace('not validated','unvalidated'))
        self.assertEqual(s['context'],'engine_running')
        self.assertTrue(any('No verified high-demand' in n for n in s['notes']))
        self.assertNotIn('power_fuel_model',{r['key'] for r in s['traces']})
    def test_context_gear_and_units(self):
        rows=[]
        for t in (0,1,2,3):
            rows.extend([(t,'Engine RPM',800+100*t,'rpm'),(t,'Engine torque',50+t,'lb-ft'),
                         (t,'Intake air temperature',20+t,'°C'),(t,'Ignition timing advance',5+t,'°'),
                         (t,'Fuel rail pressure actual',1000+t,'psi'),(t,'Fuel rail pressure target',2000+t,'raw'),
                         (t+.1,'Selected gear',2 if t<2 else (3 if t==2 else 0),'')])
        sid=self.add(rows)
        s,_=self.metrics(sid)
        traces={r['key']:r for r in s['traces']}
        self.assertEqual([v[3] for v in traces['torque']['points']],[2,2,3,None])
        self.assertEqual(traces['iat']['points'][0][1],68)
        self.assertIn('ignition_timing',traces)
        self.assertIn('rail_actual',traces)
        self.assertNotIn('rail_target',traces)
        self.assertIn('gear',traces['torque']['source_keys'])
    def test_trace_bounded_and_extrema_retained(self):
        from tuning_sessions import TRACE_POINT_LIMIT
        rows=[]
        for n in range(500):
            t=n*.3
            rows.extend([(t,'Engine RPM',800+n*5,'rpm'),
                         (t,'Engine torque',700 if n==377 else 20+n/10,'lb-ft')])
        s,_=self.metrics(self.add(rows))
        trace=next(t for t in s['traces'] if t['key']=='torque')
        self.assertLessEqual(trace['shown'],TRACE_POINT_LIMIT)
        self.assertEqual(trace['samples'],500)
        self.assertEqual(trace['points'][0][:2],[800,20])
        self.assertEqual(trace['points'][-1][:2],[3295,69.9])
        self.assertTrue(any(p[1]==700 for p in trace['points']))
    def test_archive_and_limit(self):
        self.store.import_bytes(b'unknown','x.brc')
        out=self.summaries();self.assertEqual(out['total'],1)
        self.assertEqual(out['sessions'][0]['metrics'],[])
        self.assertTrue(out['sessions'][0]['notes'])
    def test_relevant_work_budgets_never_report_partial_peaks(self):
        old=self.add([(t,'Engine RPM',900+t,'rpm') for t in range(3)])
        big=self.add([(t,'Engine RPM',1500+t,'rpm') for t in range(12)])
        recent=self.add([(t,'Engine RPM',1800+t,'rpm') for t in range(3)])
        with patch('tuning_sessions.MAX_RELEVANT_ROWS_PER_SESSION',7), patch('tuning_sessions.MAX_RELEVANT_ROWS_TOTAL',12):
            result=self.summaries()
        sessions={s['id']:s for s in result['sessions']}
        self.assertTrue(sessions[recent]['metrics'])
        self.assertEqual(sessions[big]['analysis_skip_reason'],'session_row_budget')
        self.assertEqual(sessions[old]['analysis_skip_reason'],'request_row_budget')
        self.assertEqual(sessions[big]['relevant_rows_examined'],7)
        for sid in (big,old):
            self.assertEqual(sessions[sid]['metrics'],[])
            self.assertEqual(sessions[sid]['traces'],[])
            self.assertTrue(any('budget' in note for note in sessions[sid]['notes']))
        self.assertEqual(result['work_budget']['relevant_rows_examined'],12)
        self.assertEqual(result['work_budget']['sessions_skipped'],2)

if __name__=='__main__':unittest.main()
