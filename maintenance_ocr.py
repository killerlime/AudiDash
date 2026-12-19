"""Local-only receipt OCR adapter, image checks and conservative draft extraction."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import shutil
import threading
import zlib

MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_DIMENSION = 10000
MAX_PIXELS = 60_000_000
MAX_TEXT = 100_000
MAX_ATTACHMENTS = 10
OCR_TIMEOUT = 75
OCR_LOCK = threading.BoundedSemaphore(2)
BASE = Path(__file__).resolve().parent
PNG = b"\x89PNG\r\n\x1a\n"
JPEG_SOF = {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf}


def _png_dimensions(data):
    pos = len(PNG)
    dims = None
    seen_data = False
    while pos + 12 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        end = pos + length + 12
        if end > len(data):
            break
        kind = data[pos + 4:pos + 8]
        value = data[pos + 8:pos + 8 + length]
        expected = struct.unpack_from(">I", data, end - 4)[0]
        if zlib.crc32(kind + value) != expected:
            break
        if dims is None:
            if kind != b"IHDR" or length != 13:
                break
            dims = struct.unpack_from(">II", value)
        elif kind == b"IHDR":
            break
        elif kind == b"IDAT":
            seen_data = seen_data or length > 0
        elif kind == b"IEND":
            if length == 0 and seen_data and end == len(data):
                return dims
            break
        pos = end
    raise ValueError("Invalid or incomplete PNG image")


def _jpeg_dimensions(data):
    if len(data) < 10 or not data.endswith(b"\xff\xd9"):
        raise ValueError("Invalid or incomplete JPEG image")
    pos = 2
    dims = None
    while pos < len(data) - 2:
        if data[pos] != 0xff:
            break
        while pos < len(data) and data[pos] == 0xff:
            pos += 1
        if pos >= len(data):
            break
        marker = data[pos]
        pos += 1
        if marker == 0xda:
            # Scan entropy-coded pixels is handled by the platform decoder.
            if dims and pos + 2 <= len(data):
                length = struct.unpack_from(">H", data, pos)[0]
                if length >= 2 and pos + length < len(data) - 2:
                    return dims
            break
        if marker in (0xd8, 0xd9, 0x00) or 0xd0 <= marker <= 0xd7:
            break
        if marker == 0x01:
            continue
        if pos + 2 > len(data):
            break
        length = struct.unpack_from(">H", data, pos)[0]
        if length < 2 or pos + length > len(data) - 2:
            break
        if marker in JPEG_SOF:
            if length < 8:
                break
            height, width = struct.unpack_from(">HH", data, pos + 3)
            dims = (width, height)
        pos += length
    raise ValueError("Invalid JPEG image header")


def inspect_image(data, content_type="application/octet-stream"):
    """Validate file structure, basic dimensions and declared content type."""
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Image size must be between 1 byte and 15 MiB")
    if data.startswith(PNG):
        dims = _png_dimensions(data)
        ext, mime = ".png", "image/png"
    elif data.startswith(b"\xff\xd8"):
        dims = _jpeg_dimensions(data)
        ext, mime = ".jpg", "image/jpeg"
    else:
        raise ValueError("Only JPEG and PNG images are supported")
    if content_type not in (mime, "application/octet-stream", "image/jpg" if ext == ".jpg" else mime):
        raise ValueError("Image content type does not match its bytes")
    width, height = dims
    if min(width, height) < 1 or max(width, height) > MAX_DIMENSION or width * height > MAX_PIXELS:
        raise ValueError("Image exceeds 10,000 pixels per side or 60 megapixels; crop or resize and try again")
    return ext, mime, width, height


def image_name(name, ext):
    base = Path(str(name).replace("\\", "/")).name
    if not base or len(base) > 180 or any(ord(c) < 32 for c in base):
        raise ValueError("Invalid image filename")
    suffix = Path(base).suffix.lower()
    allowed = (".jpg", ".jpeg") if ext == ".jpg" else (".png",)
    if suffix not in allowed:
        raise ValueError("Filename extension does not match the image bytes")
    return re.sub(r'[<>:"|?*]', "_", base)


def run_ocr(path):
    """Run Windows built-in OCR as a separate, timeout-bounded process.

    No data leaves this host; paths are passed as argument tokens, never interpolated.
    Error messages intentionally avoid printing image names or recognized text.
    """
    if os.name != "nt":
        exe = shutil.which("tesseract")
        if not exe:
            return "", ["Local Tesseract OCR is unavailable. The image is attached for manual review."]
        if not OCR_LOCK.acquire(timeout=5):
            return "", ["Local OCR is busy; the image is attached for manual review."]
        try:
            p = subprocess.run([exe, str(Path(path).resolve()), "stdout", "-l", "eng", "--psm", "6"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=OCR_TIMEOUT, check=False)
            if p.returncode != 0:
                return "", ["Local OCR could not read this image; review manually."]
            text = p.stdout[:MAX_TEXT * 4].decode("utf-8", "replace")[:MAX_TEXT].strip()
            return text, [] if text else ["No readable text was recognized. Enter details manually."]
        except (OSError, subprocess.TimeoutExpired):
            return "", ["Local OCR was unavailable or timed out; review the attached image manually."]
        finally:
            OCR_LOCK.release()
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    script = BASE / "maintenance_ocr.ps1"
    if not powershell.is_file() or not script.is_file():
        return "", ["Local OCR is unavailable; the image is attached for manual review."]
    if not OCR_LOCK.acquire(timeout=5):
        return "", ["Local OCR is busy; the image is attached for manual review."]
    try:
        p = subprocess.run(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-File", str(script), "-ImagePath", str(path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=OCR_TIMEOUT, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            result = json.loads(p.stdout.decode("utf-8-sig"))
        except (UnicodeError, ValueError):
            result = {}
        if not isinstance(result, dict):
            result = {}
        warnings = result.get("warnings", [])
        if not isinstance(warnings, list):
            warnings = []
        warnings = [w[:300] for w in warnings if isinstance(w, str)][:10]
        if p.returncode != 0 or not isinstance(result.get("text"), str):
            if not warnings:
                warnings = ["Local OCR could not read this image; enter the service details manually."]
            return "", warnings
        text = result["text"][:MAX_TEXT].strip()
        if not text and not warnings:
            warnings = ["No readable text was recognized; enter maintenance details manually."]
        return text, warnings
    except subprocess.TimeoutExpired:
        return "", ["Local OCR timed out; the image is attached for manual review."]
    except OSError:
        return "", ["Local OCR is unavailable; the image is attached for manual review."]
    finally:
        OCR_LOCK.release()


_MONTHS = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_DATE_TOKEN = re.compile(
    rf"(?<![\d/])(?:\d{{4}}-\d{{1,2}}-\d{{1,2}}|\d{{1,2}}[/-]\d{{1,2}}[/-](?:\d{{4}}|\d{{2}})|{_MONTHS}\s+\d{{1,2}}(?:,)?\s+\d{{4}})(?![\d/])",
    re.I,
)
_MONTH_LOOKUP = {v.lower()[:3]: i for i, v in enumerate(
    ("", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")) if v}
_MONEY_TOKEN = re.compile(r"(?<![\d,.])\$?\s*((?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})(?![\d])")
_ODO_TOKEN = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:,\d{3})+|\d{1,7})(?![\d.,])")
_ODO_LABEL = re.compile(r"\b(?:odometer|odometer\s+reading|mileage|miles?)\b", re.I)

# Exact receipt evidence triggers categories. Do not assert a performed service
# from category guesses unless a relevant phrase appears in the OCR text.
_SERVICE_PATTERNS = [
    ("Engine oil & filter", r"\b(?:oil\s*(?:and|&|/)\s*filter|engine\s+oil|oil\s+change|oil\s+filter|lube\s*(?:and|&|/)\s*oil)\b"),
    ("Spark plugs", r"\bspark\s*plugs?\b"),
    ("Brake fluid", r"\b(?:brake\s+fluid|brake\s+flush)\b"),
    ("Cabin air filter", r"\b(?:cabin\s+(?:air\s+)?filter|pollen\s+filter)\b"),
    ("Engine air filter", r"\b(?:engine\s+air\s+filter|air\s+filter\s+element|air\s+intake\s+filter)\b"),
    ("Transmission service", r"\b(?:transmission\s+(?:fluid|filter|service)|ATF\s+(?:fluid|service)|gearbox\s+fluid)\b"),
    ("Brake pads / rotors", r"\b(?:brake\s+pads?|brake\s+rotors?|disc\s+brake)\b"),
    ("Tire service", r"\b(?:tire\s+(?:rotation|replacement|installation|mount|balance)|mount\s+(?:and\s+)?balance|wheel\s+alignment)\b"),
    ("Coolant service", r"\b(?:coolant\s+(?:flush|exchange|service|replacement)|antifreeze\s+(?:flush|exchange))\b"),
    ("Battery service", r"\b(?:battery\s+(?:replacement|installation|installed)|replace\s+battery)\b"),
    ("Differential service", r"\b(?:differential\s+(?:fluid|oil|service))\b"),
]
_SERVICE_PATTERNS = [(title, re.compile(pattern, re.I)) for title, pattern in _SERVICE_PATTERNS]
_WORK = re.compile(
    r"\b(?:replace[ds]?|replacement|changed?|installed?|installation|performed|repaired?|repair|flush(?:ed)?|inspect(?:ed|ion)?|rotate[ds]?|rotation|balanced?|alignment|diagnos(?:is|tic|ed)|synthetic|oil|filter|spark\s+plug|brake\s+(?:fluid|pad|rotor)|coolant|transmission\s+fluid|wiper\s+blade|tire\s+(?:mount|balance|rotation|replacement)|differential|air\s+filter|gasket|drain\s+plug|labor|labour)\b",
    re.I,
)
_META = re.compile(
    r"\b(?:vin|vehicle\s+identification|credit\s+card|account\s+(?:number|no)|customer\s+(?:name|number|no|address)|phone|email|e-mail|bill\s+to|ship\s+to|invoice\s*(?:#|number|no|date)|receipt\s*(?:#|number|no|date)|(?:sub|grand\s+|invoice\s+|amount\s+)?total|balance\s+due|amount\s+paid|(?:sales\s+)?tax|authorization|estimated|estimate\s+only|recommended|declined|not\s+performed)\b",
    re.I,
)
_NEGATIVE = re.compile(r"\b(?:declined|recommended|estimate[d]?|not\s+(?:performed|replaced|changed|approved)|future\s+service)\b", re.I)


def _parse_date(value, today):
    try:
        if re.match(r"\d{4}-", value):
            y, m, d = map(int, value.split("-"))
        elif value[0].isdigit():
            m, d, y = map(int, re.split(r"[-/]", value))
            if y < 100:
                y += 2000 if y <= today.year % 100 else 1900
        else:
            word, d, y = re.split(r"\s+", value.replace(",", ""))
            m, d, y = _MONTH_LOOKUP[word[:3].lower()], int(d), int(y)
        result = dt.date(y, m, d)
        return result.isoformat() if dt.date(1980, 1, 1) <= result <= today else None
    except (ValueError, KeyError, IndexError):
        return None


def _choose(candidates, label, warnings):
    if not candidates:
        return None
    best = min(priority for priority, _ in candidates)
    options = list(dict.fromkeys(value for priority, value in candidates if priority == best))
    if len(options) != 1:
        warnings.append(f"Multiple candidates for {label}; verify and enter the correct value.")
        return None
    return options[0]


def draft_from_text(text, today=None):
    """Recover only evidenced candidates; uncertain/missing values stay blank."""
    today = today or dt.date.today()
    lines = [re.sub(r"[\t ]+", " ", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    warnings = []
    dates, odos, totals, work = [], [], [], []
    for i, line in enumerate(lines):
        lower = line.lower()
        # Labeled dates preferred; due dates, expiry and next appointments are not service dates.
        if not re.search(r"\b(?:due|expires?|expiry|next|valid\s+until|appointment)\b", lower):
            priority = 0 if re.search(r"\b(?:service|invoice|receipt|completed|repair\s+order)\s*date\b", lower) else 1 if re.search(r"\bdate\b", lower) else 2
            tokens = _DATE_TOKEN.findall(line)
            if not tokens and re.search(r"\b(?:service|invoice|receipt|completed)?\s*date\s*[:#]?\s*$", lower) and i + 1 < len(lines):
                tokens = _DATE_TOKEN.findall(lines[i+1])
            for token in tokens:
                date = _parse_date(token, today)
                if date:
                    dates.append((priority, date))
        # Mileage needs a label and associated integer, not a label elsewhere on page.
        for match in _ODO_LABEL.finditer(line):
            rest = line[match.end():]
            if re.search(r"\b(?:kilometers?|km)\b", rest, re.I):
                warnings.append("An odometer reading appears in kilometers; enter the mileage in miles manually.")
                continue
            # Cut at any following mileage label to avoid reading the wrong one.
            following = _ODO_LABEL.search(rest)
            if following:
                rest = rest[:following.start()]
            if not rest.strip(" :#-") and i + 1 < len(lines):
                rest = lines[i+1]
            # Value should immediately follow a mileage label, with optional In/Out, Reading or Mi.
            m = re.match(r"^\s*(?:(?:out|in|reading|mi|miles)\b\s*)?[:#=–\-]?\s*(" + _ODO_TOKEN.pattern + r")", rest, re.I)
            if m:
                context = lower + " " + rest.lower()
                if re.search(r"\b(?:interval|next|due|warranty)\b", context):
                    continue
                value = int(m.group(1).replace(",", ""))
                odos.append((0 if re.search(r"\b(?:odometer|mileage)\s+out\b", lower) else 1, value))
        # Totals only, never line-item amounts, tax or subtotal.
        if not re.search(r"\b(?:subtotal|sub\s+total|tax\s+total|(?:parts|labor|labour|discount)\s+total|total\s+(?:parts|tax|labor|labour|discount))\b", lower):
            labels = [
                (0, r"\b(?:grand\s+total|invoice\s+total|total\s+invoice|receipt\s+total|total\s+amount|amount\s+total|total\s+cost)\b"),
                (1, r"\b(?:total\s+due|amount\s+due|total\s+paid|amount\s+paid|total)\b"),
                (2, r"\bbalance\s+due\b"),
            ]
            for priority, pattern in labels:
                match = re.search(pattern, lower)
                if not match:
                    continue
                amounts = _MONEY_TOKEN.findall(line[match.end():])
                if not amounts and i + 1 < len(lines) and re.fullmatch(r"\s*\$?\s*[\d,]+\.\d{2}\s*", lines[i+1]):
                    amounts = _MONEY_TOKEN.findall(lines[i+1])
                for amount in amounts:
                    value = float(amount.replace(",", ""))
                    if 0 <= value <= 1e7:
                        totals.append((priority, value))
                break
        if (_WORK.search(line) or any(pattern.search(line) for _, pattern in _SERVICE_PATTERNS)) and not _META.search(line):
            if len(line) <= 350 and not re.search(r"(?:[\w.+-]+@[\w.-]+|\b(?:\d{4}[- ]?){3}\d{4}\b)", line):
                work.append(line)
    service_date = _choose(dates, "service date", warnings)
    odometer = _choose(odos, "odometer", warnings)
    # Paid balances are often zero despite non-zero original invoice totals.
    if any(priority < 2 for priority, _ in totals):
        totals = [entry for entry in totals if entry[0] < 2]
    cost = _choose(totals, "total cost", warnings)
    distinct_work = list(dict.fromkeys(work))
    categories = [title for title, pattern in _SERVICE_PATTERNS
                  if any(pattern.search(line) and not _NEGATIVE.search(line) for line in distinct_work)]
    if len(categories) == 1:
        service = categories[0]
    elif len(categories) > 1:
        service = "; ".join(categories)[:150]
        warnings.append("Multiple service types were found. Review the work and use separate log entries if appropriate.")
    else:
        service = ""
    details = "Receipt OCR (verify against original):\n" + "\n".join(distinct_work) if distinct_work else ""
    if not service:
        warnings.append("No definite service category was recognized; enter a service name.")
    if not service_date:
        warnings.append("Confirm service date from the original image.")
    if odometer is None:
        warnings.append("No unambiguous odometer reading was found; leave blank or enter mileage.")
    if cost is None:
        warnings.append("No unambiguous invoice total was found; leave blank or enter cost.")
    if details and len(details) > 2500:
        details = details[:2497] + "..."
        warnings.append("Work details were shortened; review the full OCR transcript.")
    notes = ""
    return {
        "service": service, "date": service_date or "", "odometer": odometer,
        "cost": cost, "details": details, "notes": notes,
    }, list(dict.fromkeys(warnings))
