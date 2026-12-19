#!/usr/bin/env bash
# Build from an upstream cloud image, NOT a cloned owner VM. Host: Debian/Ubuntu.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
out="$(realpath -m "${1:-$root/dist}")"
mkdir -p "$out"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
base_url="${AUDIDASH_BASE_URL:-https://cloud.debian.org/images/cloud/trixie/latest}"
base_file="debian-13-generic-amd64.qcow2"
# User-supplied alternative URL may select a dated official image directory.
curl --fail --show-error --silent --location --retry 3 "$base_url/SHA512SUMS" -o "$work/SHA512SUMS"
curl --fail --show-error --silent --location --retry 3 "$base_url/$base_file" -o "$work/$base_file"
(cd "$work"; grep -E "^[0-9a-fA-F]{128} [ *]$base_file$" SHA512SUMS > selected.sha512; sha512sum --check selected.sha512)
qemu-img info "$work/$base_file"
mkdir "$work/audidash-src"
# Explicit allowlist: no DB, receipts, logs, runtime settings, credentials, git metadata or archives.
for f in analytics.py brc_parser.py collector.py garage_health.py garage_insights.py garage_live.py garage_odometer.py garage_records.py log_parser.py maintenance.py maintenance_ocr.py sensors.py server.py tuning_sessions.py tuning_reference.json collector.example.json; do cp "$root/$f" "$work/audidash-src/"; done
cp -r "$root/static" "$work/audidash-src/static"
mkdir "$work/audidash-src/deploy"
cp "$root/deploy/"{install-linux.sh,run-service.py,audidash.service} "$work/audidash-src/deploy/"
# Install application and local OCR offline into the pristine Debian guest.
# virt-customize's isolated appliance can access Debian apt repositories.
sudo env LIBGUESTFS_BACKEND=direct virt-customize -a "$work/$base_file" \
 --copy-in "$work/audidash-src:/opt" \
 --run-command 'bash /opt/audidash-src/deploy/install-linux.sh --image' \
 --run-command 'rm -rf /opt/audidash-src; mkdir -p /etc/cloud/cloud.cfg.d; printf "datasource_list: [NoCloud, None]\nssh_pwauth: false\n" > /etc/cloud/cloud.cfg.d/99-audidash.cfg; passwd -l root; rm -f /etc/ssh/ssh_host_*; cloud-init clean --logs --machine-id; truncate -s 0 /etc/machine-id' \
 --run-command 'test -d /var/lib/audidash; test -z "$(ls -A /var/lib/audidash)"; test ! -e /etc/audidash/audidash.env; test -f /etc/systemd/system/multi-user.target.wants/audidash.service'
sudo chown "$(id -u):$(id -g)" "$work/$base_file"
qemu-img resize "$work/$base_file" 20G
qemu-img convert -p -f qcow2 -O vhdx -o subformat=dynamic,block_size=2097152 "$work/$base_file" "$out/AudiDash.vhdx"
qemu-img info --output=json "$out/AudiDash.vhdx" > "$out/image-info.json"
{
 printf 'Base URL: %s/%s\n' "$base_url" "$base_file"
 cat "$work/selected.sha512"
 printf 'Source commit: %s\n' "$(git -C "$root" rev-parse HEAD 2>/dev/null || echo local-source)"
 printf 'Built UTC: %s\n' "$(date -u +%FT%TZ)"
} > "$out/BUILD-PROVENANCE.txt"
(cd "$out";sha256sum AudiDash.vhdx > SHA256SUMS)
test "$(stat -c %s "$out/AudiDash.vhdx")" -lt 2000000000
echo "Built clean deployment disk: $out/AudiDash.vhdx"
