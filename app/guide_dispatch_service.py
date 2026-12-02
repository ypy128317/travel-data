"""导游服务订单、派单、接单与结算的核心业务逻辑。

本模块只接收已经打开的数据库事务游标，便于游客预约、支付回调和导游工作台
在同一事务内完成状态变更，避免出现“已支付但没有派单”或“多人同时接单”。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable

import pymysql

from .config import GUIDE_PLATFORM_COMMISSION_RATE
from .database import db_cursor
from .errors import conflict
from .utils import local_now, make_no

GUIDE_SERVICE_PRODUCT_TYPE = "guide_service"
BOOKING_PAYMENT_TTL_MINUTES = 15
DISPATCH_TTL_MINUTES = 120
DISPATCH_BATCH_SIZE = 3
MAX_DISPATCH_ROUNDS = 5

ACTIVE_BOOKING_STATUSES = ("pending", "confirmed", "in_service")
PENDING_BOOKING_STATUSES = ("pending", "dispatching")


def service_dates(service_date: date | str, days: int) -> list[date]:
    """返回一次导游服务实际占用的所有自然日。"""
    start = (
        date.fromisoformat(service_date)
        if isinstance(service_date, str)
        else service_date
    )
    if days < 1:
        raise ValueError("服务天数必须大于等于 1")
    return [start + timedelta(days=offset) for offset in range(days)]


def commission_split(
    total_amount: Decimal | float | int | str,
    rate: Decimal | float | int | str | None = None,
) -> tuple[Decimal, Decimal]:
    """计算平台佣金和导游收入，全部保留两位小数。"""
    total = Decimal(str(total_amount)).quantize(Decimal("0.01"))
    ratio = Decimal(str(GUIDE_PLATFORM_COMMISSION_RATE if rate is None else rate))
    if total < Decimal("0.00"):
        raise ValueError("服务金额不能为负数")
    if ratio < Decimal("0.00") or ratio >= Decimal("1.00"):
        raise ValueError("平台佣金比例必须在 0 到 1 之间")
    platform_fee = (total * ratio).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return platform_fee, total - platform_fee


def mask_contact(value: Any) -> str:
    """导游接单前隐藏手机号，降低私下接单和隐私泄露风险。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) >= 7:
        return f"{text[:3]}****{text[-4:]}"
    if len(text) >= 3:
        return f"{text[0]}***{text[-1]}"
    return "***"


def _log_event(
    cursor,
    booking_id: int,
    event_type: str,
    operator_role: str,
    now: datetime,
    *,
    guide_id: int | None = None,
    note: str | None = None,
) -> None:
    cursor.execute(
        """
        INSERT INTO guide_booking_events (
            booking_id, event_type, guide_id, operator_role, note, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (booking_id, event_type, guide_id, operator_role, note, now),
    )


def _booking_for_update(cursor, booking_id: int) -> dict[str, Any] | None:
    cursor.execute(
        "SELECT * FROM guide_bookings WHERE id = %s FOR UPDATE",
        (booking_id,),
    )
    return cursor.fetchone()


def _booking_by_order_for_update(cursor, order_id: int) -> dict[str, Any] | None:
    cursor.execute(
        "SELECT * FROM guide_bookings WHERE order_id = %s FOR UPDATE",
        (order_id,),
    )
    return cursor.fetchone()


def reserve_guide_locks(
    cursor,
    *,
    booking_id: int,
    guide_id: int,
    service_date: date | str,
    days: int,
    expires_at: datetime,
    now: datetime,
) -> None:
    """原子占用导游日期；同日只能有一张有效预约。"""
    dates = service_dates(service_date, days)
    placeholders = ", ".join(["%s"] * len(dates))
    cursor.execute(
        f"""
        SELECT *
        FROM guide_availability_locks
        WHERE guide_id = %s AND service_date IN ({placeholders})
        FOR UPDATE
        """,
        tuple([guide_id, *dates]),
    )
    existing = {row["service_date"]: row for row in cursor.fetchall()}
    for day in dates:
        row = existing.get(day)
        if row is None:
            continue
        if int(row["booking_id"]) == booking_id:
            cursor.execute(
                """
                UPDATE guide_availability_locks
                SET status_code = 'active',
                    expires_at = %s,
                    updated_at = %s
                WHERE id = %s
                """,
                (expires_at, now, row["id"]),
            )
            continue
        lock_expires_at = row.get("expires_at")
        if lock_expires_at is not None and lock_expires_at <= now:
            cursor.execute(
                "DELETE FROM guide_availability_locks WHERE id = %s",
                (row["id"],),
            )
            existing.pop(day, None)
            continue
        raise conflict("该导游在所选日期已有预约，请选择其他导游或日期")

    try:
        for day in dates:
            if day in existing:
                continue
            cursor.execute(
                """
                INSERT INTO guide_availability_locks (
                    guide_id, service_date, booking_id, status_code,
                    expires_at, created_at, updated_at
                ) VALUES (%s, %s, %s, 'active', %s, %s, %s)
                """,
                (guide_id, day, booking_id, expires_at, now, now),
            )
    except pymysql.err.IntegrityError as exc:
        raise conflict("该导游在所选日期刚刚被其他游客预约") from exc


def refresh_guide_locks(
    cursor,
    *,
    booking_id: int,
    guide_id: int,
    expires_at: datetime,
    now: datetime,
) -> None:
    cursor.execute(
        """
        UPDATE guide_availability_locks
        SET expires_at = %s, updated_at = %s
        WHERE booking_id = %s AND guide_id = %s AND status_code = 'active'
        """,
        (expires_at, now, booking_id, guide_id),
    )


def release_guide_locks(cursor, booking_id: int) -> None:
    cursor.execute(
        "DELETE FROM guide_availability_locks WHERE booking_id = %s",
        (booking_id,),
    )


def _candidate_guides(
    cursor,
    booking: dict[str, Any],
    *,
    excluded_guide_ids: Iterable[int],
    now: datetime,
    limit: int = DISPATCH_BATCH_SIZE,
) -> list[dict[str, Any]]:
    excluded = {int(item) for item in excluded_guide_ids}
    params: list[Any] = [booking["area_id"], booking["city_name"]]
    exclusion_sql = ""
    if excluded:
        placeholders = ", ".join(["%s"] * len(excluded))
        exclusion_sql = f" AND g.id NOT IN ({placeholders})"
        params.extend(sorted(excluded))
    params.extend(
        [
            booking["service_date"],
            booking["service_date"],
            int(booking["days"]),
            booking["id"],
            now,
            max(1, int(limit)),
        ]
    )

    cursor.execute(
        f"""
        SELECT g.*
        FROM guides g
        WHERE g.status_code = 'active'
          AND (g.area_id = %s OR g.city_name = %s)
          {exclusion_sql}
          AND NOT EXISTS (
              SELECT 1
              FROM guide_availability_locks AS l
              WHERE l.guide_id = g.id
                AND l.service_date >= %s
                AND l.service_date < DATE_ADD(%s, INTERVAL %s DAY)
                AND l.booking_id <> %s
                AND l.status_code = 'active'
                AND (l.expires_at IS NULL OR l.expires_at > %s)
          )
        ORDER BY
          FIELD(g.level_code, 'gold', 'senior', 'standard'),
          g.rating DESC,
          g.service_count DESC,
          g.id ASC
        LIMIT %s
        """,
        tuple(params),
    )
    return list(cursor.fetchall())


def _offered_guide_ids(cursor, booking_id: int) -> set[int]:
    cursor.execute(
        """
        SELECT DISTINCT guide_id
        FROM guide_dispatch_tasks
        WHERE booking_id = %s
        """,
        (booking_id,),
    )
    return {int(row["guide_id"]) for row in cursor.fetchall()}


def _create_task_batch(
    cursor,
    booking: dict[str, Any],
    guide_ids: list[int],
    now: datetime,
) -> list[dict[str, Any]]:
    if not guide_ids:
        return []
    round_no = int(booking.get("dispatch_round") or 0) + 1
    expires_at = now + timedelta(minutes=DISPATCH_TTL_MINUTES)
    cursor.execute(
        """
        UPDATE guide_bookings
        SET status_code = 'pending',
            accept_deadline = %s,
            dispatch_round = %s,
            updated_at = %s
        WHERE id = %s
          AND status_code IN ('pending', 'dispatching', 'pending_payment')
        """,
        (expires_at, round_no, now, booking["id"]),
    )
    tasks: list[dict[str, Any]] = []
    for guide_id in guide_ids:
        cursor.execute(
            """
            INSERT INTO guide_dispatch_tasks (
                booking_id, guide_id, dispatch_round, status_code, match_score,
                offered_at, expires_at, responded_at, decline_reason,
                created_at, updated_at
            ) VALUES (%s, %s, %s, 'pending', 0.00, %s, %s, NULL, NULL, %s, %s)
            """,
            (booking["id"], guide_id, round_no, now, expires_at, now, now),
        )
        tasks.append(
            {
                "taskId": int(cursor.lastrowid),
                "guideId": guide_id,
                "round": round_no,
                "expiresAt": expires_at,
            }
        )
    _log_event(
        cursor,
        int(booking["id"]),
        "dispatch_offered",
        "platform",
        now,
        note=f"第 {round_no} 轮派单，候选导游 {', '.join(map(str, guide_ids))}",
    )
    # 站内通知：每位候选导游工作台立即出现待接单提醒，无需手动刷新
    from .notification_service import notify

    service_date = str(booking.get("service_date") or "")
    for guide_id in guide_ids:
        notify(
            cursor,
            recipient_type="guide",
            recipient_id=guide_id,
            type_code="dispatch",
            title="🔔 新派单待接单",
            body=(
                f"{booking.get('product_name') or '导游服务'} · "
                f"{service_date} · {booking.get('days') or 1} 天，请在 2 小时内接单"
            ),
            target_url="guide:work",
            ref_id=int(booking["id"]),
            now=now,
        )
    return tasks


def _create_refund_request(
    cursor,
    booking: dict[str, Any],
    reason: str,
    now: datetime,
) -> int | None:
    order_id = booking.get("order_id")
    if not order_id:
        return None
    cursor.execute(
        """
        SELECT id, order_id, user_id, sale_amount
        FROM order_items
        WHERE order_id = %s AND product_type_code = 'guide_service'
        ORDER BY id ASC
        LIMIT 1
        FOR UPDATE
        """,
        (order_id,),
    )
    item = cursor.fetchone()
    if item is None:
        return None
    cursor.execute(
        """
        SELECT id
        FROM refund_requests
        WHERE order_item_id = %s AND status_code IN ('pending', 'approved', 'success')
        LIMIT 1
        """,
        (item["id"],),
    )
    if cursor.fetchone() is not None:
        return None
    cursor.execute(
        """
        INSERT INTO refund_requests (
            refund_request_no, order_id, order_item_id, user_id,
            requested_amount, approved_amount, status_code,
            requested_at, processed_at, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, NULL, 'pending', %s, NULL, %s, %s)
        """,
        (
            make_no("RR"),
            order_id,
            item["id"],
            item["user_id"],
            item["sale_amount"],
            now,
            now,
            now,
        ),
    )
    _log_event(
        cursor,
        int(booking["id"]),
        "refund_requested",
        "platform",
        now,
        note=reason,
    )
    return int(cursor.lastrowid)


def _cancel_without_guide(
    cursor,
    booking: dict[str, Any],
    reason: str,
    now: datetime,
) -> dict[str, Any]:
    refund_request_id = _create_refund_request(cursor, booking, reason, now)
    cursor.execute(
        """
        UPDATE guide_dispatch_tasks
        SET status_code = 'cancelled',
            responded_at = %s,
            updated_at = %s
        WHERE booking_id = %s AND status_code = 'pending'
        """,
        (now, now, booking["id"]),
    )
    cursor.execute(
        """
        UPDATE guide_bookings
        SET status_code = 'cancelled',
            settlement_status = CASE
                WHEN %s IS NULL THEN 'unsettled'
                ELSE 'refund_pending'
            END,
            accept_deadline = NULL,
            cancelled_at = %s,
            guide_reply = %s,
            updated_at = %s
        WHERE id = %s
        """,
        (refund_request_id, now, reason, now, booking["id"]),
    )
    release_guide_locks(cursor, int(booking["id"]))
    _log_event(
        cursor,
        int(booking["id"]),
        "booking_cancelled",
        "platform",
        now,
        note=reason,
    )
    return {
        "bookingId": int(booking["id"]),
        "statusCode": "cancelled",
        "reason": reason,
        "refundRequestId": refund_request_id,
    }


def _offer_next_round(
    cursor,
    booking: dict[str, Any],
    now: datetime,
) -> list[dict[str, Any]]:
    offered = _offered_guide_ids(cursor, int(booking["id"]))
    if int(booking.get("dispatch_round") or 0) >= MAX_DISPATCH_ROUNDS:
        _cancel_without_guide(
            cursor,
            booking,
            "平台已完成多轮派单，暂未找到可接单导游，正在自动退款",
            now,
        )
        return []
    candidates = _candidate_guides(
        cursor,
        booking,
        excluded_guide_ids=offered,
        now=now,
    )
    if not candidates:
        _cancel_without_guide(
            cursor,
            booking,
            "暂无符合条件的可接单导游，正在自动退款",
            now,
        )
        return []
    return _create_task_batch(
        cursor,
        booking,
        [int(guide["id"]) for guide in candidates],
        now,
    )


def activate_booking_after_payment(
    cursor,
    order_id: int,
    now: datetime,
) -> bool:
    """支付成功后把预约转入派单，重复回调保持幂等。"""
    booking = _booking_by_order_for_update(cursor, order_id)
    if booking is None:
        return False
    if booking["status_code"] != "pending_payment":
        return False

    expires_at = now + timedelta(minutes=DISPATCH_TTL_MINUTES)
    if booking["allocation_mode"] == "direct" and booking.get("guide_id"):
        guide_id = int(booking["guide_id"])
        cursor.execute(
            "SELECT id, status_code FROM guides WHERE id = %s",
            (guide_id,),
        )
        guide = cursor.fetchone()
        if guide is not None and guide["status_code"] == "active":
            reserve_guide_locks(
                cursor,
                booking_id=int(booking["id"]),
                guide_id=guide_id,
                service_date=booking["service_date"],
                days=int(booking["days"]),
                expires_at=expires_at,
                now=now,
            )
            tasks = _create_task_batch(cursor, booking, [guide_id], now)
            if tasks:
                _log_event(
                    cursor,
                    int(booking["id"]),
                    "payment_succeeded",
                    "payment",
                    now,
                    note=f"订单 {order_id} 支付成功，进入指定导游接单",
                )
                return True

    tasks = _offer_next_round(cursor, booking, now)
    if tasks:
        _log_event(
            cursor,
            int(booking["id"]),
            "payment_succeeded",
            "payment",
            now,
            note=f"订单 {order_id} 支付成功，进入平台派单",
        )
    return bool(tasks)


def accept_dispatch(
    cursor,
    *,
    booking_id: int,
    guide_id: int,
    reply: str | None,
    now: datetime,
) -> dict[str, Any]:
    cursor.execute(
        """
        SELECT
            t.*,
            b.status_code AS booking_status,
            b.service_date,
            b.days,
            b.total_amount
        FROM guide_dispatch_tasks AS t
        JOIN guide_bookings AS b ON b.id = t.booking_id
        WHERE t.booking_id = %s AND t.guide_id = %s
        ORDER BY t.dispatch_round DESC, t.id DESC
        LIMIT 1
        FOR UPDATE
        """,
        (booking_id, guide_id),
    )
    task = cursor.fetchone()
    if task is None:
        raise conflict("该预约单没有派给你")
    if task["status_code"] != "pending":
        raise conflict("该接单任务已处理或已失效")
    if task["expires_at"] <= now:
        raise conflict("接单时间已截止，系统正在重新派单")
    if task["booking_status"] not in PENDING_BOOKING_STATUSES:
        raise conflict("该预约已被其他导游接单或已取消")

    booking = _booking_for_update(cursor, booking_id)
    if booking is None:
        raise conflict("预约单不存在")
    reserve_guide_locks(
        cursor,
        booking_id=booking_id,
        guide_id=guide_id,
        service_date=booking["service_date"],
        days=int(booking["days"]),
        expires_at=now + timedelta(days=int(booking["days"]) + 1),
        now=now,
    )
    final_reply = reply or "已接单，期待为您服务！"
    cursor.execute(
        """
        UPDATE guide_bookings
        SET guide_id = %s,
            status_code = 'confirmed',
            guide_reply = %s,
            accepted_at = %s,
            accept_deadline = NULL,
            updated_at = %s
        WHERE id = %s
          AND status_code IN ('pending', 'dispatching')
        """,
        (guide_id, final_reply, now, now, booking_id),
    )
    if cursor.rowcount != 1:
        raise conflict("该预约已被其他导游抢先接单")
    cursor.execute(
        """
        UPDATE guide_dispatch_tasks
        SET status_code = 'accepted',
            responded_at = %s,
            updated_at = %s
        WHERE id = %s
        """,
        (now, now, task["id"]),
    )
    cursor.execute(
        """
        UPDATE guide_dispatch_tasks
        SET status_code = 'expired',
            responded_at = %s,
            updated_at = %s
        WHERE booking_id = %s
          AND id <> %s
          AND status_code = 'pending'
        """,
        (now, now, booking_id, task["id"]),
    )
    _log_event(
        cursor,
        booking_id,
        "booking_accepted",
        "guide",
        now,
        guide_id=guide_id,
        note=final_reply,
    )
    from .guide_chat_service import add_system_message
    from .notification_service import notify

    add_system_message(
        cursor,
        booking_id,
        f"导游已接单：{final_reply}",
    )
    # 站内通知：下单游客收到接单结果
    notify(
        cursor,
        recipient_type="user",
        recipient_id=int(booking["user_id"]),
        type_code="dispatch_result",
        title="✅ 导游已接单",
        body=f"{booking.get('product_name') or '导游服务'}：{final_reply}",
        target_url="#guides",
        ref_id=int(booking_id),
        now=now,
    )
    cursor.execute("SELECT * FROM guide_bookings WHERE id = %s", (booking_id,))
    accepted = cursor.fetchone()
    if accepted is None:
        raise conflict("接单状态更新失败")
    return accepted


def decline_dispatch(
    cursor,
    *,
    booking_id: int,
    guide_id: int,
    reason: str,
    now: datetime,
) -> dict[str, Any]:
    cursor.execute(
        """
        SELECT t.*, b.status_code AS booking_status
        FROM guide_dispatch_tasks AS t
        JOIN guide_bookings AS b ON b.id = t.booking_id
        WHERE t.booking_id = %s AND t.guide_id = %s
        ORDER BY t.dispatch_round DESC, t.id DESC
        LIMIT 1
        FOR UPDATE
        """,
        (booking_id, guide_id),
    )
    task = cursor.fetchone()
    if task is None:
        raise conflict("该预约单没有派给你")
    if task["status_code"] != "pending":
        raise conflict("该接单任务已处理或已失效")

    cursor.execute(
        """
        UPDATE guide_dispatch_tasks
        SET status_code = 'declined',
            responded_at = %s,
            decline_reason = %s,
            updated_at = %s
        WHERE id = %s
        """,
        (now, reason, now, task["id"]),
    )
    _log_event(
        cursor,
        booking_id,
        "dispatch_declined",
        "guide",
        now,
        guide_id=guide_id,
        note=reason,
    )
    release_guide_locks(cursor, booking_id)
    booking = _booking_for_update(cursor, booking_id)
    if booking is None or booking["status_code"] not in PENDING_BOOKING_STATUSES:
        raise conflict("预约状态已发生变化")
    cursor.execute(
        """
        SELECT MAX(expires_at) AS deadline
        FROM guide_dispatch_tasks
        WHERE booking_id = %s AND status_code = 'pending'
        """,
        (booking_id,),
    )
    pending = cursor.fetchone()
    if pending and pending.get("deadline") is not None:
        cursor.execute(
            """
            UPDATE guide_bookings
            SET accept_deadline = %s, updated_at = %s
            WHERE id = %s
            """,
            (pending["deadline"], now, booking_id),
        )
        return {
            "bookingId": booking_id,
            "statusCode": "pending",
            "reassigned": False,
            "message": "已拒绝该预约，其他候选导游仍可接单",
        }

    tasks = _offer_next_round(cursor, booking, now)
    cursor.execute("SELECT status_code FROM guide_bookings WHERE id = %s", (booking_id,))
    current = cursor.fetchone()
    return {
        "bookingId": booking_id,
        "statusCode": current["status_code"] if current else "pending",
        "reassigned": bool(tasks),
        "nextCandidates": len(tasks),
        "message": "已拒绝，系统已继续派单" if tasks else "已拒绝，暂无可继续派单的导游",
    }


def expire_dispatch_tasks(
    *,
    now: datetime | None = None,
    limit: int = 100,
) -> dict[str, int]:
    """处理超时任务；由列表请求和运营定时任务共同触发。"""
    current = now or local_now()
    expired_count = 0
    reassigned_bookings = 0
    with db_cursor() as (_, cursor):
        cursor.execute(
            """
            SELECT id, booking_id, guide_id
            FROM guide_dispatch_tasks
            WHERE status_code = 'pending' AND expires_at <= %s
            ORDER BY expires_at ASC
            LIMIT %s
            FOR UPDATE
            """,
            (current, limit),
        )
        tasks = list(cursor.fetchall())
        booking_ids: set[int] = set()
        for task in tasks:
            cursor.execute(
                """
                UPDATE guide_dispatch_tasks
                SET status_code = 'expired',
                    responded_at = %s,
                    updated_at = %s
                WHERE id = %s AND status_code = 'pending'
                """,
                (current, current, task["id"]),
            )
            if cursor.rowcount:
                expired_count += 1
                booking_ids.add(int(task["booking_id"]))
                _log_event(
                    cursor,
                    int(task["booking_id"]),
                    "dispatch_expired",
                    "system",
                    current,
                    guide_id=int(task["guide_id"]),
                    note="导游超时未接单",
                )

        for booking_id in booking_ids:
            booking = _booking_for_update(cursor, booking_id)
            if booking is None or booking["status_code"] not in PENDING_BOOKING_STATUSES:
                continue
            cursor.execute(
                """
                SELECT id
                FROM guide_dispatch_tasks
                WHERE booking_id = %s AND status_code = 'pending'
                LIMIT 1
                """,
                (booking_id,),
            )
            if cursor.fetchone() is not None:
                continue
            release_guide_locks(cursor, booking_id)
            if _offer_next_round(cursor, booking, current):
                reassigned_bookings += 1
    return {
        "expiredTasks": expired_count,
        "reassignedBookings": reassigned_bookings,
    }


def start_service(
    cursor,
    *,
    booking_id: int,
    guide_id: int,
    now: datetime,
) -> dict[str, Any]:
    booking = _booking_for_update(cursor, booking_id)
    if booking is None or int(booking["guide_id"] or 0) != guide_id:
        raise conflict("该预约未分派给你")
    if booking["status_code"] != "confirmed":
        raise conflict("只有已接单的预约可以开始服务")
    cursor.execute(
        """
        UPDATE guide_bookings
        SET status_code = 'in_service',
            service_started_at = %s,
            updated_at = %s
        WHERE id = %s
        """,
        (now, now, booking_id),
    )
    if booking.get("order_id"):
        cursor.execute(
            """
            UPDATE orders
            SET status_code = 'in_progress', updated_at = %s
            WHERE id = %s AND status_code = 'paid'
            """,
            (now, booking["order_id"]),
        )
    _log_event(
        cursor,
        booking_id,
        "service_started",
        "guide",
        now,
        guide_id=guide_id,
    )
    from .guide_chat_service import add_system_message

    add_system_message(cursor, booking_id, "导游已开始本次服务")
    cursor.execute("SELECT * FROM guide_bookings WHERE id = %s", (booking_id,))
    row = cursor.fetchone()
    if row is None:
        raise conflict("服务开始状态更新失败")
    return row


def complete_service(
    cursor,
    *,
    booking_id: int,
    guide_id: int,
    remark: str,
    now: datetime,
) -> dict[str, Any]:
    booking = _booking_for_update(cursor, booking_id)
    if booking is None or int(booking["guide_id"] or 0) != guide_id:
        raise conflict("该预约未分派给你")
    if booking["status_code"] != "in_service":
        raise conflict("请先开始服务，再提交服务完成")
    cursor.execute(
        """
        UPDATE guide_bookings
        SET status_code = 'completed',
            service_finished_at = %s,
            settlement_status = 'pending',
            guide_reply = %s,
            updated_at = %s
        WHERE id = %s
        """,
        (now, remark, now, booking_id),
    )
    cursor.execute(
        """
        INSERT INTO guide_settlements (
            booking_id, guide_id, gross_amount, platform_fee,
            guide_income, status_code, created_at, settled_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, 'pending', %s, NULL, %s)
        ON DUPLICATE KEY UPDATE updated_at = VALUES(updated_at)
        """,
        (
            booking_id,
            guide_id,
            booking["total_amount"],
            booking["platform_fee"],
            booking["guide_income"],
            now,
            now,
        ),
    )
    cursor.execute(
        "UPDATE guides SET service_count = service_count + 1, updated_at = %s WHERE id = %s",
        (now, guide_id),
    )
    if booking.get("order_id"):
        cursor.execute(
            """
            UPDATE orders
            SET status_code = 'finished',
                finalized_at = %s,
                updated_at = %s
            WHERE id = %s
            """,
            (now, now, booking["order_id"]),
        )
    release_guide_locks(cursor, booking_id)
    _log_event(
        cursor,
        booking_id,
        "service_completed",
        "guide",
        now,
        guide_id=guide_id,
        note=remark,
    )
    from .guide_chat_service import add_system_message

    add_system_message(
        cursor,
        booking_id,
        "本次服务已完成，聊天记录转为只读",
        close_conversation=True,
    )
    cursor.execute("SELECT * FROM guide_bookings WHERE id = %s", (booking_id,))
    row = cursor.fetchone()
    if row is None:
        raise conflict("服务完成状态更新失败")
    return row


def cancel_booking(
    cursor,
    *,
    booking_id: int,
    user_id: int,
    reason: str,
    now: datetime,
) -> dict[str, Any]:
    booking = _booking_for_update(cursor, booking_id)
    if booking is None or int(booking["user_id"]) != user_id:
        raise conflict("预约单不存在")
    if booking["status_code"] in {"cancelled", "completed"}:
        raise conflict("当前预约状态不可取消")
    if booking["status_code"] == "in_service":
        raise conflict("服务已开始，请通过售后或运营介入处理")

    refund_request_id: int | None = None
    if booking["status_code"] != "pending_payment":
        refund_request_id = _create_refund_request(
            cursor,
            booking,
            f"游客取消：{reason}",
            now,
        )
    elif booking.get("order_id"):
        cursor.execute(
            """
            UPDATE payments
            SET status_code = 'closed', updated_at = %s
            WHERE order_id = %s AND status_code = 'pending'
            """,
            (now, booking["order_id"]),
        )
        cursor.execute(
            """
            UPDATE order_items
            SET status_code = 'cancelled', cancelled_at = %s, updated_at = %s
            WHERE order_id = %s AND status_code = 'pending_payment'
            """,
            (now, now, booking["order_id"]),
        )
        cursor.execute(
            """
            UPDATE orders
            SET status_code = 'cancelled',
                cancel_reason = %s,
                finalized_at = %s,
                updated_at = %s
            WHERE id = %s AND status_code = 'pending_payment'
            """,
            (reason, now, now, booking["order_id"]),
        )

    cursor.execute(
        """
        UPDATE guide_dispatch_tasks
        SET status_code = 'cancelled',
            responded_at = %s,
            updated_at = %s
        WHERE booking_id = %s AND status_code = 'pending'
        """,
        (now, now, booking_id),
    )
    cursor.execute(
        """
        UPDATE guide_bookings
        SET status_code = 'cancelled',
            settlement_status = CASE
                WHEN %s IS NULL THEN settlement_status
                ELSE 'refund_pending'
            END,
            accept_deadline = NULL,
            cancelled_at = %s,
            guide_reply = %s,
            updated_at = %s
        WHERE id = %s
        """,
        (refund_request_id, now, f"游客取消：{reason}", now, booking_id),
    )
    release_guide_locks(cursor, booking_id)
    _log_event(
        cursor,
        booking_id,
        "booking_cancelled",
        "customer",
        now,
        note=reason,
    )
    if booking["status_code"] in {"confirmed", "in_service"}:
        from .guide_chat_service import add_system_message

        add_system_message(
            cursor,
            booking_id,
            f"预约已取消：{reason}",
            close_conversation=True,
        )
    return {
        "bookingId": booking_id,
        "statusCode": "cancelled",
        "refundRequestId": refund_request_id,
    }


def release_unpaid_booking_for_order(
    cursor,
    order_id: int,
    reason: str,
    now: datetime,
) -> bool:
    """支付超时或普通订单取消时，同步释放导游预约。"""
    booking = _booking_by_order_for_update(cursor, order_id)
    if booking is None or booking["status_code"] != "pending_payment":
        return False
    cursor.execute(
        """
        UPDATE guide_dispatch_tasks
        SET status_code = 'cancelled',
            responded_at = %s,
            updated_at = %s
        WHERE booking_id = %s AND status_code = 'pending'
        """,
        (now, now, booking["id"]),
    )
    cursor.execute(
        """
        UPDATE guide_bookings
        SET status_code = 'cancelled',
            accept_deadline = NULL,
            cancelled_at = %s,
            guide_reply = %s,
            updated_at = %s
        WHERE id = %s
        """,
        (now, reason, now, booking["id"]),
    )
    release_guide_locks(cursor, int(booking["id"]))
    _log_event(
        cursor,
        int(booking["id"]),
        "booking_cancelled",
        "system",
        now,
        note=reason,
    )
    return True
