"""Synthetic service history: verified categories and immutable dealer evidence."""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from maintenance import due_status
from server import Store

TODAY=dt.date(2026,12,17)
VEHICLE={'odometer':61000,'reminder_days':30,'reminder_miles':500}


def visit(date,services,odometer=40000):
    return {'date':date,'services':services,'odometer':odometer,'dealer':'Example Audi'}


def by_service(result):
    return {r['service']:r for r in result}


class EvidenceTests(unittest.TestCase):
    def test_exact_service_mapping(self):
        history=[
            visit('2025-02-01',['Engine Oil','Brake Inspection']),
            visit('2025-04-01',['Oil Filter Replacement','Brake Fluid Inspection']),
            visit('2025-06-01',['Spark Plugs','Cabin Filter Replacement']),
            visit('2025-12-01',['Engine Oil','Oil Filter Replaced']),
        ]
        due=by_service(due_status(VEHICLE,[],TODAY,history))
        self.assertEqual(due['Engine oil & filter']['status'],'unknown')
        self.assertEqual(due['Brake fluid']['status'],'unknown')
        plugs=due['Spark plugs']
        self.assertEqual(plugs['last_service_source'],'myAudi dealer history')
        self.assertEqual(plugs['last_service_date'],'2025-06-01')
        self.assertIsNone(plugs['last_service_id'])
        self.assertIn('myAudi dealer history',plugs['detail'])
        self.assertIn('any unlogged later work is unknown',plugs['detail'])
        self.assertEqual(due['Cabin air filter']['last_service_date'],'2025-06-01')
        self.assertEqual(due['Cabin air filter']['last_service_dealer'],'Example Audi')
    def test_oil_both_and_brake_fluid(self):
        history=[
            visit('2025-12-01',['Engine Oil','Oil Filter Replacement'],50000),
            visit('2026-03-01',['Brake Fluid Change'],52000),
            visit('2026-08-01',['Brake Inspection','Engine Oil'],55000),
        ]
        due=by_service(due_status(VEHICLE,[],TODAY,history))
        oil=due['Engine oil & filter']
        self.assertEqual(oil['last_service_date'],'2025-12-01')
        self.assertEqual(oil['miles_remaining'],-1000)
        self.assertEqual(oil['status'],'overdue')
        self.assertEqual(due['Brake fluid']['last_service_date'],'2026-03-01')
        self.assertEqual(due['Brake fluid']['status'],'current')
    def test_manual_newer_and_tie(self):
        history=[visit('2025-12-01',['Engine Oil','Oil Filter Replacement'],50000),
                 visit('2025-09-01',['Spark Plugs'],48000)]
        local=[
            {'id':3,'date':'2026-11-01','odometer':60000,'service':'Oil change'},
            {'id':4,'date':'2025-09-01','odometer':47700,'service':'Spark plugs'},
            {'id':5,'date':'2025-09-01','odometer':47800,'service':'Spark plugs'},
        ]
        due=by_service(due_status(VEHICLE,local,TODAY,history))
        self.assertEqual(due['Engine oil & filter']['last_service_id'],3)
        self.assertEqual(due['Engine oil & filter']['status'],'current')
        self.assertEqual(due['Spark plugs']['last_service_id'],5)
        self.assertEqual(due['Spark plugs']['last_service_source'],'Owner maintenance log')
    def test_dealer_newer_with_unknown_mileage(self):
        local=[{'id':1,'date':'2024-01-01','odometer':30000,'service':'Oil change'}]
        history=[visit('2026-06-01',['Engine Oil','Oil Filter Replacement'],'unknown'),
                 visit('2027-01-01',['Engine Oil','Oil Filter Replacement'],65000)]
        due=by_service(due_status(VEHICLE,local,TODAY,history))
        self.assertEqual(due['Engine oil & filter']['last_service_date'],'2026-06-01')
        self.assertEqual(due['Engine oil & filter']['status'],'unknown')
        self.assertIsNone(due['Engine oil & filter']['miles_remaining'])
        self.assertIn('mileage status unknown',due['Engine oil & filter']['detail'])
    def test_invalid_dealer_visits(self):
        for visits in ({},None,[None,1234,visit('not a date',['Spark Plugs']),
                          visit('2027-01-01',['Spark Plugs']),
                          {'date':'2025-01-01','services':'Spark Plugs'}]):
            with self.subTest(visits=visits):
                due=by_service(due_status(VEHICLE,[],TODAY,visits))
                self.assertEqual(due['Spark plugs']['status'],'unknown')
    def test_no_fake_records_or_vehicle_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Store(tmp)
            p=Path(tmp)/'about_vehicle_public.json'
            p.write_text(json.dumps({'dealer_history':[visit('2022-06-01',['Spark Plugs'],20000)]}))
            maintenance=s.maintenance()
            overview=s.overview()
            self.assertEqual(maintenance['records'],[])
            self.assertEqual(overview['maintenance'],[])
            self.assertIsNone(overview['vehicle']['odometer'])
            due=by_service(maintenance['due'])
            self.assertEqual(due['Spark plugs']['last_service_date'],'2022-06-01')
            self.assertIsNone(due['Spark plugs']['last_service_id'])
            self.assertEqual(maintenance['due'],overview['due'])
            self.assertEqual(overview['stats']['sessions'],0)
            with s.connection() as c:
                self.assertEqual(c.execute('SELECT count(*) FROM maintenance').fetchone()[0],0)

    def test_approximate_mileage_status(self):
        vehicle={**VEHICLE,'odometer':55000,'odometer_estimated':True}
        history=[visit('2026-10-01',['Engine Oil','Oil Filter Replacement'],45000),
                 visit('2023-09-01',['Brake Fluid Replacement'],20000)]
        due=by_service(due_status(vehicle,[],TODAY,history))
        oil=due['Engine oil & filter']
        self.assertEqual(oil['status'],'overdue')
        self.assertTrue(oil['status_estimated'])
        self.assertTrue(oil['miles_remaining_estimated'])
        self.assertEqual(oil['status_label'],'Estimated overdue')
        self.assertIn('Approx. 0 mi',oil['detail'])
        self.assertIn('confirm the odometer',oil['detail'])
        # Time-only reminders remain independent of estimated mileage.
        brake=due['Brake fluid']
        self.assertEqual(brake['status'],'overdue')
        self.assertFalse(brake['status_estimated'])
        self.assertFalse(brake['miles_remaining_estimated'])
        self.assertEqual(brake['status_label'],'Overdue')

    def test_calendar_overdue_even_if_estimate(self):
        vehicle={**VEHICLE,'odometer':51000,'odometer_estimated':True}
        history=[visit('2025-10-01',['Engine Oil','Oil Filter Replacement'],50000)]
        oil=by_service(due_status(vehicle,[],TODAY,history))['Engine oil & filter']
        self.assertEqual(oil['status_label'],'Overdue')
        self.assertFalse(oil['status_estimated'])
        self.assertTrue(oil['miles_remaining_estimated'])
        self.assertIn('Approx. 9,000 mi remaining',oil['detail'])

    def test_current_and_due_soon_estimated(self):
        history=[visit('2026-10-01',['Engine Oil','Oil Filter Replacement'],45000)]
        for odo,label in ((50000,'Estimated current'),(54750,'Estimated due soon')):
            vehicle={**VEHICLE,'odometer':odo,'odometer_estimated':True}
            oil=by_service(due_status(vehicle,[],TODAY,history))['Engine oil & filter']
            self.assertEqual(oil['status_label'],label)
            self.assertTrue(oil['status_estimated'])
        # At the same mileage, a confirmed odometer uses the normal status.
        oil=by_service(due_status({**VEHICLE,'odometer':50000},[],TODAY,history))['Engine oil & filter']
        self.assertEqual(oil['status_label'],'Current')
        self.assertFalse(oil['miles_remaining_estimated'])
        self.assertNotIn('Approx.',oil['detail'])

    def test_profile_flag_defaults_and_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Store(tmp)
            self.assertIs(s.overview()['vehicle']['odometer_estimated'],False)
            self.assertIs(s.update_vehicle({'odometer':66880})['odometer_estimated'],False)
            v=s.update_vehicle({'odometer_estimated':True})
            self.assertEqual(v['odometer'],66880)
            self.assertIs(v['odometer_estimated'],True)
            self.assertIs(s.update_vehicle({'odometer':66880})['odometer_estimated'],True)
            self.assertIs(s.update_vehicle({'notes':'example'})['odometer_estimated'],True)
            for flag in ('true',1,None):
                with self.assertRaises(ValueError):s.update_vehicle({'odometer_estimated':flag})
            self.assertIs(s.update_vehicle({'odometer':66900})['odometer_estimated'],False)
            self.assertIs(s.update_vehicle({'odometer':67000,'odometer_estimated':True})['odometer_estimated'],True)
            self.assertIs(s.update_vehicle({'odometer':None})['odometer_estimated'],False)
            self.assertEqual(s.maintenance()['records'],[])


if __name__=='__main__':unittest.main()
