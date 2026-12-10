"""
TicketWar – Native Microservices Cluster Orchestrator, API Gateway, Load Balancer,
Edge CDN Cache, Dynamic Autoscaler & DRP Sync Agent (100% Tanpa Docker!).

Menjalankan seluruh arsitektur Dokumen Rancangan Cloud secara native di Windows/Linux:
  1. Local Redis-compatible Broker (:6380) – FIFO Queue, Atomic Quota, Distributed Lock
  2. 5 Microservices terpisah sebagai proses OS independen:
       - auth-service    (slot 1..5 -> port 5101..5105)
       - catalog-service (slot 1..5 -> port 5201..5205)
       - order-service   (slot 1..5 -> port 5301..5305)
       - ticket-service  (slot 1..5 -> port 5401..5405)
       - worker          (slot 1..15 -> port 5501..5515)
  3. Internal Mesh Router (:8081) – untuk komunikasi antar-service `/internal/*`
  4. Public API Gateway + Load Balancer + Edge CDN Cache (:8080):
       - Round-robin & passive failover ke replika sehat
       - Memblokir `/internal/*` dari publik (HTTP 404 sesuai Dokumen Bab 4.2)
       - Edge CDN Cache dengan header `X-Cache-Status: MISS|HIT`, `X-CDN-Edge`, `Cache-Control`
       - Menyajikan Frontend Vue 3 (`frontend/dist`) atau proxy ke Vite Dev Server
  5. Dynamic Autoscaler thread (scale-out & scale-in otomatis berdasarkan Queue/RPS/CPU)
  6. Cross-Node DRP Sync Agent (replikasi tiap 5 detik dari PC 1 ke PC 2)

Cara menjalankan:
  PC 1 (Primary):
    python native_runner/cluster.py --role primary --port 8080
  PC 2 (Backup/Failover):
    python native_runner/cluster.py --role backup --port 8080
  PC 1 dengan auto-sync ke PC 2:
    python native_runner/cluster.py --role primary --port 8080 --peer http://192.168.1.20:8080
"""

import argparse
import hashlib
import json
import logging
import mimetypes
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import psutil
import requests

# Ensure project root is importable
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from native_runner.local_broker import start_broker_server
from services.common.config import Config
from services.common.db import apply_reference_snapshot, ensure_initialized, fetch_reference_snapshot
from services.common.shard_manager import apply_shards_snapshot, export_shards_snapshot, get_shard_status

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [CLUSTER] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("ticketwar.cluster")

SERVICE_BASE_PORTS = {
    "auth": 5100,
    "catalog": 5200,
    "order": 5300,
    "ticket": 5400,
    "worker": 5500,
}

SERVICE_MAX_SLOTS = {
    "auth": 5,
    "catalog": 5,
    "order": 5,
    "ticket": 5,
    "worker": 15,
}


# ---------------------------------------------------------------------------
#  Edge CDN In-Memory Cache (Uji UAS #2)
# ---------------------------------------------------------------------------

class EdgeCDNCache:
    def __init__(self):
        self._lock = threading.RLock()
        self._store: dict[str, dict[str, Any]] = {}
        self.hits = 0
        self.misses = 0
        self.recent_events: deque[dict] = deque(maxlen=25)

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            if time.time() >= entry["expires_at"]:
                del self._store[key]
                return None
            self.hits += 1
            age = round(time.time() - entry["stored_at"], 1)
            self.recent_events.appendleft({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "path": key,
                "status": "HIT",
                "age_sec": age,
                "size_bytes": len(entry["body"]),
            })
            return {**entry, "age": age}

    def put(self, key: str, status: int, content_type: str, body: bytes, ttl: int, extra_headers: dict[str, str] | None = None) -> None:
        with self._lock:
            now = time.time()
            self.misses += 1
            self._store[key] = {
                "status": status,
                "content_type": content_type,
                "body": body,
                "stored_at": now,
                "expires_at": now + ttl,
                "ttl": ttl,
                "extra_headers": extra_headers or {},
            }
            self.recent_events.appendleft({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "path": key,
                "status": "MISS",
                "age_sec": 0.0,
                "size_bytes": len(body),
            })

    def purge(self) -> int:
        with self._lock:
            n = len(self._store)
            self._store.clear()
            return n

    def stats(self) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            active_items = []
            for k, v in list(self._store.items()):
                if now >= v["expires_at"]:
                    del self._store[k]
                else:
                    active_items.append({
                        "key": k,
                        "size_bytes": len(v["body"]),
                        "ttl_remaining_sec": round(v["expires_at"] - now, 1),
                    })
            total = self.hits + self.misses
            hit_ratio = round((self.hits / total) * 100, 1) if total > 0 else 0.0
            return {
                "edge_node": f"TicketWar-Edge-CDN-{Config.NODE_ROLE.upper()}",
                "hits": self.hits,
                "misses": self.misses,
                "hit_ratio_pct": hit_ratio,
                "cached_objects": len(active_items),
                "items": active_items,
                "recent_events": list(self.recent_events)[:12],
            }


# ---------------------------------------------------------------------------
#  Cluster Process Manager & Orchestrator
# ---------------------------------------------------------------------------

class ClusterManager:
    def __init__(self, node_role: str, public_port: int, internal_port: int, broker_port: int, db_backend: str, peer_url: str, port_offset: int = 0):
        self.node_role = node_role
        self.public_port = public_port
        self.internal_port = internal_port
        self.broker_port = broker_port
        self.db_backend = db_backend
        self.port_offset = port_offset
        self.lock = threading.RLock()

        # instances[service][slot] = {proc, port, instance_id, started_at}
        self.instances: dict[str, dict[int, dict[str, Any]]] = {
            svc: {} for svc in SERVICE_BASE_PORTS
        }
        self._rr_counters: dict[str, int] = {svc: 0 for svc in SERVICE_BASE_PORTS}
        self.cdn = EdgeCDNCache()

        # Request rate metrics (timestamps of API requests in last 5s)
        self._req_timestamps: deque[float] = deque(maxlen=5000)

        # Autoscaler state
        self.autoscaler_cfg = {
            "enabled": True,
            "interval_sec": 3,
            "min_workers": 2,
            "max_workers": 8,
            "min_orders": 2,
            "max_orders": 5,
            "queue_scale_out": 8,
            "queue_scale_high": 25,
            "cpu_scale_out": 70.0,
            "rps_scale_out": 15.0,
            "cooldown_checks": 4,
            "worker_sim_delay_ms": 0,
        }
        self.autoscaler_state = {
            "idle_streak": 0,
            "last_queue_len": 0,
            "last_cpu_pct": 0.0,
            "last_rps": 0.0,
            "last_decision": "steady",
            "history": [],
        }

        # DRP state
        self.drp_cfg = {
            "peer_url": peer_url.rstrip("/") if peer_url else "",
            "auto_sync": bool(peer_url),
            "interval_sec": 5,
            "secret": Config.DRP_SYNC_SECRET,
        }
        self.drp_state = {
            "last_sync_at": None,
            "last_received_at": None,
            "last_checksum": None,
            "sync_count": 0,
            "receive_count": 0,
            "peer_status": "not_configured" if not peer_url else "pending",
            "last_error": None,
            "history": [],
        }

        self._running = True

    def record_request(self) -> None:
        self._req_timestamps.append(time.time())

    def current_rps(self, window: float = 5.0) -> float:
        cutoff = time.time() - window
        while self._req_timestamps and self._req_timestamps[0] < cutoff:
            self._req_timestamps.popleft()
        return round(len(self._req_timestamps) / window, 2)

    def _service_env(self, service: str, slot: int, port: int) -> dict[str, str]:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(PROJECT_ROOT)
        env["SERVICE_NAME"] = f"{service}-service" if service != "worker" else "worker"
        env["INSTANCE_ID"] = f"{service}-{slot}"
        env["NODE_ROLE"] = self.node_role
        env["PORT"] = str(port)
        env["DB_BACKEND"] = self.db_backend
        env["REDIS_BACKEND"] = "local"
        env["LOCAL_BROKER_URL"] = f"http://127.0.0.1:{self.broker_port}"
        env["CATALOG_SERVICE_URL"] = f"http://127.0.0.1:{self.internal_port}"
        env["TICKET_SERVICE_URL"] = f"http://127.0.0.1:{self.internal_port}"
        env["ORDER_SERVICE_URL"] = f"http://127.0.0.1:{self.internal_port}"
        env["AUTH_SERVICE_URL"] = f"http://127.0.0.1:{self.internal_port}"
        env["JWT_SECRET_KEY"] = Config.JWT_SECRET_KEY
        env["DRP_SYNC_SECRET"] = self.drp_cfg["secret"]
        env["WORKER_SIM_DELAY_MS"] = str(self.autoscaler_cfg.get("worker_sim_delay_ms", 0))
        return env

    def start_instance(self, service: str, slot: int) -> dict[str, Any]:
        with self.lock:
            if service not in SERVICE_BASE_PORTS:
                raise ValueError(f"Unknown service: {service}")
            max_slot = SERVICE_MAX_SLOTS[service]
            if slot < 1 or slot > max_slot:
                raise ValueError(f"Slot must be 1..{max_slot}")

            existing = self.instances[service].get(slot)
            if existing and existing["proc"].poll() is None:
                return {"status": "already_running", "instance_id": existing["instance_id"], "port": existing["port"]}

            port = SERVICE_BASE_PORTS[service] + self.port_offset + slot
            instance_id = f"{service}-{slot}"
            env = self._service_env(service, slot, port)

            proc = subprocess.Popen(
                [sys.executable, "-m", f"services.{service}.app"],
                cwd=str(PROJECT_ROOT),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.instances[service][slot] = {
                "proc": proc,
                "port": port,
                "slot": slot,
                "instance_id": instance_id,
                "started_at": time.time(),
            }
            logger.info("Started %s on port %d (PID %d)", instance_id, port, proc.pid)
            return {"status": "started", "instance_id": instance_id, "port": port, "pid": proc.pid}

    def stop_instance(self, service: str, slot: int) -> dict[str, Any]:
        with self.lock:
            info = self.instances.get(service, {}).pop(slot, None)
            if not info:
                return {"status": "not_running", "instance_id": f"{service}-{slot}"}
            proc = info["proc"]
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
            logger.info("Stopped %s (PID %d)", info["instance_id"], proc.pid)
            return {"status": "stopped", "instance_id": info["instance_id"]}

    def scale_service(self, service: str, target_count: int) -> dict[str, Any]:
        with self.lock:
            max_slot = SERVICE_MAX_SLOTS[service]
            target_count = max(0, min(int(target_count), max_slot))
            running_slots = sorted(
                s for s, info in self.instances[service].items() if info["proc"].poll() is None
            )
            # Clean dead entries
            for s in list(self.instances[service].keys()):
                if self.instances[service][s]["proc"].poll() is not None:
                    del self.instances[service][s]

            cur = len(running_slots)
            if cur < target_count:
                need = target_count - cur
                for slot in range(1, max_slot + 1):
                    if need <= 0:
                        break
                    if slot not in self.instances[service]:
                        self.start_instance(service, slot)
                        need -= 1
            elif cur > target_count:
                excess = cur - target_count
                for slot in reversed(running_slots):
                    if excess <= 0:
                        break
                    self.stop_instance(service, slot)
                    excess -= 1

            return {
                "service": service,
                "active_slots": sorted(self.instances[service].keys()),
                "active_count": len(self.instances[service]),
            }

    def uas1_preset(self, preset: str) -> dict[str, Any]:
        """
        Helper presets for Soal UAS #1:
        - 'scale_2': jalankan slot #1 & #2 untuk semua service & worker (matikan lainnya)
        - 'switch_4_5': matikan slot #1 & #2, nyalakan slot #4 & #5 (tanpa logout!)
        """
        with self.lock:
            results = {}
            if preset == "scale_2":
                for svc in SERVICE_BASE_PORTS:
                    for slot in list(self.instances[svc].keys()):
                        if slot not in (1, 2):
                            self.stop_instance(svc, slot)
                    self.start_instance(svc, 1)
                    self.start_instance(svc, 2)
                    results[svc] = sorted(self.instances[svc].keys())
            elif preset == "switch_4_5":
                # 1. Start #4 & #5 first or stop #1 & #2 then start #4 & #5 (matches UAS wording!)
                for svc in SERVICE_BASE_PORTS:
                    self.stop_instance(svc, 1)
                    self.stop_instance(svc, 2)
                    for slot in list(self.instances[svc].keys()):
                        if slot not in (4, 5):
                            self.stop_instance(svc, slot)
                for svc in SERVICE_BASE_PORTS:
                    self.start_instance(svc, 4)
                    self.start_instance(svc, 5)
                    results[svc] = sorted(self.instances[svc].keys())
            else:
                raise ValueError(f"Unknown preset: {preset}")
        # Wait outside lock so all newly spawned instances pass /health before returning!
        self.wait_until_ready(timeout_sec=15.0)
        return {"preset": preset, "active_slots": results}

    def get_healthy_ports(self, service: str) -> list[tuple[str, int]]:
        with self.lock:
            items = []
            for slot in sorted(self.instances[service].keys()):
                info = self.instances[service][slot]
                if info["proc"].poll() is None:
                    items.append((info["instance_id"], info["port"]))
            return items

    def pick_upstreams_round_robin(self, service: str) -> list[tuple[str, int]]:
        """Return active upstreams rotated by round-robin counter for retry/failover."""
        with self.lock:
            active = self.get_healthy_ports(service)
            if not active:
                return []
            idx = self._rr_counters[service] % len(active)
            self._rr_counters[service] += 1
            return active[idx:] + active[:idx]

    def get_queue_length(self) -> int:
        try:
            r = requests.post(f"http://127.0.0.1:{self.broker_port}/op/llen", json={"key": "order_queue"}, timeout=2)
            return int(r.json().get("result", 0))
        except Exception:
            return 0

    def wait_until_ready(self, timeout_sec: float = 15.0) -> None:
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            all_up = True
            for svc in ("auth", "catalog", "order", "ticket", "worker"):
                ports = self.get_healthy_ports(svc)
                if not ports:
                    continue
                for _id, port in ports:
                    try:
                        r = requests.get(f"http://127.0.0.1:{port}/health", timeout=1)
                        if r.status_code != 200:
                            all_up = False
                    except Exception:
                        all_up = False
            if all_up:
                return
            time.sleep(0.4)

    def shutdown_all(self) -> None:
        self._running = False
        with self.lock:
            for svc in SERVICE_BASE_PORTS:
                for slot in list(self.instances[svc].keys()):
                    self.stop_instance(svc, slot)

    def get_full_status(self) -> dict[str, Any]:
        with self.lock:
            svc_summary = {}
            for svc in SERVICE_BASE_PORTS:
                active = []
                for slot in sorted(self.instances[svc].keys()):
                    info = self.instances[svc][slot]
                    alive = info["proc"].poll() is None
                    active.append({
                        "slot": slot,
                        "instance_id": info["instance_id"],
                        "port": info["port"],
                        "pid": info["proc"].pid,
                        "alive": alive,
                        "uptime_sec": round(time.time() - info["started_at"], 1),
                    })
                svc_summary[svc] = {
                    "active_count": sum(1 for a in active if a["alive"]),
                    "max_slots": SERVICE_MAX_SLOTS[svc],
                    "instances": active,
                }

        local_ip = _get_local_ip()
        return {
            "node_role": self.node_role,
            "local_ip": local_ip,
            "public_url": f"http://{local_ip}:{self.public_port}",
            "db_backend": self.db_backend,
            "services": svc_summary,
            "metrics": {
                "queue_length": self.get_queue_length(),
                "cpu_percent": psutil.cpu_percent(interval=None),
                "memory_percent": psutil.virtual_memory().percent,
                "rps": self.current_rps(),
            },
            "cdn": self.cdn.stats(),
            "autoscaler": {
                "config": self.autoscaler_cfg,
                "state": self.autoscaler_state,
            },
            "sharding": get_shard_status(),
            "drp": {
                "config": {k: v for k, v in self.drp_cfg.items() if k != "secret"},
                "state": self.drp_state,
            },
        }

    # ── Background Autoscaler Thread (Soal UAS #3 & Doc Bab 2.5) ──────────
    def start_autoscaler_thread(self) -> None:
        t = threading.Thread(target=self._autoscaler_loop, daemon=True)
        t.start()

    def _autoscaler_loop(self) -> None:
        while self._running:
            interval = max(2, int(self.autoscaler_cfg.get("interval_sec", 3)))
            time.sleep(interval)
            if not self.autoscaler_cfg.get("enabled", True):
                continue
            try:
                qlen = self.get_queue_length()
                cpu = psutil.cpu_percent(interval=0.2)
                rps = self.current_rps()

                cur_w = len(self.get_healthy_ports("worker"))
                cur_o = len(self.get_healthy_ports("order"))
                min_w = int(self.autoscaler_cfg["min_workers"])
                max_w = int(self.autoscaler_cfg["max_workers"])
                min_o = int(self.autoscaler_cfg["min_orders"])
                max_o = int(self.autoscaler_cfg["max_orders"])

                new_w, new_o = cur_w, cur_o
                decision = "steady"

                if qlen >= int(self.autoscaler_cfg["queue_scale_high"]) or cpu >= 85.0 or rps >= float(self.autoscaler_cfg["rps_scale_out"]) * 2:
                    self.autoscaler_state["idle_streak"] = 0
                    new_w = min(max_w, cur_w + 2)
                    new_o = min(max_o, cur_o + 1)
                    decision = f"SCALE-OUT (HIGH: queue={qlen}, rps={rps}, cpu={cpu:.1f}%)"
                elif qlen >= int(self.autoscaler_cfg["queue_scale_out"]) or cpu >= float(self.autoscaler_cfg["cpu_scale_out"]) or rps >= float(self.autoscaler_cfg["rps_scale_out"]):
                    self.autoscaler_state["idle_streak"] = 0
                    new_w = min(max_w, cur_w + 1)
                    new_o = min(max_o, cur_o + 1) if rps >= float(self.autoscaler_cfg["rps_scale_out"]) else cur_o
                    decision = f"SCALE-OUT (MED: queue={qlen}, rps={rps}, cpu={cpu:.1f}%)"
                elif qlen == 0 and rps < 3.0 and cpu < 60.0:
                    self.autoscaler_state["idle_streak"] += 1
                    if self.autoscaler_state["idle_streak"] >= int(self.autoscaler_cfg["cooldown_checks"]):
                        if cur_w > min_w or cur_o > min_o:
                            new_w = max(min_w, cur_w - 1)
                            new_o = max(min_o, cur_o - 1)
                            decision = f"SCALE-IN (cooldown {self.autoscaler_state['idle_streak']}x idle)"
                            self.autoscaler_state["idle_streak"] = 0
                else:
                    self.autoscaler_state["idle_streak"] = 0

                self.autoscaler_state["last_queue_len"] = qlen
                self.autoscaler_state["last_cpu_pct"] = round(cpu, 1)
                self.autoscaler_state["last_rps"] = rps
                self.autoscaler_state["last_decision"] = decision

                if new_w != cur_w or new_o != cur_o:
                    if new_w != cur_w:
                        self.scale_service("worker", new_w)
                    if new_o != cur_o:
                        self.scale_service("order", new_o)
                    ev = {
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "decision": decision,
                        "workers": f"{cur_w} -> {new_w}",
                        "orders": f"{cur_o} -> {new_o}",
                        "queue": qlen,
                        "rps": rps,
                        "cpu": round(cpu, 1),
                    }
                    self.autoscaler_state["history"].insert(0, ev)
                    self.autoscaler_state["history"] = self.autoscaler_state["history"][:20]
                    logger.info("[AUTOSCALER] %s | workers %d->%d | orders %d->%d", decision, cur_w, new_w, cur_o, new_o)
            except Exception as exc:
                logger.warning("[AUTOSCALER] Error: %s", exc)

    # ── Background DRP Replication Thread (Soal UAS #5 & Doc Bab 2.4/4.3) ──
    def start_drp_thread(self) -> None:
        t = threading.Thread(target=self._drp_loop, daemon=True)
        t.start()

    def build_drp_snapshot(self) -> dict[str, Any]:
        ref = fetch_reference_snapshot()
        sharded = export_shards_snapshot()
        canonical = json.dumps(ref, sort_keys=True) + json.dumps(sharded.get("shards", {}), sort_keys=True)
        checksum = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source_role": self.node_role,
            "checksum": checksum,
            "reference": ref,
            "sharded": sharded,
        }

    def sync_drp_now(self) -> dict[str, Any]:
        peer = self.drp_cfg.get("peer_url", "").rstrip("/")
        if not peer:
            raise ValueError("Peer URL PC 2 belum dikonfigurasi (contoh: http://192.168.1.20:8080)")
        snap = self.build_drp_snapshot()
        r = requests.post(
            f"{peer}/admin/drp/receive",
            headers={"X-DRP-Secret": self.drp_cfg["secret"], "Content-Type": "application/json"},
            json=snap,
            timeout=6,
        )
        r.raise_for_status()
        res = r.json()
        now_iso = datetime.now(timezone.utc).isoformat()
        self.drp_state["last_sync_at"] = now_iso
        self.drp_state["last_checksum"] = snap["checksum"]
        self.drp_state["sync_count"] += 1
        self.drp_state["peer_status"] = "connected_synced"
        self.drp_state["last_error"] = None
        self.drp_state["history"].insert(0, {
            "timestamp": now_iso,
            "direction": f"PUSH -> {peer}",
            "checksum": snap["checksum"],
            "orders": res.get("sharded", {}).get("total_orders", 0),
            "users": res.get("reference", {}).get("users", 0),
        })
        self.drp_state["history"] = self.drp_state["history"][:15]
        return {"status": "synced", "checksum": snap["checksum"], "peer": peer, "remote_response": res}

    def receive_drp_snapshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        ref_res = apply_reference_snapshot(payload.get("reference", {}))
        shard_res = apply_shards_snapshot(payload.get("sharded", {}))
        # Also sync live quota keys into local broker so PC 2 quota matches PC 1!
        try:
            for cat in payload.get("reference", {}).get("ticket_categories", []):
                requests.post(
                    f"http://127.0.0.1:{self.broker_port}/op/set",
                    json={"key": f"quota:{cat['id']}", "value": str(cat["available_quota"])},
                    timeout=2,
                )
        except Exception:
            pass
        now_iso = datetime.now(timezone.utc).isoformat()
        self.drp_state["last_received_at"] = now_iso
        self.drp_state["last_checksum"] = payload.get("checksum")
        self.drp_state["receive_count"] += 1
        self.drp_state["peer_status"] = "receiving_from_primary"
        self.drp_state["history"].insert(0, {
            "timestamp": now_iso,
            "direction": f"RECEIVED <- {payload.get('source_role', 'primary')}",
            "checksum": payload.get("checksum"),
            "orders": shard_res.get("total_orders", 0),
            "users": ref_res.get("users", 0),
        })
        self.drp_state["history"] = self.drp_state["history"][:15]
        return {"status": "replicated", "reference": ref_res, "sharded": shard_res}

    def _drp_loop(self) -> None:
        while self._running:
            time.sleep(max(3, int(self.drp_cfg.get("interval_sec", 5))))
            if not self.drp_cfg.get("auto_sync") or not self.drp_cfg.get("peer_url"):
                continue
            try:
                self.sync_drp_now()
            except Exception as exc:
                self.drp_state["peer_status"] = "peer_unreachable"
                self.drp_state["last_error"] = str(exc)


def _get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


# ---------------------------------------------------------------------------
#  HTTP Gateway / Load Balancer / Edge CDN / Control API Handler
# ---------------------------------------------------------------------------

def _generate_cdn_poster_svg(name: str) -> bytes:
    safe = "".join(c for c in name if c.isalnum() or c in "-_")[:24] or "ticketwar"
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400" viewBox="0 0 800 400">
  <defs>
    <linearGradient id="g" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#1d4ed8"/>
      <stop offset="50%" stop-color="#7c3aed"/>
      <stop offset="100%" stop-color="#db2777"/>
    </linearGradient>
  </defs>
  <rect width="800" height="400" fill="url(#g)" rx="24"/>
  <circle cx="680" cy="90" r="110" fill="rgba(255,255,255,0.08)"/>
  <circle cx="120" cy="340" r="140" fill="rgba(255,255,255,0.06)"/>
  <text x="50" y="130" fill="#e0e7ff" font-family="Segoe UI, Arial" font-size="22" font-weight="bold">TICKETWAR EDGE CDN ASSET</text>
  <text x="50" y="210" fill="#ffffff" font-family="Segoe UI, Arial" font-size="52" font-weight="bold">{safe.upper()}</text>
  <text x="50" y="275" fill="#fde68a" font-family="Segoe UI, Arial" font-size="22">Served via Edge Cache (X-Cache-Status: HIT / MISS)</text>
  <text x="50" y="340" fill="#c7d2fe" font-family="monospace" font-size="16">Cache-Control: public, max-age=300 | TicketWar Cloud Architecture</text>
</svg>"""
    return svg.encode("utf-8")


def _make_gateway_handler(manager: ClusterManager, allow_internal: bool = False):
    dist_dir = PROJECT_ROOT / "frontend" / "dist"

    class GatewayHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _send_bytes(self, code: int, body: bytes, content_type: str = "application/json", extra_headers: dict[str, str] | None = None):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-DRP-Secret")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
            self.send_header(
                "Access-Control-Expose-Headers",
                "X-Server-ID, X-Service-Name, X-Node-Role, X-Cache-Status, X-CDN-Edge, X-CDN-Age, X-Response-Time-Ms, X-Served-By",
            )
            if extra_headers:
                for k, v in extra_headers.items():
                    if k.lower() not in ("content-length", "transfer-encoding", "connection", "content-type"):
                        self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, code: int, obj: Any, extra_headers: dict[str, str] | None = None):
            self._send_bytes(code, json.dumps(obj).encode("utf-8"), "application/json", extra_headers)

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0"))
            return self.rfile.read(length) if length > 0 else b""

        def _resolve_service(self, path: str) -> str | None:
            if path.startswith("/api/auth") or path.startswith("/api/v1/auth"):
                return "auth"
            if path.startswith("/api/catalog") or path.startswith("/api/v1/concerts") or path.startswith("/internal/catalog"):
                return "catalog"
            if path.startswith("/api/orders") or path.startswith("/api/v1/orders") or path.startswith("/internal/drp"):
                return "order"
            if path.startswith("/api/tickets") or path.startswith("/api/v1/tickets") or path.startswith("/internal/tickets"):
                return "ticket"
            if path == "/api/health" or path == "/health":
                return "auth"
            return None

        def _proxy_to_service(self, service: str, method: str, full_path: str, body: bytes):
            t0 = time.perf_counter()
            cacheable = (
                not allow_internal
                and method == "GET"
                and (full_path.startswith("/api/catalog/concerts") or full_path.startswith("/api/v1/concerts"))
                and "nocache=1" not in full_path
            )
            if cacheable:
                cached = manager.cdn.get(full_path)
                if cached is not None:
                    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                    hdrs = dict(cached["extra_headers"])
                    hdrs["X-Cache-Status"] = "HIT"
                    hdrs["X-CDN-Edge"] = f"TicketWar-Edge-CDN-{manager.node_role.upper()}"
                    hdrs["X-CDN-Age"] = str(cached["age"])
                    hdrs["X-Response-Time-Ms"] = str(elapsed_ms)
                    hdrs["Cache-Control"] = "public, max-age=15"
                    self._send_bytes(cached["status"], cached["body"], cached["content_type"], hdrs)
                    return

            upstreams = manager.pick_upstreams_round_robin(service)
            if not upstreams:
                self._send_json(503, {"error": f"Tidak ada replika aktif untuk {service}-service"})
                return

            fwd_headers = {}
            for k in ("Content-Type", "Authorization", "X-DRP-Secret"):
                if k in self.headers:
                    fwd_headers[k] = self.headers[k]

            last_err = None
            for inst_id, port in upstreams[:3]:  # proxy_next_upstream_tries 3
                url = f"http://127.0.0.1:{port}{full_path}"
                try:
                    resp = requests.request(
                        method=method,
                        url=url,
                        headers=fwd_headers,
                        data=body if body else None,
                        timeout=(1.5, 15),
                    )
                    if resp.status_code in (502, 503, 504):
                        last_err = f"HTTP {resp.status_code} from {inst_id}"
                        continue
                    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                    ctype = resp.headers.get("Content-Type", "application/json")
                    extra = {
                        "X-Server-ID": resp.headers.get("X-Server-ID", inst_id),
                        "X-Served-By": inst_id,
                        "X-Service-Name": resp.headers.get("X-Service-Name", f"{service}-service"),
                        "X-Node-Role": manager.node_role,
                        "X-Response-Time-Ms": str(elapsed_ms),
                    }
                    if cacheable and resp.status_code == 200:
                        manager.cdn.put(full_path, resp.status_code, ctype, resp.content, ttl=15, extra_headers=extra)
                        extra["X-Cache-Status"] = "MISS"
                        extra["X-CDN-Edge"] = f"TicketWar-Edge-CDN-{manager.node_role.upper()}"
                        extra["Cache-Control"] = "public, max-age=15"
                    self._send_bytes(resp.status_code, resp.content, ctype, extra)
                    return
                except Exception as exc:
                    last_err = str(exc)
                    continue

            self._send_json(502, {"error": f"Semua replika {service}-service gagal merespons", "detail": last_err})

        def _handle_admin(self, method: str, path: str, body: bytes):
            data = {}
            if body:
                try:
                    data = json.loads(body.decode("utf-8"))
                except Exception:
                    data = {}

            if method == "GET" and path == "/admin/cluster/status":
                self._send_json(200, manager.get_full_status())
                return

            if method == "POST" and path == "/admin/cluster/instance":
                svc = data.get("service", "worker")
                slot = int(data.get("slot", 1))
                action = data.get("action", "start")
                targets = list(SERVICE_BASE_PORTS.keys()) if svc == "all" else [svc]
                out = {}
                for s in targets:
                    out[s] = manager.start_instance(s, slot) if action == "start" else manager.stop_instance(s, slot)
                self._send_json(200, {"action": action, "slot": slot, "results": out})
                return

            if method == "POST" and path == "/admin/cluster/shutdown":
                self._send_json(200, {"status": "shutting_down"})
                def _stop_later():
                    time.sleep(0.2)
                    manager.shutdown_all()
                    os._exit(0)
                threading.Thread(target=_stop_later, daemon=True).start()
                return

            if method == "POST" and path == "/admin/cluster/uas1-preset":
                preset = data.get("preset", "scale_2")
                res = manager.uas1_preset(preset)
                self._send_json(200, res)
                return

            if method == "POST" and path == "/admin/cluster/scale":
                out = {}
                for svc in SERVICE_BASE_PORTS:
                    if svc in data:
                        out[svc] = manager.scale_service(svc, int(data[svc]))
                self._send_json(200, {"scaled": out})
                return

            if method == "POST" and path == "/admin/cluster/autoscaler":
                for key in ("enabled", "min_workers", "max_workers", "min_orders", "max_orders",
                            "queue_scale_out", "queue_scale_high", "cpu_scale_out", "rps_scale_out",
                            "cooldown_checks", "interval_sec", "worker_sim_delay_ms"):
                    if key in data:
                        manager.autoscaler_cfg[key] = data[key]
                self._send_json(200, {"autoscaler": manager.autoscaler_cfg})
                return

            if method == "POST" and path == "/admin/cluster/simulate-load":
                # Enqueue N synthetic orders into order_queue so Autoscaler visibly scales OUT then IN!
                count = max(1, min(int(data.get("count", 45)), 200))
                delay_ms = int(data.get("worker_delay_ms", 250))
                manager.autoscaler_cfg["worker_sim_delay_ms"] = delay_ms
                # Restart current workers with the sim delay if needed, or push enough jobs so queue builds up
                ts_ms = int(time.time() * 1000)
                pushed = 0
                for i in range(count):
                    concert_id = 1 if (i % 2 == 0) else 2
                    inv = f"INV-AUTO-{ts_ms}-{i:03d}"
                    payload = {
                        "invoice_number": inv,
                        "user_id": 3,
                        "username": "johndoe",
                        "concert_id": concert_id,
                        "category_id": 1 if concert_id == 1 else 3,
                        "category_name": "CAT 1" if concert_id == 1 else "FESTIVAL A",
                        "price": 1500000.0 if concert_id == 1 else 1800000.0,
                        "quantity": 1,
                        "ip_address": "127.0.0.1",
                    }
                    requests.post(
                        f"http://127.0.0.1:{manager.broker_port}/op/rpush",
                        json={"key": "order_queue", "values": [json.dumps(payload)]},
                        timeout=3,
                    )
                    pushed += 1
                    manager.record_request()
                self._send_json(202, {
                    "message": f"{pushed} antrean War Tiket disuntikkan ke order_queue",
                    "queue_length": manager.get_queue_length(),
                })
                return

            if method == "POST" and path == "/admin/cdn/purge":
                cleared = manager.cdn.purge()
                self._send_json(200, {"purged_objects": cleared, "cdn": manager.cdn.stats()})
                return

            if method == "GET" and path == "/admin/cdn/stats":
                self._send_json(200, manager.cdn.stats())
                return

            if method == "POST" and path == "/admin/drp/config":
                if "peer_url" in data:
                    manager.drp_cfg["peer_url"] = str(data["peer_url"]).strip().rstrip("/")
                if "auto_sync" in data:
                    manager.drp_cfg["auto_sync"] = bool(data["auto_sync"])
                if "interval_sec" in data:
                    manager.drp_cfg["interval_sec"] = max(3, int(data["interval_sec"]))
                if not manager.drp_cfg["peer_url"]:
                    manager.drp_state["peer_status"] = "not_configured"
                self._send_json(200, {"drp": {"config": {k: v for k, v in manager.drp_cfg.items() if k != "secret"}, "state": manager.drp_state}})
                return

            if method == "POST" and path == "/admin/drp/sync-now":
                try:
                    res = manager.sync_drp_now()
                    self._send_json(200, res)
                except Exception as exc:
                    self._send_json(502, {"error": str(exc)})
                return

            if method == "GET" and path == "/admin/drp/snapshot":
                if self.headers.get("X-DRP-Secret", "") != manager.drp_cfg["secret"] and self.client_address[0] not in ("127.0.0.1", "::1"):
                    self._send_json(403, {"error": "Invalid DRP secret"})
                    return
                self._send_json(200, manager.build_drp_snapshot())
                return

            if method == "POST" and path == "/admin/drp/receive":
                if self.headers.get("X-DRP-Secret", "") != manager.drp_cfg["secret"]:
                    self._send_json(403, {"error": "Invalid DRP secret"})
                    return
                res = manager.receive_drp_snapshot(data)
                self._send_json(200, res)
                return

            self._send_json(404, {"error": f"Unknown admin endpoint: {path}"})

        def _serve_cdn_asset(self, path: str):
            t0 = time.perf_counter()
            cached = manager.cdn.get(path)
            if cached is not None:
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                self._send_bytes(
                    200,
                    cached["body"],
                    cached["content_type"],
                    {
                        "Cache-Control": "public, max-age=300",
                        "X-Cache-Status": "HIT",
                        "X-CDN-Edge": f"TicketWar-Edge-CDN-{manager.node_role.upper()}",
                        "X-CDN-Age": str(cached["age"]),
                        "X-Response-Time-Ms": str(elapsed_ms),
                    },
                )
                return

            # Simulate origin fetch latency (~80ms) on MISS so HIT vs MISS latency difference is crystal clear!
            time.sleep(0.08)
            name = Path(path).stem
            body = _generate_cdn_poster_svg(name)
            manager.cdn.put(path, 200, "image/svg+xml", body, ttl=300)
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            self._send_bytes(
                200,
                body,
                "image/svg+xml",
                {
                    "Cache-Control": "public, max-age=300",
                    "X-Cache-Status": "MISS",
                    "X-CDN-Edge": f"TicketWar-Edge-CDN-{manager.node_role.upper()}",
                    "X-CDN-Age": "0.0",
                    "X-Response-Time-Ms": str(elapsed_ms),
                },
            )

        def _serve_frontend(self, path: str):
            t0 = time.perf_counter()
            if dist_dir.exists() and (dist_dir / "index.html").exists():
                clean = path.lstrip("/") or "index.html"
                file_path = (dist_dir / clean).resolve()
                if not str(file_path).startswith(str(dist_dir.resolve())) or not file_path.is_file():
                    file_path = dist_dir / "index.html"

                is_static_asset = clean.startswith("assets/") or file_path.suffix in (".js", ".css", ".svg", ".png", ".jpg", ".woff2")
                if is_static_asset:
                    cached = manager.cdn.get(path)
                    if cached is not None:
                        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                        self._send_bytes(
                            200,
                            cached["body"],
                            cached["content_type"],
                            {
                                "Cache-Control": "public, max-age=604800, immutable",
                                "X-Cache-Status": "HIT",
                                "X-CDN-Edge": f"TicketWar-Edge-CDN-{manager.node_role.upper()}",
                                "X-CDN-Age": str(cached["age"]),
                                "X-Response-Time-Ms": str(elapsed_ms),
                            },
                        )
                        return

                content = file_path.read_bytes()
                ctype = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
                extra = {
                    "X-CDN-Edge": f"TicketWar-Edge-CDN-{manager.node_role.upper()}",
                    "X-Response-Time-Ms": str(round((time.perf_counter() - t0) * 1000, 2)),
                }
                if is_static_asset:
                    manager.cdn.put(path, 200, ctype, content, ttl=300)
                    extra["Cache-Control"] = "public, max-age=604800, immutable"
                    extra["X-Cache-Status"] = "MISS"
                self._send_bytes(200, content, ctype, extra)
                return

            # Fallback proxy to Vite Dev Server on :5173 if frontend isn't built yet
            try:
                resp = requests.get(f"http://127.0.0.1:5173{path}", timeout=5)
                self._send_bytes(resp.status_code, resp.content, resp.headers.get("Content-Type", "text/html"))
            except Exception:
                msg = (
                    "<h2>TicketWar Gateway aktif di port 8080!</h2>"
                    "<p>Frontend belum di-build. Jalankan <code>cd frontend && npm install && npm run build</code> "
                    "atau jalankan Vite dev server (<code>npm run dev</code>).</p>"
                    "<p>API status: <a href='/admin/cluster/status'>/admin/cluster/status</a></p>"
                )
                self._send_bytes(200, msg.encode("utf-8"), "text/html")

        def _dispatch(self, method: str):
            parsed = urlparse(self.path)
            path = parsed.path
            body = self._read_body()

            if method == "OPTIONS":
                self._send_bytes(204, b"", "text/plain")
                return

            # ── Block /internal/* on Public Port 8080 (Dokumen Bab 4.2 & Lampiran A.2) ──
            if not allow_internal and path.startswith("/internal/"):
                self._send_json(404, {"error": "Endpoint internal diblokir di API Gateway (HTTP 404)"})
                return

            if path.startswith("/admin/"):
                self._handle_admin(method, path, body)
                return

            if path.startswith("/cdn/"):
                self._serve_cdn_asset(path)
                return

            svc = self._resolve_service(path)
            if svc is not None:
                if not allow_internal:
                    manager.record_request()
                self._proxy_to_service(svc, method, self.path, body)
                return

            self._serve_frontend(path)

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_PUT(self):
            self._dispatch("PUT")

        def do_PATCH(self):
            self._dispatch("PATCH")

        def do_DELETE(self):
            self._dispatch("DELETE")

        def do_OPTIONS(self):
            self._dispatch("OPTIONS")

    return GatewayHandler


def main():
    parser = argparse.ArgumentParser(description="TicketWar Native Microservices Cluster (Tanpa Docker)")
    parser.add_argument("--role", choices=["primary", "backup"], default=os.getenv("NODE_ROLE", "primary"))
    parser.add_argument("--port", type=int, default=8080, help="Public Gateway port (default 8080)")
    parser.add_argument("--internal-port", type=int, default=8081, help="Internal Mesh port (default 8081)")
    parser.add_argument("--broker-port", type=int, default=6380, help="Local Redis-compatible broker port (default 6380)")
    parser.add_argument("--port-offset", type=int, default=0, help="Port offset for microservices when running 2 clusters on 1 PC")
    parser.add_argument("--db", choices=["sqlite", "postgres"], default=os.getenv("DB_BACKEND", "sqlite"))
    parser.add_argument("--replicas", type=int, default=2, help="Initial replicas per service (default 2)")
    parser.add_argument("--peer", default=os.getenv("DRP_PEER_URL", ""), help="Peer Backup PC URL (e.g. http://192.168.1.20:8080)")
    args = parser.parse_args()

    # Apply runtime env overrides for this process too
    os.environ["NODE_ROLE"] = args.role
    os.environ["DB_BACKEND"] = args.db
    os.environ["REDIS_BACKEND"] = "local"
    os.environ["LOCAL_BROKER_URL"] = f"http://127.0.0.1:{args.broker_port}"
    Config.NODE_ROLE = args.role
    Config.DB_BACKEND = args.db
    Config.REDIS_BACKEND = "local"
    Config.LOCAL_BROKER_URL = f"http://127.0.0.1:{args.broker_port}"

    ensure_initialized()

    # 1. Start Local Broker thread
    broker_srv = start_broker_server("127.0.0.1", args.broker_port)
    threading.Thread(target=broker_srv.serve_forever, daemon=True).start()

    # 2. Initialize Cluster Manager & launch 5 microservices (default 2 replicas each = 10 processes!)
    manager = ClusterManager(
        node_role=args.role,
        public_port=args.port,
        internal_port=args.internal_port,
        broker_port=args.broker_port,
        db_backend=args.db,
        peer_url=args.peer,
        port_offset=args.port_offset,
    )

    for svc in ("auth", "catalog", "order", "ticket", "worker"):
        manager.scale_service(svc, args.replicas)

    # 3. Start Internal Mesh Server (127.0.0.1:8081) & Public Gateway (0.0.0.0:8080)
    internal_srv = ThreadingHTTPServer(("127.0.0.1", args.internal_port), _make_gateway_handler(manager, allow_internal=True))
    threading.Thread(target=internal_srv.serve_forever, daemon=True).start()

    public_srv = ThreadingHTTPServer(("0.0.0.0", args.port), _make_gateway_handler(manager, allow_internal=False))

    # 4. Wait for microservices health, then start Autoscaler & DRP Sync threads
    manager.wait_until_ready(timeout_sec=15.0)
    manager.start_autoscaler_thread()
    manager.start_drp_thread()

    local_ip = _get_local_ip()
    logger.info("=" * 68)
    logger.info("  TicketWar Native Microservices Cluster READY (Tanpa Docker!)")
    logger.info("  Role          : %s", args.role.upper())
    logger.info("  Web & Gateway : http://localhost:%d  (LAN: http://%s:%d)", args.port, local_ip, args.port)
    logger.info("  UAS Dashboard : http://localhost:%d/monitor", args.port)
    logger.info("  DB Backend    : %s (Dynamic Sharding active)", args.db)
    logger.info("  DRP Peer      : %s", args.peer or "(belum diset - bisa atur dari Dashboard)")
    logger.info("  Tekan Ctrl+C untuk mematikan seluruh cluster.")
    logger.info("=" * 68)

    def _handle_sig(_s, _f):
        logger.info("Shutting down TicketWar Cluster ...")
        manager.shutdown_all()
        public_srv.shutdown()
        internal_srv.shutdown()
        broker_srv.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    try:
        public_srv.serve_forever()
    except KeyboardInterrupt:
        _handle_sig(None, None)


if __name__ == "__main__":
    main()
