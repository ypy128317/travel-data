"""密码哈希、服务端会话与登录审计。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from typing import Any

from .database import db_cursor, execute, fetch_one
from .utils import local_now

PBKDF2_ROUNDS = 120_000


def hash_password(raw: str, salt: str | None = None) -> str:
    salt_value = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        raw.encode("utf-8"),
        salt_value.encode("utf-8"),
        PBKDF2_ROUNDS,
    ).hex()
    return f"pbkdf2_sha256${salt_value}${digest}"


def verify_password(raw: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algo, salt, expected = stored.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256",
            raw.encode("utf-8"),
            salt.encode("utf-8"),
            PBKDF2_ROUNDS,
        ).hex()
        return hmac.compare_digest(actual, expected)
    except (TypeError, ValueError):
        return False


def bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_auth_session(
    *,
    subject_type: str,
    subject_id: int,
    ttl_hours: int,
    user_agent: str | None = None,
) -> tuple[str, datetime]:
    token = secrets.token_urlsafe(32)
    now = local_now()
    expires_at = now + timedelta(hours=ttl_hours)
    with db_cursor() as (_, cursor):
        cursor.execute(
            """
            INSERT INTO auth_sessions (
                token_hash, subject_type, subject_id, expires_at,
                revoked_at, last_seen_at, user_agent, created_at
            ) VALUES (%s, %s, %s, %s, NULL, %s, %s, %s)
            """,
            (
                hash_session_token(token),
                subject_type,
                subject_id,
                expires_at,
                now,
                (user_agent or "")[:500] or None,
                now,
            ),
        )
    return token, expires_at


def resolve_auth_session(
    token: str,
    *,
    subject_type: str,
) -> dict[str, Any] | None:
    row = fetch_one(
        """
        SELECT *
        FROM auth_sessions
        WHERE token_hash = %s
          AND subject_type = %s
          AND revoked_at IS NULL
        LIMIT 1
        """,
        (hash_session_token(token), subject_type),
    )
    if row is None:
        return None
    now = local_now()
    if row["expires_at"] <= now:
        execute(
            "UPDATE auth_sessions SET revoked_at = %s WHERE id = %s",
            (now, row["id"]),
        )
        return None
    execute(
        "UPDATE auth_sessions SET last_seen_at = %s WHERE id = %s",
        (now, row["id"]),
    )
    return row


def revoke_auth_session(token: str) -> None:
    execute(
        """
        UPDATE auth_sessions
        SET revoked_at = %s
        WHERE token_hash = %s AND revoked_at IS NULL
        """,
        (local_now(), hash_session_token(token)),
    )


def revoke_subject_sessions(subject_type: str, subject_id: int) -> None:
    execute(
        """
        UPDATE auth_sessions
        SET revoked_at = %s
        WHERE subject_type = %s AND subject_id = %s AND revoked_at IS NULL
        """,
        (local_now(), subject_type, subject_id),
    )


def audit_login(
    *,
    subject_type: str,
    identifier: str,
    success: bool,
    reason: str | None = None,
    user_agent: str | None = None,
) -> None:
    execute(
        """
        INSERT INTO auth_login_audit (
            subject_type, identifier, success, reason, user_agent, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (
            subject_type,
            identifier[:100],
            1 if success else 0,
            (reason or "")[:255] or None,
            (user_agent or "")[:500] or None,
            local_now(),
        ),
    )
