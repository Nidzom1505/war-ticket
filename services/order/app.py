"""
TicketWar – Order Ingestion Microservice (Core Domain).

Kepemilikan Tabel (DDD Bab 3.2): `orders` (Sharded by concert_id via shard_manager)
Rute:
- POST /api/orders/reserve                 -> Fast Ingestion: atomic DECRBY + Redis FIFO queue (202)
- GET  /api/orders/status/<invoice_number> -> Polling status order & e-ticket
- GET  /api/orders/mine                    -> Riwayat order milik user (lintas semua shard)
- GET  /api/orders/shards                  -> Status Dynamic Sharding + distribusi baris per shard
- POST /api/orders/shards/scale            -> Manual scale jumlah shard (rebalance live)
- POST /api/orders/shards/policy           -> Atur ambang batas auto scale-out / scale-in shard
- POST /api/orders/shards/demo-burst       -> Suntik N order cepat untuk demo Auto-Add Shard
- POST /api/orders/shards/demo-prune       -> Hapus N order untuk demo Auto-Remove Shard
- GET  /internal/drp/snapshot              -> Ekspor snapshot Reference + Shards untuk DRP Sync
- POST /internal/drp/apply                 -> Terapkan snapshot DRP pada Backup Node (PC 2)
"""

import json
import os
import random
import string
import time
import uuid

import requests
from flask import jsonify, request

from services.common.app_factory import create_service_app, run_flask_service
from services.common.auth_middleware import jwt_required
from services.common.config import Config
from services.common.db import (
    adapt_sql,
    apply_reference_snapshot,
    fetch_reference_snapshot,
    reference_db_cursor,
)
from services.common.redis_client import get_redis_client
from services.common.shard_manager import (
    apply_shards_snapshot,
    delete_orders,
    export_shards_snapshot,
    find_order_by_invoice,
    get_shard_status,
    list_orders_for_user,
    manual_scale_shards,
    save_order,
    save_tickets,
    update_shard_policy,
)

app = create_service_app("order-service")


def _generate_invoice() -> str:
    ts = int(time.time() * 1000)
    rand = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    return f"INV-{ts}-{rand}"


def _lookup_category(category_id: int) -> dict | None:
    """Lookup category metadata via internal Catalog Service (with DB fallback for Fault Isolation Doc 3.4)."""
    try:
        resp = requests.get(
            f"{Config.CATALOG_SERVICE_URL}/internal/catalog/categories/{category_id}",
            timeout=1.5,
        )
        if resp.status_code == 200:
            return resp.json()
    except Exception:
        # Fault Isolation (Doc Bab 3.4): jika catalog-service mati, order-service tetap bisa jalan!
        pass

    try:
        with reference_db_cursor(commit=False) as (_conn, cur, is_sqlite):
            sql = adapt_sql(
                "SELECT id, concert_id, category_name, price, total_quota, available_quota FROM ticket_categories WHERE id = %s",
                is_sqlite,
            )
            cur.execute(sql, (category_id,))
            row = cur.fetchone()
            if row:
                return {
                    "id": int(row[0]),
                    "concert_id": int(row[1]),
                    "category_name": str(row[2]),
                    "price": float(row[3]),
                    "total_quota": int(row[4]),
                    "available_quota": int(row[5]),
                }
    except Exception:
        pass
    return None


@jwt_required(roles=["customer", "admin", "eo"])
def _reserve_ticket(*, current_user: dict):
    data = request.get_json(silent=True) or {}
    category_id = data.get("category_id")
    quantity = data.get("quantity", 1)

    if category_id is None:
        return jsonify({"error": "category_id wajib diisi"}), 400
    try:
        category_id = int(category_id)
        quantity = int(quantity)
    except (TypeError, ValueError):
        return jsonify({"error": "category_id dan quantity harus berupa angka"}), 400
    if quantity < 1 or quantity > 10:
        return jsonify({"error": "quantity harus antara 1 sampai 10"}), 400

    redis_cli = get_redis_client()
    quota_key = f"quota:{category_id}"

    # Seed quota key lazily if needed
    cat_info = _lookup_category(category_id)
    if not redis_cli.exists(quota_key):
        if cat_info is None:
            return jsonify({"error": "Kategori tiket tidak ditemukan"}), 404
        redis_cli.set(quota_key, cat_info["available_quota"])

    concert_id = int(cat_info["concert_id"]) if cat_info else 1

    # Atomic decrement di Redis (anti-overselling)
    remaining = redis_cli.decrby(quota_key, quantity)
    if remaining < 0:
        redis_cli.incrby(quota_key, quantity)
        return jsonify({"error": "Tiket habis (sold out)"}), 400

    invoice_number = _generate_invoice()
    order_payload = {
        "invoice_number": invoice_number,
        "user_id": current_user["user_id"],
        "username": current_user["username"],
        "concert_id": concert_id,
        "category_id": category_id,
        "category_name": cat_info["category_name"] if cat_info else f"CAT-{category_id}",
        "price": cat_info["price"] if cat_info else 1500000.0,
        "quantity": quantity,
        "ip_address": request.remote_addr or "127.0.0.1",
    }

    redis_cli.set(f"order_status:{invoice_number}", "queued", ex=600)
    redis_cli.rpush("order_queue", json.dumps(order_payload))

    return jsonify({
        "message": "Pesanan diterima, masuk antrean FIFO Redis",
        "invoice_number": invoice_number,
        "concert_id": concert_id,
        "quantity": quantity,
        "served_by": os.getenv("INSTANCE_ID", "order-service-1"),
    }), 202


@jwt_required
def _order_status(invoice_number: str, *, current_user: dict):
    order = find_order_by_invoice(invoice_number)
    if order:
        is_owner = int(order["user_id"]) == int(current_user["user_id"])
        is_priv = current_user.get("role") in ("admin", "eo")
        if not is_owner and not is_priv:
            return jsonify({"error": "Akses ditolak"}), 403
        order["served_by"] = os.getenv("INSTANCE_ID", "order-service-1")
        return jsonify(order), 200

    try:
        redis_cli = get_redis_client()
        status = redis_cli.get(f"order_status:{invoice_number}")
        if status:
            return jsonify({
                "invoice_number": invoice_number,
                "payment_status": status,
                "served_by": os.getenv("INSTANCE_ID", "order-service-1"),
            }), 200
    except Exception:
        pass

    return jsonify({"error": "Invoice tidak ditemukan"}), 404


@jwt_required
def _my_orders(*, current_user: dict):
    uid = None if current_user.get("role") == "admin" and request.args.get("all") == "1" else current_user["user_id"]
    orders = list_orders_for_user(uid)
    return jsonify({
        "orders": orders,
        "count": len(orders),
        "served_by": os.getenv("INSTANCE_ID", "order-service-1"),
    }), 200


# ── Dynamic Sharding Management Endpoints (Soal UAS #4) ──
@app.route("/api/orders/shards", methods=["GET"])
def api_shard_status():
    return jsonify(get_shard_status()), 200


@app.route("/api/orders/shards/scale", methods=["POST"])
def api_shard_manual_scale():
    data = request.get_json(silent=True) or {}
    target = int(data.get("target_shards", 2))
    return jsonify(manual_scale_shards(target)), 200


@app.route("/api/orders/shards/policy", methods=["POST"])
def api_shard_policy():
    data = request.get_json(silent=True) or {}
    return jsonify(update_shard_policy(
        scale_out_rows=data.get("scale_out_rows"),
        scale_in_rows=data.get("scale_in_rows"),
        auto_enabled=data.get("auto_enabled"),
    )), 200


@app.route("/api/orders/shards/demo-burst", methods=["POST"])
def api_shard_demo_burst():
    """Insert N synthetic orders across concerts to demonstrate Auto Scale-Out Sharding live."""
    data = request.get_json(silent=True) or {}
    count = max(1, min(int(data.get("count", 12)), 100))
    created = []
    for i in range(count):
        concert_id = 1 if (i % 2 == 0) else 2
        inv = f"INV-SHARD-{int(time.time()*1000)}-{i:03d}"
        order = {
            "invoice_number": inv,
            "user_id": 3,
            "concert_id": concert_id,
            "category_id": 1 if concert_id == 1 else 3,
            "category_name": "CAT 1" if concert_id == 1 else "FESTIVAL A",
            "price": 1500000.0 if concert_id == 1 else 1800000.0,
            "quantity": 1,
            "total_amount": 1500000.0 if concert_id == 1 else 1800000.0,
            "payment_status": "paid",
        }
        sid = save_order(order)
        save_tickets(inv, [{
            "ticket_code": str(uuid.uuid4()),
            "invoice_number": inv,
            "user_id": 3,
            "concert_id": concert_id,
            "seat_number": f"DEMO-{i+1:03d}",
        }])
        created.append({"invoice_number": inv, "shard_id": sid})
    return jsonify({
        "message": f"{count} pesanan uji sharding berhasil dimasukkan",
        "created_count": len(created),
        "status": get_shard_status(),
    }), 201


@app.route("/api/orders/shards/demo-prune", methods=["POST"])
def api_shard_demo_prune():
    """Remove N orders to demonstrate Auto Scale-In Sharding with zero data loss for remaining rows."""
    data = request.get_json(silent=True) or {}
    limit = data.get("count")
    if limit is not None:
        limit = int(limit)
    res = delete_orders(limit=limit)
    return jsonify(res), 200


# ── Internal DRP Cross-Node Sync Endpoints (PC 1 -> PC 2) ──
def _verify_drp_secret() -> bool:
    return request.headers.get("X-DRP-Secret", "") == Config.DRP_SYNC_SECRET


@app.route("/internal/drp/snapshot", methods=["GET"])
@app.route("/api/orders/drp/snapshot", methods=["GET"])
def internal_drp_export():
    if not _verify_drp_secret():
        return jsonify({"error": "Forbidden"}), 403
    ref = fetch_reference_snapshot()
    sharded = export_shards_snapshot()
    return jsonify({
        "timestamp": time.time(),
        "node_role": Config.NODE_ROLE,
        "reference": ref,
        "sharded": sharded,
    }), 200


@app.route("/internal/drp/apply", methods=["POST"])
@app.route("/api/orders/drp/receive", methods=["POST"])
def internal_drp_apply():
    if not _verify_drp_secret():
        return jsonify({"error": "Forbidden"}), 403
    payload = request.get_json(silent=True) or {}
    ref_res = apply_reference_snapshot(payload.get("reference", {}))
    shard_res = apply_shards_snapshot(payload.get("sharded", {}))
    # Sinkronkan juga kuota live ke Redis di PC 2
    try:
        r = get_redis_client()
        for cat in payload.get("reference", {}).get("ticket_categories", []):
            r.set(f"quota:{cat['id']}", int(cat["available_quota"]))
    except Exception:
        pass
    return jsonify({
        "status": "replicated",
        "reference": ref_res,
        "sharded": shard_res,
    }), 200


# Public routes sesuai Dokumen Bab 4.2 + alias backward-compatible
app.add_url_rule("/api/orders/reserve", view_func=_reserve_ticket, methods=["POST"])
app.add_url_rule("/api/v1/orders/reserve", view_func=_reserve_ticket, methods=["POST"])

app.add_url_rule("/api/orders/status/<invoice_number>", view_func=_order_status, methods=["GET"])
app.add_url_rule("/api/v1/orders/status/<invoice_number>", view_func=_order_status, methods=["GET"])

app.add_url_rule("/api/orders/mine", view_func=_my_orders, methods=["GET"])
app.add_url_rule("/api/v1/orders/mine", view_func=_my_orders, methods=["GET"])


if __name__ == "__main__":
    run_flask_service(app, int(os.getenv("PORT", 5003)))
