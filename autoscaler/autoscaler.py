"""
TicketWar – Dynamic Horizontal Autoscaler (autoscaler/autoscaler.py).

Sesuai Dokumen Bab 2.5 (Gambar 2.3) & Soal UAS #3 (Auto Scale-Out & Scale-In):
- Memantau 2 metrik utama setiap 5 detik:
  1. Panjang antrean Redis (`LLEN order_queue`)
  2. Rata-rata utilisasi CPU host/kontainer
- Kebijakan penskalaan:
  - Antrean > QUEUE_HIGH atau CPU > 80%: Scale-out cepat (+3..+5 worker, +2 order)
  - Antrean > QUEUE_MED  atau CPU > 50%: Scale-out (+1..+2 worker, +1 order)
  - Antrean == 0 & CPU < 20% selama COOLDOWN_CHECKS berturut-turut: Scale-in (-1 worker)
- Mendukung 2 mode eksekusi:
  - `AUTOSCALER_MODE=docker`: menjalankan `docker compose up -d --scale worker=N --no-recreate`
  - `AUTOSCALER_MODE=native`: memanggil Control API pada Native Cluster (`http://127.0.0.1:8080/admin/cluster/scale`)
"""

import logging
import os
import subprocess
import time

import psutil
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [AUTOSCALER] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("ticketwar.autoscaler")

MODE = os.getenv("AUTOSCALER_MODE", "docker").lower()
CHECK_INTERVAL = int(os.getenv("AUTOSCALER_INTERVAL", 5))
MIN_WORKERS = int(os.getenv("MIN_WORKERS", 2))
MAX_WORKERS = int(os.getenv("MAX_WORKERS", 15))
MIN_ORDERS = int(os.getenv("MIN_ORDERS", 2))
MAX_ORDERS = int(os.getenv("MAX_ORDERS", 5))

QUEUE_MED = int(os.getenv("QUEUE_MED_THRESHOLD", 500 if MODE == "docker" else 10))
QUEUE_HIGH = int(os.getenv("QUEUE_HIGH_THRESHOLD", 1500 if MODE == "docker" else 30))
CPU_MED = float(os.getenv("CPU_MED_THRESHOLD", 50.0))
CPU_HIGH = float(os.getenv("CPU_HIGH_THRESHOLD", 80.0))
CPU_LOW = float(os.getenv("CPU_LOW_THRESHOLD", 25.0))
COOLDOWN_CHECKS = int(os.getenv("COOLDOWN_CHECKS", 12 if MODE == "docker" else 3))

NATIVE_CONTROL_URL = os.getenv("NATIVE_CONTROL_URL", "http://127.0.0.1:8080")


def get_queue_length() -> int:
    if MODE == "native":
        broker_url = os.getenv("LOCAL_BROKER_URL", "http://127.0.0.1:6380").rstrip("/")
        resp = requests.post(f"{broker_url}/op/llen", json={"key": "order_queue"}, timeout=3)
        return int(resp.json().get("result", 0))
    import redis
    r = redis.Redis(
        host=os.getenv("REDIS_HOST", "redis-master"),
        port=int(os.getenv("REDIS_PORT", 6379)),
        decode_responses=True,
        socket_timeout=3,
    )
    return int(r.llen("order_queue"))


def apply_scale(target_workers: int, target_orders: int) -> None:
    if MODE == "docker":
        cmd = [
            "docker", "compose", "-f", "/workspace/docker-compose.yml",
            "up", "-d",
            "--scale", f"worker={target_workers}",
            "--scale", f"order-service={target_orders}",
            "--no-recreate",
        ]
        logger.info("Executing Docker scale: %s", " ".join(cmd))
        subprocess.run(cmd, check=False)
    else:
        requests.post(
            f"{NATIVE_CONTROL_URL}/admin/cluster/scale",
            json={"worker": target_workers, "order": target_orders, "source": "autoscaler"},
            timeout=5,
        )


def run_loop():
    current_workers = MIN_WORKERS
    current_orders = MIN_ORDERS
    idle_streak = 0

    logger.info(
        "Autoscaler started (mode=%s, interval=%ds, workers=%d..%d, orders=%d..%d, queue_med=%d, queue_high=%d)",
        MODE, CHECK_INTERVAL, MIN_WORKERS, MAX_WORKERS, MIN_ORDERS, MAX_ORDERS, QUEUE_MED, QUEUE_HIGH,
    )

    while True:
        try:
            qlen = get_queue_length()
            cpu = psutil.cpu_percent(interval=0.5)
            new_workers = current_workers
            new_orders = current_orders

            if qlen > QUEUE_HIGH or cpu > CPU_HIGH:
                idle_streak = 0
                new_workers = min(MAX_WORKERS, current_workers + 5)
                new_orders = min(MAX_ORDERS, current_orders + 2)
                logger.info("HIGH LOAD (queue=%d, cpu=%.1f%%) -> SCALE-OUT workers %d->%d, orders %d->%d",
                            qlen, cpu, current_workers, new_workers, current_orders, new_orders)
            elif qlen > QUEUE_MED or cpu > CPU_MED:
                idle_streak = 0
                new_workers = min(MAX_WORKERS, current_workers + 2)
                new_orders = min(MAX_ORDERS, current_orders + 1)
                logger.info("MEDIUM LOAD (queue=%d, cpu=%.1f%%) -> SCALE-OUT workers %d->%d, orders %d->%d",
                            qlen, cpu, current_workers, new_workers, current_orders, new_orders)
            elif qlen == 0 and cpu < CPU_LOW:
                idle_streak += 1
                if idle_streak >= COOLDOWN_CHECKS and (current_workers > MIN_WORKERS or current_orders > MIN_ORDERS):
                    new_workers = max(MIN_WORKERS, current_workers - 1)
                    new_orders = max(MIN_ORDERS, current_orders - 1)
                    idle_streak = 0
                    logger.info("LOW LOAD cooldown reached -> SCALE-IN workers %d->%d, orders %d->%d",
                                current_workers, new_workers, current_orders, new_orders)
            else:
                idle_streak = 0

            if new_workers != current_workers or new_orders != current_orders:
                apply_scale(new_workers, new_orders)
                current_workers = new_workers
                current_orders = new_orders

        except Exception as exc:
            logger.warning("Autoscaler check error: %s", exc)

        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    run_loop()
