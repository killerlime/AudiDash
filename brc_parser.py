"""Read Car Scanner's undocumented BRC v2 recordings.

Format independently documented by:
  https://github.com/rorph/BRC
  https://github.com/zatakon/car_scanner_brc_parser/blob/main/brc_parser.py

This decoder implements that published byte layout, independently, with stricter
validation for unattended imports. Neither source is official Car Scanner
documentation. The format is not yet validated with this particular SQ5/phone.
No byte-skipping/resynchronization is attempted: an incomplete, malformed or
unknown record is an error, so the caller can retry or quarantine the original.
No VIN, GPS samples or DTC JSON payloads are included in the returned metadata.
The input is never modified, but the original BRC itself can contain those data.

Only explicit unit suffixes in sensor labels are trusted; a numeric format
code is retained rather than guessing a mapping. Times in the BRC are a
local wall-clock datetime (no offset) plus elapsed seconds, not necessarily UTC.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import math
import os
import re
import struct
from typing import BinaryIO


class BrcError(ValueError):
    """Invalid, unsupported or incomplete BRC recording."""


MAGIC = "CARSCANNERRECORD"
VERSION = 2
DEF = b"\x90\x61\xd5\x00"
VALUE = b"\x50\x43\x27\x01"
GPS = b"\x5c\xfb\x76\x1f"
DTC = b"\x28\x32\xe1\x16"
MAX_FILE_BYTES = 128 * 1024 * 1024
MAX_READINGS = 1_000_000
MAX_STRING_BYTES = 8 * 1024 * 1024
DATE_EPOCH = datetime(1, 1, 1)


class _Reader:
    """Bounds-checked binary primitives (including .NET UTF-8 strings)."""
    def __init__(self, stream: BinaryIO, size: int):
        self.stream = stream
        self.size = size

    def tell(self) -> int:
        return self.stream.tell()

    def read(self, n: int) -> bytes:
        start = self.tell()
        if not 0 <= n <= self.size - start:
            raise BrcError(f"Truncated record/string at byte {start}")
        data = self.stream.read(n)
        if len(data) != n:
            raise BrcError(f"Recording changed or truncated at byte {start}")
        return data

    def unpack(self, fmt: str):
        return struct.unpack(fmt, self.read(struct.calcsize(fmt)))

    def length(self) -> int:
        # BinaryReader.Read7BitEncodedInt: up to five bytes, signed int32 size.
        size = 0
        start = self.tell()
        for shift in range(0, 35, 7):
            octet = self.read(1)[0]
            if shift == 28 and octet > 7:
                raise BrcError(f"Invalid string length prefix at byte {start}")
            size |= (octet & 127) << shift
            if octet < 128:
                if size > MAX_STRING_BYTES:
                    raise BrcError(f"Oversized string length at byte {start}")
                return size
        raise BrcError(f"Invalid string length prefix at byte {start}")

    def string(self) -> str:
        n = self.length()
        start = self.tell()
        try:
            return self.read(n).decode("utf-8", "strict")
        except UnicodeDecodeError as error:
            raise BrcError(f"Invalid UTF-8 string at byte {start}") from error

    def skip_string(self) -> None:
        self.read(self.length())


def _date(ticks: int) -> datetime:
    if ticks < 0:
        raise BrcError("Negative .NET session timestamp")
    try:
        return DATE_EPOCH + timedelta(microseconds=ticks // 10)
    except OverflowError as error:
        raise BrcError("Invalid .NET session timestamp") from error


def _elapsed(value: float, offset: int) -> float:
    if not math.isfinite(value):
        raise BrcError(f"Non-finite sample time at byte {offset}")
    # No rounding or assumption about app-relative offset.
    return value


# Explicit, unambiguous suffixes only. Unknown categories remain None.
_UNIT_SUFFIXES = {
    "psi", "kpa", "hpa", "mpa", "pa", "bar", "mbar", "rpm", "°c", "°f",
    "℃", "℉", "%", "v", "mv", "a", "ma", "s", "ms", "km/h", "mph",
    "m/s", "g/s", "kg/h", "l/h", "l/100 km", "l/100km", "mpg", "nm",
    "n·m", "lb-ft", "ft-lb", "°", "deg", "kw", "hp", "lambda",
}
_SUFFIX = re.compile(r"\s*[\[(]([^()\[\]]+)[\])]\s*$")


def _unit(label: str, short_name: str) -> str | None:
    for name in (label, short_name):
        found = _SUFFIX.search(name)
        if found and found.group(1).casefold().strip() in _UNIT_SUFFIXES:
            return found.group(1).strip()
    return None


def _is_gps(sensor: dict) -> bool:
    # Some GPS-derived readings are represented as ordinary VALUE records.
    # Keep them out of the returned dataset as well as dedicated GPS tags.
    label = f"{sensor['label']} {sensor['short_name']}".casefold()
    return bool(re.search(r"\b(gps|latitude|longitude|coordinates?|location)\b", label))


def parse_brc(path, *, max_file_bytes: int = MAX_FILE_BYTES,
              max_readings: int = MAX_READINGS) -> dict:
    """Parse a complete BRC v2 file; raises BrcError for invalid input.

    Returns {"header": {...}, "sensors": {id: definition}, "readings": [...],
    "warnings": [...]} suitable for a transactional import. Header timestamps
    and each timestamp are naive ISO strings; elapsed seconds are unaffected.
    Missing/nonfinite numeric readings are omitted (and counted in warnings).
    Per-sensor unit code is preserved; explicit display units may be absent.

    Size and sample caps protect unattended ingestion from exhausting memory.
    Callers that need larger files can opt into larger bounds. The file is
    never changed. A caller should archive the original only in a private
    directory, since it can itself include VIN/GPS even though neither is
    retained by this parser.
    """
    sensors: dict[int, dict] = {}
    readings: list[dict] = []
    warnings: list[str] = []
    skipped_gps = skipped_dtc = skipped_nonfinite = 0
    with open(path, "rb") as stream:
        stat_before = os.fstat(stream.fileno())
        size = stat_before.st_size
        if not 0 < size <= max_file_bytes:
            raise BrcError(f"BRC file size {size} outside supported range")
        reader = _Reader(stream, size)
        if reader.string() != MAGIC:
            raise BrcError("Not a Car Scanner recording")
        (version,) = reader.unpack("<i")
        if version != VERSION:
            raise BrcError(f"Unsupported BRC format version {version}; supported: {VERSION}")
        reader.skip_string()  # VIN — discard rather than include or log.
        car_name = reader.string()
        profile = reader.string()
        adapter = reader.string()
        (ticks,) = reader.unpack("<q")
        started = _date(ticks)
        header = {
            "version": version,
            "started_at": started.isoformat(),
            "car_name": car_name,
            "profile": profile,
            "adapter": adapter,
            "source": "car_scanner_brc",
            "time_basis": "local_wall_clock_no_offset",
        }

        while reader.tell() < size:
            offset = reader.tell()
            marker = reader.read(4)
            if marker == DEF:
                (sensor_id,) = reader.unpack("<I")
                name = reader.string()
                short_name = reader.string()
                (format_code,) = reader.unpack("<i")
                definition = {
                    "label": name or short_name or f"Sensor {sensor_id}",
                    "short_name": short_name,
                    "unit": _unit(name, short_name),
                    "format_code": format_code,
                }
                if sensor_id in sensors and sensors[sensor_id] != definition:
                    raise BrcError(f"Conflicting sensor definition {sensor_id} at byte {offset}")
                sensors[sensor_id] = definition
            elif marker == VALUE:
                elapsed, sensor_id, value = reader.unpack("<dId")
                elapsed = _elapsed(elapsed, offset)
                if not math.isfinite(value):
                    skipped_nonfinite += 1
                    continue
                if sensor_id in sensors and _is_gps(sensors[sensor_id]):
                    skipped_gps += 1
                    continue
                if len(readings) >= max_readings:
                    raise BrcError("BRC reading count exceeds configured limit")
                try:
                    timestamp = (started + timedelta(seconds=elapsed)).isoformat()
                except (OverflowError, ValueError) as error:
                    raise BrcError(f"Sample timestamp out of range at byte {offset}") from error
                readings.append({
                    "sensor_id": sensor_id,
                    "elapsed": elapsed,
                    "timestamp": timestamp,
                    "value": value,
                })
            elif marker == GPS:
                # Deliberately skip all GPS payload bytes; not decoded or kept.
                reader.read(24)
                skipped_gps += 1
            elif marker == DTC:
                # Deliberately skip raw trouble-code JSON and timestamp.
                # Its contents may include personally identifying metadata.
                reader.read(8)
                reader.skip_string()
                skipped_dtc += 1
            else:
                raise BrcError(f"Unsupported record tag {marker.hex()} at byte {offset}; "
                               "no partial import performed")
        final_stat = os.fstat(stream.fileno())
        if (final_stat.st_size, final_stat.st_mtime_ns) != (
            stat_before.st_size, stat_before.st_mtime_ns
        ):
            raise BrcError("Recording was modified during parsing; retry once finalized")

    # Resolve definitions that followed a value record. Drop GPS-type sensor
    # definitions, not merely the dedicated coordinates record.
    gps_ids = {sid for sid, sensor in sensors.items() if _is_gps(sensor)}
    if gps_ids:
        for sid in gps_ids:
            del sensors[sid]
        original_length = len(readings)
        readings[:] = [row for row in readings if row["sensor_id"] not in gps_ids]
        skipped_gps += original_length - len(readings)
    undefined_ids = set()
    for reading in readings:
        sid = reading["sensor_id"]
        definition = sensors.get(sid)
        if definition is None:
            undefined_ids.add(sid)
            # Keep the raw ID; never guess a sensor label or unit.
            definition = sensors[sid] = {
                "label": f"Sensor {sid}",
                "short_name": "",
                "unit": None,
                "format_code": None,
            }
        reading["label"] = definition["label"]
        reading["unit"] = definition["unit"]
    if skipped_nonfinite:
        warnings.append(f"Omitted {skipped_nonfinite} non-finite sensor sample(s)")
    if skipped_gps:
        warnings.append(f"Omitted {skipped_gps} location/GPS record(s) for privacy")
    if skipped_dtc:
        warnings.append(f"Omitted {skipped_dtc} raw DTC event(s)")
    if undefined_ids:
        warnings.append(f"{len(undefined_ids)} sensor ID(s) had no definition; raw IDs kept")
    if any(sensor["unit"] is None for sensor in sensors.values()):
        warnings.append("Units for some BRC sensor definitions are unknown; raw units/codes "
                        "must be verified against corresponding CSV or app metadata")
    return {"header": header, "sensors": sensors, "readings": readings,
            "warnings": warnings}
