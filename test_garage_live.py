import datetime as dt
import json
import sqlite3
import unittest
import uuid
from unittest.mock import patch

from garage_live import (
    LiveConflict, LiveValidation, accept_batch, archive_session_id,
    finalized_archive, init_live_schema, live_report, mark_archived,
)

UTC = dt.timezone.utc
T = dt.datetime(2026,12,18,4,30,0,tzinfo=UTC)
RID = str(uuid.UUID(int=1))
OTHER = str(uuid.UUID(int=2))


class LiveStoreTests(unittest.TestCase):
    def setUp(self):
        self.conn=sqlite3.connect(':memory:')
        self.conn.row_factory=sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("CREATE TABLE sessions(id INTEGER PRIMARY KEY, label TEXT)")
        self.conn.execute("INSERT INTO sessions(id,label) VALUES(1,'pre-existing')")
        init_live_schema(self.conn)
        init_live_schema(self.conn)
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def packet(self, seq=0, readings=None, final=False, run_id=RID,
               start='2026-12-18T04:30:00Z'):
        if readings is None:
            readings=[{'elapsed_s':1,'values':{'rpm':800, 'coolant_temp':190,'speed':0}}]
        return {'run_id':run_id,'seq':seq,'started_at':start,'readings':readings,'final':final}

    def accept(self, p, now=T):
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            return accept_batch(self.conn,p,now=now)

    def test_empty_and_additive_schema(self):
        r=live_report(self.conn,now=T)
        self.assertEqual(r['status'],'empty')
        self.assertIsNone(r['run'])
        self.assertEqual(r['metrics'],[])
        self.assertEqual(self.conn.execute("SELECT label FROM sessions WHERE id=1").fetchone()[0],'pre-existing')
        self.assertNotIn('boost_gauge',{x['key'] for x in r['catalog']})
        self.assertIn('map_gauge',{x['key'] for x in r['catalog']})

    def test_retry_and_rewritten_batch_contract(self):
        a=self.accept(self.packet(),T+dt.timedelta(seconds=2))
        self.assertEqual(a['status'],'accepted')
        self.assertEqual(a['next_seq'],1)
        self.assertEqual(a['sample_count'],3)
        b=self.accept(self.packet(),T+dt.timedelta(seconds=4))
        self.assertEqual(b['status'],'duplicate')
        self.assertEqual(b['sample_count'],3)
        r=live_report(self.conn,now=T+dt.timedelta(seconds=4))
        self.assertEqual(r['run']['arrival_age_s'],2.0) # retry is not fresh data
        with self.assertRaises(LiveConflict):
            self.accept(self.packet(readings=[{'elapsed_s':1, 'values':{'rpm':1200}}]))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM live_points").fetchone()[0],3)

    def test_canonical_equivalent_retry(self):
        self.accept(self.packet())
        p=self.packet(start='2026-12-18T04:30:00.000000+00:00')
        p['readings'][0]['elapsed_s']=1.0
        p['readings'][0]['values']['rpm']=800.0
        self.assertEqual(self.accept(p)['status'],'duplicate')

    def test_strict_order_and_chronology(self):
        with self.assertRaises(LiveConflict):
            self.accept(self.packet(seq=1))
        self.accept(self.packet())
        with self.assertRaises(LiveConflict):
            self.accept(self.packet(seq=2))
        with self.assertRaises(LiveConflict):
            self.accept(self.packet(seq=1,readings=[{'elapsed_s':.5,'values':{'rpm':850}}]))
        with self.assertRaises(LiveConflict):
            self.accept(self.packet(seq=1,start='2026-12-18T04:30:01Z'))
        with self.assertRaises(LiveValidation):
            self.accept(self.packet(seq=1,readings=[{'elapsed_s':2,'values':{'rpm':999}},
                  {'elapsed_s':1.2,'values':{'rpm':988}}]))
        self.assertEqual(self.accept(self.packet(seq=1,readings=[{'elapsed_s':2,'values':{'rpm':900}}]))['next_seq'],2)

    def test_finalize_archive_retry_link(self):
        self.accept(self.packet(readings=[{'elapsed_s':1.125,'values':{'rpm':800,'speed':0}},
                                            {'elapsed_s':1.25,'values':{'map_gauge':-6,'rail_abs':2000}}]))
        f=self.packet(seq=1,readings=[],final=True)
        ack=self.accept(f)
        self.assertTrue(ack['finalized'])
        self.assertEqual(ack['sample_count'],4)
        self.assertIsNone(ack['archived_session_id'])
        a=finalized_archive(self.conn,RID)
        b=finalized_archive(self.conn,RID)
        self.assertEqual(a,b)
        data,name,parsed=a
        self.assertIn(RID.encode(),data)
        self.assertIn('Manifold pressure relative to barometric'.encode(),data)
        self.assertTrue(name.endswith('.csv'))
        self.assertEqual(parsed['source'],'android_live_sae')
        self.assertEqual(parsed['started_at'],'2026-12-18T04:30:00.000000Z')
        self.assertIn((1.25,'rail_abs','Fuel rail absolute pressure (SAE)','psi',2000.),parsed['readings'])
        self.assertNotIn('boost_gauge',{x[1] for x in parsed['readings']})
        self.assertEqual(self.accept(f)['status'],'duplicate')
        with self.assertRaises(LiveConflict):
            self.accept(self.packet(seq=2,final=True,readings=[]))
        with self.conn:
            mark_archived(self.conn,RID,1)
            mark_archived(self.conn,RID,1)
        self.assertEqual(archive_session_id(self.conn,RID),1)
        self.assertIsNone(finalized_archive(self.conn,RID))
        self.assertEqual(self.accept(f)['archived_session_id'],1)
        with self.assertRaises(LiveConflict):
            mark_archived(self.conn,RID,2)
        self.assertEqual(live_report(self.conn,now=T)['status'],'finished')

    def test_empty_final(self):
        ack=self.accept(self.packet(final=True,readings=[]))
        self.assertTrue(ack['finalized'])
        self.assertEqual(ack['sample_count'],0)
        self.assertIsNone(finalized_archive(self.conn,RID))
        self.assertEqual(live_report(self.conn,now=T)['status'],'finished')
        with self.assertRaises(LiveConflict):
            mark_archived(self.conn,RID,1)

    def test_last_capture_separate_from_arrival(self):
        self.accept(self.packet(),T+dt.timedelta(seconds=70))
        r=live_report(self.conn,now=T+dt.timedelta(seconds=72))
        self.assertEqual(r['status'],'stale')
        self.assertEqual(r['run']['sample_age_s'],71)
        self.assertEqual(r['run']['arrival_age_s'],2)
        self.assertEqual(r['metrics'][0]['age_s'],71)
        p=self.packet(seq=1,readings=[{'elapsed_s':73,'values':{'rpm':1450}}])
        self.accept(p,T+dt.timedelta(seconds=74))
        r=live_report(self.conn,now=T+dt.timedelta(seconds=78))
        self.assertEqual(r['status'],'live')
        self.assertEqual(r['metrics'][0]['value'],1450)
        self.assertEqual(r['metrics'][0]['age_s'],5)
        self.assertEqual(next(x['age_s'] for x in r['metrics'] if x['key']=='speed'),77)
        self.assertEqual(live_report(self.conn,now=T+dt.timedelta(seconds=90))['status'],'stale')

    def test_future_clock_skew_is_not_fresh(self):
        with self.assertRaises(LiveValidation):
            self.accept(self.packet(readings=[{'elapsed_s':121,'values':{'rpm':900}}]),T)
        self.accept(self.packet(readings=[{'elapsed_s':60,'values':{'rpm':900}}]),T)
        r=live_report(self.conn,now=T)
        self.assertEqual(r['run']['sample_age_s'],-60)
        self.assertEqual(r['status'],'stale')

    def test_old_backlog_does_not_replace_new_run(self):
        self.accept(self.packet(),T+dt.timedelta(seconds=2))
        p=self.packet(run_id=OTHER,start='2026-12-18T04:20:00Z')
        self.accept(p,T+dt.timedelta(seconds=10))
        self.assertEqual(live_report(self.conn,now=T+dt.timedelta(seconds=10))['run']['run_id'],RID)
        r=live_report(self.conn,OTHER,now=T+dt.timedelta(seconds=10))
        self.assertEqual(r['run']['run_id'],OTHER)
        self.assertEqual(r['status'],'stale')
        self.assertEqual(len(r['recent_runs']),2)

    def test_reject_bad_input(self):
        invalids=[
            dict(self.packet(),run_id='../../../file'),
            dict(self.packet(),seq=True),
            dict(self.packet(),started_at='2026-12-18T04:30:00'),
            dict(self.packet(),started_at='2026-02-30T04:30:00Z'),
            dict(self.packet(),readings=[]),
            dict(self.packet(),final='false'),
            dict(self.packet(),junk='secret'),
            self.packet(readings=[{'elapsed_s':0,'values':{'vin':1}}]),
            self.packet(readings=[{'elapsed_s':0,'values':{'latitude':1}}]),
            self.packet(readings=[{'elapsed_s':0,'values':{'rpm':True}}]),
            self.packet(readings=[{'elapsed_s':0,'values':{'rpm':float('nan')}}]),
            self.packet(readings=[{'elapsed_s':0,'values':{'rpm':float('inf')}}]),
            self.packet(readings=[{'elapsed_s':0,'values':{'rpm':-1}}]),
            self.packet(readings=[{'elapsed_s':0,'values':{'rpm':10**400}}]),
            self.packet(readings=[{'elapsed_s':'0','values':{'rpm':0}}]),
            self.packet(readings=[{'elapsed_s':-1,'values':{'rpm':0}}]),
            self.packet(readings=[{'elapsed_s':43201,'values':{'rpm':0}}]),
        ]
        for p in invalids:
            with self.subTest(data=str(p)[:100]),self.assertRaises(LiveValidation):
                self.accept(p)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM live_runs").fetchone()[0],0)

    def test_bounds_and_trace(self):
        import garage_live
        with patch.object(garage_live,'MAX_READINGS',2):
            p=self.packet(readings=[{'elapsed_s':i,'values':{'rpm':800}} for i in range(3)])
            with self.assertRaises(LiveValidation):self.accept(p)
        with patch.object(garage_live,'MAX_BATCH_CELLS',2):
            with self.assertRaises(LiveValidation):self.accept(self.packet())
        self.accept(self.packet())
        with patch.object(garage_live,'MAX_RUN_CELLS',3):
            with self.assertRaises(LiveValidation):
                self.accept(self.packet(seq=1,readings=[{'elapsed_s':2,'values':{'rpm':900}}]))
        with patch.object(garage_live,'MAX_BATCHES',2):
            with self.assertRaises(LiveValidation):self.accept(self.packet(seq=1))
        # Many readings in a narrow window; GET output remains bounded by a
        # hard count and age, retaining actual last samples in order.
        for seq in range(1,5):
            self.accept(self.packet(seq=seq,readings=[
                {'elapsed_s':seq*20+i/100,'values':{'rpm':1000+i}} for i in range(100)
            ]),T+dt.timedelta(seconds=100))
        r=live_report(self.conn,now=T+dt.timedelta(seconds=102))
        points=next(x['points'] for x in r['series'] if x['key']=='rpm')
        self.assertEqual(len(points),250)
        self.assertEqual(points[-1],[80.99,1099])
        self.assertEqual(points,sorted(points))
        json.dumps(r,allow_nan=False)


if __name__=='__main__':
    unittest.main()
