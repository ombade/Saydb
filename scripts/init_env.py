"""Create .env, or add local passwords and keys that are missing or blank.

The JWT secret and master key are for the local full stack (`make up-full`) only.

Existing lines are kept. A value added for a blank line goes at the end, where it takes precedence.
"""

import base64
import os
import secrets
import sys
from pathlib import Path

ENV_FILE = Path(__file__).parents[1] / ".env"
LOCAL_PASSWORDS = (
    "DBSAY_ADMIN_PASSWORD",
    "DBSAY_READ_PASSWORD",
    "DBSAY_WRITE_PASSWORD",
    "DBSAY_PLATFORM_OWNER_PASSWORD",
    "DBSAY_PLATFORM_APP_PASSWORD",
    "DBSAY_REDIS_PASSWORD",
)
LOCAL_KEYS = {
    "DBSAY_JWT_SECRET": lambda: secrets.token_hex(32),
    "DBSAY_MASTER_KEY": lambda: base64.b64encode(secrets.token_bytes(32)).decode(),
}


def main() -> None:
    text = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
    pairs = [line.split("=", 1) for line in text.splitlines() if "=" in line]
    present = {name.strip() for name, value in pairs if value.strip()}
    makers = {name: (lambda: secrets.token_hex(16)) for name in LOCAL_PASSWORDS} | LOCAL_KEYS
    missing = [name for name in makers if name not in present]
    if not missing:
        return
    if text and not text.endswith("\n"):
        text += "\n"
    text += "".join(f"{name}={makers[name]()}\n" for name in missing)
    # Owner-only from the start, so the passwords are never readable by others.
    descriptor = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(text)
    sys.stdout.write(f"added to .env: {', '.join(missing)}\n")


if __name__ == "__main__":
    main()
