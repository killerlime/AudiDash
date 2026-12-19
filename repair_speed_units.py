"""One-time conservative repair of previously imported unlabeled BRC speed.

Dry run by default. Stop the garage service and take a verified DB backup
before using --apply. Never changes original archive bytes, session metadata,
sample IDs/counts/timestamps, or anything except validated speed values/units.

Eligibility requires an original, SHA-256-matching archive, exact native
Car Scanner ID 13 / code 1 / label metadata, integral SAE 01 0D data, and
complete one-to-one correspondence of timestamps/raw values in the database.
All other speed-series units, mismatches, and formats are left untouched.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from brc_parser import BrcError, MAX_FILE_BYTES, parse_brc
from sensors import is_native_brc_speed, label_key, normalize_brc_signal


def _fingerprint(path):
    size=0
    digest=hashlib.sha256()
    with path.open('rb') as source:
        while True:
            chunk=source.read(1024*1024)
            if not chunk:
                break
            size+=len(chunk)
            if size>MAX_FILE_BYTES:
                raise ValueError('archive too large')
            digest.update(chunk)
    return size,digest.hexdigest()


def _prepare_session(conn,root,session):
    rows=conn.execute("""SELECT id,label,unit,elapsed,value FROM samples
        WHERE session_id=? AND sensor_key='speed' ORDER BY elapsed,id""",
        (session['id'],)).fetchall()
    if not rows:
        return 'no_speed',[]
    units={r['unit'] for r in rows}
    if units=={'mph'}:
        return 'already_mph',[]
    if units!={''}:
        return 'mixed_or_other_speed_units',[]
    digest=session['sha256']
    if not isinstance(digest,str) or not re.fullmatch(r'[0-9a-f]{64}',digest):
        return 'invalid_archive_reference',[]
    relative='raw/'+digest+'.brc'
    stored_path=session['path']
    if not isinstance(stored_path,str) or stored_path.replace('\\','/')!=relative:
        return 'invalid_archive_reference',[]
    path=root / relative
    if path.resolve()!=path:
        return 'invalid_archive_reference',[]
    size=session['size_bytes']
    if not isinstance(size,int) or not 0<size<=MAX_FILE_BYTES:
        return 'invalid_archive_size',[]
    try:
        if _fingerprint(path)!=(size,digest):
            return 'archive_integrity_mismatch',[]
        parsed=parse_brc(path)
        # Detect any archive changes throughout parsing, including replacement
        # with a different inode of the same length.
        if _fingerprint(path)!=(size,digest):
            return 'archive_integrity_mismatch',[]
    except (OSError,ValueError,BrcError):
        return 'archive_unreadable_or_invalid',[]

    expected=[]
    for raw in parsed['readings']:
        if raw['elapsed']<0 or label_key(raw['label'],raw['sensor_id'])!='speed':
            continue
        definition=parsed['sensors'].get(raw['sensor_id'],{})
        if not is_native_brc_speed(raw,definition):
            return 'unverified_or_mixed_archive_speed',[]
        normalized=normalize_brc_signal(raw,definition)
        if normalized is None or normalized[:3]!=('speed','Vehicle speed','mph'):
            return 'unverified_or_mixed_archive_speed',[]
        expected.append((raw['elapsed'],raw['value'],normalized[3]))
    # SQLite orders tie timestamps by insertion ID, which corresponds to the
    # original BRC import order. Python's stable sort preserves that tie order.
    expected.sort(key=lambda item:item[0])
    if len(expected)!=len(rows):
        return 'sample_count_mismatch',[]
    changes=[]
    for row,(elapsed,raw,mph) in zip(rows,expected):
        if row['label']!='Vehicle speed' or row['elapsed']!=elapsed or row['value']!=raw:
            return 'sample_timestamp_or_value_mismatch',[]
        changes.append((mph,row['id'],session['id'],elapsed,raw))
    return 'matched',changes


def repair(data_dir,apply=False):
    root=Path(data_dir).resolve()
    database=root/'garage.sqlite3'
    conn=sqlite3.connect(database.as_uri()+('?mode=rw' if apply else '?mode=ro'),
                         uri=True,timeout=30)
    conn.row_factory=sqlite3.Row
    report={'mode':'apply' if apply else 'dry-run','sessions':[],
            'matched_sessions':0,'matched_samples':0,'updated_samples':0,
            'provenance':'Native BRC ID 13, format code 1, Vehicle speed / Speed, unsigned integer raw values; SAE 01 0D km/h corroborated by recorded app distance integral, not a universal BRC code-1 mapping. Explicit per-archive unit metadata or ambiguous signals are not assumed.'}
    try:
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('BEGIN IMMEDIATE' if apply else 'BEGIN')
        candidates=conn.execute("""SELECT s.id,r.sha256,r.path,r.size_bytes
            FROM sessions s LEFT JOIN raw_files r ON s.raw_file_id=r.id
            WHERE s.status='completed' AND s.format_source='car_scanner_brc'
            ORDER BY s.id""").fetchall()
        for session in candidates:
            reason,changes=_prepare_session(conn,root,session)
            report['sessions'].append({'session_id':session['id'],'status':reason,'matched_samples':len(changes)})
            if reason!='matched':
                continue
            report['matched_sessions']+=1
            report['matched_samples']+=len(changes)
            if apply:
                result=conn.executemany("""UPDATE samples SET value=?,unit='mph'
                    WHERE id=? AND session_id=? AND sensor_key='speed'
                    AND label='Vehicle speed' AND unit='' AND elapsed=? AND value=?""",changes)
                if result.rowcount!=len(changes):
                    raise RuntimeError('Validated speed samples changed before update; transaction aborted')
                report['updated_samples']+=result.rowcount
        if apply:
            conn.commit()
        else:
            conn.rollback()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,default=Path(__file__).parent/'data',
                        help='garage data directory containing garage.sqlite3 and raw/')
    parser.add_argument('--apply',action='store_true',
                        help='commit matching repairs; default only reports proposed changes')
    args=parser.parse_args()
    print(json.dumps(repair(args.data_dir,args.apply),indent=2,allow_nan=False))


if __name__=='__main__':
    main()
