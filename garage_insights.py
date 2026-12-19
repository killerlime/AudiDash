"""Conservative read-only usage summaries and guided, evidence-based diagnostics.

Trip summaries describe captured recordings and their eligible sampled intervals,
not reconstructed whole journeys or odometer/service-life predictions. No data
is inferred from unitless readings, APR specifications, or missing intervals.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import unicodedata
from bisect import bisect_left
from collections import defaultdict

MAX_LOGS = 100
MAX_ROWS_PER_SESSION = 100_000
MAX_ROWS_REPORT = 300_000
# Evidence screens (not manufacturer or failure thresholds).
MAX_INTERVAL = 2.0
MAX_PAIR_GAP = .25
RUNNING_RPM = 500.
STATIONARY_MPH = .5
POSITIVE_BOOST_PSI = 1.
COLD_START_MAX_F = 104.  # Documented screening definition: <= 40 C, not an OEM interval.
MIN_FUEL_ECONOMY_MI = .1
MIN_FUEL_ECONOMY_GAL = .01
LITRES_PER_US_GALLON = 3.785411784
TEMP_CHANNELS = {
    'coolant_temp':'max_coolant_f',
    'oil_temp':'max_oil_f',
    'iat':'max_iat_f',
    'atf_temp':'max_atf_f',
    'transmission_temp':'max_transmission_f',
}
_METRIC_KEYS = ['recorded_s','distance_mi','engine_on_s','idle_s','boost_s','cold_starts',
                'fuel_gal','fuel_economy_mpg',*TEMP_CHANNELS.values()]
_MAXIMA = set(TEMP_CHANNELS.values())
_SOURCE_KEYS = {'rpm','raw_rpm_x1000','speed','boost_gauge',*TEMP_CHANNELS}
_FUEL_LABELS = {'engine fuel rate','fuel rate','engine fuel consumption rate',
                'instant engine fuel rate','fuel consumption rate'}


def _slug(v):
    return re.sub(r'[^a-z0-9]+',' ',unicodedata.normalize('NFKD',str(v)).lower()).strip()


def _kind(row):
    key=row['sensor_key']
    if key in ('rpm','raw_rpm_x1000'):return 'rpm'
    if key in _SOURCE_KEYS:return key
    if key == 'fuel_rate' or (key.startswith('raw_') and _slug(row['label']) in _FUEL_LABELS):
        return 'fuel'
    return None


def _conversion(kind, unit):
    u=_slug(unit)
    if kind=='rpm':
        if u in {'rpm','r min','1 min','min 1'}:return (1.,0.)
        if u in {'1000 rpm','x1000 rpm','x 1000 rpm'}:return (1000.,0.)
    elif kind=='speed':
        if u=='mph':return (1.,0.)
        if u in {'km h','kph','kmph'}:return (.621371192,0.)
    elif kind=='boost_gauge' and u in {'psi','psig'}:return (1.,0.)
    elif kind in TEMP_CHANNELS:
        if u in {'f','deg f','fahrenheit'}:return (1.,0.)
        if u in {'c','deg c','celsius'}:return (1.8,32.)
    elif kind=='fuel':
        if u in {'l h','l hr','litres h','liters h','l per hour','litres per hour',
                 'liters per hour'}:return (1/LITRES_PER_US_GALLON,0.)
        # "gal/h" alone is ambiguous (US vs imperial). Do not guess.
        if u in {'us gal h','gal us h','gal h us','us gal hr','us gallons per hour','gph us','us gph'}:
            return (1.,0.)
    return None


def _convert_value(kind, value, conversion):
    if conversion is None or not isinstance(value,(int,float)) or not math.isfinite(value):
        return None
    value=value*conversion[0]+conversion[1]
    if not math.isfinite(value):return None
    # Broad physical screens only, not alerts; prevents stale/sentinel values
    # from driving calculations (e.g. -84psi custom gauge channel when off).
    ranges={'rpm':(0,10000),'speed':(0,300),'boost_gauge':(-15,100),'fuel':(0,150)}
    low,high=ranges.get(kind,(-100,500))
    return value if low<=value<=high else None


def _series(conn, sid, duration, row_budget):
    rows=defaultdict(lambda:defaultdict(list))
    units=defaultdict(set); present=set()
    query="""SELECT sensor_key,label,unit,elapsed,value FROM samples
        WHERE session_id=? AND (sensor_key IN ('rpm','raw_rpm_x1000','speed','boost_gauge',
            'coolant_temp','oil_temp','iat','atf_temp','transmission_temp','fuel_rate')
            OR sensor_key LIKE 'raw_%fuel%rate%')
        ORDER BY sensor_key,elapsed,id LIMIT ?"""
    processed=0
    for row in conn.execute(query,(sid,row_budget+1)):
        processed+=1
        if processed>row_budget:
            # Do not summarize a prefix of a large recording; the remaining
            # time or sensor keys could change every result.
            return {},set(),processed,True
        kind=_kind(row)
        if kind is None:continue
        key=row['sensor_key']; present.add(kind)
        conversion=_conversion(kind,row['unit']); units[(kind,key)].add(conversion)
        t=row['elapsed']
        if not isinstance(t,(float,int)) or not math.isfinite(t) or t<0:continue
        if duration is not None and t>duration+.001:continue
        rows[(kind,key)][t].append(_convert_value(kind,row['value'],conversion))
    series={}
    for (kind,key),by_time in rows.items():
        if None in units[(kind,key)] or len(units[(kind,key)])!=1:
            continue
        points=[]
        for t,values in sorted(by_time.items()):
            # Keep a contradictory/invalid timestamp as a barrier, so
            # downstream integration cannot bridge over an invalid reading.
            good=all(v is not None for v in values) and len(set(values))==1
            points.append((float(t),values[0] if good else None))
        if not any(v is not None for t,v in points):continue
        series.setdefault(kind,{})[key]=points
    return series,present,processed,False


def _pick(series,kind,preferred=()):
    streams=series.get(kind,{})
    if not streams:return None,[]
    for key in preferred:
        if key in streams and sum(v is not None for _,v in streams[key])>=2:
            return key,streams[key]
    key=max(streams,key=lambda k:(sum(v is not None for _,v in streams[k]),k))
    return key,streams[key]


def _nearest(points,t,times=None,tolerance=MAX_PAIR_GAP):
    if not points:return None
    if times is None:times=[p[0] for p in points]
    idx=bisect_left(times,t)
    candidates=[i for i in (idx-1,idx) if 0<=i<len(points)]
    if not candidates:return None
    best=min(candidates,key=lambda i:(abs(times[i]-t),times[i]))
    if abs(times[best]-t)>tolerance:return None
    return points[best]


def _paired(primary,secondary):
    """Retain primary time series with one-to-one closest secondary samples.

    Unmatched/invalid primary and secondary observations remain barriers. A
    subsequent interval also has to pass the gap checks in BOTH streams.
    """
    if not primary or not secondary:return []
    secondary_times=[p[0] for p in secondary]
    assignments={}
    for t,v in primary:
        if v is None:continue
        p=_nearest(secondary,t,secondary_times)
        if p is None:continue
        st,sv=p
        previous=assignments.get(st)
        if previous is None or (abs(st-t),t)<(abs(st-previous[0]),previous[0]):
            assignments[st]=(t,v,st,sv)
    by_primary={p[0]:p for p in assignments.values()}
    return [(t,(p[1],p[2],p[3]) if (p:=by_primary.get(t)) is not None and p[3] is not None else None)
            for t,_ in primary]


def _segments(points, secondary=None):
    """Only integrate consecutive valid endpoints across a bounded gap.

    If paired values, also ensure every intervening observation in secondary
    stream is valid and no interval within it exceeds MAX_INTERVAL. This avoids
    bridging contradictory or missing secondary timestamps.
    """
    secondary_times=[p[0] for p in secondary] if secondary is not None else None
    for (a,v),(b,w) in zip(points,points[1:]):
        gap=b-a
        if not 0<gap<=MAX_INTERVAL or v is None or w is None:continue
        if secondary_times is not None:
            st1,st2=v[1],w[1]
            if not 0<st2-st1<=MAX_INTERVAL:continue
            start=bisect_left(secondary_times,st1)
            end=bisect_left(secondary_times,st2)
            if start>=len(secondary) or end>=len(secondary):continue
            between=secondary[start:end+1]
            if any(x[1] is None for x in between):continue
            yield a,b,v,w,between
        else:yield a,b,v,w,[]


def _integral(points):
    total=coverage=0.
    for a,b,v,w,_ in _segments(points):
        gap=b-a
        total+=gap*(v+w)/2/3600
        coverage+=gap
    return (total,coverage) if coverage>0 else (None,0.)


def _time_condition(points, condition, secondary=None, secondary_condition=None):
    duration=coverage=0.
    for a,b,v,w,between in _segments(points,secondary):
        gap=b-a; coverage+=gap
        if condition(v) and condition(w) and (secondary_condition is None or
                all(secondary_condition(x[1]) for x in between)):
            duration+=gap
    return (duration,coverage) if coverage>0 else (None,0.)


def _cold_start_count(rpm,coolant):
    """Count only observed off -> running transitions with a recent coolant sample.

    Need two adjacent zero-RPM samples, a subsequent running pair, and a
    qualifying coolant observation within 2s preceding the running point. A
    recording that begins already running cannot count as a start.
    """
    if not rpm or not coolant:return None,0
    coverage_count=0; number=0; off=False; saw_off=0; run_points=0; candidate=None
    temp_times=[t for t,_ in coolant]
    for i,(t,v) in enumerate(rpm):
        if v is None or (i>0 and (t-rpm[i-1][0]>MAX_INTERVAL or rpm[i-1][1] is None)):
            off=False;saw_off=0;run_points=0;candidate=None
        if v is None:continue
        if v==0:
            saw_off+=1;off=saw_off>=2;run_points=0;candidate=None
        elif v>=RUNNING_RPM:
            saw_off=0
            if off and run_points==0:
                # A nearest temperature at or before engine start is required.
                idx=bisect_left(temp_times,t)
                if idx<len(temp_times) and temp_times[idx]==t:temp=coolant[idx]
                elif idx>0:temp=coolant[idx-1]
                else:temp=None
                if temp and 0<=t-temp[0]<=2 and temp[1] is not None:
                    candidate=temp[1]
            run_points+=1
            if off and run_points==2:
                if candidate is not None:
                    coverage_count+=1
                    if candidate<=COLD_START_MAX_F:number+=1
                off=False;candidate=None
        else:
            # A crank-speed observation between off/running is allowed but
            # no more than our ordinary interval continuity requirement.
            saw_off=0
            if run_points:
                off=False;candidate=None
            run_points=0
    return (number if coverage_count else None),coverage_count


def _fuel_economy(speed,fuel):
    total_miles=total_gal=coverage=0.
    for a,b,v,w,between in _segments(_paired(speed,fuel),fuel):
        gap=b-a
        total_miles+=gap*(v[0]+w[0])/2/3600
        # Secondary sample endpoints are observed within .25s of speed. Their
        # actual spacing may differ; integrate the observed fuel samples over
        # that actual span, not extrapolated to the speed timestamps.
        total_gal+=sum((right[0]-left[0])*(left[1]+right[1])/2/3600
                       for left,right in zip(between,between[1:]))
        coverage+=gap
    if total_miles < MIN_FUEL_ECONOMY_MI or total_gal < MIN_FUEL_ECONOMY_GAL:return None,None,None,0.
    return total_miles/total_gal,total_miles,total_gal,coverage


def _session(conn,row,row_budget):
    result={k:row[k] for k in ('id','name','started_at','duration_s','status')}
    result.update({'context':'unavailable','metrics':dict.fromkeys(_METRIC_KEYS),
                   'coverage_s':{},'chart_keys':[],'notes':[]})
    duration=row['duration_s']
    if not isinstance(duration,(int,float)) or not math.isfinite(duration) or duration<0:
        duration=None
    result['duration_s']=duration
    if row['status']!='completed':
        result['notes'].append('Archived recording has no completed decoded data.')
        return result,0
    m=result['metrics'];coverage=result['coverage_s'];notes=result['notes'];keys=result['chart_keys']
    m['recorded_s']=duration
    if row_budget<=0:
        result['context']='insufficient_coverage'
        notes.append('Usage calculations unavailable: report sample-row processing budget reached; no partial result or guess is produced.')
        result['sample_budget_exceeded']=True
        return result,0
    series,present,processed,exceeded=_series(conn,row['id'],duration,row_budget)
    if exceeded:
        result['context']='insufficient_coverage'
        notes.append('Usage calculations unavailable: recording exceeds the report sample-row processing budget. Raw log and Trends remain available; no partial calculation.')
        result['sample_budget_exceeded']=True
        return result,processed
    rk,rpm=_pick(series,'rpm',('rpm','raw_rpm_x1000'))
    sk,speed=_pick(series,'speed')
    bk,boost=_pick(series,'boost_gauge')
    fk,fuel=_pick(series,'fuel',('fuel_rate',))
    ck,coolant=_pick(series,'coolant_temp')

    def put(key,value,cov=None,*sources):
        if value is None:return
        m[key]=round(value,5)
        if cov is not None:coverage[key]=round(cov,3)
        for k in sources:
            if k and k not in keys:keys.append(k)

    dist,cov=_integral(speed);put('distance_mi',dist,cov,sk)
    if dist is None:notes.append('Distance unavailable: known speed units and consecutive valid observations within 2 s required.')
    on,cov=_time_condition(rpm,lambda v:v>=RUNNING_RPM)
    put('engine_on_s',on,cov,rk)
    if on is None:notes.append('Engine-on time unavailable: valid RPM intervals are missing.')
    idle,cov=_time_condition(_paired(rpm,speed),lambda p:p[0]>=RUNNING_RPM and p[2]<=STATIONARY_MPH,
                             speed,lambda v:v<=STATIONARY_MPH)
    put('idle_s',idle,cov,rk,sk)
    if idle is None:notes.append('Idle time unavailable: no synchronized, valid speed/RPM intervals.')
    bt,cov=_time_condition(_paired(rpm,boost),lambda p:p[0]>=RUNNING_RPM and p[2]>=POSITIVE_BOOST_PSI,
                           boost,lambda v:v>=POSITIVE_BOOST_PSI)
    put('boost_s',bt,cov,rk,bk)
    if bt is None:notes.append('Time in boost unavailable: synchronized engine-running RPM and valid gauge pressure are required.')
    count,starts_checked=_cold_start_count(rpm,coolant)
    if count is not None:put('cold_starts',count,None,rk,ck)
    else:notes.append('Cold starts unavailable: no qualifying observed stop-to-start transition with preceding coolant evidence.')
    result['starts_with_coolant_evidence']=starts_checked
    gal,cov=_integral(fuel);put('fuel_gal',gal,cov,fk)
    if gal is None:notes.append('Fuel used unavailable: no explicit unit-labeled fuel-volume rate across valid sampling intervals.')
    economy,pmiles,pgal,cov=_fuel_economy(speed,fuel)
    put('fuel_economy_mpg',economy,cov,sk,fk)
    if economy is not None:
        result['economy_basis']={'distance_mi':pmiles,'fuel_gal':pgal}
    for kind,key in TEMP_CHANNELS.items():
        tk,points=_pick(series,kind)
        # Require running evidence and at least 3 valid paired readings. This
        # is a recorded peak (not average or a component health judgment).
        observed=[(t,p[0]) for t,p in _paired(points,rpm) if p is not None and p[2]>=RUNNING_RPM]
        if len(observed)>=3 and observed[-1][0]-observed[0][0]>=.2:
            put(key,max(v for _,v in observed),None,tk,rk)
    if on is not None:
        result['context']='engine_off_observed' if on==0 else 'engine_running_observed'
        if on>0 and dist is not None and dist>.01:
            result['context']='movement_observed'
        elif on>0 and dist is not None and dist<=.01 and idle is not None and idle>0:
            result['context']='stationary_engine_running_observed'
    elif dist is not None and dist>.01:
        result['context']='movement_observed_engine_state_unknown'
    else:
        result['context']='insufficient_coverage'
    # Prioritize a small number of useful exact source keys for the Trends page.
    result['chart_keys']=keys[:6]
    unqualified=sorted(present-set(series))
    if unqualified:
        notes.append('Unsupported/mixed units or invalid values excluded: '+', '.join(unqualified)+'.')
    notes.append('Totals cover valid intervals in this recording; RPM transitions and sampled gaps are not filled. Missing results are not zero.')
    return result,processed


def _parse_start(value):
    if not isinstance(value,str) or not value.strip():return None
    try:return dt.datetime.fromisoformat(value.replace('Z','+00:00'))
    except (ValueError,OverflowError):return None


def _dedupe(sessions):
    # Archive imports already suppress byte-identical files. Additional partial
    # recordings may overlap. Exclude entire known-overlapping log from summed
    # quantities, preferring the longer recording, never merging/interpolating.
    included=[]; seen=[];excluded=[]
    completed=[s for s in sessions if s['status']=='completed']
    for s in sorted(completed,key=lambda x:(x['duration_s'] or 0,x['id']),reverse=True):
        start=_parse_start(s['started_at']);duration=s['duration_s'];interval=None
        if start is not None and duration is not None and duration>0:
            domain='offset' if start.tzinfo else 'local'
            if start.tzinfo:start=start.astimezone(dt.timezone.utc).replace(tzinfo=None)
            try:interval=(domain,start,start+dt.timedelta(seconds=duration))
            except (OverflowError,ValueError):interval=None
        if interval and any(interval[0]==x[0] and interval[1]<x[2] and x[1]<interval[2] for x in seen):
            excluded.append(s['id']);s['notes'].append('Not included in usage totals because its recorded time overlaps another retained, longer recording.')
            s['included_in_totals']=False;continue
        if interval:seen.append(interval)
        s['included_in_totals']=True
        included.append(s)
    return included,excluded


def _aggregate(sessions):
    result={'recordings':len(sessions),'metrics':dict.fromkeys(_METRIC_KEYS),'coverage_s':{},'counts':{}}
    for key in _METRIC_KEYS:
        qualifying=[s for s in sessions if s['metrics'].get(key) is not None]
        result['counts'][key]=len(qualifying)
        if not qualifying:continue
        values=[s['metrics'][key] for s in qualifying]
        if key=='fuel_economy_mpg':
            basis=[s['economy_basis'] for s in qualifying]
            number=sum(b['distance_mi'] for b in basis)/sum(b['fuel_gal'] for b in basis)
        else:number=max(values) if key in _MAXIMA else sum(values)
        result['metrics'][key]=round(number,5)
        coverages=[s['coverage_s'][key] for s in qualifying if key in s['coverage_s']]
        if coverages:result['coverage_s'][key]=round(sum(coverages),3)
    return result


def _periods(sessions):
    groups={name:defaultdict(list) for name in ('daily','weekly','monthly','annual')}
    for s in sessions:
        start=_parse_start(s['started_at'])
        if start is None:continue
        # Use the recorded start's as-stored local date, never force an unknown
        # offset or rely on the server's timezone. Cross-midnight sessions are
        # attributed to the recording's start period, not split into guesses.
        d=start.date();iso=d.isocalendar()
        for period,key in [('daily',d.isoformat()),('weekly',f'{iso.year:04}-W{iso.week:02}'),
                           ('monthly',f'{d.year:04}-{d.month:02}'),('annual',str(d.year))]:
            groups[period][key].append(s)
    return {kind:[{'period':key,**_aggregate(items)} for key,items in sorted(groups[kind].items(),reverse=True)]
            for kind in groups}


def _maintenance(summary,vehicle,due):
    out=[];m=summary['metrics'];counts=summary['counts']
    if m['engine_on_s'] is not None:
        out.append({'title':'Recorded engine use','status':'observed',
                    'detail':f"{m['engine_on_s']/3600:.2f} engine-running hours across sampled intervals in {counts['engine_on_s']} logs. These are lower-bound captures, not the vehicle's lifetime or since-service hours."})
    else:out.append({'title':'Engine use','status':'collecting','detail':'Need RPM intervals before estimating recorded engine hours.'})
    if m['cold_starts'] is not None:
        out.append({'title':'Observed cold starts','status':'observed',
                    'detail':f"{int(m['cold_starts'])} qualifying cold-start transitions in recorded logs. This is not a lifetime count. Track operating patterns alongside the existing maintenance records; no service interval is automatically changed."})
    else:out.append({'title':'Cold-start patterns','status':'collecting','detail':'Need a continuous RPM log beginning with engine-off and coolant temperature nearby. Starting a recording after the engine starts cannot identify cold starts.'})
    if m['idle_s'] is not None:
        out.append({'title':'Recorded stationary engine use','status':'observed',
                    'detail':f"{m['idle_s']/60:.1f} minutes of captured running and stationary-speed intervals. This metric is a usage consideration only; no automatic oil life or maintenance due calculation."})
    if vehicle and vehicle.get('odometer_estimated') is True:
        out.append({'title':'Confirm current odometer','status':'review',
                    'detail':'The current odometer is owner-estimated. Update the actual dashboard reading rather than incrementing it with incomplete recorded distance.'})
    for item in due or []:
        if not isinstance(item,dict) or item.get('status') not in ('unknown','due_soon','overdue'):continue
        out.append({'title':str(item.get('service','Scheduled maintenance')),'status':item['status'],
                    'detail':f"{item.get('status_label','')}. {item.get('detail','')}",
                    'source':'Existing Audi/owner schedule and documented history; see Maintenance.'})
    return out


def _questions(summary,sessions,health,due):
    checks=(health or {}).get('checks') or []
    events=(health or {}).get('events') or []
    m=summary['metrics'];questions=[]
    def ask(ident,question,terms,missing):
        matches=[c for c in checks if c.get('status')!='insufficient' and
                 any(term in (str(c.get('key',''))+' '+str(c.get('title',''))+' '+str(c.get('category',''))).lower() for term in terms)]
        out={'id':ident,'question':question}
        if matches:
            # Review flags first; do not concatenate unrelated checks into a
            # diagnosis. Surface source and exact session when available.
            matches.sort(key=lambda c:c.get('status')!='review')
            snippets=[]
            for c in matches[:4]:
                detail=c.get('detail','')
                latest=c.get('latest') or {}
                text=c.get('title','Recorded check')+': '+detail
                if latest.get('value') is not None:
                    text+=f" Latest {latest.get('label','reading')}: {latest['value']} {latest.get('unit','')}."
                base=c.get('baseline') or {}
                if base.get('status')=='ready' and base.get('detail'):
                    text+=' '+base['detail']
                snippets.append(text)
            out['answer']=' '.join(snippets)+' These checks describe available evidence, not a confirmed mechanical diagnosis.'
            chosen=matches[0];latest=chosen.get('latest') or {}
            if latest.get('session_id') is not None:
                out['session_id']=latest['session_id'];out['chart_keys']=(chosen.get('source_keys') or [])[:6]
        else:out['answer']=missing
        questions.append(out)
    ask('fuel_pressure','Is my fuel system keeping up with the tune?',('rail','fuel pressure','low-side','lambda'),
        'No qualified requested-versus-actual fuel pressure or lambda comparison is available yet. Logs need those channels recorded together with meaningful engine-load/RPM demand. Actual fuel ethanol content and tune assumptions matter; pressure alone cannot establish fueling capacity.')
    ask('boost','Is turbo boost behavior changing?',('turbo','boost','wastegate'),
        'Insufficient comparable boost observations to establish a trend. Request/actual reference types and units must match, and baseline comparisons need similar operating conditions. A peak without load and RPM context is not an indication of turbo health.')
    ask('timing','Which cylinder is showing timing corrections?',('timing','knock','retard','misfire'),
        'No qualified cylinder-specific running/high-demand timing observations are available. Record per-cylinder corrections, RPM and load together. Missing observations are not proof of zero knock or misfires.')
    ask('thermal','How are recorded temperatures trending?',('temperature','thermal','coolant','heat soak'),
        'No comparable thermal trend is established from the currently eligible logs. Record intake, coolant and oil temperatures with valid running and load context across drives.')
    recent=[e for e in events if e.get('severity')=='review']
    if recent:
        e=recent[0];q={'id':'reviews','question':'Which recent events should I review?',
                      'answer':f"{e.get('title','Recorded review event')}: {e.get('detail','')} Review its original recording; an event flag is not a confirmed fault.",
                      'session_id':e.get('session_id'),'chart_keys':(e.get('source_keys') or [])[:6]}
    elif health is None:
        q={'id':'reviews','question':'Which recent events should I review?',
           'answer':'Health event evidence was not included in this response. See the Health page for evaluated checks and review events.'}
    else:
        q={'id':'reviews','question':'Which recent events should I review?',
           'answer':'No review events were detected in the currently evaluated portions. Some checks may not be evaluated at all; this is not confirmation that the vehicle is healthy.'}
    questions.append(q)
    parts=[]
    if m['distance_mi'] is not None:parts.append(f"Estimate of captured distance: {m['distance_mi']:.2f} miles.")
    if m['engine_on_s'] is not None:parts.append(f"Captured engine-running time: {m['engine_on_s']/60:.1f} minutes.")
    if m['idle_s'] is not None:parts.append(f"Captured stationary-running time: {m['idle_s']/60:.1f} minutes.")
    if m['fuel_gal'] is not None:parts.append(f"Integrated logged fuel-rate estimate: {m['fuel_gal']:.3f} US gallons.")
    questions.append({'id':'usage','question':'What do my recorded trips tell me about driving usage?',
                      'answer':(' '.join(parts)+' These are sampled portions of logs, not all driving.' if parts else
                                'Current recordings have too little eligible usage data. Known units and gap-bounded time series are necessary; unavailable measurements are not zero.')})
    due_items=[f"{i.get('service','Service')}: {i.get('status_label','')}" for i in due or []
               if isinstance(i,dict) and i.get('status') in ('overdue','due_soon','unknown')]
    questions.append({'id':'maintenance','question':'What maintenance should I review?',
                      'answer':('; '.join(due_items)+'. See the Maintenance page for documented service history and qualifications.' if due_items else
                                'See the Maintenance page for current scheduled-service evidence.')+
                               ' Partial log usage supplements, but does not replace or reset, the Audi/owner schedule. Confirm odometer and completed service dates.'})
    return questions


def insights_report(conn, *, vehicle=None, due=None, health=None, limit=MAX_LOGS):
    """Read-only bounded response. sqlite3.Row is the existing Store's factory."""
    lim=max(1,min(int(limit),MAX_LOGS))
    total=conn.execute('SELECT COUNT(*) FROM sessions').fetchone()[0]
    rows=conn.execute("""SELECT id,name,started_at,duration_s,status FROM sessions
        ORDER BY COALESCE(started_at,imported_at) DESC,id DESC LIMIT ?""",(lim,)).fetchall()
    sessions=[]; remaining=MAX_ROWS_REPORT
    for row in rows:
        cap=max(0,min(MAX_ROWS_PER_SESSION,remaining-1))
        result,processed=_session(conn,row,cap)
        sessions.append(result);remaining-=processed
    included,overlap=_dedupe(sessions)
    summary=_aggregate(included)
    summary['recordings']=len(sessions)
    summary['aggregated_recordings']=len(included)
    summary['overlapping_recordings_excluded']=overlap
    summary['sample_budget_exceeded_sessions']=sum(s.get('sample_budget_exceeded') is True for s in sessions)
    notes=[
        'Trip analytics summarize captured recordings only. A log may be parked, partial, or include several trips; totals are not odometer, unique-trip, or lifetime totals.',
        'Consecutive valid observations no more than 2 s apart; synchronized RPM/speed, RPM/boost and fuel economy comparisons need independent observations within 0.25 s. No gaps are filled. Engine-running time requires RPM >= 500 at both endpoints; idle pairs also require speed <= 0.5 mph; time in boost requires gauge pressure >= 1 psi. These are usage definitions, not vehicle fault thresholds.',
        'Distance and fuel volume integrate unit-verified rate samples. Fuel economy uses only contemporaneous speed/explicit fuel rate intervals and ignores tiny near-zero samples; estimates inherit the reported fuel-rate model and are not independently calibrated for E85.',
        'Cold-start counts only include observed transitions from zero RPM to running RPM with a preceding coolant sample <= 104 °F (40 °C). Missing qualifying starts do not establish a zero count.',
        'Temperature peaks require at least three independently RPM-paired running samples. Unavailable fields are null, not zero. A zero time is only reported with qualifying coverage.',
        'Known overlapping recordings are excluded from summed totals (longer log retained); overlaps cannot be reliably identified for logs without comparable start timestamps. Calendar groups use the start date as stored and do not split cross-midnight logs. Summary scope is the latest '+str(lim)+' recordings at most.',
        'Work is bounded to 300,000 relevant rows per report and 100,000 per recording. Over-budget recordings are not partially calculated; their recording-duration metadata and raw archive remain available.',
        'Guided diagnostic insights are local, deterministic evidence summaries. No external AI service, part diagnosis, predicted failure, or changes to the ECU or maintenance schedule.',
    ]
    return {'total':total,'limit':lim,'sessions':sessions,'summary':summary,'periods':_periods(included),
            'maintenance':_maintenance(summary,vehicle,due),'questions':_questions(summary,sessions,health,due),'notes':notes}
