# AudiDash

Self-hosted, read-only vehicle telemetry and maintenance dashboard for enthusiasts. AudiDash was developed for the **2018 Audi SQ5 B9 (3.0T EA839 / 8-speed Tiptronic)**. Other model years, ECU profiles and adapters are not validated; OBD availability varies by vehicle. This is an independent project, not affiliated with Audi, APR, OBDLink, Car Scanner or Tailscale.

## Features

- Fast Overview and historical CSV / BRC Car Scanner import; original recordings archived with deduplication.
- Live telemetry, trend charts, health-review heuristics, session summaries, recorded usage and tuning reference.
- Fuel fill-ups, optional measured or calculated ethanol blend, ownership costs and modification history.
- Maintenance reminders, 73 categorized service choices plus custom entries, local receipt image OCR.
- Private SQLite database; optional, explicitly verified cluster odometer promotion.
- Optional Android companion (source under `companion/`) for import sharing and read-only Bluetooth Classic OBD logging, with Wi-Fi-first uploads.
- Optional local-only Wi-Fi ADB collector for existing authenticated Car Scanner sessions. Disabled until configured.

## Important boundaries

The public edition starts with **no VIN, odometer, trip recordings, vehicle-specific history, accounts, phone association or installed tune**. The default profile indicates the reference SQ5 platform only; fill in your actual vehicle and tune in Vehicle & settings. APR figures are public reference data, not measured performance or an assumption about your vehicle. The maintenance schedule is the reference B9 schedule; use your own service documentation and override intervals where needed. Fuel blend is not a live ethanol sensor. Diagnostic trends are engineering-review cues, not fault codes or a diagnosis. No ECU coding, tuning, adaptations, security access or actuator commands are supported.

## Quick start — Hyper-V Gen2 appliance

Open the repository's Releases page and download `AudiDash.vhdx`, `SHA256SUMS`, and `New-AudiDashVM.ps1`. The dynamic disk contains a clean Debian 13 amd64 cloud image, the server and local OCR. Use a **Generation 2** Hyper-V VM with at least 2 GB RAM and 2 vCPUs (4 GB recommended for larger logs), DHCP network access and a Linux-compatible Secure Boot template.

1. Verify the SHA-256 disk hash against the release checksum:

   ```powershell
   Get-FileHash .\AudiDash.vhdx -Algorithm SHA256
   ```

2. Generate an SSH keypair **on your own client** if needed. Protect the private key; only the public key is used to initialize the appliance.

   ```powershell
   ssh-keygen -t ed25519
   Get-VMSwitch
   ```

3. Start **elevated PowerShell** on your Hyper-V host. Use the matching checksum from the same release, your public key and the exact vSwitch name:

   ```powershell
   .\New-AudiDashVM.ps1 -Vhdx .\AudiDash.vhdx `
     -ExpectedSha256 '<64-character SHA256 from SHA256SUMS>' `
     -SshPublicKeyFile "$env:USERPROFILE\.ssh\id_ed25519.pub" `
     -SwitchName '<your virtual switch name>'
   ```

   The script copies the release disk, creates a separate CIDATA seed VHDX containing only your **public** key, creates a fresh Gen2 VM and starts it. It refuses to overwrite an existing VM or deployment folder. No default passwords or built-in login are distributed. If using a nondefault SSH key, pass its path to `ssh -i` when connecting.

4. Wait for cloud-init. Find the VM IP:

   ```powershell
   Get-VMNetworkAdapter -VMName AudiDash | Select-Object -ExpandProperty IPAddresses
   ssh -L 8765:127.0.0.1:8765 garageadmin@<VM_IP>
   ```

   Leave SSH open and visit **http://127.0.0.1:8765** in your browser. Review Vehicle & settings, input the real mileage and tune, then go to Maintenance or Import logs.

5. After the initial setup is complete, you can stop the VM, detach the CIDATA seed disk, and start it again. Its state/database are under `/var/lib/audidash`. The original downloaded release disk remains untouched. Do not distribute a previously provisioned VM; use the clean release disk.

**Security:** the service binds to loopback only. Do not open port 8765 to your LAN or the internet, and never use Tailscale Funnel. For browser access from your phone, configure private authenticated Tailscale Serve below, or use SSH forwarding. Linux Secure Boot requires the Microsoft UEFI CA template; check the VM firmware and confirm the boot disk is first if a fresh image fails to boot. UEFI smoke testing of the published disk is automated; actual Hyper-V firmware compatibility must also be checked on your host.

## Run from source — Debian / Ubuntu

```bash
git clone https://github.com/killerlime/AudiDash.git
cd AudiDash
sudo bash deploy/install-linux.sh
sudo systemctl status audidash
```

The installer creates a dedicated unprivileged system service, installs Python 3 and Tesseract OCR, copies only app source to `/opt/audidash`, and keeps all runtime data under `/var/lib/audidash` (0700). It preserves data on a reinstall. SSH-forward port 8765 as above.

For local development on Linux, macOS or Windows, Python 3.11+ is sufficient for the server itself (no pip packages):

```bash
python3 server.py --data-dir ./data
```

Open http://127.0.0.1:8765. On Windows use `py -3 server.py --data-dir .\data`. Windows local OCR uses the included PowerShell implementation; Linux supports Tesseract; if unavailable, receipt images are retained for manual review. Do not store real data in a shared or committed folder.

## Private phone access (optional)

Install Tailscale from its official platform instructions and connect the VM and phone to **your** tailnet. Use Tailscale ACLs/grants limiting access to your own identity/device. Edit root-owned `/etc/audidash/audidash.env` (mode 0600) with these two settings, substituting your actual Serve DNS name and Tailscale login:

```ini
AUDIDASH_TAILNET_HOST=your-vm.your-tailnet.ts.net
AUDIDASH_TAILNET_USER=you@example.com
```

```bash
sudo systemctl restart audidash
sudo tailscale serve --bg http://127.0.0.1:8765
sudo tailscale serve status
```

Use the reported HTTPS name in the browser and the companion app. The server validates the exact hostname and the injected Tailscale identity. Only the named account is accepted; do not substitute a public reverse proxy or expose a direct port. No Tailscale identity, auth key or ACL is shipped with AudiDash. Never share the VM's management SSH key or pair ADB over the tailnet.

## Logging and services

- **Car Scanner:** export a completed CSV or BRC recording and import it using the browser. Duplicate files are identified by SHA-256. BRC decoding is best effort; unsupported recordings remain archived for review.
- **Phone companion:** download the signed APK from [Releases](https://github.com/killerlime/AudiDash/releases) when available, verify its separate checksum, and see [companion setup](companion/README.md). It is not affiliated with the Car Scanner app. Choose a supported Bluetooth ELM327-compatible adapter and verify signals against the actual ECU.
- **Wi-Fi collector:** see [collector setup](docs/COLLECTOR.md) for optional read-only collection from an explicitly paired phone on its private LAN. No ADB pairing, service or port is enabled in the appliance.
- **Odometer:** enter the cluster mileage manually by default. Automatic promotion is deliberately off until a vehicle-specific policy is verified. See [privacy and odometer notes](docs/PRIVACY.md).
- **About:** a blank private research page is intentional. Create your own `about_vehicle_public.json` using the [schema notes](docs/PRIVACY.md) and keep it in the data directory, never in the repository.
- **Maintenance:** use the drop-down, receipt OCR and custom descriptions. Record distinct services separately so reminders update accurately.

## Backup and updates

The database, original recordings, images, OCR text, vehicle/profile settings, collector config and optional VIN research are private. Stop the service before creating a coordinated backup, copy the entire data directory to private storage, and restart:

```bash
sudo systemctl stop audidash
sudo tar -C /var/lib -czf /your/private/backup/audidash-data.tar.gz audidash
sudo systemctl start audidash
```

Protect the backup with restrictive permissions/encryption; ensure destination is actually mounted. Before upgrading, back up and check the new version's release notes. Re-run the source installer against a verified release checkout. Never replace your personalized VM disk with an empty release VHDX without preserving your data. Use systemd logs locally (`sudo journalctl -u audidash`) and redact before sharing.

## Development and releases

```bash
python3 -m unittest discover -q
for f in test_*_ui.js; do node "$f"; done
python3 deploy/check-clean.py
```

On Debian/Ubuntu, install the image-tool dependencies specified in `.github/workflows/release.yml` then run `bash deploy/build-vhdx.sh dist` and `bash deploy/smoke-vhdx.sh dist/AudiDash.vhdx`. The builder downloads the official Debian cloud image and verifies the published SHA-512 checksum, installs the curated app source in that image, clears machine-specific state, converts to dynamic VHDX and validates boot on a throwaway overlay. A GitHub Actions release workflow publishes the VHDX, checksums, deployment script, source archive and base image provenance only when all tests and the UEFI boot smoke test pass. The boot test does not modify the published disk.

See [CHANGELOG](CHANGELOG.md), [SECURITY](SECURITY.md), [contributing notes](CONTRIBUTING.md) and [third-party notices](THIRD_PARTY_NOTICES.md).

## License

AudiDash source code is licensed under the **GNU General Public License, version 3 (GPL-3.0-only)**. See [LICENSE](LICENSE). The distribution's corresponding AudiDash source and build/deployment scripts are supplied in the same GitHub release as the VHDX. Debian and other included software retain their respective licenses; see the notices and guest package copyright files.
