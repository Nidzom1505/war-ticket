"""
TicketWar Common – Dual-Mode Redis Client (Redis 7 / Sentinel + Native Local Broker).

Sesuai Dokumen Bab 2.1 & 3.3:
- Mode 'redis': Koneksi ke Redis 7 Master/Replica atau Redis Sentinel (Docker/Production).
- Mode 'local': Koneksi ke Native HTTP Broker (native_runner/local_broker.py) agar bisa
  berjalan multi-proses di Windows tanpa perlu menginstal Redis Desktop/Docker.
"""

import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any

from services.common.config import Config

logger = logging.getLogger("ticketwar.redis")


class LocalBrokerClient:
    """HTTP-backed client with Redis-compatible API for native multi-process Windows mode."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def _call(self, op: str, payload: dict | None = None, timeout: float = 10.0) -> Any:
        data = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/op/{op}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                return body.get("result")
        except urllib.error.URLError as exc:
            raise ConnectionError(f"Local broker unreachable at {self.base_url}: {exc}") from exc

    def ping(self) -> bool:
        return bool(self._call("ping"))

    def exists(self, key: str) -> int:
        return int(self._call("exists", {"key": key}) or 0)

    def get(self, key: str) -> str | None:
        return self._call("get", {"key": key})

    def set(self, key: str, value: Any, ex: int | None = None, nx: bool = False, px: int | None = None) -> bool:
        return bool(self._call("set", {"key": key, "value": str(value), "ex": ex, "nx": nx, "px": px}))

    def delete(self, *keys: str) -> int:
        return int(self._call("delete", {"keys": list(keys)}) or 0)

    def incr(self, key: str) -> int:
        return int(self._call("incrby", {"key": key, "amount": 1}))

    def incrby(self, key: str, amount: int) -> int:
        return int(self._call("incrby", {"key": key, "amount": int(amount)}))

    def decrby(self, key: str, amount: int) -> int:
        return int(self._call("decrby", {"key": key, "amount": int(amount)}))

    def rpush(self, key: str, *values: str) -> int:
        return int(self._call("rpush", {"key": key, "values": [str(v) for v in values]}))

    def llen(self, key: str) -> int:
        return int(self._call("llen", {"key": key}) or 0)

    def blpop(self, key: str, timeout: int = 5) -> tuple[str, str] | None:
        res = self._call("blpop", {"key": key, "timeout": timeout}, timeout=timeout + 5)
        if res is None:
            return None
        return (res[0], res[1])

    def eval(self, _script: str, _numkeys: int, key: str, expected_val: str) -> int:
        # Supports CAS unlock pattern used by distributed seat lock
        return int(self._call("cas_del", {"key": key, "expected": str(expected_val)}) or 0)

    def keys(self, pattern: str = "*") -> list[str]:
        return list(self._call("keys", {"pattern": pattern}) or [])

    def flushdb(self) -> bool:
        return bool(self._call("flushdb"))

    def close(self) -> None:
        pass


_client = None


def get_redis_client():
    """Return singleton Redis (or LocalBroker) client."""
    global _client
    if _client is not None:
        return _client

    if Config.REDIS_BACKEND == "local":
        logger.info("Using LocalBrokerClient at %s", Config.LOCAL_BROKER_URL)
        _client = LocalBrokerClient(Config.LOCAL_BROKER_URL)
        return _client

    import redis

    if Config.REDIS_SENTINELS:
        from redis.sentinel import Sentinel

        sentinels = []
        for entry in Config.REDIS_SENTINELS.split(","):
            entry = entry.strip()
            if ":" in entry:
                h, p = entry.rsplit(":", 1)
                sentinels.append((h, int(p)))
        sentinel = Sentinel(sentinels, socket_timeout=2.0)
        _client = sentinel.master_for(Config.REDIS_MASTER_NAME, decode_responses=True)
        logger.info("Connected to Redis via Sentinel (%s)", Config.REDIS_SENTINELS)
    else:
        _client = redis.Redis(
            host=Config.REDIS_HOST,
            port=Config.REDIS_PORT,
            db=0,
            decode_responses=True,
            socket_connect_timeout=3,
        )
        logger.info("Connected to Redis at %s:%s", Config.REDIS_HOST, Config.REDIS_PORT)

    return _client


def wait_for_redis(max_attempts: int = 30) -> Any:
    client = get_redis_client()
    for attempt in range(1, max_attempts + 1):
        try:
            client.ping()
            return client
        except Exception as exc:
            logger.warning("Waiting for Redis/Broker (%d/%d): %s", attempt, max_attempts, exc)
            time.sleep(1)
    raise RuntimeError("Could not connect to Redis/Broker")
