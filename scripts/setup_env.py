"""
Make or complete the settings file (.env) for running AutoSaarthi on this computer.

Run by setup.ps1; safe to run again. It never overwrites a value you set:

* No .env yet: copies .env.example, pointing the database and the message broker at the
  ports docker-compose.yml publishes (5433 and 1884, so another Postgres or Mosquitto on
  this computer is left alone).
* Then fills in, only where they are empty:
    JWT_SECRET           a random signing key, so sign-ins survive a server restart
    MFA_ENCRYPTION_KEY   a random key for stored two-step secrets
* Keys from outside services (Groq, Twilio, Expo) are left for you: it lists the ones
  still empty at the end.

Run:  python scripts/setup_env.py
"""

from __future__ import annotations

import base64
import re
import secrets
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL_PORTS = {
    "DATABASE_URL": "postgresql+psycopg://autosaarthi:autosaarthi@localhost:5433/autosaarthi",
    "MQTT_PORT": "1884",
}
GENERATED = {
    "JWT_SECRET": lambda: secrets.token_urlsafe(48),
    "MFA_ENCRYPTION_KEY": lambda: base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
}
# What each still-empty key unlocks, for the summary.
OPTIONAL = {
    "GROQ_API_KEY": "the live AI assistant and voice (demo answers without it)",
    "GOOGLE_CLIENT_ID": "Sign in with Google",
    "TWILIO_ACCOUNT_SID": "real SMS sign-in codes (codes print in the server log without it)",
}
LINE = re.compile(r"^(?P<key>[A-Z][A-Z0-9_]*)=(?P<value>[^#\n]*?)(?P<rest>\s*(#.*)?)$")


def value_of(text: str, key: str) -> str | None:
    for line in text.splitlines():
        m = LINE.match(line)
        if m and m["key"] == key:
            return m["value"].strip()
    return None


def set_value(text: str, key: str, value: str) -> str:
    out, done = [], False
    for line in text.splitlines():
        m = LINE.match(line)
        if m and m["key"] == key and not done:
            line, done = f"{key}={value}{m['rest']}", True
        out.append(line)
    if not done:
        out.append(f"{key}={value}")
    return "\n".join(out) + "\n"


def placeholder(v: str | None) -> bool:
    """Empty, or the example's own stand-in (gsk_xxx, AIza_xxx)."""
    return not v or v.endswith("_xxx")


def main(root: Path = ROOT) -> list[str]:
    env, example = root / ".env", root / ".env.example"
    created = not env.exists()
    if created:
        shutil.copyfile(example, env)
    text = env.read_text(encoding="utf-8")

    changed = []
    if created:
        for key, value in LOCAL_PORTS.items():
            text = set_value(text, key, value)
    for key, make in GENERATED.items():
        if not value_of(text, key):
            text = set_value(text, key, make())
            changed.append(key)
    env.write_text(text, encoding="utf-8")

    print(f"[env] {'created .env from .env.example' if created else '.env already there, kept your values'}")
    if changed:
        print(f"[env] generated: {', '.join(changed)}")
    missing = [k for k in OPTIONAL if placeholder(value_of(text, k))]
    for k in missing:
        print(f"[env] still empty: {k} -> {OPTIONAL[k]}")
    return missing


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT)
