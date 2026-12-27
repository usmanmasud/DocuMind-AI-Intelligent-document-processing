"""Server-side admin commands, for when nobody can sign in (e.g. the owner forgot their password).

    python -m documind.admin users
    python -m documind.admin reset-link owner@example.com [--base https://yourname.pythonanywhere.com]
"""

from __future__ import annotations

import argparse
import sys

from .auth import new_token, normalize_email, token_hash
from .config import Settings
from .db import Database


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m documind.admin", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("users", help="list every account")
    reset = sub.add_parser("reset-link", help="create a one-time password-reset link (valid 24 hours)")
    reset.add_argument("email")
    reset.add_argument("--base", default="", help="the site address, e.g. https://yourname.pythonanywhere.com")
    args = ap.parse_args(argv)

    settings = Settings()
    if not settings.db_path.exists():
        print(f"No database at {settings.db_path}. Set DOCUMIND_DATA_DIR to the data folder.", file=sys.stderr)
        return 1
    db = Database(settings.db_path)
    try:
        if args.cmd == "users":
            rows = db._all("SELECT u.email, u.name, u.role, u.active, w.name AS workspace FROM users u "
                           "JOIN workspaces w ON w.id = u.workspace_id ORDER BY w.name, u.created_at")
            if not rows:
                print("No accounts yet. Open the site and create the first one.")
            for r in rows:
                print(f"{r['workspace']:<28} {r['email']:<32} {r['role']:<9} {r['name']}{'' if r['active'] else '  (deactivated)'}")
            return 0
        user = db.get_user_by_email(normalize_email(args.email))
        if not user:
            print(f"No account with the email {args.email}.", file=sys.stderr)
            return 1
        token = new_token()
        db.create_link(token_hash(token), "reset", user["workspace_id"], created_by="Server admin",
                       user_id=user["id"], days=1)
        db.audit(user["workspace_id"], None, "reset_link_created", actor="Server admin", detail={"member": user["email"]})
        print(f"Password-reset link for {user['name']} ({user['email']}), valid for 24 hours:\n")
        print(f"{args.base.rstrip('/')}/#/reset/{token}" if args.base else f"<your site address>/#/reset/{token}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
