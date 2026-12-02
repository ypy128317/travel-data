"""导游订单内聊天：会话权限、消息读写、未读统计和系统通知。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .errors import bad_request, conflict, not_found
from .utils import fix_mojibake, format_datetime, local_now

CHAT_READ_STATUSES = {"confirmed", "in_service", "completed"}
CHAT_SEND_STATUSES = {"confirmed", "in_service"}
MAX_MESSAGE_LENGTH = 1000
MAX_MESSAGES_PER_PAGE = 100


def normalized_content(value: str) -> str:
    content = str(value or "").strip()
    if not content:
        raise bad_request("消息内容不能为空")
    if len(content) > MAX_MESSAGE_LENGTH:
        raise bad_request(f"单条消息不能超过 {MAX_MESSAGE_LENGTH} 个字符")
    return content


def _booking(cursor, booking_id: int) -> dict[str, Any]:
    cursor.execute(
        """
        SELECT
            b.*,
            u.nickname AS customer_name,
            g.guide_name
        FROM guide_bookings AS b
        LEFT JOIN users AS u ON u.id = b.user_id
        LEFT JOIN guides AS g ON g.id = b.guide_id
        WHERE b.id = %s
        """,
        (booking_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise not_found("预约单不存在")
    return row


def _conversation(cursor, conversation_id: int) -> dict[str, Any]:
    cursor.execute(
        "SELECT * FROM guide_conversations WHERE id = %s",
        (conversation_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise not_found("会话不存在")
    return row


def ensure_conversation(
    cursor,
    booking_id: int,
    *,
    allow_read_only_status: bool = False,
) -> dict[str, Any]:
    """导游接单后创建订单会话；重复调用保持幂等。"""
    booking = _booking(cursor, booking_id)
    allowed = CHAT_READ_STATUSES if allow_read_only_status else CHAT_SEND_STATUSES
    if booking["status_code"] not in allowed:
        raise conflict("导游接单后才能建立聊天")
    if not booking.get("guide_id"):
        raise conflict("预约尚未匹配导游")
    cursor.execute(
        """
        INSERT INTO guide_conversations (
            booking_id, customer_id, guide_id, status_code,
            last_message_at, customer_last_read_at, guide_last_read_at,
            created_at, updated_at
        ) VALUES (%s, %s, %s, 'active', NULL, NULL, NULL, %s, %s)
        ON DUPLICATE KEY UPDATE
            customer_id = VALUES(customer_id),
            guide_id = VALUES(guide_id),
            updated_at = VALUES(updated_at)
        """,
        (booking_id, booking["user_id"], booking["guide_id"], local_now(), local_now()),
    )
    cursor.execute(
        "SELECT * FROM guide_conversations WHERE booking_id = %s",
        (booking_id,),
    )
    conversation = cursor.fetchone()
    if conversation is None:
        raise conflict("会话创建失败")
    return conversation


def conversation_for_customer(
    cursor,
    booking_id: int,
    customer_id: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    booking = _booking(cursor, booking_id)
    if int(booking["user_id"]) != customer_id:
        raise not_found("预约单不存在")
    if booking["status_code"] not in CHAT_READ_STATUSES:
        raise conflict("导游接单后才能与导游聊天")
    conversation = ensure_conversation(
        cursor,
        booking_id,
        allow_read_only_status=True,
    )
    return booking, conversation


def conversation_for_guide(
    cursor,
    booking_id: int,
    guide_id: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    booking = _booking(cursor, booking_id)
    if int(booking.get("guide_id") or 0) != guide_id:
        raise not_found("预约单不存在或未分派给你")
    if booking["status_code"] not in CHAT_READ_STATUSES:
        raise conflict("接单后才能与游客聊天")
    conversation = ensure_conversation(
        cursor,
        booking_id,
        allow_read_only_status=True,
    )
    return booking, conversation


def _message_payload(
    row: dict[str, Any],
    *,
    booking: dict[str, Any],
    actor_role: str,
) -> dict[str, Any]:
    sender_role = row["sender_role"]
    if sender_role == "guide":
        sender_name = fix_mojibake(booking.get("guide_name")) or "导游"
    elif sender_role == "customer":
        sender_name = booking.get("customer_name") or "游客"
    else:
        sender_name = "系统"
    return {
        "messageId": row["id"],
        "senderRole": sender_role,
        "senderName": sender_name,
        "messageType": row["message_type"],
        "content": row["content"],
        "isMine": sender_role == actor_role,
        "createdAt": format_datetime(row["created_at"]),
    }


def _mark_read(
    cursor,
    conversation_id: int,
    actor_role: str,
    now: datetime,
) -> None:
    if actor_role == "customer":
        column = "customer_last_read_at"
    elif actor_role == "guide":
        column = "guide_last_read_at"
    else:
        raise ValueError("不支持的会话角色")
    cursor.execute(
        f"UPDATE guide_conversations SET {column} = %s, updated_at = %s WHERE id = %s",
        (now, now, conversation_id),
    )


def conversation_payload(
    cursor,
    booking: dict[str, Any],
    conversation: dict[str, Any],
    *,
    actor_role: str,
    after_id: int = 0,
    limit: int = 50,
) -> dict[str, Any]:
    now = local_now()
    _mark_read(cursor, int(conversation["id"]), actor_role, now)
    safe_limit = min(max(1, int(limit)), MAX_MESSAGES_PER_PAGE)
    if int(after_id) > 0:
        cursor.execute(
            """
            SELECT *
            FROM guide_messages
            WHERE conversation_id = %s AND id > %s
            ORDER BY id ASC
            LIMIT %s
            """,
            (conversation["id"], int(after_id), safe_limit),
        )
    else:
        cursor.execute(
            """
            SELECT *
            FROM (
                SELECT *
                FROM guide_messages
                WHERE conversation_id = %s
                ORDER BY id DESC
                LIMIT %s
            ) AS recent_messages
            ORDER BY id ASC
            """,
            (conversation["id"], safe_limit),
        )
    rows = list(cursor.fetchall())
    if actor_role == "customer":
        counterpart_name = fix_mojibake(booking.get("guide_name")) or "导游"
    else:
        counterpart_name = booking.get("customer_name") or "游客"
    can_send = booking["status_code"] in CHAT_SEND_STATUSES
    return {
        "conversationId": conversation["id"],
        "bookingId": booking["id"],
        "bookingNo": booking["booking_no"],
        "bookingStatusCode": booking["status_code"],
        "conversationStatusCode": conversation["status_code"],
        "counterpartName": counterpart_name,
        "canSend": can_send,
        "messages": [
            _message_payload(row, booking=booking, actor_role=actor_role)
            for row in rows
        ],
        "lastMessageAt": format_datetime(conversation.get("last_message_at")),
    }


def send_message(
    cursor,
    booking: dict[str, Any],
    conversation: dict[str, Any],
    *,
    actor_role: str,
    actor_id: int,
    content: str,
) -> dict[str, Any]:
    if booking["status_code"] not in CHAT_SEND_STATUSES:
        raise conflict("当前订单已结束，聊天记录只能查看")
    if conversation["status_code"] != "active":
        raise conflict("当前会话已关闭")
    text = normalized_content(content)
    now = local_now()
    cursor.execute(
        """
        INSERT INTO guide_messages (
            conversation_id, booking_id, sender_role, sender_id,
            message_type, content, created_at
        ) VALUES (%s, %s, %s, %s, 'text', %s, %s)
        """,
        (conversation["id"], booking["id"], actor_role, actor_id, text, now),
    )
    message_id = cursor.lastrowid
    cursor.execute(
        """
        UPDATE guide_conversations
        SET last_message_at = %s, updated_at = %s
        WHERE id = %s
        """,
        (now, now, conversation["id"]),
    )
    _mark_read(cursor, int(conversation["id"]), actor_role, now)
    # 站内通知：消息发给对端（游客<->导游），对端无需停留在聊天页也能看到提醒
    from .notification_service import notify

    excerpt = text[:60] + ("…" if len(text) > 60 else "")
    if actor_role == "customer":
        if booking.get("guide_id"):
            notify(
                cursor,
                recipient_type="guide",
                recipient_id=int(booking["guide_id"]),
                type_code="chat_message",
                title="💬 游客发来新消息",
                body=excerpt,
                target_url=f"guide:chat:{booking['id']}",
                ref_id=int(booking["id"]),
                now=now,
            )
    elif actor_role == "guide":
        notify(
            cursor,
            recipient_type="user",
            recipient_id=int(booking["user_id"]),
            type_code="chat_message",
            title="💬 导游发来新消息",
            body=excerpt,
            target_url=f"#guide-chat:{booking['id']}",
            ref_id=int(booking["id"]),
            now=now,
        )
    cursor.execute("SELECT * FROM guide_messages WHERE id = %s", (message_id,))
    row = cursor.fetchone()
    if row is None:
        raise conflict("消息发送失败")
    return _message_payload(row, booking=booking, actor_role=actor_role)


def add_system_message(
    cursor,
    booking_id: int,
    content: str,
    *,
    close_conversation: bool = False,
) -> None:
    """订单状态变化时写入系统消息，不向游客和导游显示为任意一方发送。"""
    booking = _booking(cursor, booking_id)
    if not booking.get("guide_id"):
        return
    cursor.execute(
        """
        INSERT INTO guide_conversations (
            booking_id, customer_id, guide_id, status_code,
            last_message_at, customer_last_read_at, guide_last_read_at,
            created_at, updated_at
        ) VALUES (%s, %s, %s, 'active', NULL, NULL, NULL, %s, %s)
        ON DUPLICATE KEY UPDATE
            customer_id = VALUES(customer_id),
            guide_id = VALUES(guide_id),
            updated_at = VALUES(updated_at)
        """,
        (booking_id, booking["user_id"], booking["guide_id"], local_now(), local_now()),
    )
    cursor.execute(
        "SELECT * FROM guide_conversations WHERE booking_id = %s",
        (booking_id,),
    )
    conversation = cursor.fetchone()
    if conversation is None:
        return
    now = local_now()
    text = normalized_content(content)
    cursor.execute(
        """
        INSERT INTO guide_messages (
            conversation_id, booking_id, sender_role, sender_id,
            message_type, content, created_at
        ) VALUES (%s, %s, 'system', NULL, 'system', %s, %s)
        """,
        (conversation["id"], booking_id, text, now),
    )
    cursor.execute(
        """
        UPDATE guide_conversations
        SET last_message_at = %s,
            status_code = %s,
            updated_at = %s
        WHERE id = %s
        """,
        (now, "closed" if close_conversation else "active", now, conversation["id"]),
    )


def unread_summary(cursor, *, actor_role: str, actor_id: int) -> dict[str, Any]:
    if actor_role == "customer":
        owner_column = "customer_id"
        read_column = "customer_last_read_at"
    elif actor_role == "guide":
        owner_column = "guide_id"
        read_column = "guide_last_read_at"
    else:
        raise ValueError("不支持的会话角色")
    cursor.execute(
        f"""
        SELECT
            c.booking_id,
            COUNT(m.id) AS unread_count
        FROM guide_conversations AS c
        LEFT JOIN guide_messages AS m
          ON m.conversation_id = c.id
         AND m.sender_role <> %s
         AND (
             c.{read_column} IS NULL
             OR m.created_at > c.{read_column}
         )
        WHERE c.{owner_column} = %s
        GROUP BY c.booking_id
        HAVING COUNT(m.id) > 0
        """,
        (actor_role, actor_id),
    )
    rows = list(cursor.fetchall())
    per_booking = {
        str(int(row["booking_id"])): int(row["unread_count"]) for row in rows
    }
    return {
        "total": sum(per_booking.values()),
        "perBooking": per_booking,
    }
