"""Isolated synthetic fixtures. No production vehicle data is created."""
import datetime as dt, http.client, json, tempfile, threading, unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from server import Store, Handler
from test_brc_parser import header, definition, point

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.s=Store(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def test_empty_and_maintenance(self):
        o=self.s.overview()
        self.assertEqual(o['stats']['samples'],0)
        self.assertIsNone(o['vehicle']['odometer'])
        self.assertTrue(all(d['status']=='unknown' for d in o['due']))
        self.s.update_vehicle({'odometer':50500,'reminder_miles':500})
        r=self.s.add_maintenance({'date':dt.date.today().isoformat(),'odometer':40000,'service':'Oil change'})
        self.assertEqual(self.s.maintenance()['due'][0]['status'],'overdue')
        self.assertTrue(self.s.remove_maintenance(r['id']))
        self.assertEqual(self.s.maintenance()['due'][0]['status'],'unknown')
        with self.assertRaises(ValueError):self.s.update_vehicle({'odometer':float('nan')})
    def test_csv_wide(self):
        data=b'Time (s),Engine RPM (rpm),Rail actual (kPa),Rail target (psi),Oil temperature (C),Latitude\n0,2300,10000,1500,30,45\n0.5,2350,10100,1500,32,46\n1,2400,10200,1600,33,47\n'
        r,status=self.s.import_bytes(data,'../../drive_2026-12-17_153000.csv')
        self.assertEqual(status,201);self.assertEqual(r['status'],'completed')
        self.assertEqual(r['samples'],12)
        rows=self.s.sensors(r['session_id'])
        bykey={x['key']:x for x in rows}
        self.assertAlmostEqual(bykey['rail_actual']['min'],1450.3773773)
        self.assertEqual(bykey['rail_target']['unit'],'psi')
        self.assertFalse(any('latitude' in x['key'] for x in rows))
        self.assertEqual(self.s.series(r['session_id'],['rpm'])[0]['points'][-1],[1.0,2400.0])
        self.assertEqual(self.s.overview()['stats']['samples'],12)
        raw=list((Path(self.temp.name)/'raw').glob('*.csv'))[0]
        self.assertEqual(raw.read_bytes(),data)
        self.assertEqual(self.s.import_bytes(data,'same.csv')[0]['status'],'duplicate')
    def test_long(self):
        data=b'SECONDS;PID;VALUE;UNITS\n0;Engine RPM;1200;rpm\n0,5;Engine oil temperature;40;C\n1;SQ5 Gauge Boost;0;psi\n1,5;SQ5 Lambda Actual;1,02;\n'
        r,status=self.s.import_bytes(data,'relative.csv')
        self.assertEqual(r['status'],'completed')
        self.assertIsNone(self.s.sessions()[0]['started_at'])
        self.assertEqual(self.s.overview()['stats']['samples'],4)
        self.assertEqual(self.s.series(r['session_id'],['oil_temp'])[0]['points'],[[0.5,104.0]])
    def test_brc_units(self):
        raw=(header()+definition(162,'Fuel rail pressure A','',5)+point(162,0,10000)
             +definition(14280060,'Fuel pressure target','',74)+point(14280060,0,10)
             +definition(100004,'SQ5 Rail Target PSI','',0)+point(100004,.1,1450)
             +definition(5,'Engine coolant temperature','',15)+point(5,.25,43)
             +definition(69,'Fuel air equivalence ratio','',0)+point(69,.5,14.63)
             +definition(100002,'SQ5 Lambda Actual','',0)+point(100002,.5,1.0))
        r,status=self.s.import_bytes(raw,'log.brc')
        self.assertEqual(r['status'],'completed',r)
        rows={x['key']:x for x in self.s.sensors(r['session_id'])}
        self.assertAlmostEqual(rows['rail_actual']['min'],1450.3773773)
        self.assertAlmostEqual(rows['rail_target_native']['min'],1450.3773773)
        self.assertEqual(rows['rail_target']['min'],1450)
        self.assertEqual(rows['lambda_actual']['min'],1)
        self.assertEqual(rows['afr_gasoline_69']['min'],14.63)
        self.assertAlmostEqual(rows['coolant_temp']['min'],109.4)
        self.assertEqual(self.s.import_bytes(b'unknown','unknown.brc')[0]['status'],'pending_decode')
    def test_sync(self):
        self.assertEqual(self.s.sync()['status'],'idle')
        self.assertEqual(self.s.request_sync()['status'],'queued')
    def test_failure_archived(self):
        r,status=self.s.import_bytes(b'invalid format','bad.csv')
        self.assertEqual(r['status'],'failed_decode')
        self.assertEqual(self.s.overview()['stats']['raw_files'],1)

class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.server.store=Store(self.temp.name)
        self.port=self.server.server_address[1]
        self.host='127.0.0.1:'+str(self.port)
        self.proxy='private.example.ts.net'
        self.server.allowed_hosts={self.host,self.proxy}
        self.server.tailnet_hosts={self.proxy}
        self.server.tailnet_user='owner@example.com'
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.temp.cleanup()
    def call(self,method,path,headers=None,body=None):
        c=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5)
        c.request(method,path,body=body,headers=headers or {})
        r=c.getresponse();out=(r.status,json.loads(r.read()));c.close();return out
    def test_access(self):
        self.assertEqual(self.call('GET','/api/overview')[0],200)
        self.assertEqual(self.call('GET','/api/overview',{'Host':'evil.com'})[0],403)
        self.assertEqual(self.call('POST','/api/sync/now',{'Origin':'https://evil.com'})[0],403)
        self.assertEqual(self.call('GET','/api/overview',{'Host':self.proxy})[0],403)
        auth={'Host':self.proxy,'Tailscale-User-Login':'Owner@Example.com'}
        self.assertEqual(self.call('GET','/api/overview',auth)[0],200)
        self.assertEqual(self.call('POST','/api/sync/now',{**auth,'Origin':'https://'+self.proxy})[0],202)
        self.assertEqual(self.call('POST','/api/sync/now',{**auth,'Origin':'https://evil.com'})[0],403)
        self.assertEqual(self.call('GET','/api/overview',{'Host':self.host,'X-Forwarded-Host':self.proxy,'Tailscale-User-Login':'Owner@Example.com'})[0],200)
        self.assertEqual(self.call('GET','/api/overview',{'Host':self.host,'X-Forwarded-Host':'evil.com'})[0],403)
        self.assertEqual(self.call('POST','/api/sync/now',{'Sec-Fetch-Site':'cross-site'})[0],403)
    def test_tuning_reference_and_private_sessions(self):
        status, ref=self.call('GET','/api/tuning')
        self.assertEqual(status,200)
        self.assertEqual(ref['ecu']['metrics'][0]['tuned'],491)
        self.assertEqual(ref['ecu']['wheel_metrics'][0]['tuned'],447)
        self.assertEqual(ref['tcu']['metrics'],[])
        status, data=self.call('GET','/api/tuning-sessions')
        self.assertEqual(status,200)
        self.assertEqual(data['total'],0)
        self.assertEqual(data['sessions'],[])
        self.assertEqual(self.call('GET','/api/tuning-sessions',{'Host':self.proxy})[0],403)
        auth={'Host':self.proxy,'Tailscale-User-Login':'owner@example.com'}
        self.assertEqual(self.call('GET','/api/tuning-sessions',auth)[0],200)
        self.assertEqual(self.call('PUT','/api/tuning',{'Content-Type':'application/json'},b'{}')[0],404)
    def test_new_garage_endpoints_private_and_validated(self):
        auth={'Host':self.proxy,'Tailscale-User-Login':'owner@example.com'}
        for resource in ('garage-health','insights','fuel','ownership'):
            with self.subTest(resource=resource):
                path='/api/'+resource
                self.assertEqual(self.call('GET',path)[0],200)
                self.assertEqual(self.call('GET',path,{'Host':self.proxy})[0],403)
                self.assertEqual(self.call('GET',path,auth)[0],200)
                self.assertEqual(self.call('GET',path,{'Host':'public.invalid'})[0],403)
        header={**auth,'Origin':'https://'+self.proxy,'Content-Type':'application/json'}
        day=dt.date.today().isoformat()
        fill={'date':day,'gallons':10,'odometer':12345,'cost':30,'full_tank':True,'fuel_ethanol_pct':75,
              'fuel_ethanol_source':'tested'}
        payload=json.dumps(fill).encode()
        self.assertEqual(self.call('POST','/api/fuel',{**header,'Origin':'https://evil.com'},payload)[0],403)
        self.assertEqual(self.call('POST','/api/fuel',{'Host':self.proxy,'Content-Type':'application/json'},payload)[0],403)
        self.assertEqual(self.call('POST','/api/fuel',header,json.dumps({**fill,'gallons':-1}).encode())[0],400)
        self.assertEqual(self.call('POST','/api/fuel',header,payload)[0],201)
        actual=self.call('GET','/api/fuel',auth)[1]
        self.assertEqual(actual['summary']['fillup_count'],1)
        self.assertIsNone(actual['fillups'][0]['blend_ethanol_pct'])
        entry={'date':day,'category':'part','title':'Synthetic fixture only','cost':25}
        self.assertEqual(self.call('POST','/api/ownership',header,json.dumps(entry).encode())[0],201)
        actual=self.call('GET','/api/ownership',auth)[1]
        self.assertEqual(actual['summary']['record_count'],1)
        for resource in ('garage-health','insights'):
            self.assertEqual(self.call('POST','/api/'+resource,header,b'{}')[0],404)
        self.assertEqual(self.call('GET','/api/overview')[1]['stats']['samples'],0)
    def test_schedule_override_roundtrip(self):
        status,out=self.call('PUT','/api/vehicle',{'Content-Type':'application/json'},b'{"schedule_overrides":{"Engine oil & filter":{"miles":5000}}}')
        self.assertEqual(status,200)
        self.assertEqual(out['schedule_overrides']['Engine oil & filter']['miles'],5000)
        self.assertEqual(self.call('GET','/api/maintenance')[1]['schedule'][0]['miles'],5000)
        status,out=self.call('PUT','/api/vehicle',{'Content-Type':'application/json'},b'{"schedule_overrides":{}}')
        self.assertEqual(status,200)
        self.assertEqual(self.call('GET','/api/maintenance')[1]['schedule'][0]['miles'],10000)
    def test_live_batch_to_archive_integration(self):
        import uuid
        auth={'Host':self.proxy,'Tailscale-User-Login':'owner@example.com',
              'Origin':'https://'+self.proxy,'Content-Type':'application/json'}
        self.assertEqual(self.call('GET','/api/live',{'Host':self.proxy})[0],403)
        self.assertEqual(self.call('GET','/api/live',auth)[0],200)
        rid=str(uuid.uuid4())
        start=dt.datetime.now(dt.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')
        packet={'run_id':rid,'seq':0,'started_at':start,'readings':[
            {'elapsed_s':0.125,'values':{'rpm':800,'speed':0,'map_abs':12.0}},
            {'elapsed_s':1.125,'values':{'rpm':900,'speed':5,'map_abs':15.0}}
        ],'final':False}
        send=lambda p,headers=auth:self.call('POST','/api/live',headers,json.dumps(p).encode())
        self.assertEqual(send(packet,{'Host':self.proxy,'Content-Type':'application/json'})[0],403)
        self.assertEqual(send(packet,{**auth,'Origin':'https://evil.com'})[0],403)
        status,ack=send(packet);self.assertEqual(status,200);self.assertEqual(ack['status'],'accepted')
        status,ack=send(packet);self.assertEqual(status,200);self.assertEqual(ack['status'],'duplicate')
        self.assertEqual(send({**packet,'readings':[{'elapsed_s':0.125,'values':{'rpm':1234}}]})[0],409)
        self.assertEqual(self.call('GET','/api/overview')[1]['stats']['sessions'],0)
        d=self.call('GET','/api/live',auth)[1]
        self.assertEqual(d['run']['run_id'],rid)
        self.assertEqual(next(x for x in d['metrics'] if x['key']=='rpm')['value'],900)
        final={**packet,'seq':1,'readings':[],'final':True}
        status,ack=send(final);self.assertEqual(status,200);self.assertTrue(ack['finalized'])
        sid=ack['archived_session_id'];self.assertGreater(sid,0)
        status,ack=send(final);self.assertEqual(status,200);self.assertEqual(ack['archived_session_id'],sid)
        o=self.call('GET','/api/overview')[1]
        self.assertEqual(o['stats']['sessions'],1);self.assertEqual(o['stats']['samples'],6)
        ses=self.call('GET','/api/sessions')[1]['sessions'][0]
        self.assertEqual(ses['source'],'android-live')
        self.assertEqual(dt.datetime.fromisoformat(ses['started_at'].replace('Z','+00:00')),dt.datetime.fromisoformat(start.replace('Z','+00:00')))
        data=self.call('GET','/api/series?session_id='+str(sid)+'&keys=rpm,speed,map_abs')[1]
        bykey={s['key']:s for s in data['series']}
        self.assertEqual(bykey['rpm']['points'],[[0.125,800.0],[1.125,900.0]])
        self.assertEqual(bykey['speed']['unit'],'mph')
        self.assertEqual(bykey['map_abs']['unit'],'psi')
        self.assertEqual(self.call('GET','/api/live')[1]['run']['archived_session_id'],sid)
        with self.server.store.connection() as c:
            raw=c.execute('SELECT path,sha256 FROM raw_files').fetchone()
            import hashlib
            data=(self.server.store.data/raw['path']).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(),raw['sha256'])
    def test_live_final_retry_after_publication_failure(self):
        import uuid
        from unittest.mock import patch
        rid=str(uuid.uuid4())
        start=dt.datetime.now(dt.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')
        packet={'run_id':rid,'seq':0,'started_at':start,'readings':[{'elapsed_s':0,'values':{'rpm':800}}],'final':True}
        header={'Content-Type':'application/json'}
        body=json.dumps(packet).encode()
        store=self.server.store
        with patch.object(store,'archive_live',side_effect=RuntimeError('simulated archive failure')):
            self.assertEqual(self.call('POST','/api/live',header,body)[0],500)
        self.assertEqual(self.call('GET','/api/overview')[1]['stats']['sessions'],0)
        self.assertTrue(self.call('GET','/api/live')[1]['run']['finalized'])
        status,ack=self.call('POST','/api/live',header,body)
        self.assertEqual(status,200)
        self.assertEqual(ack['status'],'duplicate')
        self.assertGreater(ack['archived_session_id'],0)
        self.assertEqual(self.call('GET','/api/overview')[1]['stats']['samples'],1)
    def test_upload(self):
        r=self.call('POST','/api/import?name=log.csv&source=wifi-adb',{'Content-Type':'application/octet-stream'},b'SECONDS;PID;VALUE;UNITS\n0;Engine RPM;800;rpm\n')
        self.assertEqual(r[0],201);self.assertEqual(r[1]['status'],'completed')
    def test_collector_source_is_not_client_selectable(self):
        headers={'Content-Type':'application/octet-stream'}
        body=b'SECONDS;PID;VALUE;UNITS\n0;Engine RPM;800;rpm\n'
        path='/api/import?name=log.csv&source=wifi-adb'
        self.assertEqual(self.call('POST',path,{**headers,'Host':self.proxy,'Tailscale-User-Login':'owner@example.com'},body)[0],403)
        self.assertEqual(self.call('POST',path,{**headers,'Origin':'http://'+self.host},body)[0],403)
        self.assertEqual(self.call('POST',path,{**headers,'Sec-Fetch-Site':'same-origin'},body)[0],403)
        self.assertEqual(self.call('POST',path,headers,body)[0],201)

if __name__=='__main__':unittest.main()
