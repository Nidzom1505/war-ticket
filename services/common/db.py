"""
TicketWar Common – Dual-Mode Database Layer (PostgreSQL 16 / Citus + Native SQLite).

Sesuai Dokumen Bab 1.4 & 2.2:
- Aturan Foreign Key lintas domain dilepas (microservices ownership).
- Reference Tables (`users`, `concerts`, `ticket_categories`, `audit_logs`) disimpan pada
  Coordinator/Reference DB.
- Sharded Transactional Tables (`orders`, `tickets`) dikelola melalui `shard_manager.py`
  yang mempartisi data ke beberapa shard berdasarkan `concert_id` / consistent hash dan
  mendukung Dynamic Auto Scale-Out & Scale-In Shard.
"""

import logging
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from services.common.config import Config

logger = logging.getLogger("ticketwar.db")

_pg_pool = None
_init_lock = threading.Lock()
_initialized = False


# ---------------------------------------------------------------------------
#  SQLite Reference DB Path
# ---------------------------------------------------------------------------

def get_reference_sqlite_path() -> Path:
    ref_dir = Config.DATA_DIR / "reference"
    ref_dir.mkdir(parents=True, exist_ok=True)
    return ref_dir / "coordinator.db"


def _connect_sqlite(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=15000;")
    return conn


# ---------------------------------------------------------------------------
#  PostgreSQL Pool (supports psycopg2 or psycopg v3)
# ---------------------------------------------------------------------------

def _get_pg_connection():
    global _pg_pool
    try:
        import psycopg2
        from psycopg2 import pool

        if _pg_pool is None:
            _pg_pool = pool.ThreadedConnectionPool(
                minconn=2,
                maxconn=10,
                host=Config.POSTGRES_HOST,
                port=Config.POSTGRES_PORT,
                user=Config.POSTGRES_USER,
                password=Config.POSTGRES_PASSWORD,
                dbname=Config.POSTGRES_DB,
            )
        return _pg_pool.getconn(), "psycopg2"
    except ImportError:
        import psycopg

        conn = psycopg.connect(
            host=Config.POSTGRES_HOST,
            port=Config.POSTGRES_PORT,
            user=Config.POSTGRES_USER,
            password=Config.POSTGRES_PASSWORD,
            dbname=Config.POSTGRES_DB,
        )
        return conn, "psycopg3"


def _release_pg_connection(conn, driver: str) -> None:
    if conn is None:
        return
    if driver == "psycopg2" and _pg_pool is not None:
        _pg_pool.putconn(conn)
    else:
        conn.close()


# ---------------------------------------------------------------------------
#  Uniform Query Wrapper (normalizes %s vs ? placeholders)
# ---------------------------------------------------------------------------

def adapt_sql(sql: str, is_sqlite: bool) -> str:
    if is_sqlite:
        return sql.replace("%s", "?")
    return sql


@contextmanager
def reference_db_cursor(commit: bool = False):
    """Yield `(conn, cursor, is_sqlite)` on the Reference/Coordinator database."""
    ensure_initialized()
    if Config.DB_BACKEND == "sqlite":
        conn = _connect_sqlite(get_reference_sqlite_path())
        cur = conn.cursor()
        try:
            if commit:
                conn.execute("BEGIN IMMEDIATE")
            yield conn, cur, True
            if commit:
                conn.execute("COMMIT")
        except Exception:
            if commit:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
            raise
        finally:
            conn.close()
    else:
        conn, driver = _get_pg_connection()
        cur = conn.cursor()
        try:
            yield conn, cur, False
            if commit:
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
            _release_pg_connection(conn, driver)


# ---------------------------------------------------------------------------
#  Schema Initialization & Seed Data (idempotent)
# ---------------------------------------------------------------------------

_SQLITE_REF_DDL = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL,
    email         TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'customer',
    is_active     INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS concerts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    organizer_id  INTEGER NOT NULL,
    title         TEXT NOT NULL,
    artist        TEXT NOT NULL,
    venue         TEXT NOT NULL,
    concert_date  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'published'
);

CREATE TABLE IF NOT EXISTS ticket_categories (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    concert_id      INTEGER NOT NULL,
    category_name   TEXT NOT NULL,
    price           REAL NOT NULL,
    total_quota     INTEGER NOT NULL,
    available_quota INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER,
    action      TEXT NOT NULL,
    table_name  TEXT,
    record_id   INTEGER,
    ip_address  TEXT,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
"""

_SEED_USERS = [
    (1, "admin", "admin@ticketwar.id", "$2b$12$fHKjpGJuqJefYiYrv5Qs2uoYucnrIqBaFYKAx4NoYgwdpi/EG4zVq", "admin"),
    (2, "eo_coldplay", "eo@ticketwar.id", "$2b$12$D9qATXt9QhAny6DMsvRZ3O2WOpKgydv2QD0mBwYUO8/KGvMsXYy3i", "eo"),
    (3, "johndoe", "johndoe@email.com", "$2b$12$8ssOkbmH3cnuKOBUI/.RzOd2OPY/Ugs6591j9Wqtb1SBV89uVitLK", "customer"),
]

# 2 Konser seed: ID 1 (ganjil -> Shard 1), ID 2 (genap -> Shard 2) sesuai Dokumen Bab 2.2!
_SEED_CONCERTS = [
    (1, 2, "Coldplay Music of the Spheres", "Coldplay", "Gelora Bung Karno Stadium, Jakarta", "2026-11-15T19:00:00+07:00", "published"),
    (2, 2, "Taylor Swift The Eras Tour", "Taylor Swift", "Jakarta International Stadium, Jakarta", "2026-12-20T19:30:00+07:00", "published"),
]

_SEED_CATEGORIES = [
    (1, 1, "CAT 1", 1500000.00, 100, 100),
    (2, 1, "VIP", 3500000.00, 50, 50),
    (3, 2, "FESTIVAL A", 1800000.00, 100, 100),
    (4, 2, "VVIP FLOOR", 4200000.00, 50, 50),
]


def ensure_initialized() -> None:
    global _initialized
    if _initialized:
        return
    with _init_lock:
        if _initialized:
            return
        if Config.DB_BACKEND == "sqlite":
            conn = _connect_sqlite(get_reference_sqlite_path())
            try:
                conn.executescript(_SQLITE_REF_DDL)
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM users")
                if cur.fetchone()[0] == 0:
                    conn.execute("BEGIN IMMEDIATE")
                    for u in _SEED_USERS:
                        cur.execute(
                            "INSERT OR IGNORE INTO users (id, username, email, password_hash, role) VALUES (?, ?, ?, ?, ?)",
                            u,
                        )
                    for c in _SEED_CONCERTS:
                        cur.execute(
                            "INSERT OR IGNORE INTO concerts (id, organizer_id, title, artist, venue, concert_date, status) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            c,
                        )
                    for cat in _SEED_CATEGORIES:
                        cur.execute(
                            "INSERT OR IGNORE INTO ticket_categories (id, concert_id, category_name, price, total_quota, available_quota) VALUES (?, ?, ?, ?, ?, ?)",
                            cat,
                        )
                    conn.execute("COMMIT")
                    logger.info("Initialized SQLite reference DB with seed data")
            finally:
                conn.close()
        _initialized = True


def fetch_reference_snapshot() -> dict[str, Any]:
    """Export all Reference DB tables for DRP Cross-Node Sync (PC 1 -> PC 2)."""
    with reference_db_cursor(commit=False) as (_conn, cur, is_sqlite):
        tables = {}
        for tbl in ("users", "concerts", "ticket_categories", "audit_logs"):
            cur.execute(f"SELECT * FROM {tbl} ORDER BY id")
            cols = [d[0] for d in cur.description]
            rows = []
            for r in cur.fetchall():
                item = {}
                for idx, col in enumerate(cols):
                    val = r[idx]
                    item[col] = val.isoformat() if hasattr(val, "isoformat") else (float(val) if type(val).__name__ == "Decimal" else val)
                rows.append(item)
            tables[tbl] = rows
        return tables


def apply_reference_snapshot(tables: dict[str, list[dict]]) -> dict[str, int]:
    """Apply replicated Reference DB tables on Backup PC (idempotent upsert)."""
    counts = {}
    with reference_db_cursor(commit=True) as (_conn, cur, is_sqlite):
        for u in tables.get("users", []):
            sql = (
                "INSERT OR REPLACE INTO users (id, username, email, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
                if is_sqlite
                else """
                INSERT INTO users (id, username, email, password_hash, role, is_active, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    username=EXCLUDED.username, email=EXCLUDED.email,
                    password_hash=EXCLUDED.password_hash, role=EXCLUDED.role,
                    is_active=EXCLUDED.is_active
                """
            )
            cur.execute(sql, (u["id"], u["username"], u["email"], u["password_hash"], u["role"], bool(u["is_active"]), u["created_at"]))
        counts["users"] = len(tables.get("users", []))

        for c in tables.get("concerts", []):
            sql = (
                "INSERT OR REPLACE INTO concerts (id, organizer_id, title, artist, venue, concert_date, status) VALUES (?, ?, ?, ?, ?, ?, ?)"
                if is_sqlite
                else """
                INSERT INTO concerts (id, organizer_id, title, artist, venue, concert_date, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    title=EXCLUDED.title, artist=EXCLUDED.artist,
                    venue=EXCLUDED.venue, concert_date=EXCLUDED.concert_date,
                    status=EXCLUDED.status
                """
            )
            cur.execute(sql, (c["id"], c["organizer_id"], c["title"], c["artist"], c["venue"], c["concert_date"], c["status"]))
        counts["concerts"] = len(tables.get("concerts", []))

        for cat in tables.get("ticket_categories", []):
            sql = (
                "INSERT OR REPLACE INTO ticket_categories (id, concert_id, category_name, price, total_quota, available_quota) VALUES (?, ?, ?, ?, ?, ?)"
                if is_sqlite
                else """
                INSERT INTO ticket_categories (id, concert_id, category_name, price, total_quota, available_quota)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    available_quota=EXCLUDED.available_quota, total_quota=EXCLUDED.total_quota,
                    price=EXCLUDED.price
                """
            )
            cur.execute(sql, (cat["id"], cat["concert_id"], cat["category_name"], cat["price"], cat["total_quota"], cat["available_quota"]))
        counts["ticket_categories"] = len(tables.get("ticket_categories", []))

        for a in tables.get("audit_logs", []):
            sql = (
                "INSERT OR REPLACE INTO audit_logs (id, user_id, action, table_name, record_id, ip_address, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
                if is_sqlite
                else """
                INSERT INTO audit_logs (id, user_id, action, table_name, record_id, ip_address, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """
            )
            cur.execute(sql, (a["id"], a["user_id"], a["action"], a["table_name"], a["record_id"], a["ip_address"], a["created_at"]))
        counts["audit_logs"] = len(tables.get("audit_logs", []))

    return counts
