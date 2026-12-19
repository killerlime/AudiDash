#!/usr/bin/env bash
# Boot a throwaway overlay of the release disk. The original never boots and
# can never contain the test account, test keys, logs or machine identity.
set -euo pipefail
image="$(realpath "${1:?VHDX path required}")"
work="$(mktemp -d)"
pid=''
cleanup(){ if [[ -n "$pid" ]];then kill "$pid" 2>/dev/null || true;wait "$pid" 2>/dev/null || true;fi;rm -rf "$work"; }
trap cleanup EXIT
qemu-img create -f qcow2 -F vhdx -b "$image" "$work/test.qcow2"
ssh-keygen -q -t ed25519 -N '' -f "$work/key"
pub="$(cat "$work/key.pub")"
cat > "$work/user-data" <<EOF
#cloud-config
users:
  - name: smoke
    lock_passwd: true
    ssh_authorized_keys:
      - $pub
ssh_pwauth: false
disable_root: true
EOF
printf 'instance-id: audidash-smoke\nlocal-hostname: audidash-smoke\n' > "$work/meta-data"
cloud-localds "$work/seed.iso" "$work/user-data" "$work/meta-data"
cp /usr/share/OVMF/OVMF_VARS_4M.fd "$work/vars.fd"
qemu-system-x86_64 -machine q35,accel=kvm:tcg -smp 2 -m 2048 -display none -serial "file:$work/serial.log" \
 -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
 -drive if=pflash,format=raw,file="$work/vars.fd" \
 -drive file="$work/test.qcow2",format=qcow2,if=virtio \
 -drive file="$work/seed.iso",media=cdrom,readonly=on \
 -netdev user,id=net,hostfwd=tcp:127.0.0.1:22222-:22 -device virtio-net-pci,netdev=net -boot c >"$work/qemu.log" 2>&1 &
pid=$!
ssh_cmd=(ssh -i "$work/key" -p 22222 -o ConnectTimeout=4 -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null smoke@127.0.0.1)
ok=false
for _ in $(seq 1 90); do
 if ! kill -0 "$pid" 2>/dev/null; then cat "$work/qemu.log" >&2; exit 1; fi
 if "${ssh_cmd[@]}" 'curl -fsS http://127.0.0.1:8765/api/overview?include_findings=0' > "$work/overview.json" 2>/dev/null; then ok=true;break;fi
 sleep 4
done
if [[ $ok != true ]];then tail -n 80 "$work/serial.log" >&2 || true;cat "$work/qemu.log" >&2;exit 1;fi
python3 - "$work/overview.json" <<'PY'
import json,sys
o=json.load(open(sys.argv[1]))
assert o['stats']['sessions']==o['stats']['samples']==o['stats']['raw_files']==0
assert o['vehicle']['odometer'] is None and o['vehicle']['odometer_auto_enabled'] is False
assert o['vehicle']['tune']=='' and not o['maintenance'] and o['findings'] is None
print("Clean VHDX booted in UEFI; seeded SSH works; private app has empty data.")
PY
"${ssh_cmd[@]}" 'test "$(curl -s -o /dev/null -w "%{http_code}" -H "Host: untrusted.invalid" http://127.0.0.1:8765/api/overview)" = 403 && systemctl is-active audidash && command -v tesseract'
