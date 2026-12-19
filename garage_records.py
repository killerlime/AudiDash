"""Owner-entered fuel and ownership history for SQ5 Garage.

US gallons, miles and USD. Never infer ethanol from OBD fuel trims, the pump
label, unknown tank volume, or the vehicle's estimated odometer. The caller
owns the SQLite transaction and existing authentication boundary.
"""
from __future__ import annotations

import datetime as dt
import math
from collections import deque

MAX_HISTORY = 300
ETHANOL_SOURCES = {'tested', 'estimated'}
OWNERSHIP_CATEGORIES = ('modification', 'software', 'part', 'expense', 'warranty', 'note')


def init_schema(conn):
    """Idempotent, additive migration; no edits to existing records."""
    conn.execute("""CREATE TABLE IF NOT EXISTS fuel_fillups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date TEXT NOT NULL, odometer INTEGER, gallons REAL NOT NULL CHECK(gallons>0),
        cost REAL, full_tank INTEGER NOT NULL CHECK(full_tank IN (0,1)),
        fuel_ethanol_pct REAL, fuel_ethanol_source TEXT,
        remaining_gallons REAL, remaining_ethanol_pct REAL, remaining_ethanol_source TEXT,
        tank_ethanol_pct REAL, notes TEXT NOT NULL DEFAULT '',
        CHECK(fuel_ethanol_pct IS NULL OR fuel_ethanol_pct BETWEEN 0 AND 100),
        CHECK(remaining_ethanol_pct IS NULL OR remaining_ethanol_pct BETWEEN 0 AND 100),
        CHECK(tank_ethanol_pct IS NULL OR tank_ethanol_pct BETWEEN 0 AND 100),
        CHECK(fuel_ethanol_source IS NULL OR fuel_ethanol_source IN ('tested','estimated')),
        CHECK(remaining_ethanol_source IS NULL OR remaining_ethanol_source IN ('tested','estimated'))
    )""")
    conn.execute('CREATE INDEX IF NOT EXISTS fuel_fillups_date ON fuel_fillups(date,id)')
    conn.execute("""CREATE TABLE IF NOT EXISTS ownership_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date TEXT, category TEXT NOT NULL CHECK(category IN ('modification','software','part','expense','warranty','note')),
        title TEXT NOT NULL, odometer INTEGER, cost REAL,
        part_number TEXT NOT NULL DEFAULT '', version TEXT NOT NULL DEFAULT '',
        details TEXT NOT NULL DEFAULT ''
    )""")
    conn.execute('CREATE INDEX IF NOT EXISTS ownership_records_date ON ownership_records(date,id)')


def _object(payload, fields):
    if not isinstance(payload, dict):
        raise ValueError('Expected a record object')
    if set(payload) - set(fields):
        raise ValueError('Unknown record field')


def _text(value, field, limit, required=False):
    if value is None and not required:
        return ''
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise ValueError(f'{field} is missing or too long')
    return value.strip()


def _date(value, required):
    if value in (None, '') and not required:
        return None
    if not isinstance(value, str):
        raise ValueError('Date must be YYYY-MM-DD')
    try:
        parsed = dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError('Date must be YYYY-MM-DD') from exc
    if parsed.isoformat() != value or parsed.year < 1900:
        raise ValueError('Date must be YYYY-MM-DD')
    if parsed > dt.date.today():
        raise ValueError('A completed record date cannot be in the future')
    return value


def _number(value, field, maximum, required=False, integer=False, positive=False):
    if value in (None, '') and not required:
        return None
    if isinstance(value, bool):
        raise ValueError(f'{field} must be a number')
    try:
        n = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f'{field} must be a number') from exc
    if not math.isfinite(n) or n < 0 or n > maximum or (positive and n <= 0) or (integer and n != int(n)):
        raise ValueError(f'{field} is outside the valid range')
    return int(n) if integer else n


def _dollars(value):
    n = _number(value, 'Cost', 1e7)
    return None if n is None else round(n, 2)


def _ethanol(value, source, name):
    n = _number(value, name, 100)
    source = None if source in (None, '') else source
    if n is None and source is not None:
        raise ValueError(f'{name}: enter a percentage or leave the source blank')
    if n is not None and (not isinstance(source, str) or source not in ETHANOL_SOURCES):
        raise ValueError(f'{name}: choose tested or estimated as the source')
    return n, source


def _rows(conn, query, args=()):
    cursor = conn.execute(query, args)
    columns = [column[0] for column in cursor.description]
    for row in cursor:
        yield dict(zip(columns, row))


def _blend(row):
    """Concentration after filling, not a live content sensor or APR guarantee."""
    if row['tank_ethanol_pct'] is not None:
        return round(row['tank_ethanol_pct'], 2), 'tested_tank'
    added_pct, remaining = row['fuel_ethanol_pct'], row['remaining_gallons']
    if added_pct is None or remaining is None:
        return None, 'unknown'
    if remaining == 0:
        return round(added_pct, 2), 'estimated_blend'
    remaining_pct = row['remaining_ethanol_pct']
    if remaining_pct is None:
        return None, 'unknown'
    # US gallons entered by the owner; volume-additive approximation, not a
    # laboratory measurement. Even with tested samples tank mixing is assumed.
    estimate = (row['gallons'] * added_pct + remaining * remaining_pct) / (row['gallons'] + remaining)
    return round(estimate, 2), 'estimated_blend'


def _fillup_row(row):
    row = dict(row)
    row['full_tank'] = bool(row['full_tank'])
    row['blend_ethanol_pct'], row['blend_method'] = _blend(row)
    row['price_per_gallon'] = round(row['cost'] / row['gallons'], 3) if row['cost'] is not None else None
    row['mpg'] = None
    row['cost_per_mile'] = None
    row['interval_miles'] = None
    row['interval_gallons'] = None
    return row


FUEL_FIELDS = ('date','odometer','gallons','cost','full_tank','fuel_ethanol_pct','fuel_ethanol_source',
               'remaining_gallons','remaining_ethanol_pct','remaining_ethanol_source','tank_ethanol_pct','notes')


def add_fillup(conn, payload):
    """Validate and store one owner-entered fill. Return the complete added row."""
    _object(payload, FUEL_FIELDS)
    date = _date(payload.get('date'), True)
    odo = _number(payload.get('odometer'), 'Odometer (miles)', 10_000_000, integer=True)
    # Broad input limits are typo/abuse guards, not claimed Audi specifications.
    gallons = _number(payload.get('gallons'), 'Added US gallons', 200, required=True, positive=True)
    if gallons < 0.001:
        raise ValueError('Added fuel must be at least 0.001 US gallon')
    cost = _dollars(payload.get('cost'))
    full = payload.get('full_tank', False)
    if not isinstance(full, bool):
        raise ValueError('Full tank must be true or false')
    added_pct, added_source = _ethanol(payload.get('fuel_ethanol_pct'), payload.get('fuel_ethanol_source'), 'Added fuel ethanol %')
    rem = _number(payload.get('remaining_gallons'), 'Remaining US gallons before fill', 200)
    rem_pct, rem_source = _ethanol(payload.get('remaining_ethanol_pct'), payload.get('remaining_ethanol_source'), 'Remaining fuel ethanol %')
    if rem_pct is not None and rem is None:
        raise ValueError('Remaining fuel volume is required with a remaining ethanol percentage')
    if rem is not None and gallons + rem > 200:
        raise ValueError('Combined US gallons outside the valid input range')
    tested_tank_pct = _number(payload.get('tank_ethanol_pct'), 'Tested tank ethanol %', 100)
    notes = _text(payload.get('notes'), 'Notes', 2500)
    values = (date, odo, gallons, cost, int(full), added_pct, added_source, rem, rem_pct, rem_source, tested_tank_pct, notes)
    ident = conn.execute('INSERT INTO fuel_fillups(' + ','.join(FUEL_FIELDS) + ') VALUES (' + ','.join('?' for _ in FUEL_FIELDS) + ')', values).lastrowid
    # Return MPG when the new record has a completed interval. Reports always
    # recompute the intervals because an earlier fill may be entered later.
    result = fuel_report(conn)
    for row in result['fillups']:
        if row['id'] == ident:
            return row
    return _fillup_row(next(_rows(conn, 'SELECT * FROM fuel_fillups WHERE id=?', (ident,))))


def _round_nullable(value, count, precision=2):
    return round(value, precision) if count else None


def fuel_report(conn):
    """Full-to-full fuel economy only; no assumptions about unlogged fills.

    Display is bounded, but totals and intervals include all persisted records.
    A decreasing odometer invalidates the current interval rather than guessing
    the missing distance. A full fill without mileage breaks the chain.
    """
    recent = deque(maxlen=MAX_HISTORY)
    count = priced = intervals = priced_intervals = 0
    gallons_sum = cost_sum = valid_miles = valid_gallons = 0.0
    latest = latest_mpg = latest_cost_per_mile = None
    baseline_odo = prev_odo = None
    interval_gallons = interval_cost = 0.0
    interval_priced = interval_valid = True
    yearly = {}
    for raw in _rows(conn, 'SELECT * FROM fuel_fillups ORDER BY date,id'):
        row = _fillup_row(raw)
        count += 1
        gallons_sum += row['gallons']
        group = yearly.setdefault(row['date'][:4], {'year': row['date'][:4], 'fillup_count': 0, 'gallons': 0.0, 'known_cost': 0.0, 'priced_fillups': 0})
        group['fillup_count'] += 1
        group['gallons'] += row['gallons']
        if row['cost'] is not None:
            priced += 1
            cost_sum += row['cost']
            group['priced_fillups'] += 1
            group['known_cost'] += row['cost']
        odo = row['odometer']
        if baseline_odo is not None:
            interval_gallons += row['gallons']
            if row['cost'] is None:
                interval_priced = False
            else:
                interval_cost += row['cost']
            if odo is not None:
                if odo < prev_odo:
                    interval_valid = False
                prev_odo = odo
            if row['full_tank'] and odo is not None and interval_valid and odo > baseline_odo and interval_gallons > 0:
                distance = odo - baseline_odo
                row['mpg'] = round(distance / interval_gallons, 2)
                row['interval_miles'] = distance
                row['interval_gallons'] = round(interval_gallons, 4)
                latest_mpg = row
                intervals += 1
                valid_miles += distance
                valid_gallons += interval_gallons
                if interval_priced:
                    row['cost_per_mile'] = round(interval_cost / distance, 4)
                    latest_cost_per_mile = row
                    priced_intervals += 1
        if row['full_tank']:
            baseline_odo = prev_odo = odo
            interval_gallons = interval_cost = 0.0
            interval_priced = interval_valid = True
        recent.append(row)
        latest = row
    yearly_out = []
    for year in sorted(yearly, reverse=True):
        group = yearly[year]
        group['gallons'] = round(group['gallons'], 4)
        group['known_cost'] = _round_nullable(group['known_cost'], group['priced_fillups'])
        yearly_out.append(group)
    return {
        'fillups': list(reversed(recent)),
        'summary': {
            'fillup_count': count,
            'total_gallons': round(gallons_sum, 4),
            'known_cost': _round_nullable(cost_sum, priced),
            'priced_fillups': priced,
            'latest_tank_ethanol_pct': latest['blend_ethanol_pct'] if latest else None,
            'latest_tank_ethanol_method': latest['blend_method'] if latest else 'unknown',
            'latest_fillup_date': latest['date'] if latest else None,
            'latest_mpg': latest_mpg['mpg'] if latest_mpg else None,
            'latest_mpg_date': latest_mpg['date'] if latest_mpg else None,
            'latest_cost_per_mile': latest_cost_per_mile['cost_per_mile'] if latest_cost_per_mile else None,
            'latest_cost_per_mile_date': latest_cost_per_mile['date'] if latest_cost_per_mile else None,
            'complete_intervals': intervals,
            'priced_intervals': priced_intervals,
            'combined_mpg': round(valid_miles / valid_gallons, 2) if valid_gallons else None,
        },
        'yearly': yearly_out,
        'notes': [
            'Tank concentration refers to the last documented fill only, not a live vehicle sensor. Direct tested-tank entries are distinguished from volume-weighted estimates.',
            'Ethanol estimates require the added fuel percentage and pre-fill remaining volume, plus remaining ethanol percentage unless explicitly empty; values from a pump label are estimates, not tests.',
            'MPG and fuel cost per mile use consecutive full fills with recorded odometers, including any logged partial fills between them. All intervening fuel purchases must be logged for these estimates to be meaningful. Cost per mile requires prices for the whole interval.',
            'Only entered prices contribute to costs; blanks are unknown, not zero. Volumes are US gallons, odometer values are miles, currency is USD.',
        ],
    }


OWNERSHIP_FIELDS = ('date','category','title','odometer','cost','part_number','version','details')


def add_ownership(conn, payload):
    _object(payload, OWNERSHIP_FIELDS)
    date = _date(payload.get('date'), False)
    category = payload.get('category')
    if not isinstance(category, str) or category not in OWNERSHIP_CATEGORIES:
        raise ValueError('Choose a supported ownership category')
    title = _text(payload.get('title'), 'Title', 200, True)
    odo = _number(payload.get('odometer'), 'Odometer (miles)', 10_000_000, integer=True)
    cost = _dollars(payload.get('cost'))
    part = _text(payload.get('part_number'), 'Part number', 200)
    version = _text(payload.get('version'), 'Version', 200)
    details = _text(payload.get('details'), 'Details', 2500)
    values = (date, category, title, odo, cost, part, version, details)
    ident = conn.execute('INSERT INTO ownership_records(' + ','.join(OWNERSHIP_FIELDS) + ') VALUES (' + ','.join('?' for _ in OWNERSHIP_FIELDS) + ')', values).lastrowid
    return next(_rows(conn, 'SELECT * FROM ownership_records WHERE id=?', (ident,)))


def _costs(conn, table):
    # Fixed internal table names; no user-controlled identifiers.
    if table not in ('ownership_records', 'maintenance', 'fuel_fillups'):
        raise ValueError('Internal cost source')
    if not conn.execute('SELECT 1 FROM sqlite_master WHERE type=? AND name=?', ('table', table)).fetchone():
        return 0, 0, None
    total, priced, cost = conn.execute('SELECT COUNT(*),COUNT(cost),SUM(cost) FROM ' + table).fetchone()
    return total, priced, None if cost is None else round(cost, 2)


def ownership_report(conn):
    records = list(_rows(conn, 'SELECT * FROM ownership_records ORDER BY date DESC,id DESC LIMIT ?', (MAX_HISTORY,)))
    own_count, own_priced, own_cost = _costs(conn, 'ownership_records')
    maintenance_count, maintenance_priced, maintenance_cost = _costs(conn, 'maintenance')
    fuel_count, fuel_priced, fuel_cost = _costs(conn, 'fuel_fillups')
    totals = [x for x in (own_cost, maintenance_cost, fuel_cost) if x is not None]
    category_totals = list(_rows(conn, '''SELECT category,COUNT(*) AS record_count,COUNT(cost) AS priced_records,
        ROUND(SUM(cost),2) AS known_cost FROM ownership_records GROUP BY category ORDER BY category'''))
    return {
        'records': records,
        'summary': {
            'record_count': own_count,
            'known_ownership_cost': own_cost,
            'priced_ownership_records': own_priced,
            'maintenance_record_count': maintenance_count,
            'known_maintenance_cost': maintenance_cost,
            'priced_maintenance_records': maintenance_priced,
            'fillup_count': fuel_count,
            'known_fuel_cost': fuel_cost,
            'priced_fillups': fuel_priced,
            'total_known_cost': round(sum(totals), 2) if totals else None,
        },
        'categories': list(OWNERSHIP_CATEGORIES),
        'category_totals': category_totals,
        'notes': [
            'Costs total only actual amounts entered by the owner; missing amounts remain unknown. Dealer history without invoices, taxes not entered, insurance and other unrecorded expenses are not included.',
            'Record actual maintenance in Maintenance, fuel in Fuel, and other expenses/modifications here. Do not re-enter the same expense to avoid double-counting.',
            'An unknown modification date may be left blank. Ownership entries do not modify the vehicle or verify installation.',
        ],
    }
