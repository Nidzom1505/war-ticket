"""
TicketWar – Event Catalog Microservice (Supporting Subdomain).

Kepemilikan Tabel (DDD Bab 3.2): `concerts`, `ticket_categories`
Rute Publik:
- GET  /api/catalog/concerts          (CDN/Edge Cacheable, sinkron kuota live dari Redis)
- POST /api/catalog/concerts          (EO / Admin membuat konser & kategori baru)
Rute Internal (diblokir di Gateway HTTP 404 sesuai Dokumen Bab 4.2):
- GET  /internal/catalog/categories/<id>
- POST /internal/catalog/categories/<id>/decrement
"""

import os
from flask import jsonify, make_response, request

from services.common.app_factory import create_service_app, run_flask_service
from services.common.auth_middleware import jwt_required
from services.common.db import adapt_sql, reference_db_cursor
from services.common.redis_client import get_redis_client

app = create_service_app("catalog-service")


def _sync_quota_to_redis(categories: list[dict]) -> None:
    try:
        r = get_redis_client()
        for cat in categories:
            key = f"quota:{cat['id']}"
            if not r.exists(key):
                r.set(key, cat["available_quota"])
    except Exception:
        pass


def _list_concerts():
    try:
        with reference_db_cursor(commit=False) as (_conn, cur, is_sqlite):
            cur.execute(
                """
                SELECT id, organizer_id, title, artist, venue, concert_date, status
                  FROM concerts
                 WHERE status = 'published'
                 ORDER BY id ASC
                """
            )
            concert_rows = cur.fetchall()
            if not concert_rows:
                return jsonify({"concerts": []}), 200

            cur.execute(
                """
                SELECT id, concert_id, category_name, price, total_quota, available_quota
                  FROM ticket_categories
                 ORDER BY concert_id, id
                """
            )
            cat_rows = cur.fetchall()

        cat_map: dict[int, list[dict]] = {}
        all_cats: list[dict] = []
        for r in cat_rows:
            cat = {
                "id": int(r[0]),
                "concert_id": int(r[1]),
                "category_name": str(r[2]),
                "price": float(r[3]),
                "total_quota": int(r[4]),
                "available_quota": int(r[5]),
            }
            cat_map.setdefault(cat["concert_id"], []).append(cat)
            all_cats.append(cat)

        _sync_quota_to_redis(all_cats)

        try:
            redis_cli = get_redis_client()
            for cat in all_cats:
                live = redis_cli.get(f"quota:{cat['id']}")
                if live is not None:
                    cat["available_quota"] = max(0, int(live))
        except Exception:
            pass

        concerts = []
        for r in concert_rows:
            c_id = int(r[0])
            c_date = r[5].isoformat() if hasattr(r[5], "isoformat") else str(r[5])
            concerts.append({
                "id": c_id,
                "organizer_id": int(r[1]),
                "title": str(r[2]),
                "artist": str(r[3]),
                "venue": str(r[4]),
                "concert_date": c_date,
                "status": str(r[6]),
                "default_shard": "shard_1" if c_id % 2 == 1 else "shard_2",
                "categories": cat_map.get(c_id, []),
            })

        resp = make_response(jsonify({
            "concerts": concerts,
            "served_by": os.getenv("INSTANCE_ID", "catalog-service-1"),
        }), 200)
        # Cache header sesuai Dokumen Bab 4.2 (15 detik edge cache / CDN)
        resp.headers["Cache-Control"] = "public, max-age=15"
        return resp
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@jwt_required(roles=["eo", "admin"])
def _create_concert(*, current_user: dict):
    """EO / Admin endpoint to add a new concert + categories (also great for DRP test!)."""
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()
    artist = str(data.get("artist", "")).strip()
    venue = str(data.get("venue", "")).strip()
    concert_date = str(data.get("concert_date", "2026-12-31T19:00:00+07:00")).strip()
    categories = data.get("categories") or [
        {"category_name": "REGULER", "price": 1000000, "total_quota": 50}
    ]

    if not title or not artist or not venue:
        return jsonify({"error": "title, artist, dan venue wajib diisi"}), 400

    try:
        with reference_db_cursor(commit=True) as (_conn, cur, is_sqlite):
            if is_sqlite:
                cur.execute(
                    """
                    INSERT INTO concerts (organizer_id, title, artist, venue, concert_date, status)
                    VALUES (?, ?, ?, ?, ?, 'published')
                    """,
                    (current_user["user_id"], title, artist, venue, concert_date),
                )
                concert_id = cur.lastrowid
                created_cats = []
                for c in categories:
                    q = int(c.get("total_quota", 50))
                    cur.execute(
                        """
                        INSERT INTO ticket_categories (concert_id, category_name, price, total_quota, available_quota)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (concert_id, str(c["category_name"]), float(c["price"]), q, q),
                    )
                    created_cats.append({
                        "id": cur.lastrowid,
                        "concert_id": concert_id,
                        "category_name": str(c["category_name"]),
                        "price": float(c["price"]),
                        "total_quota": q,
                        "available_quota": q,
                    })
            else:
                cur.execute(
                    """
                    INSERT INTO concerts (organizer_id, title, artist, venue, concert_date, status)
                    VALUES (%s, %s, %s, %s, %s, 'published')
                    RETURNING id
                    """,
                    (current_user["user_id"], title, artist, venue, concert_date),
                )
                concert_id = cur.fetchone()[0]
                created_cats = []
                for c in categories:
                    q = int(c.get("total_quota", 50))
                    cur.execute(
                        """
                        INSERT INTO ticket_categories (concert_id, category_name, price, total_quota, available_quota)
                        VALUES (%s, %s, %s, %s, %s)
                        RETURNING id
                        """,
                        (concert_id, str(c["category_name"]), float(c["price"]), q, q),
                    )
                    cat_id = cur.fetchone()[0]
                    created_cats.append({
                        "id": cat_id,
                        "concert_id": concert_id,
                        "category_name": str(c["category_name"]),
                        "price": float(c["price"]),
                        "total_quota": q,
                        "available_quota": q,
                    })

        _sync_quota_to_redis(created_cats)
        return jsonify({
            "message": "Konser berhasil ditambahkan",
            "concert": {
                "id": concert_id,
                "title": title,
                "artist": artist,
                "venue": venue,
                "concert_date": concert_date,
                "categories": created_cats,
            },
        }), 201
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# ── Internal Endpoints (diblokir di Gateway HTTP 404 sesuai Dokumen Bab 4.2) ──
@app.route("/internal/catalog/categories/<int:category_id>", methods=["GET"])
def internal_get_category(category_id: int):
    try:
        with reference_db_cursor(commit=False) as (_conn, cur, is_sqlite):
            sql = adapt_sql(
                "SELECT id, concert_id, category_name, price, total_quota, available_quota FROM ticket_categories WHERE id = %s",
                is_sqlite,
            )
            cur.execute(sql, (category_id,))
            row = cur.fetchone()
        if row is None:
            return jsonify({"error": "Category not found"}), 404
        return jsonify({
            "id": int(row[0]),
            "concert_id": int(row[1]),
            "category_name": str(row[2]),
            "price": float(row[3]),
            "total_quota": int(row[4]),
            "available_quota": int(row[5]),
        }), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/internal/catalog/categories/<int:category_id>/decrement", methods=["POST"])
def internal_decrement_quota(category_id: int):
    data = request.get_json(silent=True) or {}
    quantity = int(data.get("quantity", 1))
    try:
        with reference_db_cursor(commit=True) as (_conn, cur, is_sqlite):
            sql = adapt_sql(
                """
                UPDATE ticket_categories
                   SET available_quota = available_quota - %s
                 WHERE id = %s AND available_quota >= %s
                """,
                is_sqlite,
            )
            cur.execute(sql, (quantity, category_id, quantity))
            if cur.rowcount == 0:
                return jsonify({"error": "DB quota insufficient"}), 409
        return jsonify({"status": "ok", "category_id": category_id, "decremented": quantity}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/internal/catalog/reset-quota", methods=["POST"])
def internal_reset_quota():
    data = request.get_json(silent=True) or {}
    new_quota = int(data.get("quota", 100))
    try:
        with reference_db_cursor(commit=True) as (_conn, cur, is_sqlite):
            sql = adapt_sql(
                "UPDATE ticket_categories SET total_quota = %s, available_quota = %s",
                is_sqlite,
            )
            cur.execute(sql, (new_quota, new_quota))
            cur.execute("SELECT id FROM ticket_categories")
            cat_ids = [int(r[0]) for r in cur.fetchall()]
        r = get_redis_client()
        for cid in cat_ids:
            r.set(f"quota:{cid}", new_quota)
        return jsonify({"status": "ok", "reset_categories": len(cat_ids), "quota": new_quota}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# Public routes sesuai Dokumen Bab 4.2 + alias backward-compatible
app.add_url_rule("/api/catalog/concerts", view_func=_list_concerts, methods=["GET"])
app.add_url_rule("/api/catalog/concerts", view_func=_create_concert, methods=["POST"])
app.add_url_rule("/api/v1/concerts", view_func=_list_concerts, methods=["GET"])
app.add_url_rule("/api/v1/concerts/", view_func=_list_concerts, methods=["GET"])
app.add_url_rule("/api/v1/concerts", view_func=_create_concert, methods=["POST"])


if __name__ == "__main__":
    run_flask_service(app, int(os.getenv("PORT", 5002)))
