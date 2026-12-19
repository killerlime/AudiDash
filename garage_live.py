"""Durable, read-only SAE OBD telemetry submitted by the private Android companion.

This module does not send commands to a vehicle. Units and labels are a fixed
server-side contract with the companion's validated decoder. Measurements that
are unsupported or unavailable are omitted, never replaced with simulated data.
The caller owns authentication, transactions, and deterministic final archival.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import math
import re
import uuid

MAX_READINGS = 128
MAX_BATCH_CELLS = 2048
MAX_RUN_CELLS = 500_000
MAX_RUN_SECONDS = 12 * 3600
MAX_BATCHES = 25_000
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
FUTURE_TOLERANCE_S = 120
LIVE_WINDOW_S = 15
TRACE_SECONDS = 120
TRACE_POINTS = 250
RECENT_RUNS = 20

# Label, canonical unit, broad numerical input bounds. These are import
# validation boundaries, never vehicle limits or diagnoses.
CATALOG = {
    'rpm': ('Engine RPM', 'rpm', 0, 16400),
    'speed': ('Vehicle speed', 'mph', 0, 160),
    'load': ('Calculated engine load', '%', 0, 100),
    'throttle': ('Absolute throttle position', '%', 0, 100),
    'pedal': ('Accelerator pedal position', '%', 0, 100),
    'coolant_temp': ('Coolant temperature', '°F', -80, 450),
    'iat': ('Intake air temperature', '°F', -80, 450),
    'oil_temp': ('Engine oil temperature', '°F', -80, 450),
    'ambient_temp': ('Ambient air temperature', '°F', -80, 450),
    'stft': ('Short-term fuel trim (bank 1)', '%', -100, 100),
    'ltft': ('Long-term fuel trim (bank 1)', '%', -100, 100),
    'map_abs': ('Intake manifold absolute pressure (SAE MAP)', 'psi', 0, 60),
    'barometric': ('Barometric pressure', 'psi', 0, 60),
    'map_gauge': ('Manifold pressure relative to barometric (derived)', 'psi', -60, 60),
    'ecu_voltage': ('Control module voltage', 'V', 0, 66),
    'maf': ('Mass air flow', 'g/s', 0, 656),
    'fuel_level': ('Fuel level', '%', 0, 100),
    'fuel_rate': ('Engine fuel rate (SAE)', 'US gal/h', 0, 866),
    'ethanol': ('ECU-reported alcohol fuel percentage', '%', 0, 100),
    'rail_abs': ('Fuel rail absolute pressure (SAE)', 'psi', 0, 100000),
    'rail_gauge': ('Fuel rail gauge pressure (SAE)', 'psi', 0, 100000),
    'ignition_timing': ('Ignition timing advance', '°', -65, 65),
    'equiv_actual': ('SAE oxygen sensor 1 reported equivalence ratio', 'ratio', 0, 2.01),
    'equiv_target': ('SAE commanded equivalence ratio', 'ratio', 0, 2.01),
    'lambda_actual': ('Reported lambda, explicit verified ratio', 'lambda', 0, 4),
    'lambda_target': ('Commanded lambda, explicit verified ratio', 'lambda', 0, 4),
    'engine_torque': ('Engine torque (ECU calculated)', 'lb-ft', -2000, 4000),
    'odometer_mi': ('Instrument cluster odometer', 'mi', 1, 1000000),
}


class LiveValidation(ValueError):
    pass


class LiveConflict(ValueError):
    """A request conflicts with previously accepted immutable run state."""


def init_live_schema(conn):
    """Additive schema, without implicit commits."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS live_runs (
          run_id TEXT PRIMARY KEY,
          started_at TEXT NOT NULL,
          started_epoch REAL NOT NULL,
          next_seq INTEGER NOT NULL DEFAULT 0,
          finalized INTEGER NOT NULL DEFAULT 0 CHECK (finalized IN (0,1)),
          latest_elapsed_s REAL,
          last_arrival_at TEXT NOT NULL,
          sample_count INTEGER NOT NULL DEFAULT 0,
          archived_session_id INTEGER REFERENCES sessions(id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS live_batches (
          run_id TEXT NOT NULL REFERENCES live_runs(run_id),
          seq INTEGER NOT NULL,
          digest TEXT NOT NULL,
          received_at TEXT NOT NULL,
          final INTEGER NOT NULL CHECK (final IN (0,1)),
          cell_count INTEGER NOT NULL,
          PRIMARY KEY(run_id,seq)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS live_points (
          run_id TEXT NOT NULL REFERENCES live_runs(run_id),
          seq INTEGER NOT NULL,
          ordinal INTEGER NOT NULL,
          sensor_key TEXT NOT NULL,
          elapsed_s REAL NOT NULL,
          value REAL NOT NULL,
          PRIMARY KEY(run_id,seq,ordinal,sensor_key),
          FOREIGN KEY(run_id,seq) REFERENCES live_batches(run_id,seq)
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS ix_live_runs_start ON live_runs(started_epoch DESC,run_id DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_live_points_recent ON live_points(run_id,sensor_key,elapsed_s DESC,seq DESC,ordinal DESC)")


def _utc(now=None):
    if now is None:
        return dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None or now.utcoffset() != dt.timedelta(0):
        raise ValueError('Internal clock must be UTC')
    return now.astimezone(dt.timezone.utc)


def _iso(stamp):
    return stamp.astimezone(dt.timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _parse_utc(value):
    if not isinstance(value, str) or not re.fullmatch(
        r'20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)', value
    ):
        raise LiveValidation('started_at must be an ISO UTC timestamp with Z or +00:00')
    try:
        result = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise LiveValidation('started_at is not a valid UTC timestamp') from None
    return result


def _run_id(value):
    if not isinstance(value, str) or len(value) != 36:
        raise LiveValidation('run_id must be a canonical lowercase UUID')
    try:
        if str(uuid.UUID(value)) != value:
            raise ValueError()
    except (ValueError, AttributeError):
        raise LiveValidation('run_id must be a canonical lowercase UUID') from None
    return value


def _number(value, label, low, high):
    # Reject booleans, string numerals, NaN, and arbitrarily large integer
    # inputs before float conversion. This does not diagnose implausible readings.
    if type(value) not in (int, float) or not low <= value <= high:
        raise LiveValidation(f'{label} must be a number within {low}..{high}')
    converted = float(value)
    if not math.isfinite(converted):
        raise LiveValidation(f'{label} must be finite')
    return 0.0 if converted == 0.0 else converted


def _row(conn, sql, args=()):
    cur = conn.execute(sql, args)
    result = cur.fetchone()
    return dict(zip((column[0] for column in cur.description), result)) if result is not None else None


def _rows(conn, sql, args=()):
    cur = conn.execute(sql, args)
    names = [column[0] for column in cur.description]
    return [dict(zip(names, row)) for row in cur]


def _validated(payload, now):
    required = {'run_id','seq','started_at','readings'}
    if not isinstance(payload, dict) or not required <= payload.keys() or payload.keys() - (required | {'final'}):
        raise LiveValidation('Expected run_id, seq, started_at, readings, and optional final')
    run_id = _run_id(payload['run_id'])
    seq = payload['seq']
    if type(seq) is not int or not 0 <= seq < MAX_BATCHES:
        raise LiveValidation(f'seq must be an integer between 0 and {MAX_BATCHES-1}')
    start = _parse_utc(payload['started_at'])
    final = payload.get('final', False)
    if type(final) is not bool:
        raise LiveValidation('final must be a boolean')
    if seq == MAX_BATCHES-1 and not final:
        raise LiveValidation('Last allowed sequence is reserved for finalization')
    # A final is permitted to include its last samples. Empty, non-final
    # uploads are rejected; they cannot advance arrival freshness.
    readings = payload['readings']
    if not isinstance(readings, list) or len(readings) > MAX_READINGS or not readings and not final:
        raise LiveValidation(f'Readings must contain 1..{MAX_READINGS} entries (empty only for final)')
    validated = []
    cells = []
    latest = None
    for ordinal, reading in enumerate(readings):
        if not isinstance(reading, dict) or reading.keys() != {'elapsed_s', 'values'}:
            raise LiveValidation('Every reading requires elapsed_s and values')
        elapsed = _number(reading['elapsed_s'], 'elapsed_s', 0, MAX_RUN_SECONDS)
        if latest is not None and elapsed < latest:
            raise LiveValidation('Readings must be in nondecreasing elapsed order')
        latest = elapsed
        values = reading['values']
        if not isinstance(values, dict) or not values or len(values) > len(CATALOG):
            raise LiveValidation('A reading must contain one or more recognized sensor values')
        clean_values = {}
        for key, raw in sorted(values.items()):
            if key not in CATALOG:
                raise LiveValidation(f'Unknown telemetry channel: {str(key)[:48]}')
            _, _, low, high = CATALOG[key]
            value = _number(raw, key, low, high)
            cells.append((run_id, seq, ordinal, key, elapsed, value))
            clean_values[key] = value
        if len(cells) > MAX_BATCH_CELLS:
            raise LiveValidation(f'At most {MAX_BATCH_CELLS} sensor values in a batch')
        validated.append({'elapsed_s': elapsed, 'values': clean_values})
    if (start + dt.timedelta(seconds=latest or 0) - now).total_seconds() > FUTURE_TOLERANCE_S:
        raise LiveValidation('Capture timestamp is more than two minutes ahead of server time')
    canonical = {'run_id': run_id, 'seq': seq, 'started_at': _iso(start),
                 'readings': validated, 'final': final}
    digest = hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(',',':'),
                                       ensure_ascii=True, allow_nan=False).encode()).hexdigest()
    return canonical, start, cells, latest, digest


def _ack(run, seq, duplicate=False):
    return {'status': 'duplicate' if duplicate else 'accepted', 'run_id': run['run_id'], 'seq': seq,
            'next_seq': run['next_seq'], 'finalized': bool(run['finalized']),
            'sample_count': run['sample_count'], 'archived_session_id': run['archived_session_id']}


def accept_batch(conn, payload, *, now=None):
    """Accept one ordered batch. Caller must use BEGIN IMMEDIATE, then commit.

    Retries of immutable, normalized content are idempotent. Out-of-order
    batches, chronology regressions and rewritten previously accepted batches
    cause LiveConflict; requests cannot alter existing points. A final marker
    closes the run. Archival is performed after this transaction by the host.
    """
    now = _utc(now)
    request, start, cells, latest, digest = _validated(payload, now)
    run_id, seq, final = request['run_id'], request['seq'], request['final']
    stamp = _iso(now)
    run = _row(conn, "SELECT * FROM live_runs WHERE run_id=?", (run_id,))
    if run is not None:
        previous = _row(conn, "SELECT digest FROM live_batches WHERE run_id=? AND seq=?", (run_id,seq))
        if previous is not None:
            if previous['digest'] != digest:
                raise LiveConflict('A different batch with this run_id and seq was already accepted')
            return _ack(run, seq, True)
        if run['started_at'] != request['started_at']:
            raise LiveConflict('Run start timestamp cannot change')
        if run['finalized']:
            raise LiveConflict('Run is already finalized')
        if seq != run['next_seq']:
            raise LiveConflict(f'Expected sequence {run["next_seq"]}, got {seq}')
        if cells and run['latest_elapsed_s'] is not None and cells[0][4] < run['latest_elapsed_s']:
            raise LiveConflict('Batch elapsed time precedes already accepted samples')
        if run['sample_count'] + len(cells) > MAX_RUN_CELLS:
            raise LiveValidation(f'Run exceeds {MAX_RUN_CELLS} values; finalize and start a new run')
    else:
        if seq != 0:
            raise LiveConflict('A new run must begin with sequence 0')
        conn.execute("INSERT INTO live_runs(run_id,started_at,started_epoch,last_arrival_at) VALUES(?,?,?,?)",
                     (run_id,request['started_at'],start.timestamp(),stamp))
    conn.execute("INSERT INTO live_batches(run_id,seq,digest,received_at,final,cell_count) VALUES(?,?,?,?,?,?)",
                 (run_id,seq,digest,stamp,int(final),len(cells)))
    if cells:
        conn.executemany("INSERT INTO live_points(run_id,seq,ordinal,sensor_key,elapsed_s,value) VALUES(?,?,?,?,?,?)",cells)
    conn.execute("""UPDATE live_runs SET next_seq=?, finalized=?, latest_elapsed_s=COALESCE(?,latest_elapsed_s),
                    last_arrival_at=?, sample_count=sample_count+? WHERE run_id=?""",
                 (seq+1,int(final),latest,stamp,len(cells),run_id))
    run = _row(conn,"SELECT * FROM live_runs WHERE run_id=?",(run_id,))
    return _ack(run,seq)


def _age(now, stamp):
    # Negative ages mean phone's clock is ahead; preserve the distinction
    # instead of falsely claiming capture age of zero.
    return round((now-stamp).total_seconds(),3)


def _public_run(row, now):
    if row is None:
        return None
    start = dt.datetime.fromtimestamp(row['started_epoch'], dt.timezone.utc)
    elapsed = row['latest_elapsed_s']
    cap = start + dt.timedelta(seconds=elapsed) if elapsed is not None else None
    arrived = _parse_utc(row['last_arrival_at'])
    return {k: row[k] for k in ('run_id','started_at','latest_elapsed_s','last_arrival_at','sample_count',
                                'next_seq','archived_session_id')} | {
        'last_capture_at': _iso(cap) if cap else None,
        'sample_age_s': _age(now,cap) if cap else None,
        'arrival_age_s': _age(now,arrived),
        'finalized': bool(row['finalized']),
    }


def live_report(conn, run_id=None, *, now=None):
    """Bounded snapshot; no mutation. Most recently *started* run by default."""
    now = _utc(now)
    latest = _rows(conn,"SELECT * FROM live_runs ORDER BY started_epoch DESC,run_id DESC LIMIT ?", (RECENT_RUNS,))
    runs = [_public_run(r,now) for r in latest]
    if run_id is not None:
        selected = _row(conn, "SELECT * FROM live_runs WHERE run_id=?",(_run_id(run_id),))
    else:
        selected = latest[0] if latest else None
    run = _public_run(selected,now)
    catalog = [{'key': key, 'label': spec[0], 'unit': spec[1]} for key,spec in CATALOG.items()]
    result = {'schema':'sq5_live_v1','status':'empty','server_time':_iso(now),'run':run,'metrics':[],'series':[],
              'recent_runs':runs,'catalog':catalog,
              'freshness_seconds':LIVE_WINDOW_S,'trace_seconds':TRACE_SECONDS,'trace_points_limit':TRACE_POINTS}
    if run is None:
        return result
    if run['finalized']:
        result['status'] = 'finished'
    elif run['sample_age_s'] is None:
        result['status'] = 'waiting'
    elif (-2.0 <= run['sample_age_s'] <= LIVE_WINDOW_S and
          0 <= run['arrival_age_s'] <= LIVE_WINDOW_S):
        result['status'] = 'live'
    else:
        result['status'] = 'stale'
    if run['latest_elapsed_s'] is None:
        return result
    start = dt.datetime.fromtimestamp(selected['started_epoch'], dt.timezone.utc)
    rid = selected['run_id']
    cutoff = max(0,run['latest_elapsed_s']-TRACE_SECONDS)
    for key, (label,unit,_,_) in CATALOG.items():
        row = _row(conn, """SELECT elapsed_s,value FROM live_points WHERE run_id=? AND sensor_key=?
                         ORDER BY elapsed_s DESC,seq DESC,ordinal DESC LIMIT 1""",(rid,key))
        if row is None:
            continue
        elapsed = row['elapsed_s']
        captured = start + dt.timedelta(seconds=elapsed)
        result['metrics'].append({'key':key,'label':label,'unit':unit,'value':row['value'],
                                  'elapsed_s':elapsed,'captured_at':_iso(captured),'age_s':_age(now,captured)})
        # Retain actual most recent observations. No padding, interpolation or
        # fabricated series when a sensor was polled only occasionally.
        points = conn.execute("""SELECT elapsed_s,value FROM live_points WHERE run_id=? AND sensor_key=?
                         AND elapsed_s>=? ORDER BY elapsed_s DESC,seq DESC,ordinal DESC LIMIT ?""",
                         (rid,key,cutoff,TRACE_POINTS)).fetchall()
        if points:
            result['series'].append({'key':key,'label':label,'unit':unit,
                                     'points':[[r[0],r[1]] for r in reversed(points)]})
    return result


def finalized_archive(conn, run_id, *, archived_session_id=None):
    """Return deterministic CSV bytes, filename, and canonical parsed rows.

    Returns None if not finalized, empty, or already archived. The caller
    writes the immutable file plus normal sessions/samples mapping and
    invokes mark_archived in the same DB transaction. If a previously
    finalized batch is retried after an interruption, this yields the
    exact same archive content. Local administrative reconciliation may
    explicitly supply an existing session ID to reconstruct its archived
    run; a different ID never bypasses the ordinary archival guard.
    """
    rid = _run_id(run_id)
    run = _row(conn, "SELECT * FROM live_runs WHERE run_id=?",(rid,))
    if (run is None or not run['finalized'] or not run['sample_count']
        or run['archived_session_id'] != archived_session_id):
        return None
    start = _parse_utc(run['started_at'])
    name = f"SQ5 Live {start.strftime('%Y-%m-%d %H-%M-%S')} UTC {rid[:8]}.csv"
    text = io.StringIO(newline='')
    writer = csv.writer(text,lineterminator='\n')
    writer.writerow(['Start time',run['started_at']])
    writer.writerow(['Run identifier',rid])
    writer.writerow(['Elapsed seconds','Sensor','Value','Unit'])
    parsed_rows=[]
    for elapsed,key,val in conn.execute("""SELECT elapsed_s,sensor_key,value FROM live_points WHERE run_id=?
                                           ORDER BY seq,ordinal,sensor_key""",(rid,)):
        label,unit,_,_ = CATALOG[key]
        # repr(float) preserves all uploaded precision; deterministic content
        # survives restarting Python and retrying the final transport batch.
        writer.writerow([repr(elapsed),label,repr(val),unit])
        parsed_rows.append((elapsed,key,label,unit,val))
    if len(parsed_rows) != run['sample_count']:
        raise RuntimeError('Live run point count does not match committed metadata')
    data = text.getvalue().encode('utf-8')
    if len(data) > MAX_ARCHIVE_BYTES:
        raise RuntimeError('Live run archive exceeds supported archive size')
    warnings=['Standard read-only SAE OBD-II data. Unsupported channels omitted; derived manifold pressure and ECU torque are identified separately.']
    if any(r[1]=='odometer_mi' for r in parsed_rows):
        warnings.append('Instrument-cluster odometer is a separate read-only Audi diagnostic channel; vehicle mileage promotion requires a verified local source policy.')
    parsed = {'source':'android_live_sae','started_at':run['started_at'],'readings':parsed_rows,
              'warnings':warnings}
    return data,name,parsed


def mark_archived(conn, run_id, session_id):
    rid = _run_id(run_id)
    if type(session_id) is not int or session_id <= 0:
        raise ValueError('Archive session_id must be a positive integer')
    row = _row(conn,"SELECT finalized,sample_count,archived_session_id FROM live_runs WHERE run_id=?",(rid,))
    if not row or not row['finalized'] or row['sample_count']==0:
        raise LiveConflict('Only finalized nonempty runs can be archived')
    prior = row['archived_session_id']
    if prior is not None and prior != session_id:
        raise LiveConflict('This run is linked to a different archive')
    # Check session existence even when SQLite foreign keys are disabled.
    if conn.execute('SELECT 1 FROM sessions WHERE id=?',(session_id,)).fetchone() is None:
        raise ValueError('Archive session does not exist')
    if prior is None:
        conn.execute("UPDATE live_runs SET archived_session_id=? WHERE run_id=?",(session_id,rid))

def archive_session_id(conn, run_id):
    """Return durable normal-session link, or None if not archived."""
    row = _row(conn,"SELECT archived_session_id FROM live_runs WHERE run_id=?",(_run_id(run_id),))
    return row["archived_session_id"] if row is not None else None
