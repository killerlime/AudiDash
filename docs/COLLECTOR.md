# Opt-in LAN collector

Manual recording imports work without ADB. Do not enable wireless debugging on an untrusted network, expose ADB TCP ports, or route ADB over Tailscale. Pair your Android device yourself on a trusted home Wi-Fi network (using Android's pairing dialog and a recent official Android platform-tools ADB). Do not reuse any other owner's ADB key.

The collector intentionally does not launch ADB, pair, connect, issue vehicle commands, delete files or mutate the phone. It requires an existing local ADB server on loopback port 5037, the exact configured TLS mDNS instance, an already-authenticated Wi-Fi transport, matching device name/model and a private IPv4 LAN. It checks file stability and copies only timestamp-formatted Car Scanner BRC recordings from `/sdcard/Android/data/com.ovz.carscanner/files/records`. Android may restrict this location depending on Android/Car Scanner version.

From your paired Android platform-tools instance on the appliance, use `adb mdns services`, `adb devices -l`, and read-only `adb -t TRANSPORT shell settings get global device_name` and `adb -t TRANSPORT shell getprop ro.product.model` to identify your own phone. Do not paste output publicly.

Copy `collector.example.json` to your private data directory as `collector.json`; fill in your own exact values. `lan_cidr` must be an RFC1918 IPv4 subnet between /16 and /30; the mDNS instance must be the exact `adb-...` service name without its suffix. Leave disabled until you choose to start the collector. ADB and the collector should run under the same restricted local account with its own pairing key. Ensure that account can write the data directory and the server can read it. For standalone dev, both can run under the same regular account.

```bash
python3 collector.py --adb /path/to/platform-tools/adb --data-dir /path/to/private/data --interval 120
```

The collector uses port 8765 on localhost only. Disable by editing `enabled` to false and stopping the collector; revoke wireless debugging/ADB pairing on the phone if desired. Stop before changing phone identity or LAN. No collector or ADB service is automatically started in the release image.
