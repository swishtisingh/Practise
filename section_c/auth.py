"""Password hashing and small HS256 JWT helpers (stdlib only)."""
import base64
import hashlib
import hmac
import json
import os
import time


def _b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def hash_password(password, salt=None):
    salt = salt or os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 180000).hex()
    return f"{salt}${digest}"


def verify_password(password, encoded):
    try:
        salt, expected = encoded.split("$", 1)
        actual = hash_password(password, salt).split("$", 1)[1]
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def create_token(emp_code, role, secret=None, now=None):
    secret = secret or os.environ.get("JWT_SECRET")
    if not secret:
        raise RuntimeError("JWT_SECRET environment variable is required")
    now = int(time.time() if now is None else now)
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64(json.dumps({"sub": emp_code, "role": role, "iat": now, "exp": now + 3600}, separators=(",", ":")).encode())
    signing = f"{header}.{payload}"
    signature = _b64(hmac.new(secret.encode(), signing.encode(), hashlib.sha256).digest())
    return f"{signing}.{signature}"


def decode_token(token, secret=None, now=None):
    secret = secret or os.environ.get("JWT_SECRET")
    if not secret:
        raise ValueError("invalid token")
    try:
        header, payload, signature = token.split(".")
        signing = f"{header}.{payload}"
        expected = _b64(hmac.new(secret.encode(), signing.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(expected, signature):
            raise ValueError("invalid token")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if claims.get("exp", 0) <= int(time.time() if now is None else now):
            raise ValueError("expired token")
        return claims
    except Exception as exc:
        raise ValueError("invalid token") from exc
