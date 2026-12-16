"""The public tree must not contain tokens, real LAN addresses, or mailboxes."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = {".git", ".venv", "__pycache__", "data", "node_modules"}
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")
_PRIVATE_IP = re.compile(r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@(?:gmail|hotmail|outlook|yahoo)\.com", re.I)


def test_tree_has_no_secrets():
    problems = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in SKIP for part in path.parts):
            continue
        if path.suffix in {".png", ".jpg", ".webp", ".db"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        relative = path.relative_to(ROOT)
        if _JWT.search(text):
            problems.append(f"{relative} contains a JWT")
        credential = "SUPERVISOR_" + "TOKEN="
        private_key = "BEGIN " + "PRIVATE KEY"
        if private_key in text or credential in text:
            problems.append(f"{relative} contains a credential")
        # 172.30.32.2 is the Home Assistant Supervisor on the internal Docker network.
        private = [match for match in _PRIVATE_IP.findall(text) if not match.startswith("172.30.32.")]
        if private:
            problems.append(f"{relative} contains a private IP")
        if _EMAIL.search(text):
            problems.append(f"{relative} contains a mailbox")
        if "tail" + "scale" in text.lower():
            problems.append(f"{relative} mentions a mesh VPN by name")
    assert problems == []
