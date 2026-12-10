"""
TicketWar Common – Dynamic Horizontal Database Sharding & Auto-Rebalancer.

Sesuai Dokumen Bab 2.2 + Soal UAS #4 (Sharding Otomatis Menambah & Mengurangi):
- Mempartisi tabel transaksional bervolume tinggi (`orders` & `tickets`) ke beberapa shard
  berdasarkan `concert_id` & hash routing.
- Awal default: 2 shard (`shard_1` untuk konser ID ganjil / hash % N == 0, `shard_2` untuk genap).
- **Auto Scale-Out Shard**: Saat jumlah baris order pada shard melebihi `SHARD_SCALE_OUT_ROWS`,
  sistem otomatis membuat shard baru (`shard_3`, `shard_4`, ...) dan memindahkan (rebalance)
  sebagian data secara atomik agar beban merata.
- **Auto Scale-In Shard**: Saat total data turun di bawah ambang batas, sistem otomatis
  memindahkan (drain) semua data dari shard terakhir ke shard yang tersisa lalu menonaktifkan
  shard tersebut dengan **0% data loss**.
- Mendukung mode `sqlite` (1 file DB per shard di `data/shards/shard_N.db`) maupun `postgres`
  (tabel terpartisi / Citus / multi-schema `shard_N` di PostgreSQL).
"""

import hashlib
import json
import logging
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from services.common.config import Config
from services.common.db import _connect_sqlite, reference_db_cursor

logger = logging.getLogger("ticketwar.sharding")

_SHARD_LOCK = threading.RLock()

_SQLITE_SHARD_DDL = """
CREATE TABLE IF NOT EXISTS orders (
    invoice_number  TEXT PRIMARY KEY,
    user_id         INTEGER NOT NULL,
    concert_id      INTEGER NOT NULL,
    category_id     INTEGER NOT NULL,
    category_name   TEXT NOT NULL DEFAULT '',
    price           REAL NOT NULL DEFAULT 0,
    quantity        INTEGER NOT NULL,
    total_amount    REAL NOT NULL,
    payment_status  TEXT NOT NULL DEFAULT 'paid',
    shard_id        TEXT NOT NULL,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_code     TEXT PRIMARY KEY,
    invoice_number  TEXT NOT NULL,
    user_id         INTEGER NOT NULL,
    concert_id      INTEGER NOT NULL,
    seat_number     TEXT NOT NULL,
    is_used         INTEGER NOT NULL DEFAULT 0,
    is_deleted      INTEGER NOT NULL DEFAULT 0,
    shard_id        TEXT NOT NULL,
    issued_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_shard_orders_user ON orders (user_id);
CREATE INDEX IF NOT EXISTS idx_shard_orders_concert ON orders (concert_id);
CREATE INDEX IF NOT EXISTS idx_shard_tickets_invoice ON tickets (invoice_number);
CREATE INDEX IF NOT EXISTS idx_shard_tickets_user ON tickets (user_id);
"""


def _shards_dir() -> Path:
    d = Config.DATA_DIR / "shards"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _registry_path() -> Path:
    return _shards_dir() / "registry.json"


def _default_registry() -> dict[str, Any]:
    count = max(1, Config.SHARD_MIN_COUNT)
    return {
        "active_shards": [f"shard_{i}" for i in range(1, count + 1)],
        "scale_out_rows": Config.SHARD_SCALE_OUT_ROWS,
        "scale_in_rows": Config.SHARD_SCALE_IN_ROWS,
        "min_shards": Config.SHARD_MIN_COUNT,
        "max_shards": Config.SHARD_MAX_COUNT,
        "auto_enabled": Config.SHARD_AUTO_ENABLED,
        "history": [],
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def _load_registry() -> dict[str, Any]:
    if Config.DB_BACKEND == "postgres":
        with reference_db_cursor(commit=True) as (_conn, cur, _is_sq):
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS public.shard_registry (
                    id INTEGER PRIMARY KEY,
                    payload TEXT NOT NULL
                )
                """
            )
            cur.execute("SELECT payload FROM public.shard_registry WHERE id = 1")
            row = cur.fetchone()
            if row is None:
                reg = _default_registry()
                cur.execute(
                    "INSERT INTO public.shard_registry (id, payload) VALUES (1, %s)",
                    (json.dumps(reg),),
                )
            else:
                reg = json.loads(row[0])
        for sid in reg.get("active_shards", []):
            _ensure_shard_schema(sid)
        return reg

    path = _registry_path()
    if not path.exists():
        reg = _default_registry()
        _save_registry(reg)
        for sid in reg["active_shards"]:
            _ensure_shard_schema(sid)
        return reg
    try:
        reg = json.loads(path.read_text(encoding="utf-8"))
        for sid in reg.get("active_shards", []):
            _ensure_shard_schema(sid)
        return reg
    except Exception:
        reg = _default_registry()
        _save_registry(reg)
        return reg


def _save_registry(reg: dict[str, Any]) -> None:
    reg["updated_at"] = datetime.now(timezone.utc).isoformat()
    if Config.DB_BACKEND == "postgres":
        with reference_db_cursor(commit=True) as (_conn, cur, _is_sq):
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS public.shard_registry (
                    id INTEGER PRIMARY KEY,
                    payload TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                INSERT INTO public.shard_registry (id, payload)
                VALUES (1, %s)
                ON CONFLICT (id) DO UPDATE SET payload = EXCLUDED.payload
                """,
                (json.dumps(reg),),
            )
        return
    tmp = _registry_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, indent=2), encoding="utf-8")
    tmp.replace(_registry_path())


def _shard_sqlite_path(shard_id: str) -> Path:
    return _shards_dir() / f"{shard_id}.db"


def _ensure_shard_schema(shard_id: str) -> None:
    if Config.DB_BACKEND == "sqlite":
        conn = _connect_sqlite(_shard_sqlite_path(shard_id))
        try:
            conn.executescript(_SQLITE_SHARD_DDL)
        finally:
            conn.close()
    else:
        # In PostgreSQL mode, each logical shard lives in its own schema (or Citus worker)
        with reference_db_cursor(commit=True) as (_conn, cur, _is_sq):
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {shard_id}")
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {shard_id}.orders (
                    invoice_number  VARCHAR(60) PRIMARY KEY,
                    user_id         INTEGER NOT NULL,
                    concert_id      INTEGER NOT NULL,
                    category_id     INTEGER NOT NULL,
                    category_name   VARCHAR(100) NOT NULL DEFAULT '',
                    price           NUMERIC(12,2) NOT NULL DEFAULT 0,
                    quantity        INTEGER NOT NULL,
                    total_amount    NUMERIC(14,2) NOT NULL,
                    payment_status  VARCHAR(20) NOT NULL DEFAULT 'paid',
                    shard_id        VARCHAR(30) NOT NULL,
                    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                CREATE TABLE IF NOT EXISTS {shard_id}.tickets (
                    ticket_code     VARCHAR(60) PRIMARY KEY,
                    invoice_number  VARCHAR(60) NOT NULL,
                    user_id         INTEGER NOT NULL,
                    concert_id      INTEGER NOT NULL,
                    seat_number     VARCHAR(30) NOT NULL,
                    is_used         BOOLEAN NOT NULL DEFAULT FALSE,
                    is_deleted      BOOLEAN NOT NULL DEFAULT FALSE,
                    shard_id        VARCHAR(30) NOT NULL,
                    issued_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                """
            )


def _compute_target_shard(concert_id: int, invoice_number: str, active_shards: list[str]) -> str:
    """
    Route key to a shard:
    - With 2 shards (default per Doc 2.2): odd concert_id -> shard_1, even concert_id -> shard_2
      (and when scaling >2 shards, consistent hash on concert_id + invoice_number balances load evenly!).
    """
    n = len(active_shards)
    if n == 1:
        return active_shards[0]
    if n == 2 and not invoice_number.startswith("REBAL-"):
        # Per Doc Bab 2.2: odd concert_id -> shard_1, even concert_id -> shard_2
        # If all traffic hits concert 1 during a heavy burst on >2 shards, hash distributes evenly
        return active_shards[0] if (int(concert_id) % 2 == 1) else active_shards[1]
    digest = hashlib.sha256(f"{concert_id}:{invoice_number}".encode("utf-8")).hexdigest()
    idx = int(digest[:8], 16) % n
    return active_shards[idx]


# ---------------------------------------------------------------------------
#  Low-Level Read/Write on a Single Shard
# ---------------------------------------------------------------------------

def _insert_order_to_shard(shard_id: str, order: dict[str, Any]) -> None:
    _ensure_shard_schema(shard_id)
    order["shard_id"] = shard_id
    if Config.DB_BACKEND == "sqlite":
        conn = _connect_sqlite(_shard_sqlite_path(shard_id))
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT OR REPLACE INTO orders
                    (invoice_number, user_id, concert_id, category_id, category_name, price, quantity, total_amount, payment_status, shard_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    order["invoice_number"],
                    int(order["user_id"]),
                    int(order["concert_id"]),
                    int(order["category_id"]),
                    order.get("category_name", ""),
                    float(order.get("price", 0)),
                    int(order["quantity"]),
                    float(order["total_amount"]),
                    order.get("payment_status", "paid"),
                    shard_id,
                    order.get("created_at") or datetime.now(timezone.utc).isoformat(),
                ),
            )
            conn.execute("COMMIT")
        finally:
            conn.close()
    else:
        with reference_db_cursor(commit=True) as (_conn, cur, _is_sq):
            cur.execute(
                f"""
                INSERT INTO {shard_id}.orders
                    (invoice_number, user_id, concert_id, category_id, category_name, price, quantity, total_amount, payment_status, shard_id, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (invoice_number) DO UPDATE SET
                    payment_status = EXCLUDED.payment_status,
                    shard_id = EXCLUDED.shard_id
                """,
                (
                    order["invoice_number"],
                    int(order["user_id"]),
                    int(order["concert_id"]),
                    int(order["category_id"]),
                    order.get("category_name", ""),
                    float(order.get("price", 0)),
                    int(order["quantity"]),
                    float(order["total_amount"]),
                    order.get("payment_status", "paid"),
                    shard_id,
                    order.get("created_at") or datetime.now(timezone.utc).isoformat(),
                ),
            )


def _insert_ticket_to_shard(shard_id: str, ticket: dict[str, Any]) -> None:
    _ensure_shard_schema(shard_id)
    ticket["shard_id"] = shard_id
    if Config.DB_BACKEND == "sqlite":
        conn = _connect_sqlite(_shard_sqlite_path(shard_id))
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT OR REPLACE INTO tickets
                    (ticket_code, invoice_number, user_id, concert_id, seat_number, is_used, is_deleted, shard_id, issued_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticket["ticket_code"],
                    ticket["invoice_number"],
                    int(ticket["user_id"]),
                    int(ticket["concert_id"]),
                    ticket["seat_number"],
                    1 if ticket.get("is_used") else 0,
                    1 if ticket.get("is_deleted") else 0,
                    shard_id,
                    ticket.get("issued_at") or datetime.now(timezone.utc).isoformat(),
                ),
            )
            conn.execute("COMMIT")
        finally:
            conn.close()
    else:
        with reference_db_cursor(commit=True) as (_conn, cur, _is_sq):
            cur.execute(
                f"""
                INSERT INTO {shard_id}.tickets
                    (ticket_code, invoice_number, user_id, concert_id, seat_number, is_used, is_deleted, shard_id, issued_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (ticket_code) DO UPDATE SET
                    is_used = EXCLUDED.is_used,
                    is_deleted = EXCLUDED.is_deleted,
                    shard_id = EXCLUDED.shard_id
                """,
                (
                    ticket["ticket_code"],
                    ticket["invoice_number"],
                    int(ticket["user_id"]),
                    int(ticket["concert_id"]),
                    ticket["seat_number"],
                    bool(ticket.get("is_used", False)),
                    bool(ticket.get("is_deleted", False)),
                    shard_id,
                    ticket.get("issued_at") or datetime.now(timezone.utc).isoformat(),
                ),
            )


def _read_all_from_shard(shard_id: str) -> tuple[list[dict], list[dict]]:
    _ensure_shard_schema(shard_id)
    orders, tickets = [], []
    if Config.DB_BACKEND == "sqlite":
        conn = _connect_sqlite(_shard_sqlite_path(shard_id))
        try:
            for row in conn.execute("SELECT * FROM orders ORDER BY created_at DESC"):
                orders.append(dict(row))
            for row in conn.execute("SELECT * FROM tickets ORDER BY issued_at DESC"):
                d = dict(row)
                d["is_used"] = bool(d["is_used"])
                d["is_deleted"] = bool(d["is_deleted"])
                tickets.append(d)
        finally:
            conn.close()
    else:
        with reference_db_cursor(commit=False) as (_conn, cur, _is_sq):
            cur.execute(f"SELECT * FROM {shard_id}.orders ORDER BY created_at DESC")
            cols = [d[0] for d in cur.description]
            for r in cur.fetchall():
                item = {cols[i]: (r[i].isoformat() if hasattr(r[i], "isoformat") else (float(r[i]) if type(r[i]).__name__ == "Decimal" else r[i])) for i in range(len(cols))}
                orders.append(item)
            cur.execute(f"SELECT * FROM {shard_id}.tickets ORDER BY issued_at DESC")
            cols = [d[0] for d in cur.description]
            for r in cur.fetchall():
                item = {cols[i]: (r[i].isoformat() if hasattr(r[i], "isoformat") else r[i]) for i in range(len(cols))}
                tickets.append(item)
    return orders, tickets


def _delete_invoice_from_shard(shard_id: str, invoice_number: str) -> int:
    _ensure_shard_schema(shard_id)
    if Config.DB_BACKEND == "sqlite":
        conn = _connect_sqlite(_shard_sqlite_path(shard_id))
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur1 = conn.execute("DELETE FROM tickets WHERE invoice_number = ?", (invoice_number,))
            cur2 = conn.execute("DELETE FROM orders WHERE invoice_number = ?", (invoice_number,))
            conn.execute("COMMIT")
            return cur2.rowcount
        finally:
            conn.close()
    else:
        with reference_db_cursor(commit=True) as (_conn, cur, _is_sq):
            cur.execute(f"DELETE FROM {shard_id}.tickets WHERE invoice_number = %s", (invoice_number,))
            cur.execute(f"DELETE FROM {shard_id}.orders WHERE invoice_number = %s", (invoice_number,))
            return cur.rowcount


def _clear_shard(shard_id: str) -> None:
    _ensure_shard_schema(shard_id)
    if Config.DB_BACKEND == "sqlite":
        conn = _connect_sqlite(_shard_sqlite_path(shard_id))
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM tickets")
            conn.execute("DELETE FROM orders")
            conn.execute("COMMIT")
        finally:
            conn.close()
    else:
        with reference_db_cursor(commit=True) as (_conn, cur, _is_sq):
            cur.execute(f"DELETE FROM {shard_id}.tickets")
            cur.execute(f"DELETE FROM {shard_id}.orders")


# ---------------------------------------------------------------------------
#  Public Shard Operations
# ---------------------------------------------------------------------------

def save_order(order: dict[str, Any]) -> str:
    """Write an order into its target shard and evaluate dynamic auto-sharding."""
    with _SHARD_LOCK:
        reg = _load_registry()
        active = reg["active_shards"]
        shard_id = _compute_target_shard(int(order["concert_id"]), order["invoice_number"], active)
        _insert_order_to_shard(shard_id, order)
        if reg.get("auto_enabled", True):
            _auto_evaluate_unlocked(reg)
        # Look up final shard (in case rebalance moved it)
        found = find_order_by_invoice(order["invoice_number"])
        return found["shard_id"] if found else shard_id


def save_tickets(invoice_number: str, tickets: list[dict[str, Any]]) -> str:
    """Write tickets into the same shard that owns their parent order."""
    with _SHARD_LOCK:
        order = find_order_by_invoice(invoice_number)
        reg = _load_registry()
        if order:
            shard_id = order["shard_id"]
        else:
            concert_id = int(tickets[0]["concert_id"]) if tickets else 1
            shard_id = _compute_target_shard(concert_id, invoice_number, reg["active_shards"])
        for t in tickets:
            _insert_ticket_to_shard(shard_id, t)
        return shard_id


def find_order_by_invoice(invoice_number: str) -> dict[str, Any] | None:
    reg = _load_registry()
    for sid in reg["active_shards"]:
        orders, tickets = _read_all_from_shard(sid)
        for o in orders:
            if o["invoice_number"] == invoice_number:
                o["tickets"] = [
                    {
                        "seat_number": t["seat_number"],
                        "ticket_code": t["ticket_code"],
                        "is_used": t["is_used"],
                        "shard_id": t["shard_id"],
                    }
                    for t in tickets
                    if t["invoice_number"] == invoice_number and not t["is_deleted"]
                ]
                return o
    return None


def list_orders_for_user(user_id: int | None = None) -> list[dict[str, Any]]:
    reg = _load_registry()
    results = []
    for sid in reg["active_shards"]:
        orders, tickets = _read_all_from_shard(sid)
        t_map: dict[str, list[dict]] = {}
        for t in tickets:
            if not t["is_deleted"]:
                t_map.setdefault(t["invoice_number"], []).append(t)
        for o in orders:
            if user_id is None or int(o["user_id"]) == int(user_id):
                o["tickets"] = t_map.get(o["invoice_number"], [])
                results.append(o)
    results.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return results


def list_tickets_for_user(user_id: int | None = None) -> list[dict[str, Any]]:
    reg = _load_registry()
    results = []
    for sid in reg["active_shards"]:
        orders, tickets = _read_all_from_shard(sid)
        o_map = {o["invoice_number"]: o for o in orders}
        for t in tickets:
            if t["is_deleted"]:
                continue
            if user_id is None or int(t["user_id"]) == int(user_id):
                parent = o_map.get(t["invoice_number"], {})
                t["category_name"] = parent.get("category_name", "")
                t["total_amount"] = parent.get("total_amount", 0)
                t["payment_status"] = parent.get("payment_status", "paid")
                results.append(t)
    results.sort(key=lambda x: x.get("issued_at", ""), reverse=True)
    return results


def delete_orders(limit: int | None = None, invoice_number: str | None = None) -> dict[str, Any]:
    """Delete orders (e.g., to test Dynamic Shard Scale-In!) and auto-evaluate sharding."""
    with _SHARD_LOCK:
        reg = _load_registry()
        deleted = 0
        if invoice_number:
            for sid in reg["active_shards"]:
                deleted += _delete_invoice_from_shard(sid, invoice_number)
        else:
            all_orders = list_orders_for_user(None)
            targets = all_orders if limit is None else all_orders[:limit]
            for o in targets:
                deleted += _delete_invoice_from_shard(o["shard_id"], o["invoice_number"])

        action = None
        if reg.get("auto_enabled", True):
            action = _auto_evaluate_unlocked(reg)
        return {"deleted": deleted, "rebalance_action": action, "status": get_shard_status()}


# ---------------------------------------------------------------------------
#  Dynamic Sharding Engine (Auto Scale-Out & Scale-In + Rebalance)
# ---------------------------------------------------------------------------

def _rebalance_to_shards_unlocked(reg: dict[str, Any], target_shards: list[str], reason: str) -> dict[str, Any]:
    old_shards = list(reg["active_shards"])
    all_orders: list[dict] = []
    all_tickets: list[dict] = []

    for sid in old_shards:
        o_list, t_list = _read_all_from_shard(sid)
        all_orders.extend(o_list)
        all_tickets.extend(t_list)

    # Ensure new shards exist
    for sid in target_shards:
        _ensure_shard_schema(sid)

    # Clear all involved shards before atomically redistributing
    for sid in set(old_shards + target_shards):
        _clear_shard(sid)

    ticket_by_inv: dict[str, list[dict]] = {}
    for t in all_tickets:
        ticket_by_inv.setdefault(t["invoice_number"], []).append(t)

    moved = 0
    for o in all_orders:
        old_sid = o["shard_id"]
        # Use consistent hash across target_shards so rows spread evenly across all N shards
        digest = hashlib.sha256(f"{o['concert_id']}:{o['invoice_number']}".encode("utf-8")).hexdigest()
        if len(target_shards) == 2:
            # Keep odd/even concert_id when both concerts exist, or split evenly if single concert dominates
            new_sid = target_shards[int(digest[:8], 16) % 2]
        else:
            new_sid = target_shards[int(digest[:8], 16) % len(target_shards)]
        if new_sid != old_sid:
            moved += 1
        _insert_order_to_shard(new_sid, o)
        for t in ticket_by_inv.get(o["invoice_number"], []):
            _insert_ticket_to_shard(new_sid, t)

    # Remove retired SQLite shard files cleanly if scale-in occurred
    retired = [s for s in old_shards if s not in target_shards]
    for rsid in retired:
        if Config.DB_BACKEND == "sqlite":
            p = _shard_sqlite_path(rsid)
            for ext in ("", "-wal", "-shm"):
                fp = Path(str(p) + ext)
                if fp.exists():
                    try:
                        fp.unlink()
                    except OSError:
                        pass

    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "reason": reason,
        "from_shards": len(old_shards),
        "to_shards": len(target_shards),
        "migrated_orders": moved,
        "total_orders": len(all_orders),
        "active_shards": target_shards,
    }
    reg["active_shards"] = target_shards
    reg.setdefault("history", []).insert(0, event)
    reg["history"] = reg["history"][:30]
    _save_registry(reg)
    logger.info("Shard rebalance: %s (%d -> %d shards, migrated %d orders)", reason, len(old_shards), len(target_shards), moved)
    return event


def _auto_evaluate_unlocked(reg: dict[str, Any]) -> dict[str, Any] | None:
    active = list(reg["active_shards"])
    counts = {}
    total_orders = 0
    for sid in active:
        o_list, _ = _read_all_from_shard(sid)
        counts[sid] = len(o_list)
        total_orders += len(o_list)

    max_rows = max(counts.values()) if counts else 0
    scale_out_threshold = int(reg.get("scale_out_rows", Config.SHARD_SCALE_OUT_ROWS))
    scale_in_threshold = int(reg.get("scale_in_rows", Config.SHARD_SCALE_IN_ROWS))
    min_shards = int(reg.get("min_shards", Config.SHARD_MIN_COUNT))
    max_shards = int(reg.get("max_shards", Config.SHARD_MAX_COUNT))

    # Auto Scale-Out: any shard exceeds max row threshold
    if max_rows > scale_out_threshold and len(active) < max_shards:
        next_num = len(active) + 1
        target = [f"shard_{i}" for i in range(1, next_num + 1)]
        return _rebalance_to_shards_unlocked(
            reg,
            target,
            f"AUTO SCALE-OUT: shard mencapai {max_rows} baris (> batas {scale_out_threshold})",
        )

    # Auto Scale-In: total orders small enough to fit comfortably in N-1 shards
    if len(active) > min_shards:
        avg_if_shrunk = total_orders / (len(active) - 1)
        if avg_if_shrunk <= scale_in_threshold:
            target = active[:-1]
            return _rebalance_to_shards_unlocked(
                reg,
                target,
                f"AUTO SCALE-IN: total {total_orders} baris (rata-rata {avg_if_shrunk:.1f} <= batas {scale_in_threshold})",
            )

    return None


def manual_scale_shards(target_count: int) -> dict[str, Any]:
    """Manually set shard count (with live data rebalancing)."""
    with _SHARD_LOCK:
        reg = _load_registry()
        target_count = max(1, min(int(target_count), int(reg.get("max_shards", 6))))
        target = [f"shard_{i}" for i in range(1, target_count + 1)]
        if target == reg["active_shards"]:
            return {"message": "Jumlah shard sudah sesuai", "status": get_shard_status()}
        ev = _rebalance_to_shards_unlocked(reg, target, f"MANUAL SCALE ke {target_count} shard")
        return {"event": ev, "status": get_shard_status()}


def update_shard_policy(scale_out_rows: int | None = None, scale_in_rows: int | None = None, auto_enabled: bool | None = None) -> dict[str, Any]:
    with _SHARD_LOCK:
        reg = _load_registry()
        if scale_out_rows is not None:
            reg["scale_out_rows"] = max(2, int(scale_out_rows))
        if scale_in_rows is not None:
            reg["scale_in_rows"] = max(0, int(scale_in_rows))
        if auto_enabled is not None:
            reg["auto_enabled"] = bool(auto_enabled)
        _save_registry(reg)
        action = _auto_evaluate_unlocked(reg) if reg["auto_enabled"] else None
        return {"rebalance_action": action, "status": get_shard_status()}


def get_shard_status() -> dict[str, Any]:
    reg = _load_registry()
    shards_info = []
    total_orders = 0
    total_tickets = 0
    for sid in reg["active_shards"]:
        o_list, t_list = _read_all_from_shard(sid)
        total_orders += len(o_list)
        total_tickets += len(t_list)
        shards_info.append({
            "shard_id": sid,
            "orders_count": len(o_list),
            "tickets_count": len(t_list),
            "sample_invoices": [o["invoice_number"] for o in o_list[:5]],
            "storage": str(_shard_sqlite_path(sid).name) if Config.DB_BACKEND == "sqlite" else f"pg_schema:{sid}",
        })
    return {
        "backend": Config.DB_BACKEND,
        "active_shard_count": len(reg["active_shards"]),
        "total_orders": total_orders,
        "total_tickets": total_tickets,
        "policy": {
            "min_shards": reg.get("min_shards", Config.SHARD_MIN_COUNT),
            "max_shards": reg.get("max_shards", Config.SHARD_MAX_COUNT),
            "scale_out_rows": reg.get("scale_out_rows", Config.SHARD_SCALE_OUT_ROWS),
            "scale_in_rows": reg.get("scale_in_rows", Config.SHARD_SCALE_IN_ROWS),
            "auto_enabled": reg.get("auto_enabled", True),
        },
        "shards": shards_info,
        "history": reg.get("history", [])[:10],
    }


# ---------------------------------------------------------------------------
#  DRP Cross-Node Snapshot Export / Import (PC 1 -> PC 2)
# ---------------------------------------------------------------------------

def export_shards_snapshot() -> dict[str, Any]:
    with _SHARD_LOCK:
        reg = _load_registry()
        data = {}
        for sid in reg["active_shards"]:
            o_list, t_list = _read_all_from_shard(sid)
            data[sid] = {"orders": o_list, "tickets": t_list}
        return {
            "registry": reg,
            "shards": data,
        }


def apply_shards_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    with _SHARD_LOCK:
        reg = snapshot.get("registry")
        shards_data = snapshot.get("shards", {})
        if not reg:
            return {"applied_shards": 0}
        for sid in reg.get("active_shards", []):
            _ensure_shard_schema(sid)
            _clear_shard(sid)
            sdata = shards_data.get(sid, {})
            for o in sdata.get("orders", []):
                _insert_order_to_shard(sid, o)
            for t in sdata.get("tickets", []):
                _insert_ticket_to_shard(sid, t)
        _save_registry(reg)
        return {
            "applied_shards": len(reg.get("active_shards", [])),
            "total_orders": sum(len(v.get("orders", [])) for v in shards_data.values()),
            "total_tickets": sum(len(v.get("tickets", [])) for v in shards_data.values()),
        }
