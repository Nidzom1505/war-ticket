"""
TicketWar – Auth & Identity Microservice (Generic Subdomain).

Kepemilikan Tabel (DDD Bab 3.2): `users` (Reference Table)
Rute:
- POST /api/auth/register
- POST /api/auth/login       -> menerbitkan Pure Stateless JWT
- GET  /api/auth/me          -> verifikasi token stateless (tanpa Redis/session)
- GET  /health
"""

import os
import bcrypt
from flask import jsonify, request

from services.common.app_factory import create_service_app, run_flask_service
from services.common.auth_middleware import encode_token, jwt_required
from services.common.config import Config
from services.common.db import adapt_sql, reference_db_cursor

app = create_service_app("auth-service")


def _register_handler():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    email = str(data.get("email", "")).strip()
    password = str(data.get("password", ""))
    role = str(data.get("role", "customer")).strip()

    if not username or not email or not password:
        return jsonify({"error": "username, email, dan password wajib diisi"}), 400
    if role not in ("customer", "eo", "admin"):
        return jsonify({"error": "Role tidak valid"}), 400

    password_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

    try:
        with reference_db_cursor(commit=True) as (_conn, cur, is_sqlite):
            if is_sqlite:
                cur.execute(
                    "INSERT INTO users (username, email, password_hash, role) VALUES (?, ?, ?, ?)",
                    (username, email, password_hash, role),
                )
                uid = cur.lastrowid
                cur.execute(
                    "SELECT id, username, email, role, created_at FROM users WHERE id = ?",
                    (uid,),
                )
                row = cur.fetchone()
            else:
                cur.execute(
                    """
                    INSERT INTO users (username, email, password_hash, role)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, username, email, role, created_at
                    """,
                    (username, email, password_hash, role),
                )
                row = cur.fetchone()

        created_val = row[4].isoformat() if hasattr(row[4], "isoformat") else str(row[4])
        return jsonify({
            "message": "Registrasi berhasil",
            "served_by": os.getenv("INSTANCE_ID", "auth-service-1"),
            "user": {
                "id": row[0],
                "username": row[1],
                "email": row[2],
                "role": row[3],
                "created_at": created_val,
            },
        }), 201
    except Exception as exc:
        msg = str(exc).lower()
        if getattr(exc, "pgcode", None) == "23505" or "unique" in msg:
            return jsonify({"error": "Username atau email sudah terdaftar"}), 409
        return jsonify({"error": str(exc)}), 500


def _login_handler():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))

    if not username or not password:
        return jsonify({"error": "username dan password wajib diisi"}), 400

    try:
        with reference_db_cursor(commit=False) as (_conn, cur, is_sqlite):
            sql = adapt_sql(
                "SELECT id, username, email, password_hash, role, is_active FROM users WHERE username = %s",
                is_sqlite,
            )
            cur.execute(sql, (username,))
            row = cur.fetchone()

        if row is None:
            return jsonify({"error": "Username atau password salah"}), 401

        user_id, db_username, email, password_hash, role, is_active = row
        if not bool(is_active):
            return jsonify({"error": "Akun dinonaktifkan"}), 403
        if not bcrypt.checkpw(password.encode("utf-8"), str(password_hash).encode("utf-8")):
            return jsonify({"error": "Username atau password salah"}), 401

        token = encode_token(int(user_id), str(db_username), str(role))
        return jsonify({
            "message": "Login berhasil (Pure Stateless JWT)",
            "served_by": os.getenv("INSTANCE_ID", "auth-service-1"),
            "token": token,
            "user": {
                "id": int(user_id),
                "username": str(db_username),
                "email": str(email),
                "role": str(role),
            },
        }), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@jwt_required
def _me_handler(*, current_user: dict):
    """Pure Stateless verification endpoint – proves zero session loss across server failover."""
    return jsonify({
        "authenticated": True,
        "stateless": True,
        "served_by": os.getenv("INSTANCE_ID", "auth-service-1"),
        "node_role": Config.NODE_ROLE,
        "user": {
            "id": current_user["user_id"],
            "username": current_user["username"],
            "role": current_user["role"],
        },
    }), 200


# Routes sesuai Dokumen Bab 4.2 + alias backward-compatible /api/v1/auth
app.add_url_rule("/api/auth/register", view_func=_register_handler, methods=["POST"])
app.add_url_rule("/api/v1/auth/register", view_func=_register_handler, methods=["POST"])

app.add_url_rule("/api/auth/login", view_func=_login_handler, methods=["POST"])
app.add_url_rule("/api/v1/auth/login", view_func=_login_handler, methods=["POST"])

app.add_url_rule("/api/auth/me", view_func=_me_handler, methods=["GET"])
app.add_url_rule("/api/v1/auth/me", view_func=_me_handler, methods=["GET"])


if __name__ == "__main__":
    run_flask_service(app, int(os.getenv("PORT", 5001)))
