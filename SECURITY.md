# Security

AudiDash is designed for a single owner, local loopback, or an authenticated private Tailscale Serve proxy. No public API exposure is supported. Never use Funnel or publish a deployed disk, raw logs, VIN, receipt images, database, pairing keys or seed disk. No default credentials are supplied. Use a unique SSH key per deployment, restrict tailnet ACLs and update the OS regularly. Keep wireless debugging on trusted Wi-Fi only; revoke unused pairings.

If a security problem is discovered, use GitHub's private vulnerability reporting where available. Redact sensitive logs and do not include actual vehicle or network data in public issues. Do not disclose exploit details publicly before coordinated remediation.
