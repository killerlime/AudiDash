#!/usr/bin/env bash
# Install a clean app; never overwrite the owner's data/config.
set -euo pipefail
[[ $EUID == 0 ]] || { echo 'Run with sudo/root.' >&2; exit 1; }
mode=${1:-}
[[ -z $mode || $mode == --image ]] || { echo 'Usage: install-linux.sh [--image]' >&2; exit 2; }
src="$(cd "$(dirname "$0")/.." && pwd)"
export DEBIAN_FRONTEND=noninteractive
if [[ $mode == --image ]]; then
 # The build host resolved packages from the official Debian repositories
 # using this guest's actual dpkg status. Do not require guest networking.
 shopt -s nullglob
 packages=("$src/packages/"*.deb)
 if (( ${#packages[@]} )); then
  apt-get -y --no-download --no-install-recommends install "${packages[@]}"
 fi
else
 apt-get update
 apt-get install -y --no-install-recommends python3 tesseract-ocr tesseract-ocr-eng ca-certificates openssh-server curl
fi
command -v python3 >/dev/null
command -v tesseract >/dev/null
command -v curl >/dev/null
command -v sshd >/dev/null
getent group audidash >/dev/null || groupadd --system audidash
id audidash >/dev/null 2>&1 || useradd --system --gid audidash --home-dir /var/lib/audidash --shell /usr/sbin/nologin audidash
install -d -m 0755 /opt/audidash /opt/audidash/static
install -d -m 0700 -o audidash -g audidash /var/lib/audidash
install -d -m 0700 /etc/audidash
for f in analytics.py brc_parser.py collector.py garage_health.py garage_insights.py garage_live.py garage_odometer.py garage_records.py log_parser.py maintenance.py maintenance_ocr.py sensors.py server.py tuning_sessions.py tuning_reference.json collector.example.json; do
 install -m 0644 "$src/$f" "/opt/audidash/$f"
done
install -m 0644 "$src"/static/* /opt/audidash/static/
install -m 0644 "$src/LICENSE" "$src/THIRD_PARTY_NOTICES.md" /opt/audidash/
install -m 0644 "$src/deploy/run-service.py" /opt/audidash/run-service.py
install -m 0644 "$src/deploy/audidash.service" /etc/systemd/system/audidash.service
systemctl enable audidash.service
if [[ $mode != --image ]]; then
 systemctl daemon-reload
 systemctl restart audidash.service
 echo 'AudiDash listens only on 127.0.0.1:8765. Use SSH forwarding or authenticated Tailscale Serve.'
else
 apt-get clean
 rm -rf /var/lib/apt/lists/*
fi
