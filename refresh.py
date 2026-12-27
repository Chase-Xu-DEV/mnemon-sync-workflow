"""Refresh the client checksum after editing client.py."""

import hashlib
import re
from pathlib import Path

src = Path(__file__).resolve().parent
stamp = hashlib.sha256((src / "client.py").read_bytes()).hexdigest()
watch = src / "watch.py"
updated, count = re.subn(
    r"(?m)^STAMP *= *.+$", f'STAMP = "{stamp}"', watch.read_text(encoding="utf-8")
)
if count != 1:
    raise SystemExit("Expected exactly one STAMP assignment")
watch.write_text(updated, encoding="utf-8", newline="\n")
