"""
TicketWar Common – Standardized Flask App Factory for all Microservices.

Menyediakan:
- Endpoint `/health` (sesuai Dokumen Bab 3.3 & Docker Compose healthcheck)
- Header `X-Server-ID`, `X-Service-Name`, `X-Node-Role` pada setiap response
  (membuktikan Load Balancing & Stateless Failover saat UAS Soal #1 & #5)
- CORS standar
"""

import logging
import os
import time
from flask import Flask, jsonify, request

from services.common.config import Config

_START_TIME = time.time()


def create_service_app(service_name: str) -> Flask:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    app = Flask(service_name)
    app.config["JSON_SORT_KEYS"] = False

    instance_id = os.getenv("INSTANCE_ID", os.getenv("HOSTNAME", f"{service_name}-1"))
    node_role = Config.NODE_ROLE

    @app.before_request
    def _handle_options():
        if request.method == "OPTIONS":
            resp = app.make_default_options_response()
            return resp
        return None

    @app.after_request
    def _add_headers(response):
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-DRP-Secret"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        response.headers["Access-Control-Expose-Headers"] = (
            "X-Server-ID, X-Service-Name, X-Node-Role, X-Cache-Status, X-Served-By, X-Shard-ID"
        )
        response.headers["X-Service-Name"] = service_name
        response.headers["X-Server-ID"] = instance_id
        response.headers["X-Node-Role"] = node_role
        return response

    @app.route("/health", methods=["GET"])
    @app.route("/api/health", methods=["GET"])
    def health():
        return jsonify({
            "status": "ok",
            "service": service_name,
            "instance_id": instance_id,
            "node_role": node_role,
            "db_backend": Config.DB_BACKEND,
            "redis_backend": Config.REDIS_BACKEND,
            "uptime_sec": round(time.time() - _START_TIME, 1),
        }), 200

    return app


def run_flask_service(app: Flask, port: int) -> None:
    """Run Flask using Waitress (if installed) or threaded Werkzeug WSGI server."""
    try:
        from waitress import serve
        serve(app, host="0.0.0.0", port=port, threads=8)
    except ImportError:
        app.run(host="0.0.0.0", port=port, debug=False, threaded=True, use_reloader=False)
