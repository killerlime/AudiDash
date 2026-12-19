# Private runtime data and vehicle-specific configuration

AudiDash is single-owner, loopback-only. Keep your data directory, cloud-init seed, VHDX after provisioning, backups, logs and companion state private. No telemetry is sent to an external service by the server; optional Tailscale routes data through your private tailnet, and OCR runs locally.

## About page

The server reads a local `about_vehicle_public.json` object that may contain sensitive VIN, build documentation and dealer history. It does not perform authenticated Audi requests or submit the VIN automatically. The file name refers to research sources, not its sharing status. Never commit it. If absent, the About page explicitly shows no research. To add dealer history, the JSON object may contain a `dealer_history` array of objects with `date` (YYYY-MM-DD), `odometer` (integer miles or null), `dealer`, and `services` (exact documented service labels). Optional additional sections should match the fields rendered by `static/about.js`. Do not infer service work from inspections.

## Odometer

Manual mileage is the normal mode. The server checks for a locally created `odometer_config.json` validation policy; if absent or malformed no automatic updates occur. The policy schema is defined in `garage_odometer.py`. It stores a verified anchor mileage and UTC time, exact model/profile/sensor metadata and scale (if using BRC), and/or a manually verified companion source, with explicit verification timestamp and display rounding. Verify the instrument cluster against several readings on your own parked vehicle before creating a policy. Never guess diagnostic identifiers or assume another vehicle's scale. The public Android build disables the experimental B9-specific cluster query by default; ordinary Mode 01 logging remains available. A developer who verifies compatibility may opt into the guarded read-only extension when building from source; it never writes to the ECU. Do not enable promotion unless verified. An incorrect odometer reading can invalidate mileage-based maintenance reminders.
