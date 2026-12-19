"""Synthetic-only fixtures for BRC v2 decoder; no real vehicle data."""
import math
from datetime import datetime
from pathlib import Path
import struct
import tempfile
import unittest

from brc_parser import BrcError, parse_brc, DEF, VALUE, GPS, DTC, MAGIC


def text(value):
    data = value.encode("utf8")
    length = len(data)
    prefix = bytearray()
    while length >= 128:
        prefix.append((length & 127) | 128)
        length >>= 7
    prefix.append(length)
    return bytes(prefix) + data


def header(version=2):
    elapsed = datetime(2026, 12, 17, 15, 30) - datetime(1, 1, 1)
    ticks = (elapsed.days * 86400 + elapsed.seconds) * 10000000
    return (text(MAGIC) + struct.pack("<i", version) + text("SYNTHETIC_VIN") +
            text("Test vehicle") + text("Test profile") + text("Test adapter") +
            struct.pack("<q", ticks))


def definition(sid, label, short="", code=0):
    return DEF + struct.pack("<I", sid) + text(label) + text(short) + struct.pack("<i", code)


def point(sid, t, value):
    return VALUE + struct.pack("<dId", t, sid, value)


class BrcParserTests(unittest.TestCase):
    def parse(self, data, **kwargs):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "fixture.brc"
            source.write_bytes(data)
            return parse_brc(source, **kwargs)

    def test_known_layout_and_private_records(self):
        data = (header() + definition(12, "Engine speed (rpm)", "RPM", 7)
                + point(12, 1.125, 2240.25)
                + GPS + struct.pack("<ddd", 1.5, 12.34, 56.78)
                + DTC + struct.pack("<q", 0) + text('{"sensitive":"synthetic"}')
                + definition(816, "GPS altitude")
                + point(816, 1.75, 123)
                + point(12, 2.0, math.nan)
                + point(12, 2.5, 2400))
        parsed = self.parse(data)
        self.assertEqual(parsed["header"]["started_at"], "2026-12-17T15:30:00")
        self.assertEqual(parsed["header"]["source"], "car_scanner_brc")
        self.assertNotIn("vin", parsed["header"])
        self.assertNotIn(816, parsed["sensors"])
        self.assertEqual(parsed["sensors"][12]["format_code"], 7)
        self.assertEqual(parsed["sensors"][12]["unit"], "rpm")
        self.assertEqual(len(parsed["readings"]), 2)
        self.assertEqual(parsed["readings"][0], {
            "sensor_id": 12, "elapsed": 1.125,
            "timestamp": "2026-12-17T15:30:01.125000",
            "label": "Engine speed (rpm)", "unit": "rpm", "value": 2240.25,
        })
        self.assertIn("non-finite", " ".join(parsed["warnings"]))
        self.assertNotIn("SYNTHETIC_VIN", repr(parsed))

    def test_multibyte_string_length_and_late_definition(self):
        label = "a" * 300 + "é"
        data = header() + point(14280064, 10, 567.8) + definition(14280064, label, "", 99)
        result = self.parse(data)
        self.assertEqual(result["readings"][0]["label"], label)
        self.assertIsNone(result["readings"][0]["unit"])

    def test_unrecognized_tag_and_truncation_rejected(self):
        for bad in (b"ABCD", VALUE + b"\x00", DEF + struct.pack("<I", 1) + b"\x80",
                    b"\x00\x00", GPS + b"\x01"):
            with self.subTest(bad=bad), self.assertRaises(BrcError):
                self.parse(header() + bad)

    def test_unsupported_version_and_conflicting_def_rejected(self):
        with self.assertRaises(BrcError):
            self.parse(header(3))
        with self.assertRaises(BrcError):
            self.parse(header() + definition(12, "One") + definition(12, "Two"))

    def test_invalid_magic_limits_and_undefined_sensor(self):
        with self.assertRaises(BrcError):
            self.parse(text("WRONG"))
        with self.assertRaises(BrcError):
            self.parse(header(), max_file_bytes=2)
        with self.assertRaises(BrcError):
            self.parse(header() + point(3, 1, 10), max_readings=0)
        record = self.parse(header() + point(3, 1, 10))
        self.assertEqual(record["readings"][0]["label"], "Sensor 3")
        self.assertIn("no definition", record["warnings"][0])

    def test_nan_time_rejected(self):
        with self.assertRaises(BrcError):
            self.parse(header() + point(3, math.nan, 10))


if __name__ == "__main__":
    unittest.main()
