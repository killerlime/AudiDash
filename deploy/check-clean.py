"""Check the public source tree, excluding generated test/cache artifacts."""
from pathlib import Path
import re,sys
root=Path(__file__).resolve().parent.parent
# Do not encode owner-specific blocklists in the public repository.
secret_patterns=[
 re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
 re.compile(r"\b(?:ghp_|github_pat_|gho_|ghu_)[A-Za-z0-9_]{20,}"),
 re.compile(r"\btskey-(?:auth|api|client|key)-[A-Za-z0-9-]{12,}"),
 re.compile(r"\bAKIA[A-Z0-9]{16}\b"),
 re.compile(r"\b(?=[A-HJ-NPR-Z0-9]{17}\b)(?=[A-HJ-NPR-Z0-9]*[A-HJ-NPR-Z])[A-HJ-NPR-Z0-9]{13}[0-9]{4}\b"),
]
blocked={"about_vehicle_public.json","odometer_config.json","collector.json","sync_status.json","collector_state.json","id_rsa","id_ed25519","adbkey",".env"}
suffixes={".sqlite",".sqlite3",".db",".brc",".csv",".vhdx",".vhd",".qcow2",".apk",".jks",".keystore",".p12",".pfx",".pem",".zip",".log",".jpg",".png"}
bad=[]
for f in root.rglob("*"):
 if not f.is_file() or any(i in f.relative_to(root).parts for i in (".git","__pycache__","dist","build",".gradle")):continue
 if f.name in blocked or f.suffix.lower() in suffixes:bad.append((str(f.relative_to(root)),"runtime/binary file"));continue
 try:s=f.read_text(encoding="utf-8")
 except UnicodeError:bad.append((str(f.relative_to(root)),"non-text file"));continue
 if f.resolve()==Path(__file__).resolve():continue
 for pattern in secret_patterns:
  if pattern.search(s):bad.append((str(f.relative_to(root)),"potential private identifier/credential"))
if bad:
 print("\n".join(map(str,bad)));sys.exit(1)
print("Clean public source checks passed.")
