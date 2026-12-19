"""Conservative actual-mileage promotion from explicitly vehicle-verified sources.

No PID discovery, unit inference, trip-distance extrapolation, or ECU requests.
Runtime config is local to the server data directory and intentionally absent
until a real cluster reading agrees with the owner's verified odometer.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
from pathlib import Path

CONFIG = 'odometer_config.json'
MAX_MILES = 1_000_000
LABEL = 'Instrument cluster odometer'
KEY = 'odometer_mi'
MAX_MPH = 160
MAX_FUTURE_S = 120
# Allow integer-display rounding and small conversion disagreement, not
# replacing the current odometer with an estimate derived from a trip.
ANCHOR_TOLERANCE_MI = 2.0

def _utc(value):
    if not isinstance(value, str) or not re.fullmatch(
        r'20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)', value):
        return None
    try:
        return dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None

def _local(value):
    """BRC has local wall-clock time, no offset. Reject ambiguous DST values."""
    try:
        stamp = dt.datetime.fromisoformat(value)
        if stamp.tzinfo is not None:
            return None
        a = stamp.replace(fold=0).astimezone(dt.timezone.utc)
        b = stamp.replace(fold=1).astimezone(dt.timezone.utc)
        if a != b or a.astimezone().replace(tzinfo=None) != stamp:
            return None
        return a
    except (ValueError, TypeError, OverflowError, OSError):
        return None

def _num(value, low, high):
    return type(value) in (int, float) and low <= value <= high and math.isfinite(value)

def _text(value, allow_empty=False):
    return isinstance(value, str) and len(value) <= 512 and (bool(value) or allow_empty)

def load_policy(directory):
    """Validate the entire private policy, fail closed on missing/malformed data."""
    try:
        with (Path(directory) / CONFIG).open('rb') as f:
            raw = f.read(16385)
        if len(raw) > 16384:
            return None
        cfg = json.loads(raw.decode('utf-8-sig'))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None
    required={'version','anchor_miles','anchor_at','brc','companion'}
    if (not isinstance(cfg, dict) or not required <= set(cfg)
        or set(cfg)-required-{'display_rounding'}
        or type(cfg['version']) is not int or cfg['version'] != 1
        or type(cfg['anchor_miles']) is not int or not 1 <= cfg['anchor_miles'] <= MAX_MILES
        or cfg.get('display_rounding','floor') not in ('floor','nearest')):
        return None
    anchor = _utc(cfg['anchor_at'])
    if anchor is None:
        return None
    brc, companion = cfg['brc'], cfg['companion']
    if brc is not None:
        if (not isinstance(brc, dict) or set(brc) != {
                'sensor_id','label','short_name','format_code','unit','profile','scale_to_miles','verified_at'}
            or type(brc['sensor_id']) is not int or not 0 <= brc['sensor_id'] <= 0xffffffff
            or type(brc['format_code']) is not int or not -2**31 <= brc['format_code'] < 2**31
            or not _text(brc['label']) or not _text(brc['short_name'], True)
            or not _text(brc['profile']) or (brc['unit'] is not None and not _text(brc['unit']))
            or not _num(brc['scale_to_miles'], 0.000001, 1000)):
            return None
        verified = _utc(brc['verified_at'])
        if verified is None or verified < anchor:
            return None
    if companion is not None:
        if not isinstance(companion, dict) or set(companion) != {'verified_at'}:
            return None
        verified = _utc(companion['verified_at'])
        if verified is None or verified < anchor:
            return None
    return cfg if brc is not None or companion is not None else None

def brc_channel(policy, parsed):
    """Match exact BRC v2 identifier AND definition and profile, not a label guess."""
    cfg = policy and policy['brc']
    if not cfg or not parsed:
        return None
    h = parsed['header']
    if (h.get('source') != 'car_scanner_brc' or h.get('version') != 2
        or h.get('time_basis') != 'local_wall_clock_no_offset' or h.get('profile') != cfg['profile']):
        return None
    definition = parsed['sensors'].get(cfg['sensor_id'])
    if definition is None or any(definition.get(k) != cfg[k] for k in
        ('label','short_name','format_code','unit')):
        return None
    return cfg

def brc_miles(cfg, reading):
    if cfg is None or reading['sensor_id'] != cfg['sensor_id']:
        return None
    value = reading['value'] * cfg['scale_to_miles']
    return value if _num(value, 1, MAX_MILES) else None

def metadata(vehicle, enabled):
    v = dict(vehicle)
    if v.get('odometer') is None:
        v.update(odometer_source=None,odometer_observed_at=None,odometer_session_id=None)
    else:
        source = v.get('odometer_source')
        if source not in ('manual','estimated','car_scanner_cluster','android_live_cluster'):
            source = 'estimated' if v.get('odometer_estimated') else 'manual'
            v.update(odometer_source=source,odometer_observed_at=None,odometer_session_id=None)
        else:
            v.setdefault('odometer_observed_at',None)
            v.setdefault('odometer_session_id',None)
    v['odometer_auto_enabled'] = bool(enabled)
    return v

def manual_edit(vehicle, previous, observed_at):
    """Do not destroy provenance for unrelated edits or an unchanged odometer."""
    if (vehicle.get('odometer'), bool(vehicle.get('odometer_estimated'))) == (
        previous.get('odometer'), bool(previous.get('odometer_estimated'))):
        return
    value = vehicle.get('odometer')
    vehicle.update(odometer_source=(None if value is None else
                 'estimated' if vehicle.get('odometer_estimated') else 'manual'),
                 odometer_observed_at=observed_at if value is not None else None,
                 odometer_session_id=None)

def _plausible_delta(seconds, tolerance):
    # Long gaps still bound travel to less than 2,000 miles/day, not a
    # prescription for actual travel. Short gaps use a broad physical bound.
    return tolerance + min(MAX_MPH * seconds / 3600, 2000 * seconds / 86400 + 5)

def _display_miles(policy,value):
    # The display convention is separate from the diagnostic distance
    # measurement. Use a conservative whole-mile floor unless validation of
    # this vehicle establishes nearest-mile representation.
    return math.floor(value + (0.5 if policy.get('display_rounding')=='nearest' else 0))

def _evaluate(policy, cfg, vehicle, points, source, sid, now):
    """Return (new fields, explanation). Complete archive remains untouched on rejection."""
    if not cfg:
        return None, 'Verified source is not configured.'
    current = vehicle.get('odometer')
    if (vehicle.get('odometer_estimated') or type(current) is not int
        or not 1 <= current <= MAX_MILES):
        return None, 'A confirmed actual starting mileage is required.'
    anchor_at = _utc(policy['anchor_at'])
    verified_at = _utc(cfg['verified_at'])
    observed = _utc(vehicle.get('odometer_observed_at'))
    if observed is None and (current != policy['anchor_miles'] or vehicle.get('odometer_source') not in ('manual',None)):
        return None, 'Current mileage does not match the verified initial anchor.'
    cutoff = max(anchor_at, verified_at)
    # A manual correction creates a new baseline; do not promote a stale
    # record by relying on its upload time. A verified test may predate the
    # end of validation, so verified_at must identify its first sample.
    if observed is not None:
        cutoff = max(cutoff, observed)
    pairs = []
    for timestamp, value in points:
        if timestamp is None:
            return None, 'Capture time is absent or ambiguous.'
        if timestamp < cutoff or (observed is not None and timestamp <= observed):
            continue
        if not _num(value,1,MAX_MILES):
            return None, 'Invalid odometer value.'
        if (timestamp - now).total_seconds() > MAX_FUTURE_S:
            return None, 'Capture timestamp is in the future.'
        pairs.append((timestamp,value))
    if len(pairs) < 2:
        return None, 'Two independent qualifying odometer observations are required.'
    # Preserve order for chronology validation. Never sort away a rewind in
    # capture time or use a single high reading / simple max().
    prev_time, prev_value = pairs[0]
    for timestamp, value in pairs[1:]:
        seconds = (timestamp - prev_time).total_seconds()
        if seconds < 0 or value + 1e-6 < prev_value:
            return None, 'Odometer observations decreased or were out of order.'
        if seconds == 0 and abs(value-prev_value) > 1e-6:
            return None, 'Conflicting odometer observations at the same time.'
        if value-prev_value > _plausible_delta(seconds, 0.25):
            return None, 'Implausible odometer jump within recording.'
        prev_time, prev_value = timestamp, value
    first_time, first_value = pairs[0]
    last_time,last_value = pairs[-1]
    if (last_time-first_time).total_seconds() < 0.1:
        return None, 'Odometer observations were not independently timed.'
    # Require first and last readings to be compatible with prior actual
    # mileage and elapsed time, including a small whole-display tolerance.
    baseline_at = observed or anchor_at
    for timestamp, value in ((first_time,first_value),(last_time,last_value)):
        elapsed = (timestamp-baseline_at).total_seconds()
        if elapsed < 0 or value-current > _plausible_delta(elapsed, ANCHOR_TOLERANCE_MI):
            return None, 'Mileage is implausible relative to the last confirmed actual value.'
        if _display_miles(policy,value) < current:
            return None, 'Odometer would lower a confirmed actual mileage.'
    return {
        'odometer':_display_miles(policy,last_value),'odometer_estimated':False,
        'odometer_source':source,
        'odometer_observed_at':last_time.isoformat(timespec='microseconds'),
        'odometer_session_id':sid
    }, 'Verified actual cluster odometer.'

def evaluate_brc(policy, vehicle, parsed, sid, now=None):
    cfg = brc_channel(policy, parsed)
    if not cfg:
        return None, 'No exact verified Car Scanner BRC channel match.'
    points = ((_local(r.get('timestamp')), r['value'] * cfg['scale_to_miles'])
              for r in parsed['readings'] if r['sensor_id'] == cfg['sensor_id'])
    return _evaluate(policy,cfg,vehicle,points,'car_scanner_cluster',sid,
                     now or dt.datetime.now(dt.timezone.utc))

def evaluate_live(policy, vehicle, parsed, sid, now=None):
    cfg = policy and policy['companion']
    if not cfg or parsed.get('source') != 'android_live_sae':
        return None, 'Verified Android live odometer is not configured.'
    start = _utc(parsed.get('started_at'))
    if start is None:
        return None, 'Live capture timestamp is missing.'
    points = ((start+dt.timedelta(seconds=elapsed),val)
              for elapsed,key,label,unit,val in parsed['readings']
              if key == KEY and label == LABEL and unit == 'mi')
    return _evaluate(policy,cfg,vehicle,points,'android_live_cluster',sid,
                     now or dt.datetime.now(dt.timezone.utc))
