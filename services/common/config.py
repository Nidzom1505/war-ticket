"""
TicketWar Common – Configuration loaded from environment variables.
Supports both Docker (PostgreSQL + Redis) and Native Windows (SQLite + Local Broker) modes.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env from project root if present
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(_PROJECT_ROOT / ".env", override=False)


class Config:
    # -- Service Identity --
    SERVICE_NAME = os.getenv("SERVICE_NAME", "unknown-service")
    INSTANCE_ID = os.getenv("INSTANCE_ID", os.getenv("HOSTNAME", f"{SERVICE_NAME}-1"))
    NODE_ROLE = os.getenv("NODE_ROLE", "primary")  # primary (PC 1) | backup (PC 2)
    PORT = int(os.getenv("PORT", 5000))

    # -- Storage Backends --
    # DB_BACKEND: "postgres" (Docker/Production) or "sqlite" (Native Windows zero-install)
    DB_BACKEND = os.getenv("DB_BACKEND", "postgres").lower()
    DATA_DIR = Path(os.getenv("DATA_DIR", str(_PROJECT_ROOT / "data")))

    # -- PostgreSQL / Citus Coordinator & Shards --
    POSTGRES_HOST = os.getenv("DB_COORDINATOR_HOST", os.getenv("POSTGRES_HOST", "localhost"))
    POSTGRES_PORT = int(os.getenv("POSTGRES_PORT", 5432))
    POSTGRES_USER = os.getenv("POSTGRES_USER", "ticketwar")
    POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "ticketwar_secret")
    POSTGRES_DB = os.getenv("POSTGRES_DB", "ticketwar_db")

    # Optional comma-separated PostgreSQL shard DSNs:
    # e.g. "shard_1=postgresql://user:pass@pg-shard1:5432/db,shard_2=postgresql://user:pass@pg-shard2:5432/db"
    PG_SHARD_DSNS = os.getenv("PG_SHARD_DSNS", "")

    # -- Dynamic Sharding Policy --
    SHARD_MIN_COUNT = int(os.getenv("SHARD_MIN_COUNT", 2))
    SHARD_MAX_COUNT = int(os.getenv("SHARD_MAX_COUNT", 6))
    SHARD_SCALE_OUT_ROWS = int(os.getenv("SHARD_SCALE_OUT_ROWS", 10))
    SHARD_SCALE_IN_ROWS = int(os.getenv("SHARD_SCALE_IN_ROWS", 4))
    SHARD_AUTO_ENABLED = os.getenv("SHARD_AUTO_ENABLED", "true").lower() == "true"

    # -- Redis / Message Broker --
    # REDIS_BACKEND: "redis" (Redis 7 / Sentinel) or "local" (Native HTTP broker)
    REDIS_BACKEND = os.getenv("REDIS_BACKEND", "redis").lower()
    REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
    REDIS_PORT = int(os.getenv("REDIS_PORT", 6379))
    REDIS_SENTINELS = os.getenv("REDIS_SENTINELS", "")  # host1:26379,host2:26379
    REDIS_MASTER_NAME = os.getenv("REDIS_MASTER_NAME", "mymaster")
    LOCAL_BROKER_URL = os.getenv("LOCAL_BROKER_URL", "http://127.0.0.1:6380")

    # -- Pure Stateless JWT --
    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "ticketwar-super-secret-stateless-jwt-key-2026")
    JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
    JWT_EXPIRATION_HOURS = int(os.getenv("JWT_EXPIRATION_HOURS", 24))
    JWT_PRIVATE_KEY_FILE = os.getenv("JWT_PRIVATE_KEY_FILE", "")
    JWT_PUBLIC_KEY_FILE = os.getenv("JWT_PUBLIC_KEY_FILE", "")

    # -- Internal Microservice URLs (for /internal/* calls) --
    CATALOG_SERVICE_URL = os.getenv("CATALOG_SERVICE_URL", "http://catalog-service:5000")
    TICKET_SERVICE_URL = os.getenv("TICKET_SERVICE_URL", "http://ticket-service:5000")
    ORDER_SERVICE_URL = os.getenv("ORDER_SERVICE_URL", "http://order-service:5000")
    AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://auth-service:5000")

    # -- DRP Cross-Node Replication --
    DRP_PEER_URL = os.getenv("DRP_PEER_URL", "")  # e.g. http://192.168.1.20:8080
    DRP_SYNC_SECRET = os.getenv("DRP_SYNC_SECRET", "ticketwar-drp-sync-2026")
