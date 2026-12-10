"""
TicketWar Native Runner – Lightweight Redis-Compatible In-Memory Broker (local_broker.py).

Memungkinkan multi-proses API & Worker di Windows berjalan 100% TANPA Docker dan TANPA
install Redis Server, tetap mendukung:
- Atomic DECRBY / INCRBY (kuota tiket anti-overselling)
- FIFO Queue RPUSH / BLPOP / LLEN (`order_queue`)
- Distributed Seat Lock (`SET NX PX` + CAS unlock)
- TTL expiration otomatis
"""

import fnmatch
import json
import logging
import os
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [LOCAL-BROKER] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("ticketwar.local_broker")


class InMemoryStore:
    def __init__(self):
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._kv: dict[str, tuple[str, float | None]] = {}
        self._lists: dict[str, deque[str]] = {}

    def _prune_if_expired(self, key: str) -> None:
        item = self._kv.get(key)
        if item is not None:
            _val, exp = item
            if exp is not None and time.time() >= exp:
                del self._kv[key]

    def ping(self) -> bool:
        return True

    def exists(self, key: str) -> int:
        with self._lock:
            self._prune_if_expired(key)
            return 1 if (key in self._kv or (key in self._lists and len(self._lists[key]) > 0)) else 0

    def get(self, key: str) -> str | None:
        with self._lock:
            self._prune_if_expired(key)
            item = self._kv.get(key)
            return item[0] if item is not None else None

    def set(self, key: str, value: str, ex: int | None = None, nx: bool = False, px: int | None = None) -> bool:
        with self._lock:
            self._prune_if_expired(key)
            if nx and key in self._kv:
                return False
            exp = None
            if px is not None:
                exp = time.time() + (px / 1000.0)
            elif ex is not None:
                exp = time.time() + float(ex)
            self._kv[key] = (str(value), exp)
            return True

    def delete(self, keys: list[str]) -> int:
        with self._lock:
            count = 0
            for k in keys:
                if k in self._kv:
                    del self._kv[k]
                    count += 1
                if k in self._lists:
                    del self._lists[k]
                    count += 1
            return count

    def incrby(self, key: str, amount: int) -> int:
        with self._lock:
            self._prune_if_expired(key)
            cur = int(self._kv[key][0]) if key in self._kv else 0
            exp = self._kv[key][1] if key in self._kv else None
            nxt = cur + int(amount)
            self._kv[key] = (str(nxt), exp)
            return nxt

    def decrby(self, key: str, amount: int) -> int:
        return self.incrby(key, -int(amount))

    def rpush(self, key: str, values: list[str]) -> int:
        with self._cond:
            dq = self._lists.setdefault(key, deque())
            for v in values:
                dq.append(str(v))
            self._cond.notify_all()
            return len(dq)

    def llen(self, key: str) -> int:
        with self._lock:
            return len(self._lists.get(key, ()))

    def blpop(self, key: str, timeout: float = 5.0) -> list[str] | None:
        deadline = time.time() + max(0.1, float(timeout))
        with self._cond:
            while True:
                dq = self._lists.get(key)
                if dq and len(dq) > 0:
                    return [key, dq.popleft()]
                remaining = deadline - time.time()
                if remaining <= 0:
                    return None
                self._cond.wait(timeout=min(remaining, 0.5))

    def cas_del(self, key: str, expected: str) -> int:
        with self._lock:
            self._prune_if_expired(key)
            item = self._kv.get(key)
            if item is not None and item[0] == expected:
                del self._kv[key]
                return 1
            return 0

    def keys(self, pattern: str = "*") -> list[str]:
        with self._lock:
            now = time.time()
            expired = [k for k, (_, exp) in self._kv.items() if exp is not None and now >= exp]
            for k in expired:
                del self._kv[k]
            all_keys = set(self._kv.keys()) | set(self._lists.keys())
            return sorted(k for k in all_keys if fnmatch.fnmatch(k, pattern))

    def flushdb(self) -> bool:
        with self._lock:
            self._kv.clear()
            self._lists.clear()
            return True

    def stats(self) -> dict:
        with self._lock:
            return {
                "keys_count": len(self._kv),
                "order_queue_len": len(self._lists.get("order_queue", ())),
                "active_locks": sum(1 for k in self._kv if k.startswith("lock:seat:")),
            }


_STORE = InMemoryStore()


class BrokerHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # keep console clean

    def _send_json(self, code: int, body: dict):
        raw = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/health":
            self._send_json(200, {"status": "ok", **_STORE.stats()})
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            data = {}

        op = self.path.removeprefix("/op/")
        try:
            if op == "ping":
                res = _STORE.ping()
            elif op == "exists":
                res = _STORE.exists(data["key"])
            elif op == "get":
                res = _STORE.get(data["key"])
            elif op == "set":
                res = _STORE.set(data["key"], data["value"], ex=data.get("ex"), nx=bool(data.get("nx")), px=data.get("px"))
            elif op == "delete":
                res = _STORE.delete(data.get("keys", []))
            elif op == "incrby":
                res = _STORE.incrby(data["key"], int(data.get("amount", 1)))
            elif op == "decrby":
                res = _STORE.decrby(data["key"], int(data.get("amount", 1)))
            elif op == "rpush":
                res = _STORE.rpush(data["key"], data.get("values", []))
            elif op == "llen":
                res = _STORE.llen(data["key"])
            elif op == "blpop":
                res = _STORE.blpop(data["key"], timeout=float(data.get("timeout", 5)))
            elif op == "cas_del":
                res = _STORE.cas_del(data["key"], data["expected"])
            elif op == "keys":
                res = _STORE.keys(data.get("pattern", "*"))
            elif op == "flushdb":
                res = _STORE.flushdb()
            else:
                self._send_json(404, {"error": f"unknown op {op}"})
                return
            self._send_json(200, {"result": res})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})


def start_broker_server(host: str = "127.0.0.1", port: int = 6380) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), BrokerHandler)
    logger.info("Local Redis-compatible Broker listening on http://%s:%d", host, port)
    return server


if __name__ == "__main__":
    p = int(os.getenv("LOCAL_BROKER_PORT", 6380))
    srv = start_broker_server("127.0.0.1", p)
    srv.serve_forever()
