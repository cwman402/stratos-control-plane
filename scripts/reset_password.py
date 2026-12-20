#!/usr/bin/env python3
"""Reset the Stratos admin password.

Usage:
    python scripts/reset_password.py              # use/generate data/admin-password.txt
    python scripts/reset_password.py my-new-pass  # set a specific password (min 8 chars recommended)

The password hash in SQLite is replaced, every active session is revoked, and
data/admin-password.txt is rewritten (mode 0600) so `cat data/admin-password.txt`
always reflects the working password. Restart is not required; an already
running Stratos picks up the new hash on the next login.
"""
from __future__ import annotations

import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config, db  # noqa: E402


def main() -> int:
    db.init_db()
    if len(sys.argv) > 1:
        password = " ".join(sys.argv[1:]).strip()
    elif config.PASSWORD_FILE.exists() and config.PASSWORD_FILE.read_text(encoding="utf-8").strip():
        password = config.PASSWORD_FILE.read_text(encoding="utf-8").strip()
    else:
        password = secrets.token_urlsafe(9)

    if not password:
        print("Password cannot be empty.", file=sys.stderr)
        return 2
    if len(password) < 8:
        print(f"Warning: that password is only {len(password)} characters; 8+ is recommended.", file=sys.stderr)

    pw_hash = db.hash_password(password)
    username = config.ADMIN_USERNAME
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(username) DO UPDATE SET password_hash = excluded.password_hash",
            (username, pw_hash, db.utcnow()),
        )
    db.revoke_all_sessions(username)
    config.write_password_file(password)

    print(f"Password reset for '{username}'.")
    print(f"Password file: {config.PASSWORD_FILE}")
    print(f"Password:      {password}")
    print("All existing sessions were revoked. No restart is needed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
