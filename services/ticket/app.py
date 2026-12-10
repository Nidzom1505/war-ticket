"""
TicketWar – Ticket & Audit Microservice (Supporting Subdomain).

Kepemilikan Tabel (DDD Bab 3.2): `tickets` (Sharded), `audit_logs`
Rute Publik:
- GET  /api/tickets/mine             -> Daftar seluruh E-Ticket milik pengguna (lintas shard)
- GET  /api/tickets/<invoice_number> -> Detail E-Ticket per invoice
- GET  /api/tickets/audit            -> Log audit sistem (khusus Admin RBAC)
Rute Internal (diblokir di Gateway HTTP 404 sesuai Dokumen Bab 4.2):
- POST /internal/tickets             -> Diterbitkan oleh Allocation Worker setelah kunci kursi sukses
"""

import os
import uuid
from flask import jsonify, request

from services.common.app_factory import create_service_app, run_flask_service
from services.common.auth_middleware import jwt_required
from services.common.db import adapt_sql, reference_db_cursor
from services.common.shard_manager import (
    find_order_by_invoice,
    list_tickets_for_user,
    save_tickets,
)

app = create_service_app("ticket-service")


@jwt_required
def _my_tickets(*, current_user: dict):
    uid = None if (current_user.get("role") == "admin" and request.args.get("all") == "1") else current_user["user_id"]
    tickets = list_tickets_for_user(uid)
    return jsonify({
        "tickets": tickets,
        "count": len(tickets),
        "served_by": os.getenv("INSTANCE_ID", "ticket-service-1"),
    }), 200


@jwt_required
def _tickets_by_invoice(invoice_number: str, *, current_user: dict):
    order = find_order_by_invoice(invoice_number)
    if not order:
        return jsonify({"error": "Invoice / tiket tidak ditemukan"}), 404
    if int(order["user_id"]) != int(current_user["user_id"]) and current_user.get("role") not in ("admin", "eo"):
        return jsonify({"error": "Akses ditolak"}), 403
    return jsonify({
        "invoice_number": order["invoice_number"],
        "shard_id": order["shard_id"],
        "tickets": order.get("tickets", []),
        "served_by": os.getenv("INSTANCE_ID", "ticket-service-1"),
    }), 200


@jwt_required(roles=["admin"])
def _audit_logs(*, current_user: dict):
    limit = min(int(request.args.get("limit", 50)), 200)
    with reference_db_cursor(commit=False) as (_conn, cur, is_sqlite):
        sql = adapt_sql(
            "SELECT id, user_id, action, table_name, record_id, ip_address, created_at FROM audit_logs ORDER BY id DESC LIMIT %s",
            is_sqlite,
        )
        cur.execute(sql, (limit,))
        rows = cur.fetchall()
    logs = []
    for r in rows:
        logs.append({
            "id": int(r[0]),
            "user_id": r[1],
            "action": str(r[2]),
            "table_name": r[3],
            "record_id": r[4],
            "ip_address": r[5],
            "created_at": r[6].isoformat() if hasattr(r[6], "isoformat") else str(r[6]),
        })
    return jsonify({"audit_logs": logs, "count": len(logs)}), 200


@app.route("/internal/tickets", methods=["POST"])
def internal_issue_tickets():
    """Called internally by Allocation Worker to mint unique QR ticket codes & record audit log."""
    data = request.get_json(silent=True) or {}
    invoice_number = data.get("invoice_number")
    user_id = int(data.get("user_id", 0))
    concert_id = int(data.get("concert_id", 1))
    seats = data.get("seats") or []
    ip_address = str(data.get("ip_address", "127.0.0.1"))

    if not invoice_number or not seats:
        return jsonify({"error": "invoice_number dan seats wajib diisi"}), 400

    ticket_docs = []
    for seat in seats:
        ticket_docs.append({
            "ticket_code": str(uuid.uuid4()),
            "invoice_number": invoice_number,
            "user_id": user_id,
            "concert_id": concert_id,
            "seat_number": str(seat),
            "is_used": False,
            "is_deleted": False,
        })

    shard_id = save_tickets(invoice_number, ticket_docs)

    try:
        with reference_db_cursor(commit=True) as (_conn, cur, is_sqlite):
            sql = adapt_sql(
                "INSERT INTO audit_logs (user_id, action, table_name, record_id, ip_address) VALUES (%s, %s, %s, %s, %s)",
                is_sqlite,
            )
            cur.execute(sql, (user_id, f"ticket_issued:{invoice_number}", "tickets", concert_id, ip_address))
    except Exception:
        pass

    return jsonify({
        "status": "issued",
        "invoice_number": invoice_number,
        "shard_id": shard_id,
        "tickets": ticket_docs,
    }), 201


# Public routes sesuai Dokumen Bab 4.2 + alias backward-compatible
app.add_url_rule("/api/tickets/mine", view_func=_my_tickets, methods=["GET"])
app.add_url_rule("/api/v1/tickets/mine", view_func=_my_tickets, methods=["GET"])

app.add_url_rule("/api/tickets/audit", view_func=_audit_logs, methods=["GET"])
app.add_url_rule("/api/v1/tickets/audit", view_func=_audit_logs, methods=["GET"])

app.add_url_rule("/api/tickets/<invoice_number>", view_func=_tickets_by_invoice, methods=["GET"])
app.add_url_rule("/api/v1/tickets/<invoice_number>", view_func=_tickets_by_invoice, methods=["GET"])


if __name__ == "__main__":
    run_flask_service(app, int(os.getenv("PORT", 5004)))
