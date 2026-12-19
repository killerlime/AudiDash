#!/usr/bin/env python3
"""Opt-in, LAN-only, read-only Wi-Fi ADB collection of Car Scanner recordings."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import http.client
import ipaddress
import json
import os
import re
import shlex
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

SERVICE = "_adb-tls-connect._tcp"
RFC1918 = tuple(ipaddress.IPv4Network(x) for x in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"))
RECORDS = "/sdcard/Android/data/com.ovz.carscanner/files/records"
MAX_SIZE = 64 * 1024 * 1024
MIN_STABLE_SECONDS = 5
FILENAME_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}-[0-9]{2}-[0-9]{2}\.brc\Z", re.ASCII)
SPOOL_RE = re.compile(r"([a-f0-9]{64})__(.+)\Z", re.ASCII)


class Waiting(Exception):
    """Expected condition in which collection must wait."""


class CollectorError(Exception):
    """Failure with a sanitized, user-visible message."""


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def valid_filename(name):
    if not isinstance(name, str) or FILENAME_RE.fullmatch(name) is None:
        return False
    try:
        dt.datetime.strptime(name, "%Y-%m-%d %H-%M-%S.brc")
    except ValueError:
        return False
    return True


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + "-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, separators=(",", ":"), ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path, default):
    try:
        with path.open("r", encoding="utf-8") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else default
    except (OSError, ValueError):
        return default


@dataclass(frozen=True)
class PhoneConfig:
    instance: str
    network: ipaddress.IPv4Network
    device_name: str
    device_model: str

    @property
    def alias(self):
        return self.instance + "." + SERVICE

def load_phone_config(config):
    """Require explicit consent and a LAN-specific, exact device identity."""
    if isinstance(config, PhoneConfig):
        return config
    if config is None:
        return None
    try:
        v = read_json(Path(config), {})
        if v.get("enabled") is not True:
            return None
        network = ipaddress.IPv4Network(v.get("lan_cidr", ""), strict=True)
        if not any(network.subnet_of(block) for block in RFC1918) or network.prefixlen < 16 or network.prefixlen > 30:
            return None
        instance, name, model = (v.get(k) for k in ("mdns_instance","device_name","device_model"))
        if (not isinstance(instance,str) or not re.fullmatch(r"adb-[A-Za-z0-9-]{3,100}",instance)
            or any(not isinstance(x,str) or not x.strip() or len(x)>128 or any(ord(c)<32 for c in x) for x in (name,model))):
            return None
        return PhoneConfig(instance, network, name, model)
    except (ValueError, TypeError, OSError):
        return None

def opted_in(config):
    return load_phone_config(config) is not None

def endpoint_from_mdns(output, config):
    """Accept exactly the known TLS service on the configured IPv4 LAN."""
    found = set()
    for line in output.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0].rstrip(".") == config.instance and parts[1].rstrip(".") == SERVICE:
            found.add(parts[2])
        elif len(parts) == 2 and parts[0].rstrip(".") == config.alias:
            found.add(parts[1])
    if len(found) != 1:
        raise Waiting("Known Wi-Fi ADB service is absent or ambiguous.")
    endpoint = found.pop()
    try:
        host, port = endpoint.rsplit(":", 1)
        ip = ipaddress.IPv4Address(host)
        if ip not in config.network or ip in (config.network.network_address, config.network.broadcast_address):
            raise ValueError
        if not (port.isascii() and port.isdecimal() and 1 <= int(port) <= 65535):
            raise ValueError
    except (ValueError, TypeError):
        raise Waiting("Phone Wi-Fi ADB service is outside the configured LAN.")
    return endpoint


def transport_from_devices(output, endpoint, config):
    """Select only the already-authenticated mDNS/TCP transport; never USB."""
    matches = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[0].rstrip(".") not in (config.alias, endpoint):
            continue
        if parts[1] != "device" or any(x.startswith("usb:") for x in parts[2:]):
            continue
        tids = [x[13:] for x in parts[2:] if x.startswith("transport_id:")]
        if len(tids) == 1 and tids[0].isascii() and tids[0].isdigit():
            matches.append(tids[0])
    if len(matches) != 1:
        raise Waiting("Known Wi-Fi ADB transport is disconnected, unauthorized, or ambiguous.")
    return matches[0]


def local_adb_server_ready():
    # Do not start or remotely expose an ADB server.
    try:
        with socket.create_connection(("127.0.0.1", 5037), timeout=2):
            return True
    except OSError:
        return False


class Adb:
    def __init__(self, path, config=None):
        self.path = str(path)
        self.config = config

    def run(self, *args, timeout=15):
        env = os.environ.copy()
        for key in ("ADB_SERVER_SOCKET", "ADB_SERVER_PORT", "ANDROID_ADB_SERVER_PORT",
                    "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_SERIAL"):
            env.pop(key, None)
        # If a server exits between the socket check and invocation, do not
        # request automatic connection of any newly discovered device.
        env["ADB_MDNS_AUTO_CONNECT"] = "0"
        if not local_adb_server_ready():
            raise Waiting("No local ADB server is running.")
        try:
            result = subprocess.run(
                [self.path, "-H", "127.0.0.1", "-P", "5037", *args],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                check=False, env=env,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CollectorError("Local ADB command failed or timed out.") from exc
        if result.returncode != 0:
            # ADB output can contain identifiers. Keep it out of status/logs.
            raise CollectorError("ADB command did not complete successfully.")
        return result.stdout

    def verified_transport(self):
        config = load_phone_config(self.config)
        if config is None:raise Waiting("Phone collection has not been configured and explicitly enabled.")
        mdns = self.run("mdns", "services").decode("utf-8", "replace")
        endpoint = endpoint_from_mdns(mdns, config)
        devices = self.run("devices", "-l").decode("utf-8", "replace")
        transport = transport_from_devices(devices, endpoint, config)
        name = self.run("-t", transport, "shell", "settings get global device_name").decode("utf-8", "replace").strip()
        model = self.run("-t", transport, "shell", "getprop ro.product.model").decode("utf-8", "replace").strip()
        if name != config.device_name or model != config.device_model:
            raise Waiting("The selected Wi-Fi device did not match the configured phone.")
        return transport

    def list_names(self, transport):
        command = "find " + shlex.quote(RECORDS) + " -maxdepth 1 -type f -name '*.brc' -print0"
        raw = self.run("-t", transport, "shell", command)
        names = set()
        prefix = RECORDS + "/"
        for entry in raw.split(b"\x00"):
            try:
                path = entry.decode("utf-8", "strict")
            except UnicodeDecodeError:
                continue
            if path.startswith(prefix):
                name = path[len(prefix):]
                if valid_filename(name):
                    names.add(name)
        return sorted(names)

    def metadata(self, transport, name):
        if not valid_filename(name):
            raise CollectorError("Rejected an invalid recording filename.")
        p = shlex.quote(RECORDS + "/" + name)
        command = "test -f " + p + " && test ! -L " + p + " && stat -c '%s %Y' " + p
        raw = self.run("-t", transport, "shell", command)
        fields = raw.decode("ascii", "replace").strip().split()
        if len(fields) != 2 or not all(x.isascii() and x.isdigit() for x in fields):
            raise CollectorError("Recording metadata could not be read safely.")
        size, mtime = map(int, fields)
        return {"size": size, "mtime": mtime}

    def pull(self, transport, name, destination):
        if not valid_filename(name):
            raise CollectorError("Rejected an invalid recording filename.")
        self.run("-t", transport, "pull", RECORDS + "/" + name, str(destination), timeout=90)


def sha_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def archive_ack_status(ack):
    """A successful transport alone is not proof that Garage archived a file."""
    if not isinstance(ack, dict):
        raise CollectorError("The local garage backend did not acknowledge the archive.")
    session_id = ack.get("session_id")
    status = ack.get("status")
    if type(session_id) is not int or session_id <= 0 or status not in (
        "duplicate", "completed", "pending_decode", "failed_decode"
    ):
        raise CollectorError("The local garage backend did not acknowledge the archive.")
    return status


def upload_file(path, name):
    if not valid_filename(name):
        raise CollectorError("Rejected an invalid recording filename.")
    # Use http.client to avoid environment proxies or HTTP redirects.
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=60)
    try:
        query = urlencode({"name": name, "source": "wifi-adb"})
        length = path.stat().st_size
        if length < 1 or length > MAX_SIZE:
            raise CollectorError("Recording exceeds the allowed size.")
        with path.open("rb") as f:
            conn.request("POST", "/api/import?" + query, body=f, headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": str(length),
            })
            response = conn.getresponse()
            if response.status not in (200, 201):
                raise CollectorError("The local garage backend did not accept the recording.")
            body = response.read(65537)
            if len(body) > 65536:
                raise CollectorError("The local garage backend returned an invalid acknowledgement.")
            try:
                ack = json.loads(body)
            except (ValueError, UnicodeError) as exc:
                raise CollectorError("The local garage backend returned an invalid acknowledgement.") from exc
            archive_ack_status(ack)
            return ack
    except (OSError, http.client.HTTPException) as exc:
        raise CollectorError("The local garage backend was unavailable.") from exc
    finally:
        conn.close()


def same_metadata(first, second):
    return isinstance(first, dict) and isinstance(second, dict) and (
        first.get("size"), first.get("mtime")
    ) == (second.get("size"), second.get("mtime"))


class Collector:
    def __init__(self, data_dir, config, adb, uploader=upload_file, clock=time.time):
        self.data = Path(data_dir)
        self.config = Path(config)
        self.adb = adb
        self.uploader = uploader
        self.clock = clock
        self.state_file = self.data / "collector_state.json"
        self.status_file = self.data / "sync_status.json"
        self.spool = self.data / "collector_spool"
        self.data.mkdir(parents=True, exist_ok=True)
        self.state = read_json(self.state_file, {})
        for k in ("seen", "copied", "uploaded"):
            if not isinstance(self.state.get(k), dict):
                self.state[k] = {}
        self.reset_counts()

    def reset_counts(self):
        self.imported_count = 0
        self.duplicate_count = 0
        self.saved_pending_count = 0
        self.saved_failed_count = 0

    def result_message(self):
        results = []
        if self.imported_count:
            results.append(f"{self.imported_count} new recording(s) imported")
        if self.duplicate_count:
            results.append(f"{self.duplicate_count} already archived (duplicate)")
        if self.saved_pending_count:
            results.append(f"{self.saved_pending_count} saved awaiting decode")
        if self.saved_failed_count:
            results.append(f"{self.saved_failed_count} saved but decoding failed")
        return "; ".join(results) + "." if results else "No new recordings."

    def enabled(self):
        return opted_in(self.config)

    def save(self):
        atomic_json(self.state_file, self.state)

    def pending(self):
        if not self.spool.exists():
            return []
        results = []
        for p in sorted(self.spool.iterdir()):
            match = SPOOL_RE.fullmatch(p.name)
            if match and valid_filename(match[2]) and p.is_file() and not p.is_symlink():
                results.append((p, match[1], match[2]))
        return results

    def status(self, status, message, **extra):
        atomic_json(self.status_file, {
            "status": status,
            "last_sync": self.state.get("last_sync"),
            "message": message,
            "observed_count": len(self.state["seen"]),
            "imported_count": self.imported_count,
            "duplicate_count": self.duplicate_count,
            "saved_pending_count": self.saved_pending_count,
            "saved_failed_count": self.saved_failed_count,
            "archived_count": self.imported_count + self.saved_pending_count + self.saved_failed_count,
            "pending_count": len(self.pending()),
            **extra,
        })

    def flush(self):
        failed = False
        for p, digest, name in self.pending():
            if not self.enabled():
                raise Waiting("Automatic collection is disabled.")
            try:
                if digest not in self.state["uploaded"]:
                    if not 0 < p.stat().st_size <= MAX_SIZE or sha_file(p) != digest:
                        failed = True
                        continue
                    ack_status = archive_ack_status(self.uploader(p, name))
                    self.state["uploaded"][digest] = True
                    if ack_status == "completed":
                        self.imported_count += 1
                    elif ack_status == "duplicate":
                        self.duplicate_count += 1
                    elif ack_status == "pending_decode":
                        self.saved_pending_count += 1
                    else:
                        self.saved_failed_count += 1
                    self.save()
                p.unlink()
            except (CollectorError, OSError):
                failed = True
        return failed

    def copy_one(self, transport, name, expected):
        # Re-check opt-in and the known Wi-Fi TLS endpoint immediately before
        # copying. If ADB transport changes, wait for a future poll.
        if not self.enabled():
            raise Waiting("Automatic collection is disabled.")
        if self.adb.verified_transport() != transport:
            raise Waiting("Wi-Fi ADB transport changed during collection.")
        if not same_metadata(self.adb.metadata(transport, name), expected):
            return None
        self.spool.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".pull-", suffix=".part", dir=self.spool)
        os.close(fd)
        p = Path(tmp)
        try:
            self.adb.pull(transport, name, p)
            if self.adb.verified_transport() != transport:
                raise Waiting("Wi-Fi ADB transport changed during collection.")
            after = self.adb.metadata(transport, name)
            if not same_metadata(after, expected) or p.stat().st_size != expected["size"]:
                return None
            digest = sha_file(p)
            if digest not in self.state["uploaded"]:
                final = self.spool / (digest + "__" + name)
                if not final.exists():
                    os.replace(p, final)
                else:
                    # A stalled upload for this immutable hash is already queued.
                    if sha_file(final) != digest:
                        raise CollectorError("Local recording spool failed its integrity check.")
            return digest
        finally:
            p.unlink(missing_ok=True)

    def poll(self):
        self.reset_counts()
        if not self.enabled():
            self.state["seen"] = {}
            self.save()
            self.status("disabled", "Automatic Wi-Fi sync is disabled until explicitly enabled.")
            return "disabled"
        self.status("syncing", "Checking the existing, authenticated Wi-Fi ADB connection.")
        try:
            # Independently retry any already copied local recordings; these
            # are local bytes, and never require a phone connection.
            self.flush()
            transport = self.adb.verified_transport()
            old_seen = self.state["seen"]
            new_seen = {}
            now = self.clock()
            for name in self.adb.list_names(transport):
                if not self.enabled():
                    raise Waiting("Automatic collection is disabled.")
                metadata = self.adb.metadata(transport, name)
                if not 0 < metadata["size"] <= MAX_SIZE:
                    continue
                prior = old_seen.get(name)
                current = {**metadata, "first_seen": now}
                elapsed = 0
                if same_metadata(prior, current):
                    prior_time = prior.get("first_seen", now)
                    if isinstance(prior_time, (int, float)) and prior_time <= now:
                        elapsed = now - prior_time
                        current["first_seen"] = prior_time
                new_seen[name] = current
                if elapsed < MIN_STABLE_SECONDS:
                    continue
                copied = self.state["copied"].get(name)
                if same_metadata(copied, current):
                    digest = copied.get("sha256", "")
                    if re.fullmatch(r"[a-f0-9]{64}", str(digest)) and (
                        digest in self.state["uploaded"] or
                        (self.spool / (digest + "__" + name)).exists()
                    ):
                        continue
                digest = self.copy_one(transport, name, metadata)
                if digest:
                    self.state["copied"][name] = {**metadata, "sha256": digest}
                    self.save()
                else:
                    # Changed during transfer; require two new observations.
                    new_seen.pop(name, None)
            self.state["seen"] = new_seen
            self.save()
            upload_failed = self.flush()
            self.state["last_sync"] = utc_now()
            self.save()
            if upload_failed:
                self.status("error", "A local recording upload is queued for retry. " + self.result_message())
                return "error"
            self.status("ok", "Wi-Fi recording check complete. " + self.result_message())
            return "ok"
        except Waiting as exc:
            self.state["seen"] = {}
            self.save()
            status = "waiting" if self.enabled() else "disabled"
            self.status(status, str(exc) + " " + self.result_message())
            return status
        except (CollectorError, OSError):
            self.state["seen"] = {}
            self.save()
            self.status("error", "Recording sync was interrupted; pending files will be retried. " + self.result_message())
            return "error"


@contextmanager
def process_lock(path):
    """Prevent concurrent instances writing the same state/spool (Win/Linux)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as f:
        f.seek(0, os.SEEK_END)
        if f.tell() == 0:
            f.write(b"1")
            f.flush()
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            f.seek(0)
            if os.name == "nt":
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb", help="Local adb executable")
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent / "data")
    parser.add_argument("--config", type=Path, help="Consent config; defaults to DATA_DIR/collector.json")
    parser.add_argument("--interval", type=float, default=120, help="Polling interval in seconds")
    parser.add_argument("--once", action="store_true", help="Check once and exit (stable files still need two polls)")
    args = parser.parse_args()
    if not (5 <= args.interval <= 86400):
        parser.error("--interval must be between 5 and 86400 seconds")
    data = args.data_dir.resolve()
    config = args.config or data / "collector.json"
    flag = data / "sync_request"
    try:
        with process_lock(data / "collector.lock"):
            collector = Collector(data, config, Adb(args.adb, config))
            while True:
                flag.unlink(missing_ok=True)
                status = collector.poll()
                if args.once:
                    return 1 if status == "error" else 0
                deadline = time.monotonic() + args.interval
                while time.monotonic() < deadline and not flag.exists():
                    time.sleep(min(1, max(0, deadline - time.monotonic())))
    except KeyboardInterrupt:
        return 0
    except OSError:
        # No raw adapter output or device identifiers in console logs.
        print("Collector could not acquire its lock or write the local state.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
