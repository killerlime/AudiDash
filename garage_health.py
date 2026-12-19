"""Read-only, evidence-aware health screening for the SQ5's imported recordings.

No ECU interaction, inferred faults, universal fault limits or arbitrary health
scores. A finding is an invitation to review the actual observations. Lack of
a flag is NOT evidence of health. All calculations stay inside a recording;
historical comparisons use explicitly comparable, dated session summaries.
"""
from __future__ import annotations

from collections import defaultdict
import datetime as dt
import math
import statistics

from analytics import nearest, percentile, persistent_windows

SESSION_LIMIT = 50
SESSION_ROW_LIMIT = 150_000
REPORT_ROW_LIMIT = 600_000
EVENT_LIMIT = 100
PAIR_GAP = .25
CONTEXT_GAP = .5
MIN_POINTS = 4
MIN_SPAN = 1.5
BASELINE_POINTS = 20
BASELINE_SPAN = 10.0
BASELINE_DAYS = 5

# Plausibility filters eliminate obvious sentinels/unknown units, NOT OEM
# operating limits. Numeric ranges are for data validation only.
_VALID = {
    'rpm': ('rpm', 0, 10000), 'pedal': ('%', 0, 100),
    'load': ('%', 0, 100), 'coolant_temp': ('°F', -60, 350),
    'oil_temp': ('°F', -60, 400), 'oil_sump_temp': ('°F', -60, 400),
    'iat': ('°F', -80, 450), 'charge_air_temp': ('°F', -80, 450),
    'ambient_temp': ('°F', -80, 160), 'atf_temp': ('°F', -60, 400),
    'transmission_temp': ('°F', -60, 400), 'rail_actual': ('psi', 0, 10000),
    'rail_target': ('psi', 0, 10000), 'lpfp_actual': ('psi', 0, 400),
    'lpfp_target': ('psi', 0, 400), 'lambda_actual': ('lambda', .5, 1.5),
    'lambda_target': ('lambda', .5, 1.15), 'stft': ('%', -100, 100),
    'ltft': ('%', -100, 100), 'boost_gauge': ('psi', -15, 80),
    'ecu_voltage': ('V', 5, 25), 'gateway_voltage': ('V', 5, 25),
    'ethanol': ('%', 0, 100), 'misfire_total': ('count', 0, 100000000),
    **{f'knock_{i}': ('°', -30, 30) for i in range(1, 7)},
    **{f'misfire_rate_{i}': ('misfires/1000 rev', 0, 1000) for i in range(1, 7)},
}

# Each check has one stable metric and operating context. Blanks never mean 0.
# Baseline floors are deliberately labeled engineering review heuristics,
# not calibrated fault limits. Baseline reference is median of daily medians.
def _spec(key, title, category, source_keys, context, unit, label, floor=None,
          direction='both', unavailable=None):
    return dict(key=key,title=title,category=category,source_keys=source_keys,
                context=context,unit=unit,label=label,floor=floor,direction=direction,
                unavailable=unavailable)

_HIGH = 'High demand: RPM ≥ 2,000 and validated load or pedal ≥ 65%; samples aligned in this recording'
_WARM = 'Warm low demand: coolant ≥ 160°F, RPM 500–2,500, load or pedal ≤ 40%'
_RUNNING = 'RPM ≥ 500, aligned within 0.5 seconds'
_IDLE = 'Low-speed running: RPM 500–1,500 and validated load or pedal ≤ 40%'
_SPEC = [
    _spec('rail_tracking','High-side fuel pressure tracking','Fuel',
          ['rail_actual','rail_target','rpm','load','pedal'],_HIGH,'%',
          '95th percentile pressure shortfall',5,'high'),
    _spec('low_side_tracking','Low-side fuel pressure tracking','Fuel',
          ['lpfp_actual','lpfp_target','rpm','load','pedal'],_HIGH,'%',
          '95th percentile pressure shortfall',8,'high'),
    _spec('lambda_tracking','Lambda tracking','Fuel',['lambda_actual','lambda_target','rpm','load','pedal'],
          _HIGH,'lambda','95th percentile lean deviation',.025,'high'),
    _spec('short_trim','Short-term fuel trim','Fuel',['stft','coolant_temp','rpm','load','pedal'],
          _WARM,'%','Median warm low-demand trim',5),
    _spec('long_trim','Long-term fuel trim','Fuel',['ltft','coolant_temp','rpm','load','pedal'],
          _WARM,'%','Median warm low-demand trim',5),
    _spec('ethanol','Ethanol content channel','Fuel',['ethanol','rpm'],_RUNNING,
          '%','Median recorded ethanol percentage',
          unavailable='No qualified ethanol sensor recording. Fuel blends and trim alone are not physical ethanol measurements.'),
    _spec('boost_peak','Gauge boost observed','Turbo & intake',['boost_gauge','rpm'],
          _RUNNING,'psi','Maximum recorded gauge pressure'),
    _spec('boost_tracking','Requested vs. actual charge pressure','Turbo & intake',
          ['boost_abs_actual','boost_abs_target','barometric'],
          'Pressure reference validation required','psi','Charge pressure tracking',
          unavailable='Comparison disabled: actual/requested pressure reference and calibration must be independently validated.'),
    _spec('intake_temperature','Intake air temperature','Turbo & intake',['iat','rpm'],
          _RUNNING,'°F','Maximum recorded running temperature'),
    _spec('intake_excess','Intake temperature above ambient','Turbo & intake',
          ['iat','ambient_temp','rpm','load','pedal'],_HIGH,'°F','Median intake-to-ambient difference',15,'high'),
    *[_spec(f'knock_{i}',f'Cylinder {i} timing correction','Ignition & misfires',
            [f'knock_{i}','rpm','load','pedal'],_HIGH,'°','95th percentile recorded correction magnitude',2,'high')
      for i in range(1,7)],
    _spec('misfire_rate','Cylinder misfire-rate snapshots','Ignition & misfires',
          [*[f'misfire_rate_{i}' for i in range(1,7)],'rpm'],_RUNNING,
          'misfires/1000 rev','Highest qualified rate snapshot'),
    _spec('misfire_total','Total misfire counter snapshots','Ignition & misfires',
          ['misfire_total','rpm'],_RUNNING,'count','Maximum recorded counter snapshot',
          unavailable='No qualified total-counter channel. A counter value is not automatically a count for this trip.'),
    _spec('coolant_peak','Coolant temperature observed','Thermal',['coolant_temp','rpm'],
          _RUNNING,'°F','Maximum recorded running temperature'),
    _spec('warm_coolant','Warm coolant trend','Thermal',['coolant_temp','rpm','load','pedal'],
          _WARM,'°F','Median warm low-demand coolant temperature',12),
    _spec('oil_peak','Engine oil temperature observed','Thermal',['oil_temp','rpm'],
          _RUNNING,'°F','Maximum recorded running oil temperature'),
    _spec('warm_oil','Warm oil temperature trend','Thermal',['oil_temp','coolant_temp','rpm','load','pedal'],
          _WARM,'°F','Median warm low-demand oil temperature',15),
    _spec('oil_sump_peak','Oil sump temperature observed','Thermal',['oil_sump_temp','rpm'],
          _RUNNING,'°F','Maximum recorded running oil sump temperature'),
    _spec('charge_air_temperature','Charge air cooler temperature','Thermal',['charge_air_temp','rpm'],
          _RUNNING,'°F','Maximum recorded running temperature'),
    _spec('transmission_peak','Transmission oil temperature','Transmission',['transmission_temp','rpm'],
          _RUNNING,'°F','Maximum recorded running transmission oil temperature'),
    _spec('atf_peak','TCM fluid temperature','Transmission',['atf_temp','rpm'],
          _RUNNING,'°F','Maximum recorded running TCM fluid temperature'),
    _spec('ecu_voltage','ECU supply voltage','Electrical',['ecu_voltage','rpm','load','pedal'],
          _IDLE,'V','Median low-speed running voltage',.8),
    _spec('gateway_voltage','Gateway supply voltage','Electrical',['gateway_voltage','rpm','load','pedal'],
          _IDLE,'V','Median low-speed running voltage',.8),
    _spec('fault_codes','Stored diagnostic trouble codes','Diagnostics',[],
          'Requires an explicit diagnostic-code report','', 'Stored trouble codes',
          unavailable='Ordinary Car Scanner time-series samples are not a fault-code scan. No fault codes are inferred from sensor readings.'),
]

_SPEC_BY_KEY = {s['key']: s for s in _SPEC}


def _finite(v):
    return isinstance(v,(int,float)) and math.isfinite(v)


def _consistent_points(points,tolerance=0.0):
    by_time=defaultdict(set)
    for t,v in points:
        by_time[t].add(v)
    # Keep exactly one original observation, never an invented average.
    # Where explicitly allowed, equivalent float round-off variants of that
    # observation may agree within the fixed absolute tolerance.
    return [(t,min(v)) for t,v in sorted(by_time.items()) if max(v)-min(v)<=tolerance]


def _unit_ok(k,unit,label):
    expected=_VALID[k][0]
    norm=str(unit or '').strip().lower()
    if k.startswith('misfire_rate_'):
        # Profile ID maps have explicit "misfires per 1,000 revolutions";
        # exports may omit a separate unit for this dimensionless counter rate.
        return norm in ('misfires/1000 rev','misfires/1000 revolutions',
                        'count/1000 rev','1/1000 rev') or (
            norm in ('','count') and 'misfires per 1,000 revolutions' in str(label).lower())
    if k=='misfire_total':
        return norm=='count' or (not norm and str(label).strip().lower()=='total misfires')
    return str(unit or '').strip()==expected


def _load_signals(conn,sid,budget):
    keys=list(_VALID)
    placeholders=','.join('?' for _ in keys)
    query=f"""SELECT sensor_key,label,unit,elapsed,value FROM samples
      WHERE session_id=? AND sensor_key IN ({placeholders})
      ORDER BY sensor_key,elapsed,id LIMIT ?"""
    cap=min(SESSION_ROW_LIMIT,budget)
    rows=conn.execute(query,(sid,*keys,cap+1)).fetchall()
    if len(rows)>cap:
        return None,len(rows)
    channels=defaultdict(list); rejected=set()
    for r in rows:
        k,t,v=r['sensor_key'],r['elapsed'],r['value']
        if not _unit_ok(k,r['unit'],r['label']):
            rejected.add(k)
            continue
        low,high=_VALID[k][1:]
        if _finite(t) and 0<=t<=31*86400 and _finite(v) and low<=v<=high:
            channels[k].append((t,v))
    # Native and custom rail targets may coexist, converted from different
    # pressure units. Their exact same-time values differ only by float
    # rounding in observed exports. All other channels require exact equality.
    return {k:_consistent_points(p,1e-5 if k=='rail_target' else 0.)
            for k,p in channels.items() if k not in rejected},len(rows)


def _stamp(start,elapsed):
    if not start:return None
    try:return (dt.datetime.fromisoformat(start.replace('Z','+00:00'))+
                dt.timedelta(seconds=elapsed)).isoformat(timespec='milliseconds')
    except (AttributeError,ValueError,OverflowError,TypeError):return None


def _day(s):
    # Prefer captured start timestamp; imported_at is not a drive date.
    if not s.get('started_at'):return None
    try:return dt.datetime.fromisoformat(s['started_at'].replace('Z','+00:00')).date().isoformat()
    except (AttributeError,ValueError,TypeError):return None


def _running(signals,t):
    r=nearest(signals.get('rpm',[]),t,CONTEXT_GAP)
    return bool(r and r[1]>=500)


def _high(signals,t):
    r=nearest(signals.get('rpm',[]),t,CONTEXT_GAP)
    if not r or r[1]<2000:return False
    return any(x and x[1]>=65 for x in (
        nearest(signals.get('load',[]),t,CONTEXT_GAP),
        nearest(signals.get('pedal',[]),t,CONTEXT_GAP)))


def _low(signals,t,*,warm=True):
    r=nearest(signals.get('rpm',[]),t,CONTEXT_GAP)
    if not r or not 500<=r[1]<=(2500 if warm else 1500):return False
    controls=[x[1] for x in (
        nearest(signals.get('load',[]),t,CONTEXT_GAP),
        nearest(signals.get('pedal',[]),t,CONTEXT_GAP)) if x]
    # If both controls exist, neither can indicate high demand.
    if not controls or max(controls)>40:return False
    if warm:
        c=nearest(signals.get('coolant_temp',[]),t,CONTEXT_GAP)
        return bool(c and c[1]>=160)
    return True


def _pairs(signals,akey,bkey,context,guard):
    targets=signals.get(bkey,[]); candidates={}
    for t,a in signals.get(akey,[]):
        target=nearest(targets,t,PAIR_GAP)
        if not target or not context(signals,t) or not guard(a,target[1]):continue
        rt,b=target
        if not context(signals,rt):continue
        p=(t,a,b,rt)
        previous=candidates.get(rt)
        if previous is None or (abs(t-rt),t)<(abs(previous[0]-rt),previous[0]):
            candidates[rt]=p
    return sorted(candidates.values())


def _enough(points,n=MIN_POINTS,span=MIN_SPAN):
    return len(points)>=n and points[-1][0]-points[0][0]>=span


def _precision(unit):
    return 4 if unit=='lambda' else 2


def _metric(s,check,points,source_keys,kind='median',detail=''):
    """A scalar session summary plus provenance. No signal interpolation."""
    if not _enough(points):return None
    values=[p[1] for p in points]
    if kind=='p95':v=percentile(values,.95)
    elif kind=='max':v=max(values)
    else:v=statistics.median(values)
    spec=_SPEC_BY_KEY[check]
    closest=min(points,key=lambda p:(abs(p[1]-v),p[0]))
    # Baseline requires independently sufficient qualified samples and actual
    # persistence; a few bursts spread over 10 seconds do not qualify.
    coherent=persistent_windows(points,lambda p:True,min_duration=BASELINE_SPAN,
                               min_samples=BASELINE_POINTS,max_gap=2.0)
    return {'session_id':s['id'],'session_name':s['name'],'started_at':s.get('started_at'),
            'value':round(v,_precision(spec['unit'])),'unit':spec['unit'],'label':spec['label'],
            'samples':len(points),'elapsed_s':round(closest[0],3),
            'source_keys':source_keys,'detail':detail,'baseline_eligible':bool(coherent),
            'day':_day(s),'first_s':points[0][0],'last_s':points[-1][0]}


def _event(s,check,points,title,detail,*,value=None,unit=None,keys=None,
           severity='review',elapsed_s=None):
    spec=_SPEC_BY_KEY[check]
    start=points[0][0] if elapsed_s is None else elapsed_s
    end=points[-1][0] if elapsed_s is None else elapsed_s
    return {'key':check,'title':title,'category':spec['category'],
            'severity':severity,'detail':detail,'confidence':'limited',
            'session_id':s['id'],'session_name':s['name'],'started_at':s.get('started_at'),
            'recorded_at':_stamp(s.get('started_at'),start),'elapsed_s':round(start,3),
            'duration_s':round(end-start,3),'samples':len(points),
            'source_keys':keys if keys is not None else spec['source_keys'],
            'value':round(value,_precision(unit or spec['unit'])) if value is not None else None,
            'unit':unit or spec['unit']}


def _session_measurements(s,signals):
    measurements={};events=[]
    def add(check,points,kind='median',detail='',keys=None):
        source_keys=keys or [k for k in _SPEC_BY_KEY[check]['source_keys'] if signals.get(k)]
        met=_metric(s,check,points,source_keys,kind,detail)
        if met:measurements[check]=met
        return met

    # Matched pressure pairs are absolute error in the same normalized psi
    # units; guard targets independently of apparent deviation.
    for check,actual,target,min_target,percent,psi in (
        ('rail_tracking','rail_actual','rail_target',100,8,100),
        ('low_side_tracking','lpfp_actual','lpfp_target',5,15,5),
    ):
        matched=_pairs(signals,actual,target,_high,lambda a,b:b>min_target)
        points=[(t,(b-a)*100/b,a,b) for t,a,b,_ in matched]
        met=add(check,points,'p95',
                'Positive shortfall means actual pressure below target. Values are ECM/OBD samples, not a calibrated pressure test.')
        if met:
            windows=persistent_windows(points,lambda p:p[1]>percent and p[3]-p[2]>psi)
            for window in sorted(windows,key=lambda w:w[-1][0]-w[0][0],reverse=True)[:2]:
                value=max(p[1] for p in window)
                events.append(_event(s,check,window,('High-side' if check=='rail_tracking' else 'Low-side')+' pressure shortfall',
                    f'Actual trailed target by more than {percent}% and {psi} psi across {len(window)} aligned high-demand samples. '
                    'Engineering review heuristic; inspect both source curves and sample timing before diagnosing any component.',
                    value=value,keys=met['source_keys']))

    matched=_pairs(signals,'lambda_actual','lambda_target',_high,lambda a,b:True)
    points=[(t,a-b) for t,a,b,_ in matched]
    met=add('lambda_tracking',points,'p95','Positive values are higher lambda than commanded; no inferred AFR or fuel composition.')
    if met:
        for window in persistent_windows(points,lambda p:p[1]>.05)[:2]:
            events.append(_event(s,'lambda_tracking',window,'Sustained lambda deviation',
                f'Actual was more than 0.05 lambda above target across {len(window)} aligned high-demand samples. '
                'Screening heuristic rather than a fault; inspect actual/target trends and fuel information.',
                value=max(p[1] for p in window),keys=met['source_keys']))

    for check,key in (('short_trim','stft'),('long_trim','ltft'),('warm_coolant','coolant_temp'),('warm_oil','oil_temp')):
        add(check,[(t,v) for t,v in signals.get(key,[]) if _low(signals,t)],
            detail='Compared only with warm low-demand snapshots; coolant threshold is a context selection heuristic, not a warning limit.')
    for check,key in (
        ('ethanol','ethanol'),('boost_peak','boost_gauge'),('intake_temperature','iat'),
        ('coolant_peak','coolant_temp'),('oil_peak','oil_temp'),('oil_sump_peak','oil_sump_temp'),
        ('charge_air_temperature','charge_air_temp'),('transmission_peak','transmission_temp'),('atf_peak','atf_temp'),
    ):
        detail='Descriptive running observations only; no factory or tuner fault limit assumed.'
        if key=='ethanol':detail='Reported channel only; not independently measured by this application.'
        if key=='boost_gauge':detail='Gauge pressure, not an absolute-pressure target comparison; only validated running samples.'
        add(check,[(t,v) for t,v in signals.get(key,[]) if _running(signals,t)],
            'median' if key=='ethanol' else 'max',detail)
    matched=_pairs(signals,'iat','ambient_temp',_high,lambda a,b:True)
    add('intake_excess',[(t,a-b) for t,a,b,_ in matched],detail=
        'Observed intake minus ambient temperature in high-demand samples; not an intercooler efficiency measurement.')
    for i in range(1,7):
        check=f'knock_{i}'
        add(check,[(t,abs(v)) for t,v in signals.get(check,[]) if _high(signals,t)],'p95',
            'Reported ECU timing correction magnitude; timing correction alone does not establish abnormal combustion or engine damage.')

    # Rate snapshots are separate by cylinder, never summed across timestamps,
    # across cylinders, or across drive sessions.
    rate_metrics=[]
    for i in range(1,7):
        k=f'misfire_rate_{i}'
        pts=[(t,v) for t,v in signals.get(k,[]) if _running(signals,t)]
        keys=[k,'rpm']
        met=_metric(s,'misfire_rate',pts,keys,'max',f'Cylinder {i}; rate snapshots are not a count of misfires during this recording.')
        if met:
            rate_metrics.append(met)
            for w in persistent_windows(pts,lambda p:p[1]>0,min_duration=1.5,min_samples=4,max_gap=2.0)[:1]:
                events.append(_event(s,'misfire_rate',w,f'Cylinder {i} nonzero misfire-rate snapshots',
                    'Repeated nonzero recorded rate snapshots. These samples may represent a rolling monitor and are not proof of new/frequent misfires. Review with diagnostics.',
                    value=max(p[1] for p in w),keys=keys))
    if rate_metrics:
        # Show snapshot of worst recorded cylinder, not a blended number.
        worst=max(rate_metrics,key=lambda m:m['value'])
        measurements['misfire_rate']=dict(worst,samples=sum(m['samples'] for m in rate_metrics),
            source_keys=list(dict.fromkeys([*worst['source_keys'],*(k for m in rate_metrics for k in m['source_keys'])])),
            baseline_eligible=False,channels=[{k:m[k] for k in ('value','source_keys','samples','detail')} for m in rate_metrics])

    points=[(t,v) for t,v in signals.get('misfire_total',[]) if _running(signals,t)]
    met=add('misfire_total',points,'max','Counter snapshot only; meaning, reset behavior and accumulation period need validation.')
    if met:
        # An increasing counter is a descriptive event, not an inferred rate
        # or trip total. Do not combine increments across resets/gaps.
        for p,q in zip(points,points[1:]):
            if q[0]-p[0]<=2 and q[1]>p[1]:
                events.append(_event(s,'misfire_total',[p,q],'Recorded misfire counter increased',
                    'Two nearby running counter snapshots increased. Reset/aggregation behavior needs independent validation; this is not a trip misfire count.',
                    value=q[1],severity='info',keys=met['source_keys']))
                break

    for k in ('ecu_voltage','gateway_voltage'):
        add(k,[(t,v) for t,v in signals.get(k,[]) if _low(signals,t,warm=False)],
            detail='Low-speed running samples only. Charging behavior depends on battery state and control strategy; no battery-failure inference.')

    return measurements,events


def _baseline(spec,history,current):
    base={'status':'not_applicable' if spec['floor'] is None else 'collecting',
          'prior_sessions':0,'prior_days':0,'reference':None,'spread':None,'unit':spec['unit'],
          'context':spec['context'],'detail':'Descriptive observations only; no cross-session fault limit or comparable baseline defined.'}
    if spec['floor'] is None:return base,None
    day=current.get('day') if current else None
    # Exclude undated imports, repeated captures from same day as current, and
    # chronologically later recordings. One median per independent day avoids
    # repeated captures dominating the reference.
    by_day=defaultdict(list)
    if day:
        for m in history:
            if m['baseline_eligible'] and m['day'] and m['day']<day:
                by_day[m['day']].append(m['value'])
    daily=[statistics.median(v) for v in by_day.values()]
    base.update(prior_sessions=sum(len(v) for v in by_day.values()),prior_days=len(daily))
    if current is None:
        base['detail']='No current qualified session summary for a comparison.'
        return base,None
    if not day or not current['baseline_eligible'] or len(daily)<BASELINE_DAYS:
        base['detail']=f'Collecting baseline: need a dated current session plus {BASELINE_DAYS} earlier distinct recording days with ≥ {BASELINE_POINTS} qualified points in a coherent ≥ {BASELINE_SPAN:g}s window each.'
        return base,None
    ref=statistics.median(daily);mad=statistics.median(abs(v-ref) for v in daily)
    # Require BOTH absolute floor and robust prior variability margin. These
    # floors are conservative review heuristics and cannot establish faults.
    margin=max(spec['floor'],4*1.4826*mad)
    change=current['value']-ref
    anomaly=change>margin if spec['direction']=='high' else abs(change)>margin
    base.update(status='ready',reference=round(ref,_precision(spec['unit'])),
                spread=round(mad,_precision(spec['unit'])),review_margin=round(margin,_precision(spec['unit'])),
                detail='Reference: median of daily comparable-session summaries; spread: median absolute deviation. '
                       'Review heuristic: change exceeds both the minimum review margin and four scaled MADs. '
                       'Matched context is not a controlled test; ambient conditions and vehicle use can differ.')
    if not anomaly:return base,None
    return base,change


def health_report(conn):
    """Summarize latest 50 completed recordings; only read database records."""
    counts=dict(conn.execute('SELECT status,COUNT(*) FROM sessions GROUP BY status').fetchall())
    total=sum(counts.values());completed=counts.get('completed',0)
    rows=[dict(r) for r in conn.execute("""SELECT id,name,started_at,imported_at,duration_s
      FROM sessions WHERE status='completed' ORDER BY COALESCE(started_at,imported_at) DESC,id DESC LIMIT ?""",(SESSION_LIMIT,))]
    # Descending scan favors latest controls under bounded work; chronological
    # comparisons are evaluated afterward without future-data leakage.
    scanned=[]; budget=REPORT_ROW_LIMIT;skipped=0
    for s in rows:
        if budget<=0:skipped+=1;continue
        signals,used=_load_signals(conn,s['id'],budget)
        budget-=min(used,budget)
        if signals is None:skipped+=1;continue
        measures,events=_session_measurements(s,signals)
        scanned.append((s,measures,events))
    histories=defaultdict(list);all_events=[];latest_baseline={};latest={}
    for s,measures,events in reversed(scanned):
        all_events.extend(events)
        for check,metric in measures.items():
            spec=_SPEC_BY_KEY[check]
            base,change=_baseline(spec,histories[check],metric)
            latest_baseline[check]=base
            latest[check]=metric
            if base['status']=='ready' and change is not None:
                # Session-summary anomaly, not a sustained sample event: point
                # links to closest representative observation; duration=0.
                all_events.append(_event(s,check,[],f"{spec['title']}: historical variation",
                    f"{metric['label']} differs from prior comparable daily reference by {change:+.{_precision(spec['unit'])}f} {spec['unit']}. "
                    'Review source curves and changing conditions; a historical difference does not identify a defect.',
                    value=metric['value'],keys=metric['source_keys'],elapsed_s=metric['elapsed_s']))
                all_events[-1]['samples']=metric['samples']
            histories[check].append(metric)
    review_checks={e['key'] for e in all_events if e['severity']=='review'}
    checks=[]
    for spec in _SPEC:
        k=spec['key'];m=latest.get(k)
        history=histories[k]
        if m:
            status='review' if k in review_checks else 'observed'
            detail=m['detail']+' '
            if status=='review':
                detail+='At least one recording in the analyzed range has a review event; open the event timeline.'
            else:detail+='No review event was identified in the evaluated evidence; this is not a pass or a health certification.'
            keys=m['source_keys']
        else:
            status='insufficient';keys=spec['source_keys']
            detail=spec['unavailable'] or 'No qualified samples under the stated operating context. A sensor may be missing, unvalidated, insufficiently sampled, or captured outside the required conditions.'
        base=latest_baseline[k] if k in latest_baseline else _baseline(spec,[],None)[0]
        # Hide internal baseline state from the displayed current measurement.
        public_m={key:value for key,value in m.items() if key not in ('day','baseline_eligible','first_s','last_s')} if m else None
        checks.append({'key':k,'title':spec['title'],'category':spec['category'],'status':status,
                       'detail':detail,'source_keys':keys,'context':spec['context'],
                       'eligible_sessions':len(history),'eligible_samples':sum(p['samples'] for p in history),
                       'latest':public_m,'baseline':base})
    all_events.sort(key=lambda e:(next((i for i,s in enumerate(rows) if s['id']==e['session_id']),SESSION_LIMIT),
                                  -e['elapsed_s'],e['title']))
    coverage={'checks_total':len(checks),'checks_observed':sum(c['status']=='observed' for c in checks),
              'checks_review':sum(c['status']=='review' for c in checks),
              'checks_insufficient':sum(c['status']=='insufficient' for c in checks),
              'baseline_ready':sum(c['baseline']['status']=='ready' for c in checks)}
    notes=[
        'Monitoring is based only on recognized, consistently unit-labeled imported Car Scanner channels and qualified samples. No direct ECU interrogation or diagnostic verdict.',
        'Context alignment is within 0.5s; actual/target pairing within 0.25s with no reused target observation. Conflicting duplicate timestamps and obvious sentinels are discarded; rail-target duplicates within 0.00001 psi are equivalent for rounding purposes.',
        'Review events use explicit engineering screening heuristics, not factory or APR fault limits. The absence of events is not evidence that the vehicle is healthy.',
        f'Bounded analysis covers up to {SESSION_LIMIT} latest completed recordings; very large recordings are skipped rather than silently truncated. Up to {EVENT_LIMIT} most recent events displayed.',
        'Baseline references use earlier dated, comparable recordings only. Logging coverage and operating conditions may differ substantially from day to day.',
        'Counts and rate snapshots are not integrated into trip misfire totals. Boost target/reference validation, diagnostic trouble codes, and unrecognized channels remain unavailable.',
    ]
    return {'scope':{'total_sessions':total,'completed_sessions':completed,'analyzed_sessions':len(scanned),
                     'session_limit':SESSION_LIMIT,'skipped_sessions':skipped,
                     'events_total':len(all_events),'event_limit':EVENT_LIMIT},
            'coverage':coverage,'checks':checks,'events':all_events[:EVENT_LIMIT],'notes':notes}
