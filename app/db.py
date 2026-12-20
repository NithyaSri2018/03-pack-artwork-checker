"""SQLite storage: users, login sessions and the append-only event log.

The `events` table is the single source of truth for every upload, approval and rejection. There is deliberately no
mutable "status" column anywhere: an artwork's state is always re-derived by replaying its events (see workflow.py).
"""
import sqlite3
import threading

from .config import DB_PATH

write_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  type TEXT NOT NULL,
  artwork TEXT NOT NULL,
  version INTEGER NOT NULL,
  actor_id INTEGER NOT NULL,
  actor_name TEXT NOT NULL,
  actor_role TEXT NOT NULL,
  payload TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_artwork ON events(artwork, seq);
-- Defence in depth: the application never updates or deletes events, and the database refuses to as well.
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
"""

DEMO_USERS = [
    ("Asha Designer", "designer"),
    ("Dev Designer", "designer"),
    ("Lena Design Lead", "design_lead"),
    ("Bina Brand Manager", "brand_manager"),
    ("Ravi Regulatory", "regulatory"),
    ("Qasim Quality", "quality"),
    ("Vik Print Vendor", "print_vendor"),
]


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    conn = connect()
    conn.executescript(SCHEMA)
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        conn.executemany("INSERT INTO users(name, role) VALUES (?, ?)", DEMO_USERS)
    conn.close()
