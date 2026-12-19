"""Read Car Scanner / OBDLink CSV files; keep the archive separately."""
from __future__ import annotations
import csv, datetime as dt, io, math, re
from pathlib import Path
from sensors import norm_name, normalize_signal

TIME_KEYS={'seconds','second','sec','time','timestamp','timestamp s','timestamp sec','seconds from start','elapsed','elapsed time','elapsed seconds','time seconds','time s','time ms','date time','datetime','date','recorded at','time since start','time sec','sample time','time stamp'}
PID_KEYS={'pid','parameter','sensor','sensor name','name','parameter name','parameter id','signal','signal name','description','label','channel'}
VAL_KEYS={'value','reading','sensor value','parameter value','data'}
UNIT_KEYS={'unit','units','measurement unit','unit of measure'}
ID_KEYS={'sensor id','pid id','signal id'}
VALUE_RE=re.compile(r'^\s*([+-]?(?:(?:\d+(?:[.,]\d*)?)|(?:[.,]\d+))(?:[eE][+-]?\d+)?)\s*$')

def number(s):
    if isinstance(s,(int,float)) and not isinstance(s,bool):
        return float(s) if math.isfinite(s) else None
    m=VALUE_RE.match(str(s).replace('\u2212','-'))
    if not m:return None
    try:
        f=float(m.group(1).replace(',','.'))
        return f if math.isfinite(f) else None
    except ValueError:return None

def decode_csv(b):
    if b.startswith((b'\xff\xfe',b'\xfe\xff')): return b.decode('utf-16')
    if b'\x00' in b[:1000]:
        for enc in ('utf-16-le','utf-16-be'):
            try:
                s=b.decode(enc)
                if 'seconds' in s.lower() or 'timestamp' in s.lower() or 'time' in s.lower():return s
            except UnicodeError:pass
        raise ValueError('CSV appears binary or text encoding is unsupported')
    try:return b.decode('utf-8-sig')
    except UnicodeError:return b.decode('cp1252')

def time_value(s,header=''):
    s=str(s).strip()
    if not s:return None
    n=number(s)
    if n is not None:
        # Epoch detection only plausible modern dates; numeric otherwise elapsed.
        if 946684800000 <= n <= 4102444800000:
            return 'absolute',dt.datetime.fromtimestamp(n/1000,dt.timezone.utc)
        if 946684800 <= n <= 4102444800:
            return 'absolute',dt.datetime.fromtimestamp(n,dt.timezone.utc)
        if header.endswith(' ms'):n/=1000
        return 'elapsed',n
    try:
        d=dt.datetime.fromisoformat(s.replace('Z','+00:00'))
        return 'absolute',d
    except ValueError:pass
    for fmt in ('%m/%d/%Y %H:%M:%S.%f','%m/%d/%Y %H:%M:%S','%m/%d/%Y %I:%M:%S %p','%Y/%m/%d %H:%M:%S','%d.%m.%Y %H:%M:%S','%m/%d/%Y %H:%M','%m/%d/%Y %I:%M %p','%m/%d/%Y','%d.%m.%Y'):
        try:return 'absolute',dt.datetime.strptime(s,fmt)
        except ValueError:pass
    m=re.match(r'^(\d{1,3}):(\d\d)(?::(\d\d)(?:[.,](\d+))?)?$',s)
    if m:
        a,b,c,f=m.groups()
        if int(b)<60 and (not c or int(c)<60):
            if c is None:return 'elapsed',float(int(a)*60+int(b))
            return 'clock',int(a)*3600+int(b)*60+int(c)+(float('0.'+f) if f else 0)
    return None

def filename_timestamp(name):
    stem=Path(name).stem
    m=re.search(r'(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})[T _-]+(\d{2})[:._-]?(\d{2})(?:[:._-]?(\d{2}))?',stem)
    if not m:return None
    try:return dt.datetime(*map(int,m.groups(default='0')))
    except ValueError:return None

def parse_label_unit(s):
    s=str(s).strip()
    # Unit designations in brackets or parentheses: don't accidentally strip
    # descriptive suffixes such as "(absolute)" or "(bank 1)".
    m=re.search(r'\s*[\[(]([^\])]+)[\])]\s*$',s)
    if m:
        raw=m.group(1).strip()
        from sensors import normalize_unit
        known={'psi','kPa','hPa','MPa','bar','inHg','rpm','mph','km/h','°C','°F','%','°','lambda','V','A','N·m','count','g/s','l/h','L/h','mg/stroke','kg/h','mA','Hz','s','ms'}
        u=normalize_unit(raw)
        if u in known:return s[:m.start()].strip(),raw
    return s,''

def get_header_index(rows):
    best=None
    for i,row in enumerate(rows[:60]):
        names=[norm_name(c) for c in row]
        if not names:continue
        times=[j for j,n in enumerate(names) if n in TIME_KEYS or n.startswith('time seconds') or n.startswith('time from')]
        if not times:continue
        pids=[j for j,n in enumerate(names) if n in PID_KEYS]
        vals=[j for j,n in enumerate(names) if n in VAL_KEYS]
        units=[j for j,n in enumerate(names) if n in UNIT_KEYS]
        ids=[j for j,n in enumerate(names) if n in ID_KEYS]
        if pids and vals:return (i,times[0],pids[0],vals[0],units[0] if units else None, ids[0] if ids else None)
        if len(names)>=2 and (best is None or len(names)>len(rows[best[0]])):
            best=(i,times[0],None,None,None,None)
    return best

def parse_csv(path,filename=None):
    path=Path(path)
    text=decode_csv(path.read_bytes())
    if not text.strip():raise ValueError('Empty CSV')
    possibilities=[]
    for delim in (';',',','\t','|'):
        try:
            rows=list(csv.reader(io.StringIO(text),delimiter=delim))
            h=get_header_index(rows)
            if h is not None:
                score=(2 if h[2] is not None else 1,len(rows[h[0]]))
                possibilities.append((score,rows,h))
        except csv.Error:continue
    if not possibilities:raise ValueError('Could not locate a recognizable timestamp / sensor CSV header')
    _,rows,h=max(possibilities,key=lambda x:x[0])
    hi,ti,pi,vi,ui,idi=h; header=rows[hi]; nheader=[norm_name(x) for x in header]
    source='car_scanner_csv' if pi is not None else 'csv_wide'
    base_dt=None
    for r in rows[:hi]:
        if not r:continue
        first=r[0].strip().lower()
        if first.startswith(('date','start time','started','recorded')):
            for textvalue in (r[1:] if len(r)>1 else [r[0].partition(':')[2]]):
                v=time_value(textvalue)
                if v and v[0]=='absolute':base_dt=v[1];break
    if base_dt is None:base_dt=filename_timestamp(filename or path.name)
    date_ix=next((i for i,n in enumerate(nheader) if n=='date' and i!=ti),None)
    if nheader[ti]=='date' and any(n=='time' for n in nheader):
        date_ix=ti; ti=nheader.index('time')
    wide_cols={}
    if pi is None:
        for idx,head in enumerate(header):
            if idx in (ti,date_ix) or not head.strip():continue
            label,u=parse_label_unit(head);wide_cols[idx]=[label,u]
        if hi+1<len(rows):
            r=rows[hi+1]
            # Convention: separate unit row immediately after a wide header;
            # require missing/non-numeric timestamp and at least one unit-like cell.
            tv=time_value(r[ti] if ti<len(r) else '',nheader[ti])
            if tv is None and any(idx<len(r) and r[idx].strip() and number(r[idx]) is None for idx in wide_cols):
                from sensors import normalize_unit
                for idx,pair in wide_cols.items():
                    if idx<len(r) and not pair[1]:
                        u=normalize_unit(r[idx]); 
                        if len(u)<16:pair[1]=u
                hi+=1
    readings=[]; skipped=0; raw_valid=0
    first_abs=None; first_elapsed=None; first_clock=None; clock_offset=0; last_clock=None; time_modes=set()
    for r in rows[hi+1:]:
        if ti>=len(r):continue
        st=r[ti]
        if date_ix is not None and date_ix<len(r) and r[date_ix].strip():st=r[date_ix].strip()+' '+st
        tm=time_value(st,nheader[ti])
        if not tm:skipped+=1;continue
        mode,stamp=tm
        time_modes.add(mode)
        if mode=='absolute':
            if first_abs is None:first_abs=stamp
            try:elapsed=(stamp-first_abs).total_seconds()
            except TypeError: skipped+=1;continue
        elif mode=='clock':
            if last_clock is not None and stamp+12*3600<last_clock:clock_offset+=86400
            last_clock=stamp
            stamp+=clock_offset
            if first_clock is None:first_clock=stamp
            elapsed=stamp-first_clock
        else:
            if first_elapsed is None:first_elapsed=stamp
            elapsed=stamp-first_elapsed
        if elapsed < 0 or not math.isfinite(elapsed):skipped+=1;continue
        if pi is not None:
            if max(pi,vi)>=len(r):skipped+=1;continue
            v=number(r[vi])
            if v is None:skipped+=1;continue
            lab, maybe_unit=parse_label_unit(r[pi]);u=r[ui] if ui is not None and ui<len(r) else maybe_unit
            sid=r[idi] if idi is not None and idi<len(r) else None
            raw_valid+=1
            norm=normalize_signal(lab,v,u,sid)
            if norm:readings.append((round(elapsed,6),*norm))
        else:
            for idx,(lab,u) in wide_cols.items():
                if idx>=len(r):continue
                v=number(r[idx])
                if v is None:continue
                raw_valid+=1;norm=normalize_signal(lab,v,u)
                if norm:readings.append((round(elapsed,6),*norm))
    if not readings:raise ValueError('No finite sensor readings found in CSV')
    if len(time_modes)>1:raise ValueError('CSV mixes timestamp formats; cannot safely align readings')
    warnings=[]
    if skipped:warnings.append(f'{skipped} rows had missing/invalid timestamps or sensor readings')
    if base_dt is None and first_abs is None:warnings.append('Start date not present; relative times preserved')
    private_omitted=raw_valid-len(readings)
    if private_omitted:warnings.append(f'{private_omitted} location/identifier readings omitted from analytics; raw archive retained')
    started=first_abs or base_dt
    # For an elapsed-time export, base timestamp is recording start. Preserve
    # observed first elapsed rather than invent an absolute timestamp.
    if first_abs is None and started is not None and first_elapsed is not None:
        started=started+dt.timedelta(seconds=first_elapsed)
    return {'source':source,'started_at':started.isoformat() if started else None,'readings':readings,'warnings':warnings}
