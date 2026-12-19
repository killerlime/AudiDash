import hashlib
import ipaddress
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collector import (
    Adb, PhoneConfig, SERVICE, RECORDS,
    Collector, CollectorError, Waiting, endpoint_from_mdns,
    transport_from_devices, valid_filename, upload_file, archive_ack_status,
)

NAME = "2026-12-17 16-47-30.brc"
SECOND = "2026-12-17 16-53-30.brc"
INSTANCE = "adb-EXAMPLE-TEST"
ALIAS = INSTANCE + "." + SERVICE
DEVICE_NAME = "Test phone"
DEVICE_MODEL = "Test model"
CONFIG = PhoneConfig(INSTANCE,ipaddress.IPv4Network("192.168.50.0/24"),DEVICE_NAME,DEVICE_MODEL)
ENDPOINT = "192.168.50.22:42351"


class FixtureAdb:
    def __init__(self):
        self.calls = []
        self.contents = {NAME: b"sample recording 1"}
        self.times = {NAME: 1000}
        self.reachable = True
        self.change_during_copy = False

    def verified_transport(self):
        self.calls.append("verify")
        if not self.reachable:
            raise Waiting("Known Wi-Fi device unavailable.")
        return "42"

    def list_names(self, transport):
        self.calls.append("list")
        return sorted(self.contents)

    def metadata(self, transport, name):
        self.calls.append("stat")
        return {"size": len(self.contents[name]), "mtime": self.times[name]}

    def pull(self, transport, name, destination):
        self.calls.append("pull")
        destination.write_bytes(self.contents[name])
        if self.change_during_copy:
            self.contents[name] += b"more"
            self.times[name] += 1


class TestGates(unittest.TestCase):
    def test_filename_whitelist(self):
        self.assertTrue(valid_filename(NAME))
        for name in ("../2026-12-17 16-47-30.brc", "123.brc", NAME + "\n",
                     NAME + ".bak", "2026-02-30 16-47-30.brc", "2026-12-17 26-47-30.brc",
                     "2026-12-17 16-47-30.BRC"):
            self.assertFalse(valid_filename(name), name)

    def test_mdns_exact_alias_and_lan(self):
        self.assertEqual(endpoint_from_mdns(f"{INSTANCE}\t{SERVICE}.\t{ENDPOINT}\n", CONFIG), ENDPOINT)
        self.assertEqual(endpoint_from_mdns(f"{ALIAS}\t{ENDPOINT}\n", CONFIG), ENDPOINT)
        for output in (
            f"{INSTANCE} {SERVICE} 192.168.1.5:42351",
            f"other-phone {SERVICE} {ENDPOINT}",
            f"{INSTANCE} _adb-tls-pairing._tcp {ENDPOINT}",
            f"{INSTANCE} {SERVICE} 192.168.50.255:42351",
            f"{INSTANCE} {SERVICE} 192.168.50.23:0",
            f"{INSTANCE} {SERVICE} [fd00::5]:42351",
            f"{INSTANCE} {SERVICE} {ENDPOINT}\n{INSTANCE} {SERVICE} 192.168.50.9:5555",
        ):
            with self.subTest(output=output), self.assertRaises(Waiting):
                endpoint_from_mdns(output, CONFIG)

    def test_active_transport_tcp_only(self):
        devices = f"anotherphone device usb:1-5 transport_id:9\n{ALIAS} device model:Test_model transport_id:42"
        self.assertEqual(transport_from_devices(devices, ENDPOINT, CONFIG), "42")
        self.assertEqual(transport_from_devices(f"{ENDPOINT} device transport_id:42", ENDPOINT, CONFIG), "42")
        for output in (
            f"{ALIAS} unauthorized transport_id:42",
            f"{ALIAS} offline transport_id:42",
            f"{ALIAS} device usb:2-1 transport_id:42",
            "anotherphone device transport_id:42",
            f"{ALIAS} device transport_id:42\n{ENDPOINT} device transport_id:43",
        ):
            with self.subTest(output=output), self.assertRaises(Waiting):
                transport_from_devices(output, ENDPOINT, CONFIG)

    def test_device_identity(self):
        adapter = Adb("fake-adb", CONFIG)
        with patch.object(adapter, "run", side_effect=[
            f"{INSTANCE} {SERVICE} {ENDPOINT}".encode(),
            f"{ALIAS} device transport_id:42".encode(),
            DEVICE_NAME.encode(), DEVICE_MODEL.encode(),
        ]):
            self.assertEqual(adapter.verified_transport(), "42")
        with patch.object(adapter, "run", side_effect=[
            f"{INSTANCE} {SERVICE} {ENDPOINT}".encode(),
            f"{ALIAS} device transport_id:42".encode(),
            b"Not the intended device", DEVICE_MODEL.encode(),
        ]):
            with self.assertRaises(Waiting):
                adapter.verified_transport()

    def test_read_only_filename_whitelist(self):
        adapter = Adb("fake-adb", CONFIG)
        with patch.object(adapter, "run", return_value=(
            f"{RECORDS}/{NAME}\x00{RECORDS}/../../{SECOND}\x00"
            f"other/{SECOND}\x00{RECORDS}/unrelated.brc\x00"
        ).encode()) as run:
            self.assertEqual(adapter.list_names("42"), [NAME])
            self.assertIn(RECORDS, run.call_args.args[-1])
        with patch.object(adapter, "run") as run:
            with self.assertRaises(CollectorError):
                adapter.pull("42", "../outside", Path("not-used"))
            run.assert_not_called()

    def test_archive_acknowledgement_requires_session_and_known_status(self):
        for status in ("duplicate", "completed", "pending_decode", "failed_decode"):
            self.assertEqual(archive_ack_status({"session_id": 1, "status": status}), status)
        for ack in (None, [], {}, {"status": "completed"},
                    {"session_id": True, "status": "completed"},
                    {"session_id": "1", "status": "completed"},
                    {"session_id": 0, "status": "completed"},
                    {"session_id": 1, "status": "ok"}):
            with self.subTest(ack=ack), self.assertRaises(CollectorError):
                archive_ack_status(ack)

    def test_upload_validates_http_json_archive_ack(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / NAME
            path.write_bytes(b"recording")
            for code, body, valid in (
                (200, {"session_id": 1, "status": "duplicate"}, True),
                (201, {"session_id": 2, "status": "completed"}, True),
                (201, {"session_id": 3, "status": "pending_decode"}, True),
                (201, {"session_id": 4, "status": "failed_decode"}, True),
                (200, {"session_id": 0, "status": "completed"}, False),
                (200, b"<html>OK</html>", False),
                (200, b"\xff", False),
                (200, b" " * 65537, False),
                (204, {"session_id": 1, "status": "duplicate"}, False),
                (500, {"session_id": 1, "status": "completed"}, False),
            ):
                with self.subTest(code=code, valid=valid), patch("collector.http.client.HTTPConnection") as connect:
                    conn = connect.return_value
                    response = conn.getresponse.return_value
                    response.status = code
                    response.read.return_value = body if isinstance(body, bytes) else json.dumps(body).encode()
                    if valid:
                        self.assertEqual(upload_file(path, NAME), body)
                    else:
                        with self.assertRaises(CollectorError):
                            upload_file(path, NAME)
                    connect.assert_called_once_with("127.0.0.1", 8765, timeout=60)
                    self.assertEqual(conn.request.call_args.args[0], "POST")
                    self.assertIn("source=wifi-adb", conn.request.call_args.args[1])
                    conn.close.assert_called_once()


class TestCollector(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        self.config = self.data / "collector.json"
        self.adb = FixtureAdb()
        self.uploads = []
        self.now = 100
        self.upload_failed = False
        self.upload_ack = {"status": "completed", "session_id": 1}
        self.upload_acks = {}
        self.collector = Collector(self.data, self.config, self.adb, self.upload, lambda: self.now)

    def opt_in(self, enabled=True, lan="192.168.50.0/24"):
        self.config.write_text(json.dumps({"enabled": enabled, "lan_cidr": lan, "mdns_instance":INSTANCE,"device_name":DEVICE_NAME,"device_model":DEVICE_MODEL}))

    def upload(self, p, name):
        if self.upload_failed:
            raise CollectorError("Simulated local failure")
        self.uploads.append((name, p.read_bytes()))
        return self.upload_acks.get(name, self.upload_ack)

    def tick(self, seconds=120):
        self.now += seconds
        return self.collector.poll()

    def status(self):
        return json.loads((self.data / "sync_status.json").read_text())

    def test_default_disabled(self):
        self.assertEqual(self.collector.poll(), "disabled")
        self.assertEqual(self.adb.calls, [])
        self.opt_in(True, "100.64.0.0/24")
        self.assertEqual(self.collector.poll(), "disabled")
        self.assertEqual(self.adb.calls, [])
        self.assertEqual(self.status()["status"], "disabled")

    def test_two_polls_minimum_and_dedup(self):
        self.opt_in()
        self.assertEqual(self.collector.poll(), "ok")
        self.assertEqual(self.adb.calls.count("pull"), 0)
        self.assertEqual(self.tick(1), "ok")
        self.assertEqual(self.adb.calls.count("pull"), 0)
        self.assertEqual(self.tick(), "ok")
        self.assertEqual(self.uploads, [(NAME, b"sample recording 1")])
        self.assertEqual(self.status()["pending_count"], 0)
        self.assertEqual(self.tick(), "ok")
        self.assertEqual(self.adb.calls.count("pull"), 1)
        self.adb.contents[SECOND] = self.adb.contents[NAME]
        self.adb.times[SECOND] = 1001
        self.tick()
        self.tick()
        self.assertEqual(len(self.uploads), 1)
        self.assertEqual(self.adb.calls.count("pull"), 2)

    def test_change_during_copy_and_after(self):
        self.opt_in()
        self.collector.poll()
        self.adb.change_during_copy = True
        self.tick()
        self.assertEqual(self.uploads, [])
        self.adb.change_during_copy = False
        self.tick()
        self.assertEqual(self.uploads, [])
        self.tick()
        self.assertEqual(len(self.uploads), 1)
        self.assertTrue(self.uploads[0][1].endswith(b"more"))

    def test_interrupted_upload_retried_locally_without_phone(self):
        self.opt_in()
        self.collector.poll()
        self.upload_failed = True
        self.assertEqual(self.tick(), "error")
        self.assertEqual(len(self.collector.pending()), 1)
        self.assertEqual(self.status()["pending_count"], 1)
        self.adb.reachable = False
        self.upload_failed = False
        # State persists across restarts.
        self.collector = Collector(self.data, self.config, self.adb, self.upload, lambda: self.now)
        self.assertEqual(self.tick(), "waiting")
        self.assertEqual(self.uploads, [(NAME, b"sample recording 1")])
        self.assertEqual(len(self.collector.pending()), 0)
        self.assertEqual(self.status()["imported_count"], 1)

    def test_disconnect_requires_two_fresh_observations(self):
        self.opt_in()
        self.collector.poll()
        self.adb.reachable = False
        self.tick()
        self.adb.reachable = True
        self.tick()
        self.assertEqual(self.uploads, [])
        self.tick()
        self.assertEqual(len(self.uploads), 1)

    def test_archive_ack_counts_distinguish_duplicates_and_raw_saved(self):
        third = "2026-12-17 17-19-14.brc"
        fourth = "2026-12-17 18-00-00.brc"
        self.adb.contents.update({SECOND: b"second", third: b"third", fourth: b"fourth"})
        self.adb.times.update({SECOND: 1001, third: 1002, fourth: 1003})
        self.upload_acks = {
            NAME: {"status": "duplicate", "session_id": 1},
            SECOND: {"status": "completed", "session_id": 2},
            third: {"status": "pending_decode", "session_id": 3},
            fourth: {"status": "failed_decode", "session_id": 4},
        }
        self.opt_in()
        self.collector.poll()
        self.assertEqual(self.tick(), "ok")
        status = self.status()
        for key in ("imported_count", "duplicate_count", "saved_pending_count", "saved_failed_count"):
            self.assertEqual(status[key], 1)
        self.assertEqual(status["archived_count"], 3)
        self.assertEqual(status["pending_count"], 0)
        self.assertIn("1 already archived (duplicate)", status["message"])
        self.assertIn("1 saved awaiting decode", status["message"])
        self.assertIn("1 saved but decoding failed", status["message"])
        self.tick()
        self.assertEqual(self.status()["duplicate_count"], 0)
        self.assertEqual(self.status()["archived_count"], 0)

    def test_unacknowledged_upload_preserved_and_retried(self):
        self.opt_in()
        self.collector.poll()
        self.upload_ack = {"status": "completed", "session_id": 0}
        self.assertEqual(self.tick(), "error")
        self.assertEqual(len(self.collector.pending()), 1)
        self.assertEqual(self.status()["archived_count"], 0)
        self.assertEqual(self.status()["pending_count"], 1)
        self.assertEqual(self.collector.state["uploaded"], {})
        self.upload_ack = {"status": "duplicate", "session_id": 1}
        self.assertEqual(self.tick(), "ok")
        self.assertEqual(len(self.collector.pending()), 0)
        self.assertEqual(self.status()["duplicate_count"], 1)
        self.assertEqual(self.status()["imported_count"], 0)
        self.assertNotIn("new recording(s) imported", self.status()["message"])

    def test_revoking_consent(self):
        self.opt_in()
        self.collector.poll()
        self.upload_failed = True
        self.tick()
        self.assertEqual(len(self.collector.pending()), 1)
        self.opt_in(False)
        before = len(self.adb.calls)
        self.assertEqual(self.tick(), "disabled")
        self.assertEqual(len(self.adb.calls), before)
        self.assertEqual(self.uploads, [])
        self.assertEqual(len(self.collector.pending()), 1)


if __name__ == "__main__":
    unittest.main()
