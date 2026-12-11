"""密码哈希、服务端会话与登录审计。"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta
from typing import Any

from .database import db_cursor, execute, fetch_one
from .utils import local_now

PBKDF2_ROUNDS = 120_000

# 密码强度基线：后台账号一旦被撞开就是全量数据，门槛不能按 C 端来设。
PASSWORD_MIN_LEN = 10
PASSWORD_MAX_LEN = 64

# 常见弱口令（小写比较），这些即使长度够也不放行
_WEAK_PASSWORDS = {
    "1234567890", "12345678910", "password12", "password123", "qwertyuiop",
    "1qaz2wsx3e", "abcd123456", "admin12345", "administrator", "yunyou1234",
    "travel1234", "abc1234567", "aa12345678", "woaini1314", "5201314520",
}


def password_problem(raw: str) -> str | None:
    """校验后台密码强度：通过返回 None，不通过返回给用户看的原因。

    规则刻意保守但可执行：≥10 位、必须同时含字母和数字、不能是常见弱口令、
    字符种类不能过于单一（例如 Aa11111111 这种）。
    """
    value = raw or ""
    if len(value) < PASSWORD_MIN_LEN:
        return f"密码至少 {PASSWORD_MIN_LEN} 位"
    if len(value) > PASSWORD_MAX_LEN:
        return f"密码最长 {PASSWORD_MAX_LEN} 位"
    if not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
        return "密码需要同时包含字母和数字"
    if value.lower() in _WEAK_PASSWORDS:
        return "该密码过于常见，请换一个"
    if len(set(value)) < 4:
        return "密码字符重复过多，请换一个"
    # 连续键盘序列 / 连续数字（1234、abcd、qwer）出现 4 位以上直接拒绝
    lowered = value.lower()
    for seq in ("0123456789", "abcdefghijklmnopqrstuvwxyz", "qwertyuiop", "asdfghjkl", "zxcvbnm"):
        for i in range(len(seq) - 3):
            if seq[i:i + 4] in lowered:
                return "密码包含连续序列，请换一个"
    return None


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
    client_ip: str = "",
) -> None:
    """记录一次登录尝试。审计失败不能反过来影响登录，所以整段包在 try 里。"""
    payload = (
        subject_type,
        identifier[:100],
        1 if success else 0,
        (reason or "")[:255] or None,
        (user_agent or "")[:500] or None,
        (client_ip or "")[:60],
        local_now(),
    )
    try:
        execute(
            """
            INSERT INTO auth_login_audit (
                subject_type, identifier, success, reason, user_agent, client_ip, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            payload,
        )
    except Exception:
        # 老环境可能还没有 client_ip 列，降级为不带 IP 写入
        try:
            execute(
                """
                INSERT INTO auth_login_audit (
                    subject_type, identifier, success, reason, user_agent, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (payload[0], payload[1], payload[2], payload[3], payload[4], payload[6]),
            )
        except Exception:
            pass
