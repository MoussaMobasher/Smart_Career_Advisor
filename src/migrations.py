"""Phase P2: numbered, idempotent SQLite migrations (new tables only).

Design:
  * Migrations live in <project>/migrations/NNN_name.sql and apply in numeric order.
  * Applied versions are tracked in the `schema_version` table (created on demand).
  * Legacy schema (src/database.py SCHEMA) is NOT a migration: Database.__init__
    still executes it first (CREATE TABLE IF NOT EXISTS), then runs pending
    migrations. Existing databases therefore upgrade cleanly and safely.
  * Every SQL file must be idempotent (IF NOT EXISTS) so a crash mid-file can be
    recovered by simply re-running migrate().

Run manually:  python -m src.migrations
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import DB_PATH  # noqa: E402

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


def available_migrations():
    """[(version:int, path:Path)] sorted by version. Raises on bad file names."""
    found = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        prefix = path.name.split("_", 1)[0]
        if not prefix.isdigit():
            raise ValueError(f"Migration file must be named NNN_name.sql: {path.name}")
        found.append((int(prefix), path))
    versions = [v for v, _ in found]
    if len(versions) != len(set(versions)):
        raise ValueError(f"Duplicate migration versions: {versions}")
    return found


def applied_versions(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "version INTEGER PRIMARY KEY, name TEXT NOT NULL,"
        "applied_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    return {row[0] for row in conn.execute("SELECT version FROM schema_version")}


def migrate(path=DB_PATH):
    """Apply pending migrations. Returns the list of versions applied (may be empty)."""
    from src.database import SCHEMA   # lazy: database.py imports this module
    conn = sqlite3.connect(path)
    try:
        # migration 001 indexes the legacy tables, so they must exist first
        conn.executescript(SCHEMA)
        done = applied_versions(conn)
        newly = []
        for version, file_path in available_migrations():
            if version in done:
                continue
            sql = file_path.read_text(encoding="utf-8")
            name = file_path.stem.split("_", 1)[1] if "_" in file_path.stem else file_path.stem
            try:
                conn.executescript(sql)   # idempotent DDL
                conn.execute(
                    "INSERT INTO schema_version(version, name) VALUES(?, ?)",
                    (version, name))
                conn.commit()
            except sqlite3.OperationalError as exc:
                # executescript() commits implicitly, so a crash between it and the
                # version insert leaves applied-but-unrecorded DDL. ALTER TABLE ADD
                # COLUMN is the one statement that cannot be IF-NOT-EXISTS guarded;
                # "duplicate column name" therefore means "this migration already
                # ran" -> just record the version and move on.
                if "duplicate column" in str(exc).lower():
                    conn.execute(
                        "INSERT OR IGNORE INTO schema_version(version, name) VALUES(?, ?)",
                        (version, name))
                    conn.commit()
                    newly.append(version)
                    continue
                conn.rollback()
                raise RuntimeError(f"Migration {file_path.name} failed; DB rolled back "
                                   "(re-run after fixing the file)")
            except Exception:
                conn.rollback()
                raise RuntimeError(f"Migration {file_path.name} failed; DB rolled back "
                                   "(re-run after fixing the file)")
            newly.append(version)
        return newly
    finally:
        conn.close()


if __name__ == "__main__":
    applied = migrate()
    print(f"Applied {len(applied)} migration(s): {applied or 'none (up to date)'}")
