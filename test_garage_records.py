"""Fuel and ownership tests; no live database or vehicle interaction."""
import datetime as dt
import json
import sqlite3
import unittest

from garage_records import add_fillup, add_ownership, fuel_report, init_schema, ownership_report, MAX_HISTORY


class GarageRecordsTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.c.execute('CREATE TABLE maintenance(id INTEGER PRIMARY KEY,date TEXT NOT NULL,odometer INTEGER,service TEXT,cost REAL)')
        init_schema(self.c)
        init_schema(self.c)

    def tearDown(self):
        self.c.close()

    def fill(self, day=1, **overrides):
        return add_fillup(self.c, {'date': f'2024-04-{day:02d}', 'gallons': 10, **overrides})

    def test_empty_is_unknown_not_free_or_zero_ethanol(self):
        f = fuel_report(self.c)
        self.assertEqual(f['fillups'], [])
        self.assertEqual(f['summary']['fillup_count'], 0)
        self.assertEqual(f['summary']['total_gallons'], 0)
        self.assertIsNone(f['summary']['latest_tank_ethanol_pct'])
        self.assertIsNone(f['summary']['latest_mpg'])
        self.assertIsNone(f['summary']['known_cost'])
        self.assertIsNone(ownership_report(self.c)['summary']['total_known_cost'])
        json.dumps(f, allow_nan=False)

    def test_weighted_blend_is_an_estimate_and_tank_test_takes_precedence(self):
        row = self.fill(gallons=12, fuel_ethanol_pct=85, fuel_ethanol_source='estimated', remaining_gallons=4,
                        remaining_ethanol_pct=10, remaining_ethanol_source='tested')
        self.assertEqual(row['blend_ethanol_pct'], 66.25)
        self.assertEqual(row['blend_method'], 'estimated_blend')
        measured = self.fill(2, gallons=12, fuel_ethanol_pct=85, fuel_ethanol_source='tested', remaining_gallons=4,
                             remaining_ethanol_pct=10, remaining_ethanol_source='tested', tank_ethanol_pct=68.4)
        self.assertEqual(measured['blend_ethanol_pct'], 68.4)
        self.assertEqual(measured['blend_method'], 'tested_tank')
        self.assertEqual(fuel_report(self.c)['summary']['latest_tank_ethanol_pct'], 68.4)
        self.assertEqual(fuel_report(self.c)['summary']['latest_tank_ethanol_method'], 'tested_tank')
        unknown = self.fill(3, fuel_ethanol_pct=85, fuel_ethanol_source='estimated')
        self.assertIsNone(unknown['blend_ethanol_pct'])
        self.assertIsNone(fuel_report(self.c)['summary']['latest_tank_ethanol_pct'])

    def test_empty_and_unknown_remaining_amount(self):
        row = self.fill(fuel_ethanol_pct=72, fuel_ethanol_source='tested', remaining_gallons=0)
        self.assertEqual(row['blend_ethanol_pct'], 72)
        self.assertEqual(row['blend_method'], 'estimated_blend')
        row = self.fill(2, fuel_ethanol_pct=72, fuel_ethanol_source='tested', remaining_gallons=1)
        self.assertIsNone(row['blend_ethanol_pct'])
        zero = self.fill(3, tank_ethanol_pct=0)
        self.assertEqual(zero['blend_ethanol_pct'], 0)
        self.assertEqual(zero['blend_method'], 'tested_tank')

    def test_validation(self):
        invalid = [
            {'date': '20240401'}, {'date': (dt.date.today()+dt.timedelta(days=1)).isoformat()},
            {'date': None}, {'date': []}, {'gallons': 0}, {'gallons': -1}, {'gallons': 201},
            {'gallons': 1e-300}, {'gallons': True}, {'gallons': float('nan')}, {'gallons': float('inf')},
            {'odometer': 10.5}, {'odometer': False}, {'cost': -1}, {'cost': 'NaN'}, {'full_tank':'false'},
            {'fuel_ethanol_pct':101,'fuel_ethanol_source':'tested'}, {'fuel_ethanol_pct':45},
            {'fuel_ethanol_source':'estimated'}, {'fuel_ethanol_pct':10,'fuel_ethanol_source':[]},
            {'fuel_ethanol_pct':10,'fuel_ethanol_source':'sensor'}, {'tank_ethanol_pct':-1},
            {'remaining_ethanol_pct':10,'remaining_ethanol_source':'tested'}, {'remaining_gallons':-1},
            {'remaining_gallons':199}, {'notes':'x'*2501}, {'unexpected':'x'},
        ]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.fill(**data)
        self.assertEqual(fuel_report(self.c)['summary']['fillup_count'], 0)
        with self.assertRaises(ValueError):
            add_fillup(self.c, [])

    def test_full_to_full_mpg_includes_partial_fills_and_only_interval_cost(self):
        self.fill(1, odometer=10000, cost=75, full_tank=True)
        row = self.fill(3, odometer=10125, gallons=5, cost=10)
        self.assertIsNone(row['mpg'])
        row = self.fill(5, odometer=10300, gallons=10, cost=20, full_tank=True)
        self.assertEqual(row['mpg'], 20)
        self.assertEqual(row['interval_gallons'], 15)
        self.assertEqual(row['interval_miles'], 300)
        self.assertEqual(row['cost_per_mile'], 0.1)
        row = self.fill(6, odometer=10400, gallons=5, full_tank=True)
        self.assertEqual(row['mpg'],20)
        self.assertIsNone(row['cost_per_mile'])
        summary = fuel_report(self.c)['summary']
        self.assertEqual(summary['known_cost'],105)
        self.assertEqual(summary['priced_fillups'],3)
        self.assertEqual(summary['latest_mpg_date'],'2024-04-06')
        self.assertEqual(summary['latest_cost_per_mile_date'],'2024-04-05')
        self.assertEqual(summary['complete_intervals'],2)
        self.assertEqual(summary['priced_intervals'],1)
        json.dumps(fuel_report(self.c),allow_nan=False)

    def test_fuel_out_of_order_and_invalid_odometer(self):
        self.fill(2, odometer=100, full_tank=True)
        row = self.fill(6, odometer=300, full_tank=True)
        self.assertEqual(row['mpg'],20)
        self.fill(4, odometer=200, gallons=5)
        self.assertAlmostEqual(fuel_report(self.c)['fillups'][0]['mpg'], 13.33)
        self.fill(5, odometer=199, gallons=5)
        self.assertIsNone(fuel_report(self.c)['fillups'][0]['mpg'])
        self.fill(7, full_tank=True)
        row = self.fill(8, odometer=400, gallons=5, full_tank=True)
        self.assertIsNone(row['mpg'])  # missing preceding odometer must break chain

    def test_history_limit_preserves_complete_totals(self):
        # Insert records directly to avoid O(n^2) unit-test setup.
        self.c.executemany("INSERT INTO fuel_fillups(date,gallons,cost,full_tank) VALUES ('2024-01-01',1,2,0)", [()]*(MAX_HISTORY+2))
        f = fuel_report(self.c)
        self.assertEqual(len(f['fillups']), MAX_HISTORY)
        self.assertEqual(f['summary']['fillup_count'],MAX_HISTORY+2)
        self.assertEqual(f['summary']['total_gallons'],MAX_HISTORY+2)
        self.assertEqual(f['summary']['known_cost'],2*(MAX_HISTORY+2))
        self.assertEqual(f['fillups'][0]['id'],MAX_HISTORY+2)
        self.assertEqual(f['yearly'][0]['fillup_count'],MAX_HISTORY+2)

    def test_ownership_unknown_installation_date_and_cost_breakdown(self):
        mod = add_ownership(self.c, {'category':'software','title':'APR Stage 1','version':'unknown','details':'Owner-reported'})
        self.assertIsNone(mod['date'])
        self.assertIsNone(mod['cost'])
        part = add_ownership(self.c, {'category':'part','title':'replacement part','part_number':'AB-123','date':'2024-04-03','cost':140.50,'odometer':12345})
        self.assertEqual(part['cost'],140.5)
        self.assertEqual(part['part_number'],'AB-123')
        self.c.execute("INSERT INTO maintenance(date,service,cost) VALUES ('2024-04-02','Oil change',85.25), ('2024-04-03','Unknown cost',NULL)")
        self.fill(cost=23.25)
        self.fill(2, cost=0)
        self.fill(3)
        report = ownership_report(self.c)
        s = report['summary']
        self.assertEqual(s['known_ownership_cost'],140.50)
        self.assertEqual(s['known_maintenance_cost'],85.25)
        self.assertEqual(s['known_fuel_cost'],23.25)
        self.assertEqual(s['priced_fillups'],2)
        self.assertEqual(s['total_known_cost'],249.0)
        self.assertEqual(s['priced_maintenance_records'],1)
        self.assertEqual(s['maintenance_record_count'],2)
        self.assertEqual(report['records'][0]['id'],part['id'])
        json.dumps(report,allow_nan=False)

    def test_ownership_validation_and_plain_text(self):
        for overrides in [ {'category':'service'}, {'category':{}}, {'title':''}, {'title':'x'*201},
                           {'cost':float('inf')}, {'odometer':True}, {'date':'not a date'}, {'id':123} ]:
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                add_ownership(self.c, {'category':'note','title':'Valid title',**overrides})
        x = "<script>alert('x')</script> ; DROP TABLE ownership_records;"
        record = add_ownership(self.c, {'category':'note','title':x, 'details':x})
        self.assertEqual(record['title'],x)
        self.assertEqual(ownership_report(self.c)['summary']['record_count'],1)

    def test_additive_and_transaction_owned_by_caller(self):
        self.c.execute("INSERT INTO maintenance(date,service,cost) VALUES ('2024-04-02','Original',85.25)")
        self.c.commit()
        init_schema(self.c)
        self.assertEqual(self.c.execute('SELECT service FROM maintenance').fetchone()[0],'Original')
        self.fill()
        add_ownership(self.c, {'category':'note','title':'Rollback'})
        self.c.rollback()
        self.assertEqual(fuel_report(self.c)['summary']['fillup_count'],0)
        self.assertEqual(ownership_report(self.c)['summary']['record_count'],0)


if __name__ == '__main__':
    unittest.main()
