#!/usr/bin/env python3
"""AudiDash: local-only logging, data archive, review analytics, maintenance log."""
from __future__ import annotations
import argparse, datetime as dt, hashlib, json, math, mimetypes, os, re, sqlite3, tempfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote, quote
from sensors import normalize_brc_signal
from log_parser import parse_csv
from analytics import analyze_session
from maintenance import schedule, due_status, SCHEDULE
from tuning_sessions import tuning_sessions
from garage_health import health_report
from garage_insights import insights_report
import garage_records
import garage_live
import garage_odometer
from maintenance_ocr import (
    MAX_ATTACHMENTS, MAX_IMAGE_BYTES, MAX_TEXT, inspect_image, image_name,
    run_ocr, draft_from_text,
)

BASE=Path(__file__).resolve().parent
MAX_UPLOAD=64*1024*1024
DEFAULT_VEHICLE={'name':'2018 Audi SQ5','year':2018,'engine':'3.0L EA839 turbo V6',
                 'tune':'','odometer':None,'odometer_estimated':False,'notes':'','reminders_enabled':True,
                 'reminder_miles':500,'reminder_days':30,'schedule_overrides':{}}

def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
def stamp(base,elapsed):
    if not base:return None
    try:return (dt.datetime.fromisoformat(base.replace('Z','+00:00'))+dt.timedelta(seconds=elapsed)).isoformat(timespec='milliseconds')
    except (ValueError,OverflowError,TypeError):return None
def asdict(row):return dict(row) if row else None
def clean_text(value,maxlen=300,required=False):
    if not isinstance(value,str):raise ValueError('Text field must be a string')
    value=value.strip()
    if len(value)>maxlen or (required and not value):raise ValueError('Text field empty or too long')
    return value
def numeric(value,limit=1e8,integer=False,optional=True):
    if value is None or value=='':
        if optional:return None
        raise ValueError('Numeric field required')
    if isinstance(value,bool):raise ValueError('Expected a number')
    try:n=float(value)
    except (ValueError,TypeError):raise ValueError('Expected a number')
    if not math.isfinite(n) or n<0 or n>limit or (integer and n!=int(n)):
        raise ValueError('Numeric field outside valid range')
    return int(n) if integer else n
def clean_filename(name):
    base=Path(str(name).replace('\\','/')).name
    if not base or len(base)>180 or base in ('.','..') or any(ord(c)<32 for c in base):raise ValueError('Invalid filename')
    extension=Path(base).suffix.lower()
    if extension not in ('.csv','.brc'):raise ValueError('Supported uploads: .csv and .brc')
    # No client path is used for archive storage. Filename is descriptive only.
    return re.sub(r'[<>:"|?*]', '_',base),extension
def downsample(points,budget=2000):
    """Return ordered pairs retaining end points and bucket minima/maxima."""
    if len(points)<=budget:return points
    interior=points[1:-1];bucket_n=(budget-2)//2;out=[points[0]]
    for i in range(bucket_n):
        chunk=interior[i*len(interior)//bucket_n:(i+1)*len(interior)//bucket_n]
        lo=min(range(len(chunk)),key=lambda j:chunk[j][1]);hi=max(range(len(chunk)),key=lambda j:chunk[j][1])
        out.extend(chunk[j] for j in sorted({lo,hi}))
    return out+[points[-1]]

class Store:
    def __init__(self,data_dir):
        self.data=Path(data_dir).resolve()
        self.data.mkdir(parents=True,exist_ok=True)
        self.archives=self.data/'raw';self.archives.mkdir(exist_ok=True)
        self.maintenance_images=self.data/'maintenance_attachments';self.maintenance_images.mkdir(exist_ok=True)
        self.db=self.data/'garage.sqlite3'
        with self.connection() as c:
            c.execute('PRAGMA journal_mode=WAL')
            c.executescript("""
            CREATE TABLE IF NOT EXISTS vehicle (id INTEGER PRIMARY KEY CHECK(id=1),data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS raw_files (
              id INTEGER PRIMARY KEY, sha256 TEXT UNIQUE NOT NULL, filename TEXT NOT NULL,
              path TEXT NOT NULL,size_bytes INTEGER NOT NULL,imported_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions (
              id INTEGER PRIMARY KEY,raw_file_id INTEGER UNIQUE NOT NULL REFERENCES raw_files(id),
              name TEXT NOT NULL, source TEXT NOT NULL,format_source TEXT,started_at TEXT,ended_at TEXT,
              duration_s REAL,sample_count INTEGER NOT NULL DEFAULT 0,sensor_count INTEGER NOT NULL DEFAULT 0,
              status TEXT NOT NULL,filename TEXT NOT NULL,notes TEXT NOT NULL DEFAULT '',imported_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS samples (
              id INTEGER PRIMARY KEY,session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
              sensor_key TEXT NOT NULL,label TEXT NOT NULL,unit TEXT NOT NULL,elapsed REAL NOT NULL,value REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS sample_key_time ON samples(session_id,sensor_key,elapsed,id);
            CREATE TABLE IF NOT EXISTS maintenance (
              id INTEGER PRIMARY KEY,date TEXT NOT NULL,odometer INTEGER,service TEXT NOT NULL,
              details TEXT NOT NULL DEFAULT '',cost REAL,notes TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS maintenance_attachments (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              maintenance_id INTEGER REFERENCES maintenance(id) ON DELETE SET NULL,
              state TEXT NOT NULL CHECK(state IN ('pending','linked','archived')),
              sha256 TEXT NOT NULL, filename TEXT NOT NULL, content_type TEXT NOT NULL,
              size_bytes INTEGER NOT NULL, ocr_text TEXT NOT NULL DEFAULT '',
              uploaded_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS maintenance_attachment_record ON maintenance_attachments(maintenance_id);
            CREATE INDEX IF NOT EXISTS maintenance_attachment_sha ON maintenance_attachments(sha256);
            """)
            c.execute('INSERT OR IGNORE INTO vehicle VALUES (1,?)',(json.dumps(DEFAULT_VEHICLE),))
            garage_records.init_schema(c)
            garage_live.init_live_schema(c)
    @contextmanager
    def connection(self):
        c=sqlite3.connect(self.db,timeout=30)
        c.row_factory=sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('PRAGMA busy_timeout=30000')
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback();raise
        finally:c.close()

    def vehicle(self,c):
        stored={**DEFAULT_VEHICLE,**json.loads(c.execute('SELECT data FROM vehicle WHERE id=1').fetchone()[0])}
        return garage_odometer.metadata(stored,garage_odometer.load_policy(self.data) is not None)
    def save_vehicle(self,c,v):
        # Runtime enablement is not a user-editable or persisted vehicle field.
        persisted={k:value for k,value in v.items() if k!='odometer_auto_enabled'}
        c.execute('UPDATE vehicle SET data=? WHERE id=1',(json.dumps(persisted,allow_nan=False),))
    def update_vehicle(self,payload):
        if not isinstance(payload,dict):raise ValueError('Expected object')
        with self.connection() as c:
            c.execute('BEGIN IMMEDIATE')
            v=self.vehicle(c)
            previous=dict(v)
            for field in ('name','engine','tune','notes'):
                if field in payload:v[field]=clean_text(payload[field],2000 if field=='notes' else 200,field=='name')
            if 'year' in payload:
                v['year']=numeric(payload['year'],2200,True,False)
                if v['year']<1886:raise ValueError('Invalid year')
            if 'odometer' in payload:
                old_odometer=v.get('odometer')
                v['odometer']=numeric(payload['odometer'],10000000,True)
                if v['odometer']!=old_odometer and 'odometer_estimated' not in payload:
                    v['odometer_estimated']=False
            if 'odometer_estimated' in payload:
                if not isinstance(payload['odometer_estimated'],bool):raise ValueError('Odometer estimated must be a boolean')
                v['odometer_estimated']=payload['odometer_estimated']
            if v.get('odometer') is None:v['odometer_estimated']=False
            garage_odometer.manual_edit(v,previous,dt.datetime.now(dt.timezone.utc).isoformat(timespec='microseconds'))
            for field in ('reminder_days','reminder_miles'):
                if field in payload:v[field]=numeric(payload[field],1000000,True,False)
            if 'reminders_enabled' in payload:
                if not isinstance(payload['reminders_enabled'],bool):raise ValueError('Expected boolean')
                v['reminders_enabled']=payload['reminders_enabled']
            if 'schedule_overrides' in payload:
                overrides=payload['schedule_overrides']
                if not isinstance(overrides,dict):raise ValueError('Expected schedule override object')
                for key,item in overrides.items():
                    if key not in {s['service'] for s in SCHEDULE} or not isinstance(item,dict):raise ValueError('Unknown scheduled service')
                    if set(item)-{'miles','months'}:raise ValueError('Unknown interval')
                    for field in item:
                        item[field]=numeric(item[field],1200000 if field=='miles' else 600,True)
                        if item[field]==0:raise ValueError('Interval must be positive')
                v['schedule_overrides']=overrides
            self.save_vehicle(c,v)
        return v
    def record_attachments(self,c,record_id):
        out=[]
        for r in c.execute("""SELECT id,filename,content_type,size_bytes
            FROM maintenance_attachments WHERE maintenance_id=? AND state='linked' ORDER BY id""",(record_id,)):
            attachment=dict(r)
            attachment['url']='/api/maintenance/attachments/'+str(r['id'])
            out.append(attachment)
        return out
    def records(self,c):
        out=[]
        for row in c.execute('SELECT * FROM maintenance ORDER BY date DESC,id DESC'):
            record=dict(row);record['attachments']=self.record_attachments(c,row['id']);out.append(record)
        return out
    def maintenance(self):
        with self.connection() as c:
            v=self.vehicle(c);r=self.records(c)
            return {'records':r,'due':due_status(v,r,dealer_history=self.about().get('dealer_history')),'schedule':schedule(v)}
    def add_maintenance(self,d):
        if not isinstance(d,dict):raise ValueError('Expected object')
        date=clean_text(d.get('date',''),10,True)
        try:record_date=dt.date.fromisoformat(date)
        except ValueError:raise ValueError('Date must be YYYY-MM-DD')
        if record_date>dt.date.today():raise ValueError('Completed service date cannot be in the future')
        if record_date.isoformat()!=date:raise ValueError('Date must be YYYY-MM-DD')
        vals=(date,numeric(d.get('odometer'),10000000,True),clean_text(d.get('service',''),150,True),
              clean_text(d.get('details',''),2500),numeric(d.get('cost'),1e7),clean_text(d.get('notes',''),2500))
        ids=d.get('attachment_ids',[])
        if not isinstance(ids,list) or len(ids)>MAX_ATTACHMENTS or any(
                type(x) is not int or not 1<=x<=2**53-1 for x in ids) or len(set(ids))!=len(ids):
            raise ValueError('Choose at most ten different pending receipt attachments')
        with self.connection() as c:
            c.execute('BEGIN IMMEDIATE')
            for aid in ids:
                if not c.execute("SELECT 1 FROM maintenance_attachments WHERE id=? AND state='pending' AND maintenance_id IS NULL",(aid,)).fetchone():
                    raise ValueError('Receipt attachment is unavailable or already linked to a service record')
            rowid=c.execute('INSERT INTO maintenance(date,odometer,service,details,cost,notes) VALUES(?,?,?,?,?,?)',vals).lastrowid
            c.executemany("UPDATE maintenance_attachments SET maintenance_id=?,state='linked' WHERE id=?",((rowid,aid) for aid in ids))
            record=dict(c.execute('SELECT * FROM maintenance WHERE id=?',(rowid,)).fetchone())
            record['attachments']=self.record_attachments(c,rowid)
            return record
    def remove_maintenance(self,id):
        with self.connection() as c:
            c.execute('BEGIN IMMEDIATE')
            # Retain originals for audit/backup; archived attachments cannot be relinked
            # or removed through the pending-draft cleanup endpoint.
            c.execute("UPDATE maintenance_attachments SET state='archived',maintenance_id=NULL WHERE maintenance_id=?",(id,))
            return bool(c.execute('DELETE FROM maintenance WHERE id=?',(id,)).rowcount)
    def attachment_path(self,digest,content_type):
        if not re.fullmatch(r'[0-9a-f]{64}',digest) or content_type not in ('image/jpeg','image/png'):
            raise ValueError('Invalid archived image metadata')
        return self.maintenance_images/(digest+('.png' if content_type=='image/png' else '.jpg'))
    def upload_maintenance_image(self,data,name,content_type):
        ext,mime,_,_=inspect_image(data,content_type)
        name=image_name(name,ext)
        digest=hashlib.sha256(data).hexdigest()
        archived=self.attachment_path(digest,mime)
        # OCR a private temporary copy before publishing a persistent attachment.
        # Concurrent uploads have independent pending IDs and share identical bytes.
        temp=None
        try:
            with tempfile.NamedTemporaryFile(dir=self.maintenance_images,prefix='.ocr-',suffix=ext,delete=False) as f:
                f.write(data);temp=Path(f.name)
            text,warnings=run_ocr(temp)
            text=text[:MAX_TEXT]
            draft,parse_warnings=draft_from_text(text)
            with self.connection() as c:
                c.execute('BEGIN IMMEDIATE')
                if not archived.exists():
                    os.replace(temp,archived)
                elif archived.stat().st_size!=len(data) or hashlib.sha256(archived.read_bytes()).hexdigest()!=digest:
                    raise ValueError('An existing archived image failed its integrity check')
                ident=c.execute("""INSERT INTO maintenance_attachments
                    (state,sha256,filename,content_type,size_bytes,ocr_text,uploaded_at)
                    VALUES ('pending',?,?,?,?,?,?)""",(digest,name,mime,len(data),text,now())).lastrowid
            return {'attachment_id':ident,'filename':name,'text':text,'draft':draft,
                    'warnings':list(dict.fromkeys([*warnings,*parse_warnings])),
                    'content_type':mime,'size_bytes':len(data),'url':'/api/maintenance/attachments/'+str(ident)}
        finally:
            if temp is not None:temp.unlink(missing_ok=True)
    def attachment(self,attachment_id):
        with self.connection() as c:
            row=c.execute('SELECT * FROM maintenance_attachments WHERE id=?',(attachment_id,)).fetchone()
            if not row:return None
            path=self.attachment_path(row['sha256'],row['content_type'])
            if not path.is_file() or path.stat().st_size!=row['size_bytes']:return None
            data=path.read_bytes()
            if hashlib.sha256(data).hexdigest()!=row['sha256']:return None
            return data,row['filename'],row['content_type']
    def delete_pending_attachment(self,attachment_id):
        with self.connection() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT * FROM maintenance_attachments WHERE id=?',(attachment_id,)).fetchone()
            if not row:return 404
            if row['state']!='pending' or row['maintenance_id'] is not None:return 409
            c.execute('DELETE FROM maintenance_attachments WHERE id=?',(attachment_id,))
            # Unlink the unconfirmed image only when no other draft or saved record
            # refers to these bytes. Hold the write transaction against concurrent uploads.
            if not c.execute('SELECT 1 FROM maintenance_attachments WHERE sha256=?',(row['sha256'],)).fetchone():
                self.attachment_path(row['sha256'],row['content_type']).unlink(missing_ok=True)
            return 200
    def about(self):
        path=self.data/'about_vehicle_public.json'
        try:
            with path.open('rb') as f:raw=f.read(1024*1024+1)
            if len(raw)<=1024*1024:
                result=json.loads(raw.decode('utf-8-sig'))
                if isinstance(result,dict):return result
        except (OSError,UnicodeError,ValueError):pass
        return {'status':'unavailable','message':'Vehicle research has not been added yet.'}
    def import_bytes(self,data,name,source='manual'):
        name,ext=clean_filename(name);source=clean_text(source,80,True)
        if not data:raise ValueError('Empty file')
        if len(data)>MAX_UPLOAD:raise ValueError('Maximum file size is 64 MiB')
        digest=hashlib.sha256(data).hexdigest()
        archived=self.archives/(digest+ext)
        imported=now()
        with self.connection() as c:
            c.execute('BEGIN IMMEDIATE')
            old=c.execute('SELECT s.id,s.status FROM raw_files r JOIN sessions s ON r.id=s.raw_file_id WHERE r.sha256=?',(digest,)).fetchone()
            if old:return {'status':'duplicate','session_id':old['id'],'session_status':old['status'],'message':'This exact file was already archived.'},200
            if not archived.exists():
                with tempfile.NamedTemporaryFile(dir=self.archives,delete=False) as tmp:
                    tmp.write(data);temp=Path(tmp.name)
                try:os.replace(temp,archived)
                finally:
                    if temp.exists():temp.unlink()
            raw_id=c.execute('INSERT INTO raw_files(sha256,filename,path,size_bytes,imported_at) VALUES(?,?,?,?,?)',
                       (digest,name,str(archived.relative_to(self.data)),len(data),imported)).lastrowid
            sid=c.execute('INSERT INTO sessions(raw_file_id,name,source,status,filename,notes,imported_at) VALUES(?,?,?,?,?,?,?)',
                    (raw_id,Path(name).stem,source,'pending_decode',name,'Archived; awaiting decoder.',imported)).lastrowid
        try:
            policy=garage_odometer.load_policy(self.data)
            b=None
            if ext=='.csv':parsed=parse_csv(archived,filename=name)
            else:
                from brc_parser import parse_brc
                b=parse_brc(archived)
                channel=garage_odometer.brc_channel(policy,b) if source=='wifi-adb' else None
                rows=[]
                for r in b['readings']:
                    mileage=garage_odometer.brc_miles(channel,r)
                    v=(garage_odometer.KEY,garage_odometer.LABEL,'mi',mileage) if mileage is not None else normalize_brc_signal(r,b['sensors'].get(r['sensor_id'],{}))
                    if v:rows.append((r['elapsed'],*v))
                if not any(x[1]=='rail_target' for x in rows):
                    rows=[(x[0],'rail_target','Fuel rail pressure target',x[3],x[4]) if x[1]=='rail_target_native' else x for x in rows]
                parsed={'source':b['header'].get('source','car_scanner_brc'),'started_at':b['header'].get('started_at'),
                        'readings':rows,'warnings':b.get('warnings',[])}
            rows=[r for r in parsed['readings'] if math.isfinite(float(r[0])) and math.isfinite(float(r[4])) and r[0]>=0]
            if not rows:raise ValueError('No finite supported readings')
            end=max(r[0] for r in rows);start=parsed.get('started_at')
            notes='; '.join(str(w) for w in parsed.get('warnings',[]))[:3000]
            with self.connection() as c:
                c.execute('BEGIN IMMEDIATE')
                c.executemany('INSERT INTO samples(session_id,elapsed,sensor_key,label,unit,value) VALUES(?,?,?,?,?,?)',
                              ((sid,*r) for r in rows))
                c.execute('UPDATE sessions SET format_source=?,started_at=?,ended_at=?,duration_s=?,sample_count=?,sensor_count=?,status=?,notes=? WHERE id=?',
                    (parsed['source'],start,stamp(start,end),end,len(rows),len({r[1] for r in rows}),'completed',notes,sid))
                if b is not None and source=='wifi-adb':
                    # Re-read the policy at promotion time; disablement takes
                    # effect before any vehicle metadata is committed.
                    v=self.vehicle(c)
                    update,_=garage_odometer.evaluate_brc(garage_odometer.load_policy(self.data),v,b,sid)
                    if update:self.save_vehicle(c,{**v,**update})
            return {'status':'completed','session_id':sid,'samples':len(rows),'message':f'Imported {len(rows):,} readings; original file preserved.'},201
        except Exception as exc:
            status='pending_decode' if ext=='.brc' else 'failed_decode'
            msg=('Original archived; decoding unavailable: '+str(exc))[:600]
            with self.connection() as c:
                c.execute('UPDATE sessions SET status=?,notes=? WHERE id=?',(status,msg,sid))
            return {'status':status,'session_id':sid,'message':msg},201
    def archive_live(self,run_id):
        """Atomically publish a completed live run in standard history.

        The live tables are durable before this step. Failed finalization can
        be retried using the same immutable final batch; the archived CSV
        and canonical samples are created once, using the exact capture time.
        """
        with self.connection() as c:
            c.execute('BEGIN IMMEDIATE')
            prepared=garage_live.finalized_archive(c,run_id)
            if not prepared:return garage_live.archive_session_id(c,run_id)
            data,name,parsed=prepared
            name,ext=clean_filename(name)
            if not data or ext!='.csv' or len(data)>MAX_UPLOAD:
                raise RuntimeError('Live recording archive exceeds the import limit')
            rows=parsed['readings']
            if not rows:raise RuntimeError('Nonempty live run has no recordings')
            digest=hashlib.sha256(data).hexdigest()
            archived=self.archives/(digest+ext)
            if archived.exists():
                if archived.stat().st_size!=len(data) or hashlib.sha256(archived.read_bytes()).hexdigest()!=digest:
                    raise RuntimeError('Existing live archive failed integrity verification')
            else:
                with tempfile.NamedTemporaryFile(dir=self.archives,delete=False) as tmp:
                    tmp.write(data);temp=Path(tmp.name)
                try:os.replace(temp,archived)
                finally:temp.unlink(missing_ok=True)
            old=c.execute('SELECT s.id,s.status,s.source FROM raw_files r JOIN sessions s ON r.id=s.raw_file_id WHERE r.sha256=?',(digest,)).fetchone()
            if old:
                if old['status']!='completed' or old['source']!='android-live':
                    raise RuntimeError('Existing recording of live archive has unexpected state')
                garage_live.mark_archived(c,run_id,old['id'])
                return old['id']
            imported=now()
            raw_id=c.execute('INSERT INTO raw_files(sha256,filename,path,size_bytes,imported_at) VALUES(?,?,?,?,?)',
                       (digest,name,str(archived.relative_to(self.data)),len(data),imported)).lastrowid
            end=max(r[0] for r in rows);start=parsed['started_at']
            notes='; '.join(str(w) for w in parsed.get('warnings',[]))[:3000]
            sid=c.execute("""INSERT INTO sessions(raw_file_id,name,source,format_source,started_at,ended_at,duration_s,sample_count,sensor_count,status,filename,notes,imported_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",(raw_id,Path(name).stem,'android-live',parsed['source'],start,stamp(start,end),end,len(rows),len({r[1] for r in rows}),'completed',name,notes,imported)).lastrowid
            c.executemany('INSERT INTO samples(session_id,elapsed,sensor_key,label,unit,value) VALUES(?,?,?,?,?,?)',
                          ((sid,*r) for r in rows))
            garage_live.mark_archived(c,run_id,sid)
            v=self.vehicle(c)
            update,_=garage_odometer.evaluate_live(garage_odometer.load_policy(self.data),v,parsed,sid)
            if update:self.save_vehicle(c,{**v,**update})
            return sid
    def reconcile_odometer(self,session_id,apply=False):
        """Local admin-only one-session reconcile after validating its source.

        By default only preview. SHA/size check, exact channel policy and
        normal promotion checks are mandatory. Live reconciliation also
        verifies the finalized persisted live run, reconstructs its original
        CSV exactly and checks the canonical history against that run.
        Never rewrites sample history. This method has no HTTP endpoint.
        """
        if type(session_id) is not int or session_id<1:raise ValueError('Expected positive session ID')
        if type(apply) is not bool:raise ValueError('Expected explicit boolean apply flag')
        from brc_parser import parse_brc
        with self.connection() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute("""SELECT s.source,s.format_source,s.status,s.started_at,s.ended_at,
                                     s.duration_s,s.sample_count,s.sensor_count,s.filename,r.sha256,r.path,r.size_bytes
                              FROM sessions s JOIN raw_files r ON r.id=s.raw_file_id WHERE s.id=?""",(session_id,)).fetchone()
            if not row or row['status']!='completed':
                raise ValueError('Selected session is not a completed recording')
            source=(row['source'],row['format_source'])
            if source==('wifi-adb','car_scanner_brc'):
                ext='.brc'
            elif source==('android-live','android_live_sae'):
                ext='.csv'
            else:raise ValueError('Selected recording has no approved odometer source')
            raw=(self.data/row['path']).resolve()
            if (raw.parent!=self.archives.resolve() or not re.fullmatch(r'[a-f0-9]{64}',row['sha256'])
                or raw.name!=row['sha256']+ext or not 0<row['size_bytes']<=MAX_UPLOAD
                or not raw.is_file() or raw.stat().st_size!=row['size_bytes']):
                raise ValueError('Selected original recording failed archive integrity validation')
            contents=raw.read_bytes()
            if len(contents)!=row['size_bytes'] or hashlib.sha256(contents).hexdigest()!=row['sha256']:
                raise ValueError('Selected original recording failed archive integrity validation')
            v=self.vehicle(c)
            policy=garage_odometer.load_policy(self.data)
            if ext=='.brc':
                parsed=parse_brc(raw)
                update,reason=garage_odometer.evaluate_brc(policy,v,parsed,session_id)
            else:
                runs=c.execute("""SELECT run_id FROM live_runs WHERE archived_session_id=?""",(session_id,)).fetchall()
                if len(runs)!=1:
                    raise ValueError('Selected live archive has no unique persisted run')
                prepared=garage_live.finalized_archive(c,runs[0]['run_id'],archived_session_id=session_id)
                if prepared is None:
                    raise ValueError('Selected live archive run is not finalized')
                rebuilt,name,parsed=prepared
                points=parsed['readings']
                end=max(r[0] for r in points)
                if (rebuilt!=contents or name!=row['filename'] or parsed['started_at']!=row['started_at']
                    or len(points)!=row['sample_count'] or len({r[1] for r in points})!=row['sensor_count']
                    or end!=row['duration_s'] or stamp(row['started_at'],end)!=row['ended_at']):
                    raise ValueError('Persisted live run does not match the archived recording')
                # Compare the actual canonical history as well, not a CSV
                # imported by a generic client claiming source=android-live.
                history=c.execute("""SELECT elapsed,sensor_key,label,unit,value FROM samples
                                      WHERE session_id=? ORDER BY id""",(session_id,))
                for point_row in points:
                    saved=history.fetchone()
                    if saved is None or tuple(saved)!=point_row:
                        raise ValueError('Persisted live run does not match canonical history')
                if history.fetchone() is not None:
                    raise ValueError('Persisted live run does not match canonical history')
                update,reason=garage_odometer.evaluate_live(policy,v,parsed,session_id)
            if update and apply:self.save_vehicle(c,{**v,**update})
            return {'session_id':session_id,'eligible':bool(update),'applied':bool(update and apply),'proposed':update,'reason':reason}
    def sessions(self):
        with self.connection() as c:
            return [dict(r) for r in c.execute('SELECT * FROM sessions ORDER BY COALESCE(started_at,imported_at) DESC,id DESC')]
    def sensors(self,sid):
        with self.connection() as c:
            return [dict(r) for r in c.execute('SELECT sensor_key AS key,label,unit,COUNT(*) AS count,MIN(value) AS min,MAX(value) AS max,AVG(value) AS avg FROM samples WHERE session_id=? GROUP BY sensor_key,label,unit ORDER BY sensor_key',(sid,))]
    def series(self,sid,keys):
        if len(keys)>16:raise ValueError('Choose at most 16 sensors')
        out=[]
        with self.connection() as c:
            if not keys:keys=[r[0] for r in c.execute('SELECT DISTINCT sensor_key FROM samples WHERE session_id=? ORDER BY sensor_key LIMIT 12',(sid,))]
            for k in dict.fromkeys(keys):
                rows=c.execute('SELECT label,unit,elapsed,value FROM samples WHERE session_id=? AND sensor_key=? ORDER BY elapsed,id',(sid,k)).fetchall()
                if rows:out.append({'key':k,'label':rows[0]['label'],'unit':rows[0]['unit'],
                    'points':downsample([[r['elapsed'],r['value']] for r in rows]),'original_count':len(rows)})
        return out
    def health(self,c):
        findings=[];q={};sessions=[]
        for r in c.execute("SELECT id,name,started_at,sensor_count,sample_count FROM sessions WHERE status='completed' ORDER BY COALESCE(started_at,imported_at) DESC,id DESC LIMIT 5"):
            f,quality=analyze_session(c,r['id'])
            findings.extend(f)
            sessions.append({'id':r['id'],'name':r['name'],'started_at':r['started_at'],'quality':quality})
            if not q:q=quality
        return {'findings':findings,'quality':q,'sessions':sessions,'analyzed_sessions':len(sessions)}
    def sync(self):
        status={'status':'idle','last_sync':None,'message':'No collector status recorded yet.'}
        try:
            p=self.data/'sync_status.json'
            if p.stat().st_size<=65536:
                d=json.loads(p.read_text(encoding='utf-8-sig'))
                if isinstance(d,dict):status.update(d)
        except (OSError,ValueError):pass
        if (self.data/'sync_request').exists() and status['status'] not in ('running','syncing'):
            status['status']='queued';status['message']='Sync requested; awaiting local collector.'
        return status
    def request_sync(self):
        (self.data/'sync_request').touch()
        return self.sync()
    def overview(self,include_findings=True):
        with self.connection() as c:
            v=self.vehicle(c);records=self.records(c)
            counts={'sessions':c.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],
                    'samples':c.execute('SELECT COUNT(*) FROM samples').fetchone()[0],
                    'raw_files':c.execute('SELECT COUNT(*) FROM raw_files').fetchone()[0],
                    'latest_at':None,'latest_source':None}
            latest=[]
            s=c.execute("SELECT * FROM sessions WHERE status='completed' ORDER BY COALESCE(started_at,imported_at) DESC,id DESC LIMIT 1").fetchone()
            if s:
                counts.update(latest_at=s['ended_at'],latest_source=s['source'])
                # Enumerate unique keys through the covering index, then seek
                # each sensor's last reading (including the original id tie-break).
                # Avoid running a correlated lookup once per recorded sample.
                for r in c.execute("""SELECT s.sensor_key AS key,s.label,s.unit,s.value,s.elapsed
                FROM (SELECT DISTINCT sensor_key FROM samples WHERE session_id=?) AS k
                JOIN samples s ON s.id=(SELECT x.id FROM samples x WHERE x.session_id=?
                    AND x.sensor_key=k.sensor_key ORDER BY x.elapsed DESC,x.id DESC LIMIT 1)
                ORDER BY k.sensor_key""",(s['id'],s['id'])):
                    row=dict(r);row['recorded_at']=stamp(s['started_at'],row.pop('elapsed'));latest.append(row)
            # Legacy callers still receive the full findings. The UI opts out
            # so that independent diagnostic work never blocks its initial view.
            findings=self.health(c)['findings'] if include_findings else None
            return {'vehicle':v,'stats':counts,'latest':latest,'findings':findings,'maintenance':records,
                    'due':due_status(v,records,dealer_history=self.about().get('dealer_history')),'sync':self.sync()}

class Handler(BaseHTTPRequestHandler):
    server_version='AudiDash/1.0'
    def valid_host(self):
        # Never trust arbitrary forwarded host or wildcard. The reverse proxy
        # is local, and Tailscale Serve injects an authenticated identity.
        raw=self.headers.get('Host','').strip().lower()
        forwarded=self.headers.get('X-Forwarded-Host','').strip().lower()
        if raw not in self.server.allowed_hosts:
            return False
        if forwarded and forwarded not in self.server.allowed_hosts:
            return False
        effective=forwarded or raw
        if raw in self.server.tailnet_hosts and effective not in self.server.tailnet_hosts:
            return False
        if effective in self.server.tailnet_hosts:
            login=self.headers.get('Tailscale-User-Login','').strip().lower()
            if not self.server.tailnet_user or login!=self.server.tailnet_user:
                return False
        elif self.headers.get('Tailscale-User-Login') or forwarded:
            # Direct localhost collector does not send proxy identity/headers.
            return False
        self.effective_host=effective
        return True
    def authorized(self,mutating=False):
        if not self.valid_host():
            self.respond({'message':'Host or authenticated proxy identity not allowed'},403);return False
        if mutating:
            origin=self.headers.get('Origin')
            host=self.effective_host
            allowed_origins={'http://'+host,'https://'+host}
            if host.endswith(':443'):allowed_origins.add('https://'+host[:-4])
            if origin and origin.lower() not in allowed_origins:
                self.respond({'message':'Cross-origin request rejected'},403);return False
            if self.headers.get('Sec-Fetch-Site','').lower() in ('cross-site','same-site'):
                self.respond({'message':'Cross-site request rejected'},403);return False
        return True
    def respond(self,data,status=200):
        encoded=json.dumps(data,allow_nan=False,separators=(',',':')).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(encoded)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.end_headers()
        if self.command!='HEAD':self.wfile.write(encoded)
    def read_body(self,maximum):
        if self.headers.get('Transfer-Encoding'):raise ValueError('Chunked upload is not supported')
        size=self.headers.get('Content-Length')
        if size is None:raise ValueError('Content-Length required')
        try:size=int(size)
        except ValueError:raise ValueError('Invalid Content-Length')
        if size<0 or size>maximum:raise ValueError('Request body exceeds size limit')
        data=self.rfile.read(size)
        if len(data)!=size:raise ValueError('Request body incomplete')
        return data
    def json_body(self):
        if self.headers.get_content_type()!='application/json':raise ValueError('Expected application/json')
        try:return json.loads(self.read_body(1024*1024).decode('utf-8'))
        except (ValueError,UnicodeError) as e:raise ValueError('Invalid JSON body') from e
    def get_static(self,path):
        root=BASE/'static'
        rel='index.html' if path=='/' else unquote(path).lstrip('/')
        target=(root/rel).resolve()
        if root.resolve() not in target.parents or not target.is_file():
            self.respond({'message':'Not found'},404);return
        data=target.read_bytes()
        content_type=mimetypes.guess_type(str(target))[0] or 'application/octet-stream'
        self.send_response(200)
        self.send_header('Content-Type',content_type+('; charset=utf-8' if content_type.startswith('text/') or content_type=='application/javascript' else ''))
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-cache')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.end_headers()
        if self.command!='HEAD':self.wfile.write(data)
    def get_maintenance_attachment(self,attachment_id):
        if self.headers.get('Sec-Fetch-Site','').lower() in ('cross-site','same-site'):
            return self.respond({'message':'Cross-site attachment access rejected'},403)
        result=self.server.store.attachment(attachment_id)
        if result is None:return self.respond({'message':'Attachment not found'},404)
        data,name,mime=result
        self.send_response(200)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Content-Disposition',"inline; filename*=UTF-8''"+quote(name,safe=''))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('Content-Security-Policy',"sandbox; default-src 'none'")
        self.send_header('Referrer-Policy','no-referrer')
        self.end_headers()
        if self.command!='HEAD':self.wfile.write(data)
    def handle_api(self,mutating=False):
        if not self.authorized(mutating):return
        path=urlparse(self.path).path;q=parse_qs(urlparse(self.path).query)
        store=self.server.store
        def param(name,default=None):return q.get(name,[default])[0]
        try:
            attachment=re.fullmatch(r'/api/maintenance/attachments/([1-9][0-9]{0,15})',path)
            if attachment:
                aid=int(attachment.group(1))
                if self.command in ('GET','HEAD'):return self.get_maintenance_attachment(aid)
                if self.command=='DELETE':
                    status=store.delete_pending_attachment(aid)
                    return self.respond({'status':'deleted'} if status==200 else
                        {'message':'Saved receipt images are preserved' if status==409 else 'Attachment not found'},status)
            if self.command in ('GET','HEAD'):
                if path=='/api/overview':return self.respond(store.overview(include_findings=param('include_findings','1')!='0'))
                if path=='/api/sessions':return self.respond({'sessions':store.sessions()})
                if path in ('/api/sensors','/api/series'):
                    sid=numeric(param('session_id'),2**53-1,True,False)
                    if path=='/api/sensors':return self.respond({'sensors':store.sensors(sid)})
                    keys=(param('keys','') or '').split(',')
                    return self.respond({'series':store.series(sid,[k for k in keys if k])})
                if path=='/api/health':
                    with store.connection() as c:return self.respond(store.health(c))
                if path=='/api/live':
                    with store.connection() as c:return self.respond(garage_live.live_report(c))
                if path=='/api/garage-health':
                    with store.connection() as c:
                        report=health_report(c)
                        report['basic']=store.health(c)
                        return self.respond(report)
                if path=='/api/insights':
                    with store.connection() as c:
                        vehicle=store.vehicle(c)
                        due=due_status(vehicle,store.records(c),dealer_history=store.about().get('dealer_history'))
                        return self.respond(insights_report(c,vehicle=vehicle,due=due,health=health_report(c)))
                if path=='/api/fuel':
                    with store.connection() as c:return self.respond(garage_records.fuel_report(c))
                if path=='/api/ownership':
                    with store.connection() as c:return self.respond(garage_records.ownership_report(c))
                if path=='/api/maintenance':return self.respond(store.maintenance())
                if path=='/api/about':return self.respond(store.about())
                if path=='/api/tuning':
                    # Static APR literature; never contacts APR or alters the ECU/TCU.
                    p=BASE/'tuning_reference.json'
                    try:
                        with p.open('rb') as f: raw=f.read(256*1024+1)
                        if len(raw)>256*1024:raise ValueError('Tuning reference too large')
                        result=json.loads(raw.decode('utf-8-sig'))
                        if not isinstance(result,dict):raise ValueError('Invalid tuning reference')
                        return self.respond(result)
                    except (OSError,ValueError,UnicodeError):
                        return self.respond({'status':'unavailable','message':'APR tuning reference is not installed.'})
                if path=='/api/tuning-sessions':
                    with store.connection() as c:return self.respond(tuning_sessions(c))
                if path=='/api/sync':return self.respond(store.sync())
                if not path.startswith('/api/'):return self.get_static(path)
            elif self.command=='POST':
                if path=='/api/live':
                    payload=self.json_body()
                    try:
                        with store.connection() as c:
                            c.execute('BEGIN IMMEDIATE')
                            ack=garage_live.accept_batch(c,payload)
                    except garage_live.LiveConflict as e:
                        return self.respond({'message':str(e)[:500]},409)
                    if ack['finalized'] and ack['sample_count']>0 and not ack.get('archived_session_id'):
                        archive_id=store.archive_live(ack['run_id'])
                        if not archive_id:raise RuntimeError('Completed live recording could not be published')
                        ack['archived_session_id']=archive_id
                    return self.respond(ack,200)
                if path=='/api/import':
                    source=param('source','manual')
                    if source=='wifi-adb' and (self.effective_host in self.server.tailnet_hosts or self.headers.get('Origin') or self.headers.get('Sec-Fetch-Site')):
                        return self.respond({'message':'Wi-Fi collector source is reserved for direct local collector requests'},403)
                    raw=self.read_body(MAX_UPLOAD)
                    result,http=store.import_bytes(raw,param('name',''),source)
                    return self.respond(result,http)
                if path=='/api/maintenance/ocr':
                    raw=self.read_body(MAX_IMAGE_BYTES)
                    return self.respond(store.upload_maintenance_image(
                        raw,param('name',''),self.headers.get_content_type()),201)
                if path in ('/api/fuel','/api/ownership'):
                    payload=self.json_body()
                    with store.connection() as c:
                        c.execute('BEGIN IMMEDIATE')
                        result=garage_records.add_fillup(c,payload) if path=='/api/fuel' else garage_records.add_ownership(c,payload)
                    return self.respond(result,201)
                if path=='/api/maintenance':return self.respond(store.add_maintenance(self.json_body()),201)
                if path=='/api/sync/now':return self.respond(store.request_sync(),202)
            elif self.command=='PUT' and path=='/api/vehicle':
                return self.respond(store.update_vehicle(self.json_body()))
            elif self.command=='DELETE' and path.startswith('/api/maintenance/'):
                rid=numeric(path.rsplit('/',1)[1],2**53-1,True,False)
                deleted=store.remove_maintenance(rid)
                return self.respond({'status':'deleted'} if deleted else {'message':'Record not found'}, 200 if deleted else 404)
            return self.respond({'message':'Not found'},404)
        except (ValueError,TypeError,UnicodeError) as e:
            return self.respond({'message':str(e)[:500]},400)
        except (BrokenPipeError,ConnectionResetError):return
        except Exception as e:
            self.log_error('Request failed: %s',type(e).__name__)
            return self.respond({'message':'Request failed; check local server logs.'},500)
    def do_GET(self):self.handle_api()
    def do_HEAD(self):self.handle_api()
    def do_POST(self):self.handle_api(True)
    def do_PUT(self):self.handle_api(True)
    def do_DELETE(self):self.handle_api(True)
    def do_OPTIONS(self):self.respond({'message':'Cross-origin requests not supported'},403)

def main():
    p=argparse.ArgumentParser(description='Private local AudiDash')
    p.add_argument('--host',default='127.0.0.1',choices=['127.0.0.1','localhost'],
                   help='Bind loopback only; use private authenticated proxy for phone access')
    p.add_argument('--port',type=int,default=8765)
    p.add_argument('--data-dir',default=str(BASE/'data'))
    p.add_argument('--tailnet-host',default=None,help='Exact private Tailscale Serve DNS hostname, no scheme')
    p.add_argument('--tailnet-user',default=None,help='Expected Tailscale-User-Login identity')
    args=p.parse_args()
    if bool(args.tailnet_host)!=bool(args.tailnet_user):
        p.error('Tailnet hostname and login must be configured together')
    server=ThreadingHTTPServer((args.host,args.port),Handler)
    server.store=Store(args.data_dir)
    port=server.server_address[1]
    server.allowed_hosts={f'localhost:{port}',f'127.0.0.1:{port}'}
    server.tailnet_hosts=set()
    server.tailnet_user=args.tailnet_user.strip().lower() if args.tailnet_user else None
    if port==80:server.allowed_hosts.update(('localhost','127.0.0.1'))
    if args.tailnet_host:
        host=args.tailnet_host.lower().strip()
        if not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.ts\.net',host):
            p.error('Tailnet host must be exact *.ts.net hostname without scheme or wildcard')
        if not server.tailnet_user:p.error('Tailnet user must not be empty')
        server.tailnet_hosts={host,host+':443'}
        server.allowed_hosts.update(server.tailnet_hosts)
    print(f'AudiDash running on http://{args.host}:{port} (private loopback)',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
if __name__=='__main__':main()
