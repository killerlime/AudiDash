"""Synthetic regression tests for speed normalization and archival repair."""
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

from brc_parser import parse_brc
from repair_speed_units import repair
from sensors import normalize_brc_signal
from test_brc_parser import definition, header, point


class SpeedUnitTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.archives=self.root/'raw'
        self.archives.mkdir()
        self.db=self.root/'garage.sqlite3'
        with sqlite3.connect(self.db) as conn:
            conn.executescript("""
              CREATE TABLE raw_files(id INTEGER PRIMARY KEY,sha256 TEXT,filename TEXT,path TEXT,size_bytes INTEGER);
              CREATE TABLE sessions(id INTEGER PRIMARY KEY,raw_file_id INTEGER,status TEXT,
                                    format_source TEXT,name TEXT,sample_count INTEGER);
              CREATE TABLE samples(id INTEGER PRIMARY KEY,session_id INTEGER,sensor_key TEXT,
                                   label TEXT,unit TEXT,elapsed REAL,value REAL);
            """)
        self.data=header()+definition(13,'Vehicle speed','Speed',1)+(
            point(13,1.125,80)+point(13,.5,0)+point(13,1.125,81)+
            definition(12,'Engine RPM','RPM',6)+point(12,.5,900))

    def tearDown(self):
        self.temp.cleanup()

    def record(self,data=None,units=None,rows=None,fmt='car_scanner_brc'):
        if data is None:
            data=self.data
        digest=hashlib.sha256(data).hexdigest()
        archive=self.archives/(digest+'.brc')
        archive.write_bytes(data)
        if rows is None:
            rows=[(1.125,80),(.5,0),(1.125,81)]
        if units is None:
            units=['']*len(rows)
        with sqlite3.connect(self.db) as conn:
            rid=conn.execute('INSERT INTO raw_files(sha256,filename,path,size_bytes) VALUES(?,?,?,?)',
                             (digest,'record.brc','raw\\'+archive.name,len(data))).lastrowid
            sid=conn.execute("INSERT INTO sessions(raw_file_id,status,format_source,name,sample_count) VALUES(?,'completed',?,'Drive',?)",
                             (rid,fmt,len(rows)+1)).lastrowid
            conn.executemany("""INSERT INTO samples(session_id,sensor_key,label,unit,elapsed,value)
                                 VALUES(?,'speed','Vehicle speed',?,?,?)""",
                             [(sid,u,t,v) for u,(t,v) in zip(units,rows)])
            conn.execute("""INSERT INTO samples(session_id,sensor_key,label,unit,elapsed,value)
                            VALUES(?,'rpm','Engine RPM','rpm',.5,900)""",(sid,))
        return sid,archive

    def snapshot(self):
        with sqlite3.connect(self.db) as conn:
            return tuple(conn.execute('SELECT * FROM '+table+' ORDER BY id').fetchall()
                         for table in ('raw_files','sessions','samples'))

    def test_exact_native_speed_normalization(self):
        sid,archive=self.record()
        parsed=parse_brc(archive)
        reading=parsed['readings'][0]
        definition13=parsed['sensors'][13]
        self.assertEqual(normalize_brc_signal(reading,definition13),
                         ('speed','Vehicle speed','mph',80*.621371192))
        # Numeric code 1 alone, a conflicting label, or non-SAE integer
        # value cannot supply the missing unit.
        self.assertEqual(normalize_brc_signal(reading,{**definition13,'format_code':3})[2],'')
        self.assertEqual(normalize_brc_signal(reading,{**definition13,'short_name':'Other'})[2],'')
        self.assertEqual(normalize_brc_signal({**reading,'value':80.1},definition13)[2],'')
        self.assertEqual(normalize_brc_signal({**reading,'value':256},definition13)[2],'')
        self.assertEqual(normalize_brc_signal(reading,{**definition13,'unit':'mph'})[3],80)
        fuel={'sensor_id':230,'label':'Calculated instant fuel rate','unit':None,'value':0.0}
        self.assertEqual(normalize_brc_signal(fuel,{'format_code':12})[2:4],('',0.0))
        distance={'sensor_id':235,'label':'Distance','unit':None,'value':1.0}
        self.assertEqual(normalize_brc_signal(distance,{'format_code':3})[2:4],('',1.0))
        other={'sensor_id':99,'label':'Other value','unit':None,'value':80.0}
        self.assertEqual(normalize_brc_signal(other,{'format_code':1})[2:4],('',80.0))

    def test_dry_run_apply_integrity_and_idempotence(self):
        sid,archive=self.record()
        before=self.snapshot()
        report=repair(self.root)
        self.assertEqual(report['mode'],'dry-run')
        self.assertEqual(report['updated_samples'],0)
        self.assertEqual(report['matched_samples'],3)
        self.assertEqual(before,self.snapshot())
        report=repair(self.root,apply=True)
        self.assertEqual(report['updated_samples'],3)
        after=self.snapshot()
        self.assertEqual(before[:2],after[:2])
        self.assertEqual(before[2][-1],after[2][-1])
        for old,new in zip(before[2][:3],after[2][:3]):
            self.assertEqual(old[:4],new[:4])
            self.assertEqual(old[5],new[5])
            self.assertEqual(new[4],'mph')
            self.assertEqual(new[6],old[6]*.621371192)
        self.assertEqual(archive.read_bytes(),self.data)
        self.assertEqual(repair(self.root,apply=True)['sessions'][0]['status'],'already_mph')
        self.assertEqual(after,self.snapshot())

    def test_reject_mixed_unverified_and_nonmatching_series(self):
        sid,a=self.record(units=['','mph',''])
        self.record(rows=[(1.125,80),(.5,1),(1.125,81)])
        self.record(rows=[(1.1251,80),(.5,0),(1.125,81)])
        self.record(rows=[(1.125,80),(.5,0)])
        data=header()+definition(13,'Vehicle speed','Speed',3)+point(13,.5,0)
        self.record(data,rows=[(.5,0)])
        data=header()+definition(13,'Vehicle speed','Speed',1)+point(13,.5,80.5)
        self.record(data,rows=[(.5,80.5)])
        data=header()+definition(13,'Vehicle speed','Speed',1)+point(13,.5,1)
        self.record(data,rows=[(.5,1)],fmt='car_scanner_csv')
        before=self.snapshot()
        report=repair(self.root,apply=True)
        self.assertEqual(report['updated_samples'],0)
        self.assertEqual([s['status'] for s in report['sessions']],[
            'mixed_or_other_speed_units','sample_timestamp_or_value_mismatch',
            'sample_timestamp_or_value_mismatch','sample_count_mismatch',
            'unverified_or_mixed_archive_speed','unverified_or_mixed_archive_speed'])
        self.assertEqual(before,self.snapshot())

    def test_archive_sha_and_path_guard(self):
        sid,a=self.record()
        a.write_bytes(self.data[:-1]+b'\xff')
        before=self.snapshot()
        self.assertEqual(repair(self.root,apply=True)['sessions'][0]['status'],'archive_integrity_mismatch')
        self.assertEqual(before,self.snapshot())
        a.write_bytes(self.data)
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE raw_files SET path='../untrusted.brc'")
        before=self.snapshot()
        self.assertEqual(repair(self.root,apply=True)['sessions'][0]['status'],'invalid_archive_reference')
        self.assertEqual(before,self.snapshot())

if __name__=='__main__':
    unittest.main()
