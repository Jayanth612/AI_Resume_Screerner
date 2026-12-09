"""Create the ORM tables for the active DB_MODE (idempotent). Run from backend/:  python init_db.py
Works for DB_MODE=sqlite (local file) and DB_MODE=mydb (own MySQL). Refuses to touch the shared DB.
"""
import sys

from app.database import DB_MODE, engine, ensure_schema

if __name__ == "__main__":
    if not ensure_schema():
        sys.exit(f"DB_MODE resolves to '{DB_MODE}' (shared database) - refusing to create tables there.")
    print(f"[{DB_MODE}] tables ready in", engine.url.render_as_string(hide_password=True))