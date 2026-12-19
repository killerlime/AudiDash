#!/usr/bin/env python3
"""Run AudiDash loopback-only; optional private authenticated Tailscale Serve."""
import os,sys
from pathlib import Path
base=Path(__file__).resolve().parent
cmd=[sys.executable,str(base/'server.py'),'--data-dir','/var/lib/audidash']
host=os.environ.get('AUDIDASH_TAILNET_HOST','').strip()
user=os.environ.get('AUDIDASH_TAILNET_USER','').strip()
if bool(host)!=bool(user):
    sys.exit('Configure both AUDIDASH_TAILNET_HOST and AUDIDASH_TAILNET_USER, or neither.')
if host:cmd+=['--tailnet-host',host,'--tailnet-user',user]
os.execv(sys.executable,cmd)
