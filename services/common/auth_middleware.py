"""
TicketWar Common – Pure Stateless JWT Authentication & RBAC Middleware.

Sesuai Dokumen Bab 2.3:
- Tidak ada sesi yang disimpan di memori server atau Redis.
- Mendukung HMAC-SHA256 (HS256) dan RS256 (asimetris public/private key via PyJWT).
- Validasi token dilakukan independen (< 1 ms) di setiap replika microservice & lintas laptop.
- Memiliki fallback RFC-7519 HS256 murni berbasis stdlib agar tetap jalan tanpa dependensi ekstra.
"""

import base64
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

from flask import jsonify, request

from services.common.config import Config

try:
    import jwt as _pyjwt
except ImportError:
    _pyjwt = None


class TokenExpiredError(Exception):
    pass


class TokenInvalidError(Exception):
    pass


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def _stdlib_encode_hs256(payload: dict, secret: str) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    h_seg = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_seg = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_seg}.{p_seg}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_seg}.{p_seg}.{_b64url_encode(sig)}"


def _stdlib_decode_hs256(token: str, secret: str) -> dict:
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenInvalidError("Malformed JWT")
    h_seg, p_seg, s_seg = parts
    signing_input = f"{h_seg}.{p_seg}".encode("ascii")
    expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    try:
        actual_sig = _b64url_decode(s_seg)
    except Exception as exc:
        raise TokenInvalidError("Invalid signature encoding") from exc
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise TokenInvalidError("Invalid signature")
    try:
        payload = json.loads(_b64url_decode(p_seg).decode("utf-8"))
    except Exception as exc:
        raise TokenInvalidError("Invalid payload") from exc
    exp = payload.get("exp")
    if exp is not None and time.time() > float(exp):
        raise TokenExpiredError("Token expired")
    return payload


def _load_key(path_str: str) -> str | None:
    if not path_str:
        return None
    p = Path(path_str)
    if p.exists():
        return p.read_text(encoding="utf-8")
    return None


def _get_signing_key() -> tuple[str, str]:
    if Config.JWT_ALGORITHM.startswith("RS"):
        priv = _load_key(Config.JWT_PRIVATE_KEY_FILE)
        if priv:
            return priv, Config.JWT_ALGORITHM
    return Config.JWT_SECRET_KEY, "HS256"


def _get_verify_key() -> tuple[str, list[str]]:
    if Config.JWT_ALGORITHM.startswith("RS"):
        pub = _load_key(Config.JWT_PUBLIC_KEY_FILE)
        if pub:
            return pub, [Config.JWT_ALGORITHM]
    return Config.JWT_SECRET_KEY, ["HS256"]


def encode_token(user_id: int, username: str, role: str) -> str:
    """Create a cryptographically signed Pure Stateless JWT."""
    now = datetime.now(timezone.utc)
    exp = now + timedelta(hours=Config.JWT_EXPIRATION_HOURS)
    payload = {
        "user_id": user_id,
        "username": username,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "iss": "ticketwar-auth-service",
    }
    key, alg = _get_signing_key()
    if _pyjwt is not None:
        return _pyjwt.encode(payload, key, algorithm=alg)
    return _stdlib_encode_hs256(payload, Config.JWT_SECRET_KEY)


def decode_token(token: str) -> dict:
    """Verify JWT signature & expiry locally without DB or Redis lookup."""
    key, algs = _get_verify_key()
    if _pyjwt is not None:
        try:
            return _pyjwt.decode(token, key, algorithms=algs)
        except _pyjwt.ExpiredSignatureError as exc:
            raise TokenExpiredError("Token sudah kedaluwarsa") from exc
        except _pyjwt.InvalidTokenError as exc:
            raise TokenInvalidError("Token tidak valid") from exc
    return _stdlib_decode_hs256(token, Config.JWT_SECRET_KEY)


def jwt_required(f=None, *, roles: list[str] | None = None):
    """
    Decorator enforcing Pure Stateless JWT + Role-Based Access Control (RBAC).

    Usage:
        @jwt_required
        @jwt_required(roles=["customer"])
        @jwt_required(roles=["eo", "admin"])
    """
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            auth_header = request.headers.get("Authorization", "")
            if not auth_header.startswith("Bearer "):
                return jsonify({"error": "Token tidak ditemukan"}), 401

            token = auth_header.split(" ", 1)[1].strip()
            try:
                claims = decode_token(token)
            except TokenExpiredError:
                return jsonify({"error": "Token sudah kedaluwarsa"}), 401
            except TokenInvalidError:
                return jsonify({"error": "Token tidak valid"}), 401

            if roles and claims.get("role") not in roles:
                return jsonify({"error": "Akses ditolak (RBAC)"}), 403

            kwargs["current_user"] = claims
            return fn(*args, **kwargs)
        return wrapper

    if f is not None:
        return decorator(f)
    return decorator
