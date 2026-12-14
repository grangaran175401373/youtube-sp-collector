from __future__ import annotations

import hashlib
import hmac
import time

AUTH_STORAGE_KEY = "yt_sp_collector_auth_token"
DEFAULT_REMEMBER_DAYS = 30
_TOKEN_CONTEXT_PREFIX = "yt-sp-collector-auth:v1:"


def verify_password(entered: str, expected: str) -> bool:
    """タイミング攻撃対策付きでパスワードを照合する."""
    if not expected:
        return False
    return hmac.compare_digest(entered, expected)


def _sign_expiry(password: str, expires_ts: int) -> str:
    message = f"{_TOKEN_CONTEXT_PREFIX}{expires_ts}".encode("utf-8")
    return hmac.new(password.encode("utf-8"), message, hashlib.sha256).hexdigest()


def create_auth_token(
    password: str,
    *,
    ttl_days: int = DEFAULT_REMEMBER_DAYS,
    now: int | None = None,
) -> str:
    """有効期限付きの HMAC-SHA256 署名済みログイン保持トークンを生成する.

    平文パスワードは含まず、サーバー側で APP_PASSWORD を変更すると
    既存トークンは自動的に無効化される。
    """
    if not password:
        raise ValueError("password must not be empty")
    if ttl_days <= 0:
        raise ValueError("ttl_days must be positive")

    current_ts = int(time.time()) if now is None else int(now)
    expires_ts = current_ts + int(ttl_days) * 86400
    sig = _sign_expiry(password, expires_ts)
    return f"{expires_ts}.{sig}"


def verify_auth_token(
    token: str | None,
    password: str,
    *,
    now: int | None = None,
) -> bool:
    """ログイン保持トークンの署名と有効期限を検証する."""
    if not token or not password:
        return False

    parts = token.strip().split(".")
    if len(parts) != 2:
        return False

    expires_str, provided_sig = parts
    if not expires_str.isdigit() or not provided_sig:
        return False

    expires_ts = int(expires_str)
    current_ts = int(time.time()) if now is None else int(now)
    if expires_ts <= current_ts:
        return False

    expected_sig = _sign_expiry(password, expires_ts)
    return hmac.compare_digest(provided_sig, expected_sig)
