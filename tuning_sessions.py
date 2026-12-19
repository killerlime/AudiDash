"""Read-only APR tuning-session summaries of actually recorded Car Scanner channels.

The metrics are per-log sample peaks, never vehicle/dyno ratings.  No power is
inferred from boost, fuel consumption, load %, tune advertising or target torque.
No interpolation/extrapolation is used across time gaps or sessions.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
import datetime as dt
import math
import re

# Screening/context tolerances, NOT component fault limits or tuning targets.
MAX_PAIR_GAP_S = .25
MIN_POINTS = 3
MIN_SPAN_S = .2
RUNNING_RPM = 500
MAX_SESSION_LIMIT = 100
TRACE_POINT_LIMIT = 96
# Each request has a deterministic row-work cap, not a sampled peak scan.
# A log that reaches either cap is explicitly skipped, never summarized from
# only its first rows. Long recordings remain available in Sessions & Trends.
MAX_RELEVANT_ROWS_PER_SESSION = 120_000
MAX_RELEVANT_ROWS_TOTAL = 450_000
HP_PER_KW = 1.3410220896
HP_PER_PS = .9863200706
LBFT_PER_NM = .7375621493
HP_DIVISOR = 5252.113122

# Exact supported label slugs of reported engine-power signals.  Unqualified
# 'power', 'power requested', wheel/gearbox power, etc. are deliberately absent.
_POWER_LABELS = {
    'engine power': 'reported',
    'engine power actual': 'reported',
    'actual engine power': 'reported',
    'engine horsepower': 'reported',
    'instant engine power': 'reported',
    'instant engine power based on engine torque': 'torque_model',
    'instant engine power based on torque': 'torque_model',
    'instant engine power based on fuel consumption': 'fuel_model',
}
_TORQUE_LABELS = {'engine torque','engine torque actual','actual engine torque','engine torque actual value'}
_BASE_KEYS = {'rpm','raw_rpm_x1000','engine_torque','boost_gauge','speed','pedal','load','engine_power'}
_CONTEXT_CHANNELS = {
    'iat': ('Intake air temperature','temperature','°F'),
    'charge_air_temp': ('Charge air cooler temperature','temperature','°F'),
    'ignition_timing': ('Ignition timing advance','angle','°'),
    'rail_actual': ('Fuel rail pressure actual','pressure','psi'),
    'rail_target': ('Fuel rail pressure requested','pressure','psi'),
    'lpfp_actual': ('Low-side fuel pressure actual','pressure','psi'),
    'atf_temp': ('ATF temperature','temperature','°F'),
    'transmission_temp': ('Transmission oil temperature','temperature','°F'),
}


def _slug(s):
    import unicodedata
    return re.sub(r'[^a-z0-9]+',' ',unicodedata.normalize('NFKD',str(s)).lower()).strip()


def _unit_factor(kind, unit):
    u = _slug(unit)
    # No units => no interpretation. Normalized ECU torque is lb-ft.
    if kind == 'torque':
        if u in {'lb ft','lbf ft','ft lb','ft lbf','pound foot','pound feet'}: return 1.
        if u in {'nm','n m','newton meter','newton metre'}: return LBFT_PER_NM
    elif kind == 'power':
        if u in {'hp','bhp','horsepower','mechanical horsepower'}: return 1.
        if u in {'kw','kilowatt','kilowatts'}: return HP_PER_KW
        if u in {'ps','metric horsepower'}: return HP_PER_PS
    elif kind == 'rpm':
        if u in {'rpm','r min','1 min','min 1'}: return 1.
        # The one BRC raw fallback has a verified scaling in sensors.py.
        if u in {'1000 rpm','x1000 rpm','x 1000 rpm'}: return 1000.
    elif kind == 'boost' and u in {'psi','psig'}: return 1.
    elif kind == 'speed':
        if u == 'mph': return 1.
        if u in {'km h','kph'}: return .621371192
    elif kind == 'percent' and str(unit).strip().lower() in {'%','percent'}: return 1.
    # The importer already normalizes these canonical temperature and
    # pressure channels; do not guess a native BRC unit.
    elif kind == 'temperature' and str(unit).strip()=='°F': return 1.
    elif kind == 'pressure' and str(unit).strip().lower()=='psi': return 1.
    elif kind == 'angle' and str(unit).strip() in {'°','deg','degrees'}: return 1.
    # Selected gear is a dimensionless ordinal on this eight-speed platform.
    elif kind == 'gear' and u in {'','gear','count'}: return 1.
    return None


def _channel(row):
    key = row['sensor_key']
    label = _slug(row['label'])
    if key in ('rpm','raw_rpm_x1000'): return 'rpm', 'rpm'
    if key == 'engine_torque' or (key.startswith('raw_') and label in _TORQUE_LABELS):
        return 'torque','torque'
    if key == 'boost_gauge': return 'boost','boost'
    if key == 'speed': return 'speed','speed'
    if key in ('pedal','load'): return key, 'percent'
    if key == 'gear' and label == 'selected gear': return 'gear','gear'
    if key in _CONTEXT_CHANNELS: return key,_CONTEXT_CHANNELS[key][1]
    if key == 'engine_power' or key.startswith('raw_'):
        category = _POWER_LABELS.get(label)
        if category: return 'power:'+category, 'power'
    return None


def _consistent_points(points):
    """Collapse equal duplicates, discard contradictory values at same timestamp."""
    by_time = defaultdict(set)
    for t,v in points: by_time[t].add(v)
    return [(t,next(iter(v))) for t,v in sorted(by_time.items()) if len(v)==1]


def _enough(points):
    return len(points)>=MIN_POINTS and points[-1][0]-points[0][0]>=MIN_SPAN_S


def _peak(points):
    return max(points,key=lambda row:row[1])


def _nearest_index(times, t):
    index=bisect_left(times,t)
    candidates=[j for j in (index-1,index) if 0<=j<len(times)]
    if not candidates: return None
    return min(candidates,key=lambda j:(abs(times[j]-t),times[j]))


def _running_pairs(points, rpm):
    """Closest observation per RPM timestamp; no reuse/averaging/interpolation.

    Select nearest including engine-off readings first, then reject any pair
    whose observed RPM is below the running threshold or whose gap exceeds .25s.
    No magnitude-biased selection is performed; both streams stay within this log.
    """
    times=[t for t,_ in rpm]
    chosen={}
    for t,v in points:
        i=_nearest_index(times,t)
        if i is None: continue
        rt,rv=rpm[i]; gap=abs(rt-t)
        if rv<RUNNING_RPM or gap>MAX_PAIR_GAP_S: continue
        old=chosen.get(i)
        if old is None or (gap,t)<(old[-1],old[0]):
            chosen[i]=(t,v,rt,rv,gap)
    return sorted(chosen.values())


def _stamp(start, elapsed):
    if not start:return None
    try:return (dt.datetime.fromisoformat(start.replace('Z','+00:00'))+dt.timedelta(seconds=elapsed)).isoformat(timespec='milliseconds')
    except (TypeError, ValueError, OverflowError):return None


def _metric(s, key,label,unit,points,source_keys,provenance,notes,decimals=2,**extra):
    t,value,*_ = _peak(points)
    return {'key':key,'label':label,'value':round(value,decimals),'unit':unit,
            'elapsed_s':t,'recorded_at':_stamp(s.get('started_at'),t),
            'samples':len(points),'source_keys':list(dict.fromkeys(source_keys)),
            'notes':notes,'provenance':provenance,**extra}


def _series(conn, sid, row_budget):
    grouped=defaultdict(list); raw_units=defaultdict(set); missing=set()
    # No unrelated telemetry is loaded into this read-only summary. Include raw
    # keys only for the exact label allowlist in _channel; keep originals intact.
    keys=sorted(_BASE_KEYS|set(_CONTEXT_CHANNELS)|{'gear'})
    query='''SELECT sensor_key,label,unit,elapsed,value FROM samples
             WHERE session_id=? AND (sensor_key IN ('''+','.join('?' for _ in keys)+''')
                 OR sensor_key LIKE 'raw_%power%' OR sensor_key LIKE 'raw_%horsepower%' OR sensor_key LIKE 'raw_%torque%')
             ORDER BY sensor_key,elapsed,id LIMIT ?'''
    examined=0
    for row in conn.execute(query,(sid,*keys,row_budget)):
        examined+=1
        # Reaching the bound is deliberately conservative, including the
        # exact-cap edge: completeness is not established within the budget.
        if examined>=row_budget:return {},set(),examined,True
        classification=_channel(row)
        if classification is None:continue
        category,kind=classification; key=row['sensor_key']
        factor=_unit_factor(kind,row['unit']); raw_units[(category,key)].add(factor)
        if factor is None:
            missing.add(category);continue
        t,v=row['elapsed'],row['value']
        if not (math.isfinite(t) and t>=0 and math.isfinite(v)):continue
        v*=factor
        if not math.isfinite(v):continue
        if kind=='rpm' and not 0<=v<=10000:continue
        # Gauge pressure physically cannot be below approximately -1 bar at
        # sea level. Invalid stale/custom engine-off values are not performance.
        if kind=='boost' and v < -15:continue
        if kind=='speed' and v<0:continue
        if kind=='percent' and not 0<=v<=100:continue
        if kind=='gear' and (not v.is_integer() or not 1<=v<=8):continue
        if kind=='temperature' and v < -459.67:continue
        if kind=='pressure' and v<0:continue
        grouped[(category,key)].append((t,v))
    series={}
    for (category,key),points in grouped.items():
        # Mixed/unknown units in a single key are not safe to aggregate/graph.
        if len(raw_units[(category,key)])!=1 or None in raw_units[(category,key)]:
            missing.add(category);continue
        points=_consistent_points(points)
        if points:
            series.setdefault(category,{})[key]=points
    return series, missing, examined, False


def _pick(series, category, preferred=()):
    streams=series.get(category,{})
    # Never merge separate source keys into a synthetic peak stream; prefer the
    # canonical native signal, otherwise select the best covered single stream.
    for key in preferred:
        if key in streams and _enough(streams[key]): return key,streams[key]
    if not streams:return None,[]
    key=max(streams,key=lambda k:(len(streams[k]),k))
    return key,streams[key]


def _trace(key,label,unit,pairs,source_keys,gear_stream=(),gear_key=None,notes=''):
    """Emit a small, noninterpolated RPM scatter sample and full observed range.

    Retain both chronological endpoints and actual x/y extrema, then uniformly
    sample other observations. Each plotted item remains a real time pair,
    rather than a bin mean, interpolated curve, or independently sorted signal.
    """
    if not _enough(pairs):return None
    indices={0,len(pairs)-1}
    for col in (1,3):
        indices.add(min(range(len(pairs)),key=lambda i:pairs[i][col]))
        indices.add(max(range(len(pairs)),key=lambda i:pairs[i][col]))
    slots=TRACE_POINT_LIMIT-len(indices)
    if len(pairs)<=TRACE_POINT_LIMIT:
        indices=range(len(pairs))
    else:
        for n in range(1,slots+1):
            indices.add(round(n*(len(pairs)-1)/(slots+1)))
        indices=sorted(indices)
    gt=[t for t,_ in gear_stream]; points=[]
    for i in indices:
        t,value,rt,rpm,gap=pairs[i]
        gear=None
        j=_nearest_index(gt,t)
        if j is not None and abs(gt[j]-t)<=MAX_PAIR_GAP_S and abs(gt[j]-rt)<=MAX_PAIR_GAP_S:
            gear=int(gear_stream[j][1])
        points.append([round(rpm,3),round(value,3),round(t,3),gear])
    keys=list(dict.fromkeys(k for k in source_keys if k))
    if gear_key and any(p[3] is not None for p in points):keys.append(gear_key)
    return {'key':key,'label':label,'unit':unit,'points':points,'samples':len(pairs),
            'shown':len(points),'source_keys':keys,'notes':notes,
            'rpm_min':round(min(p[3] for p in pairs),3),'rpm_max':round(max(p[3] for p in pairs),3),
            'min':round(min(p[1] for p in pairs),3),'max':round(max(p[1] for p in pairs),3),
            'max_pair_gap_s':round(max(p[4] for p in pairs),3)}


def _summarize(conn,session,row_budget):
    s={k:session[k] for k in ('id','name','source','format_source','started_at','ended_at','duration_s','status','sample_count','sensor_count','filename')}
    s['metrics']=[];s['traces']=[];s['notes']=[];s['chart_keys']=[];s['context']='unavailable';s['relevant_rows_examined']=0
    if s['status']!='completed':
        s['notes'].append('Original log archived; decoded performance data is not yet available.')
        return s
    if row_budget<=0:
        s['analysis_skip_reason']='request_row_budget'
        s['notes'].append('Performance summary not evaluated: this request exhausted its relevant-sample work budget. Original recording remains available in Sessions & Trends.')
        return s
    series,missing,examined,limited=_series(conn,s['id'],row_budget)
    s['relevant_rows_examined']=examined
    if limited:
        s['analysis_skip_reason']='session_row_budget' if row_budget==MAX_RELEVANT_ROWS_PER_SESSION else 'request_row_budget'
        s['notes'].append('Performance summary skipped because the relevant-sample budget was reached before completeness could be established. No partial peaks or traces are reported; original recording remains available in Sessions & Trends.')
        return s
    rpmkey,rpm=_pick(series,'rpm',('rpm','raw_rpm_x1000'))
    running=[p for p in rpm if p[1]>=RUNNING_RPM]
    s['running_rpm_samples']=len(running)
    if not _enough(running):
        s['notes'].append('Insufficient contemporaneous engine-running RPM evidence. No engine-performance peaks reported.')
        return s
    s['context']='engine_running'
    high=[]
    for category,min_pct in (('pedal',80),('load',80)):
        _,points=_pick(series,category)
        high.extend(p for p in _running_pairs(points,rpm) if p[1]>=min_pct and p[3]>=2000)
    high=_consistent_points([(p[0],p[3]) for p in high]);s['high_demand_samples']=len(high)
    if _enough(high):
        s['context']='high_demand_observed';s['notes'].append('High-demand observations exist, but this session is not verified as a full-throttle pull or dyno run.')
    else:
        s['notes'].append('No verified high-demand or full-throttle run. Any peaks shown may be idle or light-load observations.')
    base_note='Peak observed in engine-running samples; not a full-throttle or vehicle rating.'
    metrics=s['metrics']
    gkey,gear=_pick(series,'gear',('gear',))
    def trace(key,label,unit,pairs,keys,note=''):
        result=_trace(key,label,unit,pairs,keys,gear,gkey,note)
        if result is not None:s['traces'].append(result)
    # Torque source must be actual engine torque, not target, % or transmission torque.
    tkey,torque=_pick(series,'torque',('engine_torque',))
    torque_pairs=_running_pairs([(t,v) for t,v in torque if v>0],rpm)
    if _enough(torque_pairs):
        metrics.append(_metric(s,'peak_torque','Peak ECU-reported engine torque','lb-ft',torque_pairs,[tkey,rpmkey],
            'ecu_reported','ECU-modeled engine torque from the log, not wheel torque or an independent measurement. '+base_note,
            decimals=1,max_pair_gap_s=round(max(p[4] for p in torque_pairs),3)))
        trace('torque','ECU-reported engine torque','lb-ft',torque_pairs,[tkey,rpmkey],
              'Engine torque estimate, not independently measured torque.')
    # Recognize direct, explicitly unit-labeled reports, preserving the app's
    # origin if known. Fuel-model power is particularly unsuitable for E85;
    # retain it only as a reported model, never a tune-output comparison.
    direct_specs=[('reported','Peak logged engine power','logged_engine_power'),
                  ('torque_model','Peak Car Scanner torque-model power','car_scanner_torque_model'),
                  ('fuel_model','Peak Car Scanner fuel-model power','car_scanner_fuel_model')]
    has_direct_power=False
    for category,label,provenance in direct_specs:
        key,points=_pick(series,'power:'+category,('engine_power',))
        pairs=_running_pairs([(t,v) for t,v in points if v>0],rpm)
        if not _enough(pairs):continue
        has_direct_power=True
        caveat=('Fuel-consumption model; fuel assumptions are not validated for E85. Do not compare to catalog or dyno figures.' if category=='fuel_model' else
                'Reported engine-power channel (not an independent dyno measurement). '+base_note)
        metrics.append(_metric(s,'peak_power_'+category,label,'hp',pairs,[key,rpmkey],provenance,caveat,decimals=1,
            max_pair_gap_s=round(max(p[4] for p in pairs),3)))
        if category!='fuel_model':
            trace('power_'+category,label.replace('Peak ','').capitalize(),'hp',pairs,[key,rpmkey],caveat)
    if _enough(torque_pairs):
        # P = T × angular velocity. Mechanical hp = lb-ft × RPM / 5252.11.
        # Multiply each timestamp-matched pair, never the separate maxima.
        powers=[(t,tq*(rr/HP_DIVISOR),rt,rr,gap) for t,tq,rt,rr,gap in torque_pairs if math.isfinite(tq*(rr/HP_DIVISOR))]
        # The RPM and torque at the peak are also returned as audit evidence.
        if _enough(powers):
            peak=_peak(powers); tp=next(p for p in torque_pairs if p[0]==peak[0])
            metrics.append(_metric(s,'peak_power_derived','Peak estimated engine power','hp',powers,[tkey,rpmkey],
            'calculated_from_ecu_torque_and_rpm',
            'Calculated from paired ECU engine torque × RPM / 5252.11, with each independent pair within 0.25 s. Not measured horsepower, not wheel power. '+base_note,
            decimals=1,max_pair_gap_s=round(max(p[4] for p in powers),3),
            peak_torque_lb_ft=round(tp[1],3),peak_rpm=tp[3],peak_rpm_elapsed_s=tp[2]))
            trace('power_derived','Estimated engine power','hp',powers,[tkey,rpmkey],
                  'Mechanical hp estimated from ECU torque × measured RPM / 5252.11; not wheel power.')
    elif not has_direct_power:
        s['notes'].append('No qualified horsepower metric: need an explicit power unit and running evidence, or at least three independent torque/RPM pairs within 0.25 s.')
    if 'power:fuel_model' in missing:
        s['notes'].append('The logged fuel-consumption power channel has no verified power unit; it is excluded. Its model is also unvalidated for E85.')
    bkey,boost=_pick(series,'boost',('boost_gauge',));bp=_running_pairs(boost,rpm)
    if _enough(bp):
        metrics.append(_metric(s,'peak_boost','Peak logged gauge boost','psi',bp,[bkey,rpmkey],
            'logged_gauge_pressure','Paired engine-running gauge pressure, relative to atmospheric pressure; absolute/target pressure is excluded. '+base_note,
            max_pair_gap_s=round(max(p[4] for p in bp),3)))
        trace('boost','Gauge boost','psi',bp,[bkey,rpmkey],
              'Observed relative-to-atmosphere pressure; not absolute or requested pressure.')
    metrics.append(_metric(s,'peak_rpm','Peak observed engine RPM','rpm',running,[rpmkey],
        'logged_engine_speed',base_note,decimals=0))
    vkey,speed=_pick(series,'speed',('speed',));vp=_running_pairs(speed,rpm)
    if _enough(vp):
        metrics.append(_metric(s,'peak_speed','Peak logged vehicle speed','mph',vp,[vkey,rpmkey],
            'logged_vehicle_speed','Observed session speed, not a maximum-speed test.',decimals=1))
    # Prioritize tuning-relevant values while retaining the independent channels.
    order=['peak_power_reported','peak_power_derived','peak_power_torque_model','peak_power_fuel_model','peak_torque','peak_boost','peak_rpm','peak_speed']
    metrics.sort(key=lambda m:order.index(m['key']))
    for category,(label,kind,unit) in _CONTEXT_CHANNELS.items():
        key,points=_pick(series,category,(category,))
        trace(category,label,unit,_running_pairs(points,rpm),[key,rpmkey],
              'Observed samples in this recording; load, gear and temperatures may vary.')
    s['chart_keys']=list(dict.fromkeys(k for m in [*metrics,*s['traces']] for k in m['source_keys']))
    return s


def tuning_sessions(conn, limit=50):
    """Return recent logs and their read-only evidence-limited peak summaries.

    Storage schema requires a sqlite3.Row factory (the application's Store does).
    Includes archived/failed-decode logs, which have empty metric lists. `total`
    counts all sessions; callers should state 'latest N of total' if truncated.
    """
    lim=max(1,min(int(limit),MAX_SESSION_LIMIT))
    total=conn.execute('SELECT COUNT(*) FROM sessions').fetchone()[0]
    rows=conn.execute('''SELECT * FROM sessions
        ORDER BY COALESCE(started_at,imported_at) DESC,id DESC LIMIT ?''',(lim,)).fetchall()
    sessions=[];remaining=MAX_RELEVANT_ROWS_TOTAL
    for row in rows:
        summary=_summarize(conn,row,min(MAX_RELEVANT_ROWS_PER_SESSION,remaining))
        remaining-=summary['relevant_rows_examined'];sessions.append(summary)
    return {'sessions':sessions, 'total':total,
            'work_budget':{'relevant_rows_per_session':MAX_RELEVANT_ROWS_PER_SESSION,
                           'relevant_rows_total':MAX_RELEVANT_ROWS_TOTAL,
                           'relevant_rows_examined':MAX_RELEVANT_ROWS_TOTAL-remaining,
                           'sessions_skipped':sum(bool(s.get('analysis_skip_reason')) for s in sessions)},
            'limit':lim,'notes':[
                'These are observed session peaks; missing or insufficiently sampled channels are omitted, not zero-filled.',
                'Engine-running evidence requires at least three distinct timestamps spanning 0.2 s; power and torque context uses independent RPM matches within 0.25 s. No interpolation or extrapolation.',
                'RPM scatter plots contain actual qualified time-paired observations (at most 96 per signal per recording); extrema and endpoints are retained. Gear is included only when a valid selected gear is temporally matched. Shift duration cannot be established by these summaries.',
                'Performance analysis has bounded, per-session and per-request relevant-row budgets. Recordings that reach a budget are not summarized with partial data; use their original Trends to inspect them.',
                'ECU torque and computed/reported engine horsepower are model-based, not a dyno or measured wheel output. Session peaks must not be treated as evidence that a calibration met or failed APR advertised ratings.',
                'Do not use these summaries to validate maximum performance unless the log contains suitable controlled test data.'
            ]}
