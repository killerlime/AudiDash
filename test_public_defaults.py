"""Public defaults never import owner information or enable private integrations."""
import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from server import Store
from collector import load_phone_config,Adb,Waiting
from maintenance_ocr import run_ocr

class PublicDefaults(unittest.TestCase):
    def test_clean_profile(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(d);o=s.overview(include_findings=False)
            self.assertEqual(o['vehicle']['tune'],'')
            self.assertIsNone(o['vehicle']['odometer'])
            self.assertFalse(o['vehicle']['odometer_auto_enabled'])
            self.assertEqual(o['stats']['samples'],0)
            self.assertEqual(o['maintenance'],[])
            self.assertEqual(s.about()['status'],'unavailable')
    def test_collector_disabled_and_needs_exact_config(self):
        with tempfile.TemporaryDirectory() as d:
            cfg=Path(d)/'collector.json'
            self.assertIsNone(load_phone_config(cfg))
            cfg.write_text(json.dumps({'enabled':True,'lan_cidr':'192.168.50.0/24'}))
            self.assertIsNone(load_phone_config(cfg))
            with patch.object(Adb,'run',side_effect=AssertionError('must not probe phone')):
                with self.assertRaises(Waiting):Adb('adb',cfg).verified_transport()
            cfg.write_text(json.dumps({'enabled':True,'lan_cidr':'192.168.50.0/24','mdns_instance':'adb-TEST-ONLY','device_name':'Test phone','device_model':'Test model'}))
            self.assertIsNotNone(load_phone_config(cfg))
            cfg.write_text(json.dumps({'enabled':True,'lan_cidr':'100.64.0.0/24','mdns_instance':'adb-TEST-ONLY','device_name':'Test phone','device_model':'Test model'}))
            self.assertIsNone(load_phone_config(cfg))
