"""站内通知中心：写入、查询、未读统计、标记已读。

三类接收方：
  - user  : 游客，recipient_id = users.id
  - guide : 导游，recipient_id = guides.id
  - admin : 管理员，recipient_id = 0（全体管理员共享一条通知）

所有写操作都在调用方已有的事务 cursor 内执行，避免跨库事务不一致。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .utils import format_datetime, local_now

VALID_TYPES = {
    "user",
    "guide",
    "admin",
}


def notify(
    cursor,
    *,
    recipient_type: str,
    recipient_id: int,
    type_code: str,
    title: str,
    body: str = "",
    target_url: str = "",
    ref_id: int = 0,
    now: datetime | None = None,
) -> int:
    """写入一条通知，返回通知 ID。调用方负责事务提交。"""
    if recipient_type not in VALID_TYPES:
        raise ValueError(f"未知通知接收方类型：{recipient_type}")
    now = now or local_now()
    cursor.execute(
        """
        INSERT INTO notifications (
            recipient_type, recipient_id, type_code, title, body,
            target_url, ref_id, is_read, created_at, read_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, 0, %s, NULL)
        """,
        (
            recipient_type,
            int(recipient_id),
            type_code[:40],
            title[:200],
            (body or "")[:1000],
            (target_url or "")[:300],
            int(ref_id or 0),
            now,
        ),
    )
    return int(cursor.lastrowid)


def _payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "typeCode": row["type_code"],
        "title": row["title"],
        "body": row["body"] or "",
        "targetUrl": row["target_url"] or "",
        "refId": int(row["ref_id"] or 0),
        "isRead": bool(row["is_read"]),
        "createdAt": format_datetime(row["created_at"]),
        "readAt": format_datetime(row["read_at"]) if row["read_at"] else None,
    }


def list_notifications(
    cursor,
    *,
    recipient_type: str,
    recipient_id: int,
    limit: int = 50,
) -> dict[str, Any]:
    cursor.execute(
        """
        SELECT id, type_code, title, body, target_url, ref_id,
               is_read, created_at, read_at
        FROM notifications
        WHERE recipient_type = %s AND recipient_id = %s
        ORDER BY id DESC LIMIT %s
        """,
        (recipient_type, recipient_id, limit),
    )
    rows = cursor.fetchall() or []
    cursor.execute(
        """
        SELECT COUNT(*) AS c FROM notifications
        WHERE recipient_type = %s AND recipient_id = %s AND is_read = 0
        """,
        (recipient_type, recipient_id),
    )
    unread = int((cursor.fetchone() or {}).get("c") or 0)
    return {
        "items": [_payload(r) for r in rows],
        "unreadCount": unread,
    }


def unread_count(cursor, *, recipient_type: str, recipient_id: int) -> int:
    cursor.execute(
        """
        SELECT COUNT(*) AS c FROM notifications
        WHERE recipient_type = %s AND recipient_id = %s AND is_read = 0
        """,
        (recipient_type, recipient_id),
    )
    return int((cursor.fetchone() or {}).get("c") or 0)


def mark_read(
    cursor,
    *,
    notification_id: int,
    recipient_type: str,
    recipient_id: int,
) -> bool:
    now = local_now()
    cursor.execute(
        """
        UPDATE notifications
        SET is_read = 1, read_at = %s
        WHERE id = %s AND recipient_type = %s AND recipient_id = %s AND is_read = 0
        """,
        (now, notification_id, recipient_type, recipient_id),
    )
    return (cursor.rowcount or 0) > 0


def mark_all_read(
    cursor,
    *,
    recipient_type: str,
    recipient_id: int,
) -> int:
    now = local_now()
    cursor.execute(
        """
        UPDATE notifications
        SET is_read = 1, read_at = %s
        WHERE recipient_type = %s AND recipient_id = %s AND is_read = 0
        """,
        (now, recipient_type, recipient_id),
    )
    return int(cursor.rowcount or 0)
