"""Overview regression checks; all fixtures are isolated."""
import unittest, tempfile, threading, http.client, json
from unittest.mock import patch
from server import Store, Handler
from http.server import ThreadingHTTPServer

class OverviewPerformanceTests(unittest.TestCase):
    def test_latest_and_deferred_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=Store(tmp)
            r,status=store.import_bytes(b'Time (s),Engine RPM (rpm),Oil temperature (C)\n0,1200,40\n1,1500,45\n','drive_2026-12-17_153000.csv')
            self.assertEqual(status,201)
            with store.connection() as c:
                c.execute("INSERT INTO samples(session_id,sensor_key,label,unit,elapsed,value) VALUES(?,?,?,?,?,?)",(r['session_id'],'rpm','Tie winner','rpm',1,1600))
            full=store.overview()
            self.assertEqual({x['key']:x['value'] for x in full['latest']}['rpm'],1600)
            self.assertEqual(len(full['latest']),2)
            self.assertEqual(full['stats']['samples'],5)
            with patch.object(store,'health',side_effect=AssertionError('Deferred health must not run')):
                fast=store.overview(include_findings=False)
            self.assertIsNone(fast['findings'])
            self.assertEqual({**fast,'findings':full['findings']},full)

class OverviewHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.server.store=Store(self.temp.name)
        self.port=self.server.server_address[1]
        self.server.allowed_hosts={f'127.0.0.1:{self.port}'}
        self.server.tailnet_hosts=set()
        self.server.tailnet_user=''
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.temp.cleanup()
    def call(self,method,path):
        c=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5)
        c.request(method,path)
        r=c.getresponse();out=(r.status,json.loads(r.read()));c.close();return out
    def test_fast_overview(self):
        with patch.object(self.server.store,'health',side_effect=AssertionError('Deferred health must not run')):
            status,fast=self.call('GET','/api/overview?include_findings=0')
        self.assertEqual(status,200)
        self.assertIsNone(fast['findings'])
        status,full=self.call('GET','/api/overview')
        self.assertEqual(status,200)
        self.assertIsInstance(full['findings'],list)
        self.assertEqual({**fast,'findings':full['findings']},full)

