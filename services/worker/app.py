"""
TicketWar – Allocation Worker Microservice (Core Domain).

Sesuai Dokumen Bab 2.5, 3.2 & Gambar 3.2:
1. Menarik job dari antrean FIFO Redis (`BLPOP order_queue`).
2. Mengambil nomor kursi sekuensial & memasang Distributed Seat Lock atomik (`SET NX PX 10000`).
3. Menyimpan transaksi pesanan ke shard database yang tepat (`shard_manager.save_order`).
4. Memanggil `POST /internal/tickets` pada Ticket Service untuk menerbitkan e-ticket & audit log
   (dengan fallback lokal jika ticket-service sedang gangguan -> Fault Isolation!).
5. Mengurangi kuota permanen di Catalog Service (`POST /internal/catalog/categories/<id>/decrement`).
6. Melepas distributed lock (CAS) dan menandai `order_status:{invoice} = completed`.
7. Menjalankan HTTP `/health` endpoint ringan di background thread agar Docker healthcheck & monitor aktif.
"""

import json
import logging
import os
import signal
import threading
import time
import uuid

import requests

from services.common.app_factory import create_service_app, run_flask_service
from services.common.config import Config
from services.common.db import adapt_sql, reference_db_cursor
from services.common.redis_client import wait_for_redis
from services.common.shard_manager import save_order, save_tickets

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("ticketwar.worker")

QUEUE_KEY = "order_queue"
BLPOP_TIMEOUT = 3
LOCK_TTL_MS = 10_000
ORDER_STATUS_TTL = 600

_running = True
_processed_count = 0
_instance_id = os.getenv("INSTANCE_ID", os.getenv("HOSTNAME", "worker-1"))


def _generate_seats(redis_cli, category_name: str, category_id: int, quantity: int) -> list[str]:
    prefix = category_name.replace(" ", "").upper()
    seats = []
    for _ in range(quantity):
        seq = redis_cli.incr(f"seat_counter:{category_id}")
        seats.append(f"{prefix}-{seq:03d}")
    return seats


def _acquire_seat_locks(redis_cli, seats: list[str]) -> dict[str, str]:
    acquired: dict[str, str] = {}
    try:
        for seat in seats:
            token = str(uuid.uuid4())
            ok = redis_cli.set(f"lock:seat:{seat}", token, nx=True, px=LOCK_TTL_MS)
            if not ok:
                raise RuntimeError(f"Seat {seat} already locked")
            acquired[seat] = token
    except Exception:
        _release_seat_locks(redis_cli, acquired)
        raise
    return acquired


def _release_seat_locks(redis_cli, locks: dict[str, str]) -> None:
    lua = """
    if redis.call("GET", KEYS[1]) == ARGV[1] then
        return redis.call("DEL", KEYS[1])
    else
        return 0
    end
    """
    for seat, token in locks.items():
        try:
            redis_cli.eval(lua, 1, f"lock:seat:{seat}", token)
        except Exception as exc:
            logger.warning("Failed to release lock %s: %s", seat, exc)


def _decrement_catalog_quota(category_id: int, quantity: int) -> None:
    try:
        resp = requests.post(
            f"{Config.CATALOG_SERVICE_URL}/internal/catalog/categories/{category_id}/decrement",
            json={"quantity": quantity},
            timeout=2.0,
        )
        if resp.status_code == 200:
            return
    except Exception:
        pass
    # Fallback direct DB update if catalog-service is temporarily stopped (Fault Isolation)
    try:
        with reference_db_cursor(commit=True) as (_conn, cur, is_sqlite):
            sql = adapt_sql(
                "UPDATE ticket_categories SET available_quota = available_quota - %s WHERE id = %s AND available_quota >= %s",
                is_sqlite,
            )
            cur.execute(sql, (quantity, category_id, quantity))
    except Exception as exc:
        logger.warning("Fallback quota decrement error: %s", exc)


def _issue_tickets(invoice_number: str, user_id: int, concert_id: int, seats: list[str], ip_address: str) -> None:
    try:
        resp = requests.post(
            f"{Config.TICKET_SERVICE_URL}/internal/tickets",
            json={
                "invoice_number": invoice_number,
                "user_id": user_id,
                "concert_id": concert_id,
                "seats": seats,
                "ip_address": ip_address,
            },
            timeout=3.0,
        )
        if resp.status_code in (200, 201):
            return
    except Exception:
        pass

    # Fallback local issue if ticket-service is unreachable
    ticket_docs = [
        {
            "ticket_code": str(uuid.uuid4()),
            "invoice_number": invoice_number,
            "user_id": user_id,
            "concert_id": concert_id,
            "seat_number": seat,
            "is_used": False,
            "is_deleted": False,
        }
        for seat in seats
    ]
    save_tickets(invoice_number, ticket_docs)


def process_order(redis_cli, payload: dict) -> None:
    global _processed_count
    invoice_number = payload["invoice_number"]
    user_id = int(payload["user_id"])
    concert_id = int(payload.get("concert_id", 1))
    category_id = int(payload["category_id"])
    category_name = str(payload.get("category_name", f"CAT-{category_id}"))
    price = float(payload.get("price", 1500000.0))
    quantity = int(payload["quantity"])
    ip_address = str(payload.get("ip_address", "127.0.0.1"))

    locks = {}
    try:
        redis_cli.set(f"order_status:{invoice_number}", "processing", ex=ORDER_STATUS_TTL)

        # Optional simulated work delay for visual autoscaling demo (env WORKER_SIM_DELAY_MS)
        sim_delay = int(os.getenv("WORKER_SIM_DELAY_MS", "0"))
        if sim_delay > 0:
            time.sleep(sim_delay / 1000.0)

        seats = _generate_seats(redis_cli, category_name, category_id, quantity)
        locks = _acquire_seat_locks(redis_cli, seats)

        order_doc = {
            "invoice_number": invoice_number,
            "user_id": user_id,
            "concert_id": concert_id,
            "category_id": category_id,
            "category_name": category_name,
            "price": price,
            "quantity": quantity,
            "total_amount": price * quantity,
            "payment_status": "paid",
        }
        shard_id = save_order(order_doc)
        _issue_tickets(invoice_number, user_id, concert_id, seats, ip_address)
        _decrement_catalog_quota(category_id, quantity)

        redis_cli.set(f"order_status:{invoice_number}", "completed", ex=ORDER_STATUS_TTL)
        _processed_count += 1
        logger.info(
            "[%s] Processed %s -> %s (seats: %s)",
            _instance_id, invoice_number, shard_id, ", ".join(seats),
        )
    except Exception as exc:
        logger.error("[%s] Order %s FAILED: %s", _instance_id, invoice_number, exc)
        try:
            redis_cli.incrby(f"quota:{category_id}", quantity)
            redis_cli.set(f"order_status:{invoice_number}", "failed", ex=ORDER_STATUS_TTL)
        except Exception:
            pass
    finally:
        if locks:
            _release_seat_locks(redis_cli, locks)


def _start_health_server() -> None:
    health_app = create_service_app("worker")

    @health_app.route("/metrics", methods=["GET"])
    def worker_metrics():
        return {"instance_id": _instance_id, "processed_count": _processed_count}, 200

    port = int(os.getenv("PORT", 5000))
    t = threading.Thread(target=run_flask_service, args=(health_app, port), daemon=True)
    t.start()
    logger.info("[%s] Worker health server listening on :%d", _instance_id, port)


def main_loop() -> None:
    redis_cli = wait_for_redis()
    logger.info("[%s] Allocation Worker listening on queue '%s'", _instance_id, QUEUE_KEY)

    while _running:
        try:
            result = redis_cli.blpop(QUEUE_KEY, timeout=BLPOP_TIMEOUT)
            if result is None:
                continue
            _key, raw = result
            payload = json.loads(raw)
            process_order(redis_cli, payload)
        except Exception as exc:
            logger.warning("[%s] Worker loop error: %s", _instance_id, exc)
            time.sleep(1)


def _shutdown(signum, _frame):
    global _running
    logger.info("[%s] Received signal %s – shutting down", _instance_id, signum)
    _running = False


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    _start_health_server()
    main_loop()
