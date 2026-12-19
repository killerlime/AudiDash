"""Conservative, sample-quality-aware findings; never diagnose parts."""
from __future__ import annotations
import bisect, math, statistics
from collections import defaultdict

RELEVANT=['rpm','load','relative_throttle','pedal','rail_actual','rail_target','lpfp_actual','lpfp_target',
          'lambda_actual','lambda_target','boost_gauge','boost_abs_actual','boost_abs_target',
          'oil_temp','coolant_temp','atf_temp','transmission_temp','iat','stft','ltft','ethanol']
RELEVANT += ['knock_%d'%i for i in range(1,7)] + ['misfire_rate_%d'%i for i in range(1,7)]

def percentile(xs,p):
    ys=sorted(xs)
    if not ys:return None
    idx=(len(ys)-1)*p; low=int(idx);high=min(low+1,len(ys)-1)
    return ys[low]+(ys[high]-ys[low])*(idx-low)

def sampling_summary(points):
    times=sorted({p[0] for p in points})
    spans=[b-a for a,b in zip(times,times[1:]) if b>a]
    med=statistics.median(spans) if spans else None
    return {'samples':len(points),'distinct_times':len(times),'median_gap_s':round(med,3) if med else None,
            'approx_hz':round(1/med,2) if med and med>0 else None,
            'longest_gap_s':round(max(spans),3) if spans else None}

def nearest(points,t,tolerance=.5):
    # sorted (elapsed, value) per signal, no interpolation through gaps
    i=bisect.bisect_left(points,(t,-math.inf))
    candidates=points[max(0,i-1):i+1]
    if not candidates:return None
    row=min(candidates,key=lambda x:abs(x[0]-t))
    return row if abs(row[0]-t)<=tolerance else None

def active_rail_window(t,signals):
    rpm=nearest(signals.get('rpm',[]),t)
    load=nearest(signals.get('load',[]),t)
    pedal=nearest(signals.get('pedal',[]),t)
    if not rpm or rpm[1]<2000:return False
    # High demand eligibility is a context filter, not a failure threshold.
    return bool((load and load[1]>=65) or (pedal and pedal[1]>=65))

def persistent_windows(points,condition,min_duration=1.5,min_samples=4,max_gap=.75):
    results=[]; current=[]
    for p in points:
        if not condition(p) or (current and p[0]-current[-1][0]>max_gap):
            if len(current)>=min_samples and current[-1][0]-current[0][0]>=min_duration:results.append(current)
            current=[]
        if condition(p):current.append(p)
    if len(current)>=min_samples and current[-1][0]-current[0][0]>=min_duration:results.append(current)
    return results

def pair_rows(signals,actual,target,guard):
    if not signals.get(actual) or not signals.get(target):return []
    rows=[]; used=set()
    for t,a in signals[actual]:
        b=nearest(signals[target],t)
        if not b or b[0] in used or not guard(t,a,b[1]):continue
        used.add(b[0]);rows.append((t,a,b[1],a-b[1]))
    return rows

def finding(title,severity,detail,confidence,session_id):
    return {'title':title,'severity':severity,'detail':detail,'confidence':confidence,'session_id':session_id}

def analyze_session(conn,session_id):
    signalmap=defaultdict(list); units={}
    # Only visit the channels actually consumed by the analysis. The existing
    # (session_id,sensor_key,elapsed,id) index bounds each relevant range.
    marks=','.join('?' for _ in RELEVANT)
    for r in conn.execute(f'SELECT sensor_key,unit,elapsed,value FROM samples WHERE session_id=? AND sensor_key IN ({marks}) ORDER BY sensor_key,elapsed,id',(session_id,*RELEVANT)):
        units.setdefault(r['sensor_key'],set()).add(r['unit'])
        signalmap[r['sensor_key']].append((r['elapsed'],r['value']))
    quality={k:sampling_summary(v) for k,v in signalmap.items()}
    findings=[]; metrics={}
    # No real load/target semantics => analytics unavailable; never synthesize.
    rail_ok=units.get('rail_actual')=={'psi'} and units.get('rail_target')=={'psi'}
    lam_ok=units.get('lambda_actual')=={'lambda'} and units.get('lambda_target')=={'lambda'}
    if rail_ok:
        rail=pair_rows(signalmap,'rail_actual','rail_target',lambda t,a,b:active_rail_window(t,signalmap) and a>=0 and b>100)
        metrics['rail_pairs']=len(rail)
        if rail:
            metrics['rail_error_median_psi']=round(statistics.median([r[3] for r in rail]),2)
            windows=persistent_windows(rail,lambda r:r[3]<-max(r[2]*.08,100))
            if windows:
                w=max(windows,key=lambda w:w[-1][0]-w[0][0])
                findings.append(finding('Rail pressure tracking review','review',
                    f'Actual rail pressure trailed target by at least 8% and 100 psi for {w[-1][0]-w[0][0]:.1f}s in {len(w)} distinct high-demand paired samples. Review low-side feed, fueling, sensor alignment and tuner logs before diagnosis. This is a configurable engineering review heuristic, not an Audi fault limit.',
                    'limited',session_id))
        # No alert about missing high-load data: it is an expected parked or cruise log.
    if lam_ok:
        # Avoid engine-off, fuel-cut, 2.0 placeholder, impossible readings.
        lam=pair_rows(signalmap,'lambda_actual','lambda_target',lambda t,a,b:active_rail_window(t,signalmap) and .5<=a<=1.5 and .5<=b<=1.15)
        metrics['lambda_pairs']=len(lam)
        if lam:
            metrics['lambda_error_median']=round(statistics.median([r[3] for r in lam]),4)
            windows=persistent_windows(lam,lambda r:r[3]>.05)
            if windows:
                w=max(windows,key=lambda w:w[-1][0]-w[0][0])
                findings.append(finding('Lambda tracking review','review',
                    f'Lambda was over target by more than 0.05 for {w[-1][0]-w[0][0]:.1f}s during a high-demand window ({len(w)} paired samples). Review fuel pressure, actual ethanol measurement and sensor timing; avoid heavy load if repeated. Screening heuristic, not an OEM diagnosis.',
                    'limited',session_id))
    # Report a descriptive knock observation, by cylinder only if retard channels present.
    knock_stats={}
    for i in range(1,7):
        k='knock_%d'%i
        if units.get(k)!={'°'}:continue
        eligible=[abs(v) for t,v in signalmap.get(k,[]) if active_rail_window(t,signalmap)]
        if len(eligible)>=4:
            knock_stats[k]={'samples':len(eligible),'p95_magnitude_deg':round(percentile(eligible,.95),3),'max_magnitude_deg':round(max(eligible),3)}
    if knock_stats:metrics['knock']=knock_stats
    # Export rate channels are rates/snapshots, not cumulative trip counts.
    rates={}
    for i in range(1,7):
        k='misfire_rate_%d'%i; p=signalmap.get(k,[])
        if p:rates[k]={'samples':len(p),'max_observed_rate':max(v for _,v in p)}
    if rates:metrics['misfire_rate_peaks']=rates
    metrics['thermal_extremes']={k:{'min':min(v for _,v in signalmap[k]),'max':max(v for _,v in signalmap[k])} for k in ('oil_temp','coolant_temp','atf_temp','transmission_temp','iat') if signalmap.get(k) and units.get(k)=={'°F'}}
    if not signalmap:
        findings.append(finding('No supported sensor data available','info','A log is archived but has no recognized readings for analysis.','insufficient',session_id))
    elif not findings:
        findings.append(finding('Review recorded conditions','info',
            f'No sustained review flags in the portions evaluated ({metrics.get("rail_pairs",0)} rail, {metrics.get("lambda_pairs",0)} lambda high-demand pairs). Limited coverage is not a vehicle health certification.',
            'limited' if (metrics.get('rail_pairs',0)+metrics.get('lambda_pairs',0)) else 'insufficient',session_id))
    return findings,{'signals':quality,'metrics':metrics,'boost_target_comparison':'disabled: target pressure reference needs validation',
                     'ethanol':'measured sensor available' if 'ethanol' in signalmap else 'unavailable; not inferred'}
