"""Create a one-time password link from the server, for when no administrator can sign in.

Usage (from backend/, or inside the container):
    python -m app.reset_password someone@company.com
"""

import sys

from app.database import get_db_context
from app.models import create_tables
from app.services.auth import create_password_reset, record_audit_event


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    email = sys.argv[1].strip().lower()
    with get_db_context() as conn:
        create_tables(conn)
        user = conn.execute("SELECT id, email FROM users WHERE lower(email) = ?;", (email,)).fetchone()
        if not user:
            print(f"No user with the email {email}.")
            return 1
        token = create_password_reset(conn, user["id"])
        record_audit_event(conn, None, "auth.password_reset_link", "user", str(user["id"]), f"Created a password link for {user['email']} on the server")
    print(f"Open this in the app within 24 hours, after your app's address: /#/reset/{token}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
