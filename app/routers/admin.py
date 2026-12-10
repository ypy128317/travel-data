"""运营管理后台：给工作人员查看平台数据的只读统计接口。

与 C 端（游客）接口区分：统一前缀 /api/admin/*，只读为主，登录为演示级鉴权。
所有统计基于真实业务表；单表查询失败时降级为 0/空，不影响整体返回。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from pydantic import BaseModel

from .. import alipay_service
from ..audit_log import client_ip, record_admin_action
from ..config import (
    ADMIN_SESSION_HOURS,
    ALIPAY_APPID,
    ALIPAY_ENABLED,
    ALIPAY_PRIVATE_KEY,
    ALIPAY_PUBLIC_KEY,
)
from ..database import db_cursor, fetch_all, fetch_one
from ..dependencies import (
    CS_REFUND_LIMIT,
    ROLE_CS,
    AdminPrincipal,
    require_admin,
    require_admin_operator,
    require_refund_reviewer,
)
from ..errors import bad_request, conflict, forbidden, not_found, unauthorized
from ..guide_dispatch_service import expire_dispatch_tasks
from ..knowledge import KB
from ..security import (
    audit_login,
    bearer_token,
    hash_password,
    issue_auth_session,
    revoke_auth_session,
    revoke_subject_sessions,
    verify_password,
)
from ..utils import fix_mojibake
from ..utils import local_now, make_no

router = APIRouter(prefix="/api/admin", tags=["admin"])

MAX_LOGIN_ATTEMPTS = 5
LOCK_MINUTES = 15

# 枚举中文映射
ORDER_TYPE_LABEL = {
    "hotel_room": "酒店",
    "scenic_ticket": "景点门票",
    "flight_cabin": "机票",
    "train_seat": "火车票",
    "bus_seat": "汽车票",
    "transfer_service": "接送服务",
    "guide_service": "导游服务",
}
ORDER_STATUS_LABEL = {
    "pending_payment": "待支付",
    "paid": "已支付",
    "in_progress": "进行中",
    "finished": "已完成",
    "cancelled": "已取消",
}
MEMBER_LEVEL_LABEL = {"normal": "普通会员", "silver": "银卡会员", "gold": "金卡会员"}
REFUND_STATUS_LABEL = {
    "pending": "待处理",
    "approved": "已通过",
    "rejected": "已驳回",
    "success": "已退款",
}
GUIDE_LEVEL_LABEL = {"gold": "金牌导游", "senior": "高级导游", "standard": "标准导游"}
BOOKING_STATUS_LABEL = {
    "pending_payment": "待支付",
    "pending": "待确认",
    "confirmed": "已确认",
    "in_service": "服务中",
    "completed": "已完成",
    "cancelled": "已取消",
    "refunding": "退款处理中",
}


class LoginBody(BaseModel):
    username: str = ""
    password: str = ""


class ChangePasswordBody(BaseModel):
    oldPassword: str
    newPassword: str


def _safe_all(sql: str, params: Any = None) -> list[dict[str, Any]]:
    try:
        return fetch_all(sql, params)
    except Exception:
        return []


def _safe_one(sql: str, params: Any = None) -> dict[str, Any] | None:
    try:
        return fetch_one(sql, params)
    except Exception:
        return None


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except Exception:
        return 0.0


@router.post("/login")
def login(
    body: LoginBody,
    user_agent: Annotated[str | None, Header(alias="User-Agent")] = None,
) -> dict[str, Any]:
    """管理员账号密码登录，账号与密码均来自数据库。"""
    username = (body.username or "").strip().lower()
    if not username or not body.password:
        raise bad_request("请输入管理员账号和密码")

    login_failed = False
    with db_cursor() as (_, cursor):
        cursor.execute(
            "SELECT * FROM admin_accounts WHERE username = %s FOR UPDATE",
            (username,),
        )
        account = cursor.fetchone()
        if account is None:
            raise unauthorized("账号或密码错误")
        if account["status_code"] != "active":
            raise unauthorized("管理员账号已停用")
        now = local_now()
        if account["locked_until"] is not None and account["locked_until"] > now:
            raise unauthorized("登录失败次数过多，请稍后再试")
        if not verify_password(body.password, account["password_hash"]):
            attempts = int(account["failed_login_attempts"] or 0) + 1
            locked_until = (
                now + timedelta(minutes=LOCK_MINUTES)
                if attempts >= MAX_LOGIN_ATTEMPTS
                else None
            )
            cursor.execute(
                """
                UPDATE admin_accounts
                SET failed_login_attempts = %s,
                    locked_until = %s,
                    updated_at = %s
                WHERE id = %s
                """,
                (attempts, locked_until, now, account["id"]),
            )
            login_failed = True
        else:
            cursor.execute(
                """
                UPDATE admin_accounts
                SET failed_login_attempts = 0,
                    locked_until = NULL,
                    last_login_at = %s,
                    updated_at = %s
                WHERE id = %s
                """,
                (now, now, account["id"]),
            )

    if login_failed:
        audit_login(
            subject_type="admin",
            identifier=username,
            success=False,
            reason="密码错误",
            user_agent=user_agent,
        )
        raise unauthorized("账号或密码错误")

    token, expires_at = issue_auth_session(
        subject_type="admin",
        subject_id=int(account["id"]),
        ttl_hours=ADMIN_SESSION_HOURS,
        user_agent=user_agent,
    )
    audit_login(
        subject_type="admin",
        identifier=username,
        success=True,
        user_agent=user_agent,
    )
    return {
        "ok": True,
        "token": token,
        "username": account["username"],
        "displayName": account["display_name"],
        "roleCode": account["role_code"],
        "expiresAt": expires_at.strftime("%Y-%m-%d %H:%M:%S"),
    }


@router.post("/logout")
def logout(authorization: Annotated[str | None, Header()] = None) -> dict[str, bool]:
    token = bearer_token(authorization)
    if token:
        revoke_auth_session(token)
    return {"ok": True}


@router.get("/me")
def me(
    principal: Annotated[AdminPrincipal, Depends(require_admin)],
) -> dict[str, Any]:
    return {
        "ok": True,
        "accountId": principal.account_id,
        "username": principal.username,
        "displayName": principal.display_name,
        "roleCode": principal.role_code,
    }


@router.post("/change-password")
def change_password(
    body: ChangePasswordBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin)],
) -> dict[str, bool]:
    if len(body.newPassword) < 8:
        raise bad_request("新密码至少 8 位")
    account = fetch_one(
        "SELECT password_hash FROM admin_accounts WHERE id = %s",
        (principal.account_id,),
    )
    if account is None:
        raise unauthorized("管理员账号不存在")
    if not verify_password(body.oldPassword, account["password_hash"]):
        raise bad_request("原密码错误")
    with db_cursor() as (_, cursor):
        cursor.execute(
            "UPDATE admin_accounts SET password_hash = %s WHERE id = %s",
            (hash_password(body.newPassword), principal.account_id),
        )
    revoke_subject_sessions("admin", principal.account_id)
    return {"ok": True}


@router.get("/overview", dependencies=[Depends(require_admin)])
def overview() -> dict[str, Any]:
    """核心指标卡：订单、营收、用户、会员、退款、导游等。"""
    order = _safe_one("SELECT COUNT(*) c, COALESCE(SUM(paid_amount),0) revenue FROM orders") or {}
    user = _safe_one("SELECT COUNT(*) c FROM users") or {}
    member = _safe_one("SELECT COUNT(*) c FROM member_accounts") or {}
    pay = _safe_one("SELECT COALESCE(SUM(amount),0) s FROM payments WHERE status_code='success'") or {}
    refund = _safe_one("SELECT COUNT(*) c, COALESCE(SUM(requested_amount),0) amt FROM refund_requests WHERE status_code='pending'") or {}
    guide = _safe_one("SELECT COUNT(*) c FROM guides WHERE status_code='active'") or {}
    booking = _safe_one("SELECT COUNT(*) c FROM guide_bookings") or {}
    today = _safe_one(
        "SELECT COUNT(*) c, COALESCE(SUM(paid_amount),0) amt FROM orders WHERE DATE(created_at)=CURDATE()"
    ) or {}
    return {
        "cards": [
            {"key": "orders", "label": "累计订单", "value": int(order.get("c") or 0), "unit": "单", "icon": "📋", "tone": "blue"},
            {"key": "revenue", "label": "累计营收", "value": round(_num(order.get("revenue")), 2), "unit": "元", "icon": "💰", "tone": "green"},
            {"key": "users", "label": "注册用户", "value": int(user.get("c") or 0), "unit": "人", "icon": "👥", "tone": "purple"},
            {"key": "members", "label": "会员账户", "value": int(member.get("c") or 0), "unit": "个", "icon": "💎", "tone": "orange"},
            {"key": "payments", "label": "支付成功额", "value": round(_num(pay.get("s")), 2), "unit": "元", "icon": "✅", "tone": "teal"},
            {"key": "refundPending", "label": "待处理退款", "value": int(refund.get("c") or 0), "unit": "笔", "icon": "↩️", "tone": "red"},
            {"key": "guides", "label": "在岗导游", "value": int(guide.get("c") or 0), "unit": "位", "icon": "🧭", "tone": "indigo"},
            {"key": "bookings", "label": "导游预约", "value": int(booking.get("c") or 0), "unit": "单", "icon": "📅", "tone": "pink"},
        ],
        "today": {
            "orders": int(today.get("c") or 0),
            "amount": round(_num(today.get("amt")), 2),
        },
    }


@router.get("/order-trend", dependencies=[Depends(require_admin)])
def order_trend(days: int = Query(default=14, ge=7, le=90)) -> dict[str, Any]:
    """最近 N 天订单量与营收趋势。"""
    start = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    rows = _safe_all(
        """SELECT DATE(created_at) d, COUNT(*) cnt, COALESCE(SUM(paid_amount),0) amt
           FROM orders WHERE DATE(created_at)>=%s GROUP BY DATE(created_at) ORDER BY d""",
        (start,),
    )
    by_day = {str(r["d"]): r for r in rows}
    labels, counts, amounts = [], [], []
    for i in range(days):
        d = (datetime.now() - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        labels.append(d[5:])
        r = by_day.get(d)
        counts.append(int(r["cnt"]) if r else 0)
        amounts.append(round(_num(r["amt"]), 2) if r else 0.0)
    return {"labels": labels, "counts": counts, "amounts": amounts}


@router.get("/order-distribution", dependencies=[Depends(require_admin)])
def order_distribution() -> dict[str, Any]:
    """订单类型分布 + 状态分布。"""
    type_rows = _safe_all("SELECT order_type_code k, COUNT(*) c FROM orders GROUP BY order_type_code")
    status_rows = _safe_all("SELECT status_code k, COUNT(*) c FROM orders GROUP BY status_code")
    types = [
        {"name": ORDER_TYPE_LABEL.get(r["k"], str(r["k"])), "value": int(r["c"])}
        for r in type_rows
    ]
    statuses = [
        {"name": ORDER_STATUS_LABEL.get(r["k"], str(r["k"])), "value": int(r["c"])}
        for r in status_rows
    ]
    return {"types": types, "statuses": statuses}


@router.get("/orders", dependencies=[Depends(require_admin)])
def orders_list(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
    """订单明细列表（含用户名）。"""
    rows = _safe_all(
        """SELECT o.order_no, u.nickname, o.order_type_code, o.status_code,
                  o.payable_amount, o.paid_amount, o.created_at
           FROM orders o LEFT JOIN users u ON u.id=o.user_id
           ORDER BY o.created_at DESC LIMIT %s""",
        (limit,),
    )
    items = [
        {
            "orderNo": r["order_no"],
            "user": r.get("nickname") or "-",
            "type": ORDER_TYPE_LABEL.get(r["order_type_code"], r["order_type_code"]),
            "status": ORDER_STATUS_LABEL.get(r["status_code"], r["status_code"]),
            "payable": round(_num(r["payable_amount"]), 2),
            "paid": round(_num(r["paid_amount"]), 2),
            "createdAt": str(r["created_at"])[:19] if r.get("created_at") else "",
        }
        for r in rows
    ]
    return {"items": items, "total": len(items)}


@router.get("/users", dependencies=[Depends(require_admin)])
def users_list(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
    """用户与会员等级列表。"""
    rows = _safe_all(
        """SELECT u.id, u.nickname, u.phone, u.status_code, u.created_at,
                  m.member_level_code, m.points_balance
           FROM users u LEFT JOIN member_accounts m ON m.user_id=u.id
           ORDER BY u.created_at DESC LIMIT %s""",
        (limit,),
    )
    items = [
        {
            "id": r["id"],
            "nickname": r.get("nickname") or "-",
            "phone": r.get("phone") or "",
            "status": r.get("status_code") or "normal",
            "member": MEMBER_LEVEL_LABEL.get(r.get("member_level_code"), "—"),
            "points": int(r.get("points_balance") or 0),
            "createdAt": str(r["created_at"])[:10] if r.get("created_at") else "",
        }
        for r in rows
    ]
    return {"items": items, "total": len(items)}


def _restore_refunded_inventory(
    cursor,
    product_type: str,
    product_id: int,
    travel_time,
    travel_end_time,
    now,
) -> None:
    """退款成功：把支付时确认扣减的 sold_inventory 回补为 available_inventory。"""
    if product_type == "guide_service":
        return
    tt = travel_time or now
    if product_type == "hotel_room":
        cursor.execute(
            """UPDATE hotel_room_daily
               SET available_inventory = available_inventory + 1,
                   sold_inventory = GREATEST(sold_inventory - 1, 0), updated_at = %s
               WHERE room_type_id = %s AND business_date >= DATE(%s) AND business_date < DATE(%s)""",
            (now, product_id, tt, travel_end_time or tt),
        )
    elif product_type == "scenic_ticket":
        cursor.execute(
            """UPDATE scenic_ticket_daily
               SET available_inventory = available_inventory + 1,
                   sold_inventory = GREATEST(sold_inventory - 1, 0), updated_at = %s
               WHERE ticket_type_id = %s AND business_date = DATE(%s)""",
            (now, product_id, tt),
        )
    elif product_type in {"flight_cabin", "train_seat", "bus_seat"}:
        table = {
            "flight_cabin": "flight_cabin_inventory",
            "train_seat": "train_seat_inventory",
            "bus_seat": "bus_seat_inventory",
        }[product_type]
        cursor.execute(
            f"""UPDATE {table}
                SET available_inventory = available_inventory + 1,
                    sold_inventory = GREATEST(sold_inventory - 1, 0), updated_at = %s
                WHERE id = %s""",
            (now, product_id),
        )
    else:
        cursor.execute(
            """UPDATE transfer_capacity_calendar
               SET available_inventory = available_inventory + 1,
                   sold_inventory = GREATEST(sold_inventory - 1, 0), updated_at = %s
               WHERE transfer_service_id = %s AND business_date = DATE(%s)""",
            (now, product_id, tt),
        )


def _refund_member_level(growth_value: int) -> str:
    if growth_value >= 12000:
        return "gold"
    if growth_value >= 5000:
        return "silver"
    return "normal"


@router.get("/refunds", dependencies=[Depends(require_admin)])
def refunds_list(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
    """退款申请列表。"""
    rows = _safe_all(
        """SELECT rr.id, rr.refund_request_no, rr.status_code, rr.requested_amount,
                  rr.approved_amount, rr.requested_at, rr.order_id, rr.order_item_id,
                  rr.user_id, oi.product_name,
                  (SELECT rc.alipay_refund_no FROM refund_records rc
                    WHERE rc.refund_request_id = rr.id LIMIT 1) AS alipay_refund_no
           FROM refund_requests rr
           LEFT JOIN order_items oi ON oi.id = rr.order_item_id
           ORDER BY rr.requested_at DESC LIMIT %s""",
        (limit,),
    )
    items = [
        {
            "id": int(r["id"]),
            "no": r["refund_request_no"],
            "status": REFUND_STATUS_LABEL.get(r["status_code"], r["status_code"]),
            "requested": round(_num(r["requested_amount"]), 2),
            "approved": round(_num(r["approved_amount"]), 2),
            "requestedAt": str(r["requested_at"])[:19] if r.get("requested_at") else "",
            "orderId": r["order_id"],
            "orderItemId": r["order_item_id"],
            "user": r["user_id"],
            "product": r.get("product_name") or "",
            "refundChannel": "alipay_sandbox" if r.get("alipay_refund_no") else "",
            "alipayRefundNo": r.get("alipay_refund_no") or "",
        }
        for r in rows
    ]
    return {"items": items, "total": len(items)}


class RefundDecisionBody(BaseModel):
    approvedAmount: float | None = None
    note: str = ""


@router.post("/refund-requests/{refundRequestId}/approve")
def approve_refund_request(
    body: RefundDecisionBody,
    refund_request_id: Annotated[int, Path(alias="refundRequestId")],
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_refund_reviewer)],
) -> dict[str, Any]:
    """审批通过：沙箱支付单先调真实支付宝退款，成功后写流水、回写状态、撤销积分并回补库存。

    权限：超级管理员可审批任意金额；客服只能审批不超过 CS_REFUND_LIMIT 的单笔退款，
    超出部分需转交超级管理员，避免单人决定大额资金流出。
    """
    now = local_now()

    # 预检（只读）：拿到支付渠道，决定是否需要调用真实支付宝退款。
    pre = fetch_one("SELECT * FROM refund_requests WHERE id = %s", (refund_request_id,))
    if pre is None:
        raise not_found("退款申请不存在")
    if pre["status_code"] != "pending":
        raise conflict("该退款申请已处理，不能重复审批")
    pre_payment = fetch_one(
        """SELECT id, payment_no, payment_channel, trade_no, amount
           FROM payments
           WHERE order_id = %s AND status_code = 'success' ORDER BY id LIMIT 1""",
        (pre["order_id"],),
    )
    alipay_ready = bool(
        ALIPAY_ENABLED and ALIPAY_APPID and ALIPAY_PRIVATE_KEY and ALIPAY_PUBLIC_KEY
    )
    is_sandbox_order = bool(
        alipay_ready
        and pre_payment is not None
        and pre_payment.get("payment_channel") == "alipay_sandbox"
    )
    # out_request_no 用退款申请 id：同一申请重试时支付宝侧幂等，不会重复退款
    out_request_no = f"RF{refund_request_id}"

    with db_cursor() as (_, cursor):
        cursor.execute(
            "SELECT * FROM refund_requests WHERE id = %s FOR UPDATE",
            (refund_request_id,),
        )
        req = cursor.fetchone()
        if req is None:
            raise not_found("退款申请不存在")
        if req["status_code"] != "pending":
            raise conflict("该退款申请已处理，不能重复审批")
        requested = float(req["requested_amount"])
        approved = (
            float(body.approvedAmount)
            if body.approvedAmount is not None
            else requested
        )
        if approved <= 0 or approved > requested:
            raise bad_request("核准金额必须大于 0 且不超过申请金额")

        # 资金出口双重约束：客服只能放行小额，大额必须升级到超级管理员
        if principal.role_code == ROLE_CS and approved > CS_REFUND_LIMIT:
            raise forbidden(
                f"客服单笔审批额度为 ¥{CS_REFUND_LIMIT:.0f}，本单 ¥{approved:.2f} 需超级管理员审批"
            )

        cursor.execute(
            """SELECT * FROM order_items
               WHERE id = %s AND order_id = %s AND user_id = %s FOR UPDATE""",
            (req["order_item_id"], req["order_id"], req["user_id"]),
        )
        item = cursor.fetchone()
        if item is None:
            raise not_found("退款明细不存在")
        if item["status_code"] not in {"paid", "ticketed", "completed"}:
            raise conflict("该明细当前状态不允许退款")

        cursor.execute(
            """SELECT COALESCE(SUM(amount), 0) AS total
               FROM refund_records WHERE order_item_id = %s AND status_code = 'success'""",
            (item["id"],),
        )
        already = float(cursor.fetchone()["total"] or 0)
        sale_amount = float(item["sale_amount"])
        if already + approved > sale_amount + 0.005:
            raise conflict("核准金额超过该明细剩余可退金额")

        cursor.execute(
            """SELECT id, payment_no, payment_channel, trade_no FROM payments
               WHERE order_id = %s AND status_code = 'success' ORDER BY id LIMIT 1""",
            (req["order_id"],),
        )
        payment = cursor.fetchone()

        # 所有本地校验通过后，才调用真实支付宝退款；失败则抛错回滚，不写任何本地流水。
        # 事务持有行锁期间做网络调用，能避免并发重复审批；沙箱退款通常 1~2 秒完成。
        alipay_result: dict[str, Any] | None = None
        sandbox_payment = (
            payment if payment and payment.get("payment_channel") == "alipay_sandbox" else None
        )
        if is_sandbox_order and sandbox_payment is not None:
            alipay_result = alipay_service.trade_refund(
                payment_no=sandbox_payment["payment_no"],
                refund_no=out_request_no,
                amount=f"{approved:.2f}",
                reason=body.note or f"云游旅行订单退款 #{req['order_id']}",
            )

        cursor.execute(
            """UPDATE refund_requests
               SET status_code = 'approved', approved_amount = %s,
                   processed_at = %s, updated_at = %s WHERE id = %s""",
            (approved, now, now, refund_request_id),
        )
        refund_no = make_no("RF") + str(refund_request_id)
        cursor.execute(
            """INSERT INTO refund_records (
                   refund_no, refund_request_id, order_id, order_item_id, user_id,
                   payment_id, currency_code, amount, status_code,
                   alipay_refund_no, alipay_trade_no,
                   processed_at, created_at, updated_at
               ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'success', %s, %s, %s, %s, %s)""",
            (
                refund_no,
                refund_request_id,
                req["order_id"],
                item["id"],
                req["user_id"],
                payment["id"] if payment else None,
                "CNY",
                approved,
                out_request_no if alipay_result else None,
                (alipay_result or {}).get("tradeNo") or None,
                now,
                now,
                now,
            ),
        )
        cursor.execute(
            "UPDATE refund_requests SET status_code = 'success', updated_at = %s WHERE id = %s",
            (now, refund_request_id),
        )

        new_refunded = round(already + approved, 2)
        will_full = new_refunded >= sale_amount - 0.005
        full_flag = 1 if will_full else 0
        cursor.execute(
            """UPDATE order_items
               SET refunded_amount = %s,
                   status_code = CASE WHEN %s = 1 THEN 'refunded' ELSE status_code END,
                   refunded_at = CASE WHEN %s = 1 THEN %s ELSE refunded_at END,
                   updated_at = %s
               WHERE id = %s""",
            (new_refunded, full_flag, full_flag, now, now, item["id"]),
        )
        cursor.execute(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN status_code = 'refunded' THEN 1 ELSE 0 END) AS done
               FROM order_items WHERE order_id = %s""",
            (req["order_id"],),
        )
        agg = cursor.fetchone()
        all_refunded = (
            int(agg["total"] or 0) > 0
            and int(agg["done"] or 0) == int(agg["total"])
        )
        cursor.execute(
            """SELECT COALESCE(SUM(amount), 0) AS total
               FROM refund_records WHERE order_id = %s AND status_code = 'success'""",
            (req["order_id"],),
        )
        order_refunded = float(cursor.fetchone()["total"] or 0)
        if all_refunded:
            cursor.execute(
                """UPDATE orders
                   SET status_code = 'refunded', refunded_amount = %s,
                       finalized_at = %s, updated_at = %s WHERE id = %s""",
                (order_refunded, now, now, req["order_id"]),
            )
        else:
            cursor.execute(
                "UPDATE orders SET refunded_amount = %s, updated_at = %s WHERE id = %s",
                (order_refunded, now, req["order_id"]),
            )

        cursor.execute(
            "SELECT paid_amount FROM orders WHERE id = %s", (req["order_id"],)
        )
        order_row = cursor.fetchone()
        paid_amount = float(order_row["paid_amount"] or 0) if order_row else 0
        revoked = 0
        if paid_amount > 0:
            earned = int(paid_amount)
            revoked = min(earned, max(0, int(round(earned * approved / paid_amount))))
        if revoked > 0:
            cursor.execute(
                """SELECT points_balance, growth_value FROM member_accounts
                   WHERE user_id = %s FOR UPDATE""",
                (req["user_id"],),
            )
            ma = cursor.fetchone()
            if ma is not None:
                new_balance = max(0, int(ma["points_balance"]) - revoked)
                new_growth = max(0, int(ma["growth_value"]) - revoked)
                cursor.execute(
                    """INSERT INTO member_point_ledger (
                           user_id, ledger_type_code, points_delta, balance_after, created_at
                       ) VALUES (%s, 'order_earn_revoke', %s, %s, %s)""",
                    (req["user_id"], -revoked, new_balance, now),
                )
                cursor.execute(
                    """UPDATE member_accounts
                       SET points_balance = %s, growth_value = %s,
                           member_level_code = %s, updated_at = %s WHERE user_id = %s""",
                    (
                        new_balance,
                        new_growth,
                        _refund_member_level(new_growth),
                        now,
                        req["user_id"],
                    ),
                )

        if will_full:
            _restore_refunded_inventory(
                cursor,
                item["product_type_code"],
                int(item["product_id"]),
                item["travel_time"],
                item["travel_end_time"],
                now,
            )

        # 站内通知：审批结果回传游客
        from ..notification_service import notify

        notify(
            cursor,
            recipient_type="user",
            recipient_id=int(req["user_id"]),
            type_code="refund_result",
            title="✅ 退款申请已通过",
            body=(
                f"订单 #{req['order_id']} 退款 ¥{approved:.2f} 已通过审批"
                + ("，款项将原路退回" if alipay_result else "，请留意后续到账")
            ),
            target_url="#refund",
            ref_id=int(refund_request_id),
            now=now,
        )

    record_admin_action(
        principal,
        action_code="refund.approve",
        action_label="退款审批通过",
        target_type="refund_request",
        target_id=refund_request_id,
        summary=(
            f"通过退款申请 #{refund_request_id}，核准 ¥{approved:.2f}"
            f"（订单 #{req['order_id']}，"
            + ("支付宝沙箱原路退回" if alipay_result else "本地记账")
            + "）"
        ),
        before={"status": "pending", "requested": requested},
        after={"status": "success", "approved": round(approved, 2)},
        client_ip=client_ip(request),
    )
    return {
        "refundRequestId": refund_request_id,
        "refundNo": refund_no,
        "statusCode": "success",
        "approvedAmount": round(approved, 2),
        "orderId": req["order_id"],
        "orderItemId": item["id"],
        "orderStatusCode": "refunded" if all_refunded else "paid",
        "pointsRevoked": revoked,
        "inventoryRestored": will_full,
        "note": body.note,
        "refundChannel": "alipay_sandbox" if alipay_result else "local",
        "alipayRefundNo": out_request_no if alipay_result else None,
        "alipayTradeNo": (alipay_result or {}).get("tradeNo") or None,
    }


@router.post("/refund-requests/{refundRequestId}/reject")
def reject_refund_request(
    body: RefundDecisionBody,
    refund_request_id: Annotated[int, Path(alias="refundRequestId")],
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_refund_reviewer)],
) -> dict[str, Any]:
    """审批驳回：不写流水，明细恢复为可再次申请退款。"""
    now = local_now()
    with db_cursor() as (_, cursor):
        cursor.execute(
            "SELECT id, status_code, user_id, requested_amount FROM refund_requests WHERE id = %s FOR UPDATE",
            (refund_request_id,),
        )
        row = cursor.fetchone()
        if row is None:
            raise not_found("退款申请不存在")
        if row["status_code"] != "pending":
            raise conflict("该退款申请已处理，不能重复审批")
        cursor.execute(
            """UPDATE refund_requests
               SET status_code = 'rejected', approved_amount = 0,
                   processed_at = %s, updated_at = %s WHERE id = %s""",
            (now, now, refund_request_id),
        )
        from ..notification_service import notify

        notify(
            cursor,
            recipient_type="user",
            recipient_id=int(row["user_id"]),
            type_code="refund_result",
            title="⚠️ 退款申请未通过",
            body=(body.note or "管理员驳回了本次退款申请，如有疑问请联系客服")[:200],
            target_url="#refund",
            ref_id=int(refund_request_id),
            now=now,
        )
    record_admin_action(
        principal,
        action_code="refund.reject",
        action_label="退款审批驳回",
        target_type="refund_request",
        target_id=refund_request_id,
        summary=f"驳回退款申请 #{refund_request_id}（申请 ¥{float(row['requested_amount'] or 0):.2f}）：{body.note or '无备注'}",
        before={"status": "pending"},
        after={"status": "rejected"},
        client_ip=client_ip(request),
    )
    return {
        "refundRequestId": refund_request_id,
        "statusCode": "rejected",
        "note": body.note,
    }


@router.get("/guides", dependencies=[Depends(require_admin)])
def guides_list(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
    """导游档案 + 预约记录。"""
    rows = _safe_all(
        """SELECT guide_name, city_name, level_code, rating, service_count,
                  price_per_day, status_code FROM guides ORDER BY rating DESC LIMIT %s""",
        (limit,),
    )
    guides = [
        {
            "name": fix_mojibake(r["guide_name"]),
            "city": fix_mojibake(r.get("city_name")) or "-",
            "level": GUIDE_LEVEL_LABEL.get(r["level_code"], r["level_code"]),
            "rating": round(_num(r["rating"]), 2),
            "services": int(r.get("service_count") or 0),
            "price": round(_num(r["price_per_day"]), 2),
            "status": r.get("status_code") or "active",
        }
        for r in rows
    ]
    bookings = _safe_all(
        """SELECT booking_no, city_name, service_date, days, total_amount, status_code
           FROM guide_bookings ORDER BY created_at DESC LIMIT 20"""
    )
    booking_items = [
        {
            "no": b["booking_no"],
            "city": fix_mojibake(b.get("city_name")) or "-",
            "date": str(b.get("service_date") or ""),
            "days": int(b.get("days") or 0),
            "amount": round(_num(b.get("total_amount")), 2),
            "status": BOOKING_STATUS_LABEL.get(b["status_code"], b["status_code"]),
        }
        for b in bookings
    ]
    return {"guides": guides, "bookings": booking_items}


@router.post("/guide-dispatch/expire")
def expire_guide_dispatch(
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, int]:
    """运营定时任务入口：处理导游接单超时并自动进入下一轮派单。"""
    del principal
    return expire_dispatch_tasks(limit=limit)


@router.get("/ai-ops", dependencies=[Depends(require_admin)])
def ai_ops() -> dict[str, Any]:
    """AI 运营数据：知识库覆盖 + 商品/攻略规模 + 预订联动。"""
    kb = KB.stats()
    city_count = _safe_one("SELECT COUNT(*) c FROM areas WHERE level=2 AND status_code='active'") or {}
    product_counts = {
        "hotels": int((_safe_one("SELECT COUNT(*) c FROM hotels") or {}).get("c") or 0),
        "scenic": int((_safe_one("SELECT COUNT(*) c FROM scenic_spots") or {}).get("c") or 0),
        "flights": int((_safe_one("SELECT COUNT(*) c FROM flight_departures") or {}).get("c") or 0),
        "trains": int((_safe_one("SELECT COUNT(*) c FROM train_departures") or {}).get("c") or 0),
    }
    # AI 行程与导游预约的联动量：plan_summary 非空即视为 AI 行程带来的预约
    linked = _safe_one(
        "SELECT COUNT(*) c FROM guide_bookings WHERE plan_summary IS NOT NULL AND plan_summary<>''"
    ) or {}
    return {
        "kb": {
            "chunks": int(kb.get("chunks") or 0),
            "cities": kb.get("cities") or [],
            "byType": kb.get("byType") or {},
        },
        "areas": int(city_count.get("c") or 0),
        "products": product_counts,
        "aiLinkedBookings": int(linked.get("c") or 0),
        "model": "通义千问 qwen-flash",
        "capabilities": [
            "一句话智能规划",
            "实时天气感知与重排",
            "多轮对话微调",
            "多人偏好折中",
            "真实商品匹配与下单",
            "中转联程航班",
        ],
    }
