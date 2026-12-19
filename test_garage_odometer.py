"""Synthetic-only tests for local, explicitly verified odometer promotion."""
import copy
import datetime as dt
import json
from pathlib import Path
import struct
import tempfile
import unittest
import uuid

import garage_live
import garage_odometer
from brc_parser import MAGIC
from server import Store
from test_brc_parser import definition, point, text

UTC=dt.timezone.utc
SID=12345
LABEL='Synthetic cluster distance'
SHORT='Synthetic total'
CODE=25
MILES=32123
PROFILE='Synthetic known vehicle profile'


class OdometerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=Store(self.temp.name)
        self.path=Path(self.temp.name)/garage_odometer.CONFIG
        self.start=(dt.datetime.now(UTC)-dt.timedelta(minutes=3)).replace(microsecond=0)
        anchor=self.start-dt.timedelta(seconds=30)
        # A pre-existing actual mileage before provenance metadata migration,
        # matching the verified local configuration's explicit anchor value.
        self.store.update_vehicle({'odometer':MILES,'notes':'Owner notes','reminder_miles':145})
        with self.store.connection() as c:
            v=self.store.vehicle(c)
            for k in ('odometer_source','odometer_observed_at','odometer_session_id'):
                v.pop(k,None)
            self.store.save_vehicle(c,v)
        self.policy={
            'version':1,'anchor_at':anchor.isoformat(),'anchor_miles':MILES,
            'display_rounding':'nearest',
            'brc':{'sensor_id':SID,'label':LABEL,'short_name':SHORT,'format_code':CODE,
                   'unit':None,'profile':PROFILE,'scale_to_miles':0.001,
                   'verified_at':(self.start+dt.timedelta(seconds=1)).isoformat()},
            'companion':{'verified_at':(self.start+dt.timedelta(seconds=1)).isoformat()}
        }
    def tearDown(self):
        self.temp.cleanup()
    def vehicle(self):
        with self.store.connection() as c:return self.store.vehicle(c)
    def write_policy(self, p=None):
        self.path.write_text(json.dumps(self.policy if p is None else p))
    def brc(self, pairs=None, sid=SID, label=LABEL, short=SHORT, code=CODE, profile=PROFILE, start=None):
        local=(start or self.start).astimezone().replace(tzinfo=None)
        elapsed=local-dt.datetime(1,1,1)
        ticks=(elapsed.days*86400+elapsed.seconds)*10_000_000+elapsed.microseconds*10
        header=(text(MAGIC)+struct.pack('<i',2)+text('SYNTHETIC_VIN')
              +text('Synthetic car')+text(profile)+text('Synthetic adapter')+struct.pack('<q',ticks))
        pairs=pairs if pairs is not None else [(1.5,MILES+0.01),(2.5,MILES+0.01)]
        return (header+definition(sid,label,short,code)+
                b''.join(point(sid,seconds,val*1000) for seconds,val in pairs))
    def record(self, **kwargs):
        result,code=self.store.import_bytes(self.brc(**kwargs),'fixture.brc','wifi-adb')
        self.assertEqual(code,201)
        self.assertEqual(result['status'],'completed')
        return result['session_id']
    def live(self, pairs=None, start=None):
        pairs=pairs if pairs is not None else [(1.5,MILES),(2.5,MILES)]
        packet={'run_id':str(uuid.uuid4()),'seq':0,'started_at':(start or self.start).isoformat(),
            'readings':[{'elapsed_s':seconds,'values':{'odometer_mi':value,'rpm':0}} for seconds,value in pairs],
            'final':True}
        with self.store.connection() as c:
            c.execute('BEGIN IMMEDIATE')
            garage_live.accept_batch(c,packet)
        return self.store.archive_live(packet['run_id'])
    def test_disabled_and_malformed(self):
        for p in (None,{}, {'version':0}, {**self.policy,'anchor_at':'not-a-utc-date'}):
            if p is not None:self.write_policy(p)
            v=self.vehicle()
            self.assertFalse(v['odometer_auto_enabled'])
            self.assertEqual(v['odometer'],MILES)
            self.assertEqual(v['odometer_source'],'manual')
        self.record()
        self.live()
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
    def test_brc_exact_match_and_recorded_provenance(self):
        self.write_policy()
        sid=self.record(pairs=[(0.25,MILES-123),(1.5,MILES+0.3),(2.5,MILES+0.31)])
        v=self.vehicle()
        self.assertEqual(v['odometer'],MILES)
        self.assertFalse(v['odometer_estimated'])
        self.assertEqual(v['odometer_source'],'car_scanner_cluster')
        self.assertEqual(v['odometer_session_id'],sid)
        self.assertEqual(dt.datetime.fromisoformat(v['odometer_observed_at']), self.start+dt.timedelta(seconds=2.5))
        self.assertTrue(v['odometer_auto_enabled'])
        self.assertEqual(v['notes'],'Owner notes')
        self.assertEqual(v['reminder_miles'],145)
        self.assertIn(garage_odometer.KEY,{s['key'] for s in self.store.sensors(sid)})
        self.assertEqual(self.store.overview()['stats']['sessions'],1)
    def test_wrong_channel_not_promoted(self):
        self.write_policy()
        for kwargs in ({'sid':SID+1},{'label':'Trip distance'},{'short':'trip'},
                       {'code':CODE+1},{'profile':'Other vehicle profile'},{'label':LABEL+' (km)'}):
            with self.subTest(kwargs=kwargs):
                self.record(**kwargs)
                self.assertEqual(self.vehicle()['odometer_source'],'manual')
        result,status=self.store.import_bytes(self.brc(),'manual.brc','manual')
        self.assertEqual(status,201)
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
        raw=b'Time (s),Instrument cluster odometer (mi)\n0,32124\n1,32124\n'
        self.store.import_bytes(raw,'manual.csv','wifi-adb')
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
    def test_unconfirmed_and_implausible_values_not_promoted(self):
        self.write_policy()
        for pairs in ([(1.5,MILES)],[(1.5,MILES),(1.5,MILES)],
                      [(1.5,MILES+.2),(2.5,MILES+.1)],[(1.5,MILES),(2.5,MILES+50)],
                      [(1.5,MILES-5),(2.5,MILES-5)],[(1.5,MILES+50),(2.5,MILES+50)]):
            with self.subTest(pairs=pairs):
                self.record(pairs=pairs)
                self.assertEqual(self.vehicle()['odometer_source'],'manual')
        self.record(start=dt.datetime.now(UTC)+dt.timedelta(minutes=5))
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
        self.record(start=self.start-dt.timedelta(minutes=10))
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
    def test_live_and_manual_metadata_lifecycle(self):
        self.write_policy()
        sid=self.live(pairs=[(1.5,MILES+.55),(2.5,MILES+.55)])
        v=self.vehicle()
        self.assertEqual(v['odometer'],MILES+1)
        self.assertEqual(v['odometer_source'],'android_live_cluster')
        self.assertEqual(v['odometer_session_id'],sid)
        self.assertEqual(self.store.archive_live(str(uuid.uuid4())),None)
        self.store.update_vehicle({'notes':'Updated note','odometer':MILES+1,
            'odometer_estimated':False,'odometer_source':'forged','odometer_session_id':42})
        self.assertEqual(self.vehicle()['odometer_session_id'],sid)
        self.assertEqual(self.vehicle()['odometer_observed_at'],v['odometer_observed_at'])
        # Stale same-mileage observations and new lower observations are not
        # allowed to replace provenance.
        self.live(pairs=[(1.5,MILES+.9),(2.5,MILES+.9)])
        self.live(pairs=[(1.5,MILES),(2.5,MILES)],start=self.start+dt.timedelta(seconds=10))
        self.assertEqual(self.vehicle()['odometer_session_id'],sid)
        self.store.update_vehicle({'odometer':MILES+3})
        v=self.vehicle()
        self.assertEqual(v['odometer_source'],'manual')
        self.assertIsNone(v['odometer_session_id'])
        self.assertIsNotNone(v['odometer_observed_at'])
        self.live(pairs=[(1.5,MILES+4),(2.5,MILES+4)],start=self.start+dt.timedelta(seconds=20))
        self.assertEqual(self.vehicle()['odometer'],MILES+3)
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
    def test_reconcile_exact_prior_archive_and_integrity(self):
        sid=self.record()
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
        self.write_policy()
        preview=self.store.reconcile_odometer(sid)
        self.assertTrue(preview['eligible'])
        self.assertFalse(preview['applied'])
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
        old_sensors=self.store.sensors(sid)
        self.assertTrue(self.store.reconcile_odometer(sid,apply=True)['applied'])
        self.assertEqual(self.vehicle()['odometer_session_id'],sid)
        self.assertEqual(self.store.sensors(sid),old_sensors)
        self.assertFalse(self.store.reconcile_odometer(sid,apply=True)['applied'])
        raw=next(self.store.archives.glob('*.brc'))
        raw.write_bytes(raw.read_bytes()[:-1]+b'X')
        with self.assertRaises(ValueError):self.store.reconcile_odometer(sid)
    def test_reconcile_provisional_live_requires_validated_policy(self):
        sid=self.live(pairs=[(1.5,MILES+.65),(2.5,MILES+.65)])
        raw=next(self.store.archives.glob('*.csv'))
        original=raw.read_bytes()
        original_history=self.store.sensors(sid)
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
        self.assertFalse(self.store.reconcile_odometer(sid,apply=True)['applied'])
        self.write_policy()
        preview=self.store.reconcile_odometer(sid)
        self.assertTrue(preview['eligible'])
        self.assertFalse(preview['applied'])
        self.assertEqual(preview['proposed']['odometer_source'],'android_live_cluster')
        self.assertEqual(preview['proposed']['odometer_session_id'],sid)
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
        self.assertTrue(self.store.reconcile_odometer(sid,apply=True)['applied'])
        v=self.vehicle()
        self.assertEqual(v['odometer_source'],'android_live_cluster')
        self.assertEqual(v['odometer_session_id'],sid)
        self.assertEqual(v['odometer'],MILES+1)
        self.assertFalse(self.store.reconcile_odometer(sid,apply=True)['applied'])
        self.assertEqual(raw.read_bytes(),original)
        self.assertEqual(self.store.sensors(sid),original_history)
    def test_reconcile_live_archive_and_run_integrity(self):
        sid=self.live()
        self.write_policy()
        raw=next(self.store.archives.glob('*.csv'))
        original=raw.read_bytes()
        raw.write_bytes(original[:-1]+b'X')
        with self.assertRaises(ValueError):self.store.reconcile_odometer(sid)
        raw.write_bytes(original)
        with self.store.connection() as c:
            c.execute("UPDATE live_points SET value=value+1 WHERE sensor_key='odometer_mi'")
        with self.assertRaises(ValueError):self.store.reconcile_odometer(sid)
        with self.store.connection() as c:
            c.execute("UPDATE live_points SET value=value-1 WHERE sensor_key='odometer_mi'")
            c.execute("UPDATE samples SET value=value+1 WHERE session_id=? AND sensor_key='odometer_mi'",(sid,))
        with self.assertRaises(ValueError):self.store.reconcile_odometer(sid)
        with self.store.connection() as c:
            c.execute("UPDATE samples SET value=value-1 WHERE session_id=? AND sensor_key='odometer_mi'",(sid,))
            c.execute("UPDATE live_runs SET finalized=0 WHERE archived_session_id=?",(sid,))
        with self.assertRaises(ValueError):self.store.reconcile_odometer(sid)
        with self.store.connection() as c:
            c.execute("UPDATE live_runs SET finalized=1 WHERE archived_session_id=?",(sid,))
        self.assertTrue(self.store.reconcile_odometer(sid)['eligible'])
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
    def test_reconcile_live_no_matching_run_or_stale_observable(self):
        sid=self.live()
        self.write_policy()
        self.store.update_vehicle({'odometer':MILES+1})
        self.assertFalse(self.store.reconcile_odometer(sid,apply=True)['eligible'])
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
        with self.store.connection() as c:
            c.execute('UPDATE live_runs SET archived_session_id=NULL WHERE archived_session_id=?',(sid,))
        with self.assertRaises(ValueError):self.store.reconcile_odometer(sid)
        result,_=self.store.import_bytes(b'Time (s),Engine RPM (rpm)\n0,900\n1,1000\n','fake-live.csv','android-live')
        fake_sid=result['session_id']
        with self.store.connection() as c:
            c.execute("UPDATE sessions SET format_source='android_live_sae' WHERE id=?",(fake_sid,))
        with self.assertRaises(ValueError):self.store.reconcile_odometer(fake_sid,apply=True)
    def test_manual_estimate_and_anchor_conflict(self):
        self.write_policy()
        self.store.update_vehicle({'odometer_estimated':True})
        self.record()
        self.live()
        self.assertEqual(self.vehicle()['odometer_source'],'estimated')
        self.store.update_vehicle({'odometer':MILES+50})
        self.live(start=self.start+dt.timedelta(seconds=10))
        self.assertEqual(self.vehicle()['odometer'],MILES+50)
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
    def test_each_source_requires_own_verified_policy(self):
        policy=copy.deepcopy(self.policy)
        policy['companion']=None
        self.write_policy(policy)
        self.live()
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
        policy['brc']=None
        policy['companion']=self.policy['companion']
        self.write_policy(policy)
        self.record()
        self.assertEqual(self.vehicle()['odometer_source'],'manual')
    def test_cluster_display_floor(self):
        self.policy['display_rounding']='floor'
        self.write_policy()
        self.live(pairs=[(1.5,MILES+.75),(2.5,MILES+.75)])
        self.assertEqual(self.vehicle()['odometer'],MILES)
        self.assertEqual(self.vehicle()['odometer_source'],'android_live_cluster')


if __name__=='__main__':
    unittest.main()
