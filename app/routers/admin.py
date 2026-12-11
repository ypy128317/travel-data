"""运营管理后台：给工作人员查看平台数据的只读统计接口。

与 C 端（游客）接口区分：统一前缀 /api/admin/*，只读为主，登录为演示级鉴权。
所有统计基于真实业务表；单表查询失败时降级为 0/空，不影响整体返回。
"""

from __future__ import annotations

import threading
import time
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
from ..dependencies import AdminPrincipal, require_admin, require_admin_operator
from ..errors import bad_request, conflict, not_found, too_many, unauthorized
from ..guide_dispatch_service import expire_dispatch_tasks
from ..knowledge import KB
from ..security import (
    audit_login,
    bearer_token,
    hash_password,
    issue_auth_session,
    password_problem,
    revoke_auth_session,
    revoke_subject_sessions,
    verify_password,
)
from ..utils import fix_mojibake
from ..utils import local_now, make_no

router = APIRouter(prefix="/api/admin", tags=["admin"])

MAX_LOGIN_ATTEMPTS = 5
LOCK_MINUTES = 15

# ---- 登录限流（按来源 IP）----
# 账号级锁定只能防住「盯着一个账号打」，防不住换账号撞库，
# 也挡不住有人故意连错 5 次把超管锁死。这里再加一层 IP 维度。
LOGIN_WINDOW_SECONDS = 600      # 统计窗口 10 分钟
LOGIN_MAX_FAILS_PER_IP = 10     # 窗口内同一 IP 最多失败次数
_login_fail_bucket: dict[str, list[float]] = {}
_login_fail_lock = threading.Lock()


def _ip_locked_seconds(ip: str) -> int:
    """该 IP 还需等待多少秒才能再试；0 表示放行。"""
    if not ip:
        return 0
    now = time.time()
    with _login_fail_lock:
        stamps = [t for t in _login_fail_bucket.get(ip, []) if now - t < LOGIN_WINDOW_SECONDS]
        if not stamps:
            _login_fail_bucket.pop(ip, None)
            return 0
        _login_fail_bucket[ip] = stamps
        if len(stamps) < LOGIN_MAX_FAILS_PER_IP:
            return 0
        return max(1, int(LOGIN_WINDOW_SECONDS - (now - stamps[-1])))


def _ip_note_fail(ip: str) -> None:
    if not ip:
        return
    now = time.time()
    with _login_fail_lock:
        _login_fail_bucket.setdefault(ip, []).append(now)
        # 防止被大量伪造来源刷爆内存
        if len(_login_fail_bucket) > 2000:
            cutoff = now - LOGIN_WINDOW_SECONDS
            for key in [k for k, v in _login_fail_bucket.items() if not v or v[-1] < cutoff]:
                _login_fail_bucket.pop(key, None)


def _ip_clear(ip: str) -> None:
    if not ip:
        return
    with _login_fail_lock:
        _login_fail_bucket.pop(ip, None)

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
    request: Request,
    user_agent: Annotated[str | None, Header(alias="User-Agent")] = None,
) -> dict[str, Any]:
    """管理员账号密码登录。

    安全约束：
    - 账号维度：连续 5 次密码错误锁 15 分钟（原有逻辑）
    - IP 维度：10 分钟内失败 10 次直接拒绝，防止换账号撞库
    - 账号不存在 / 已停用 / 密码错误统一返回同一句，避免枚举出哪些账号存在
    - 每次尝试（成功与失败）都落登录审计并带来源 IP
    """
    username = (body.username or "").strip().lower()
    if not username or not body.password:
        raise bad_request("请输入管理员账号和密码")
    if len(username) > 64 or len(body.password) > 128:
        raise unauthorized("账号或密码错误")

    ip = client_ip(request)
    wait = _ip_locked_seconds(ip)
    if wait > 0:
        audit_login(
            subject_type="admin",
            identifier=username,
            success=False,
            reason="来源 IP 触发限流",
            user_agent=user_agent,
            client_ip=ip,
        )
        raise too_many(
            f"尝试过于频繁，请 {max(1, wait // 60)} 分钟后再试",
            retry_after=wait,
        )

    reason = ""
    with db_cursor() as (_, cursor):
        cursor.execute(
            "SELECT * FROM admin_accounts WHERE username = %s FOR UPDATE",
            (username,),
        )
        account = cursor.fetchone()
        now = local_now()
        if account is None:
            reason = "账号不存在"
        elif account["status_code"] != "active":
            reason = "账号已停用"
        elif account["locked_until"] is not None and account["locked_until"] > now:
            reason = "账号锁定中"
        elif not verify_password(body.password, account["password_hash"]):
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
            reason = "密码错误"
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

    if reason:
        _ip_note_fail(ip)
        audit_login(
            subject_type="admin",
            identifier=username,
            success=False,
            reason=reason,
            user_agent=user_agent,
            client_ip=ip,
        )
        if reason == "账号锁定中":
            raise unauthorized("登录失败次数过多，请 15 分钟后再试")
        raise unauthorized("账号或密码错误")

    _ip_clear(ip)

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
        client_ip=ip,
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
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_admin)],
) -> dict[str, bool]:
    problem = password_problem(body.newPassword)
    if problem:
        raise bad_request(problem)
    if body.oldPassword == body.newPassword:
        raise bad_request("新密码不能与原密码相同")
    account = fetch_one(
        "SELECT password_hash FROM admin_accounts WHERE id = %s",
        (principal.account_id,),
    )
    if account is None:
        raise unauthorized("管理员账号不存在")
    if not verify_password(body.oldPassword, account["password_hash"]):
        # 原密码输错同样是攻击面，记一次失败但不锁账号，避免自己把自己锁在门外
        audit_login(
            subject_type="admin",
            identifier=principal.username,
            success=False,
            reason="修改密码时原密码错误",
            client_ip=client_ip(request),
        )
        raise bad_request("原密码错误")
    with db_cursor() as (_, cursor):
        cursor.execute(
            "UPDATE admin_accounts SET password_hash = %s, failed_login_attempts = 0, "
            "locked_until = NULL, updated_at = %s WHERE id = %s",
            (hash_password(body.newPassword), local_now(), principal.account_id),
        )
    # 改密后所有旧会话立即失效，强制重新登录
    revoke_subject_sessions("admin", principal.account_id)
    record_admin_action(
        principal,
        "account.change_password",
        "修改自己的登录密码",
        target_type="admin_account",
        target_id=principal.account_id,
        summary=f"{principal.username} 修改了登录密码，旧会话已全部失效",
        client_ip=client_ip(request),
    )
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
        """SELECT o.id, o.order_no, u.nickname, o.order_type_code, o.status_code,
                  o.payable_amount, o.paid_amount, o.created_at
           FROM orders o LEFT JOIN users u ON u.id=o.user_id
           ORDER BY o.created_at DESC LIMIT %s""",
        (limit,),
    )
    items = [
        {
            "id": r["id"],
            "orderNo": r["order_no"],
            "user": r.get("nickname") or "-",
            "type": ORDER_TYPE_LABEL.get(r["order_type_code"], r["order_type_code"]),
            "status": ORDER_STATUS_LABEL.get(r["status_code"], r["status_code"]),
            "statusCode": r["status_code"],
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


@router.post(
    "/refund-requests/{refundRequestId}/approve",
    dependencies=[Depends(require_admin_operator)],
)
def approve_refund_request(
    body: RefundDecisionBody,
    refund_request_id: Annotated[int, Path(alias="refundRequestId")],
) -> dict[str, Any]:
    """审批通过：沙箱支付单先调真实支付宝退款，成功后写流水、回写状态、撤销积分并回补库存。"""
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


@router.post(
    "/refund-requests/{refundRequestId}/reject",
    dependencies=[Depends(require_admin_operator)],
)
def reject_refund_request(
    body: RefundDecisionBody,
    refund_request_id: Annotated[int, Path(alias="refundRequestId")],
) -> dict[str, Any]:
    """审批驳回：不写流水，明细恢复为可再次申请退款。"""
    now = local_now()
    with db_cursor() as (_, cursor):
        cursor.execute(
            "SELECT id, status_code, user_id FROM refund_requests WHERE id = %s FOR UPDATE",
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


# ==================== 订单详情 / 取消 / 后台代退款 ====================

ITEM_STATUS_LABEL = {
    "pending_payment": "待支付", "paid": "已支付", "ticketed": "已出票",
    "completed": "已完成", "refunded": "已退款", "cancelled": "已取消",
}
PAYMENT_STATUS_LABEL = {
    "pending": "待支付", "success": "支付成功", "failed": "支付失败", "closed": "已关闭",
}


def _audit(principal: AdminPrincipal, action_code: str, action_label: str,
           target_type: str, target_id: Any, summary: str) -> None:
    try:
        with db_cursor() as (_, cursor):
            cursor.execute(
                """
                INSERT INTO admin_operation_logs
                    (account_id, username, role_code, action_code, action_label,
                     target_type, target_id, summary, client_ip, created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'-',NOW())
                """,
                (principal.account_id, principal.username, principal.role_code,
                 action_code, action_label, target_type, str(target_id), summary[:500]),
            )
    except Exception:  # noqa: BLE001
        pass


@router.get("/orders/{orderId}", dependencies=[Depends(require_admin)])
def order_detail(order_id: Annotated[int, Path(alias="orderId")]) -> dict[str, Any]:
    """订单详情：主单 + 明细 + 支付单 + 退款申请，运营处理异常订单用。"""
    order = fetch_one(
        """
        SELECT o.*, u.nickname AS user_name, u.phone AS user_phone
        FROM orders o LEFT JOIN users u ON u.id = o.user_id
        WHERE o.id = %s
        """,
        (order_id,),
    )
    if order is None:
        raise not_found("订单不存在")
    items = fetch_all(
        """
        SELECT id, product_type_code, product_name, sale_amount, refunded_amount,
               settlement_amount, status_code, travel_time, travel_end_time
        FROM order_items WHERE order_id = %s ORDER BY id
        """,
        (order_id,),
    )
    payments = fetch_all(
        """
        SELECT payment_no, payment_method_code, amount, status_code, paid_at, created_at
        FROM payments WHERE order_id = %s ORDER BY id
        """,
        (order_id,),
    )
    refunds = fetch_all(
        """
        SELECT id, refund_request_no, requested_amount, approved_amount,
               status_code, requested_at
        FROM refund_requests WHERE order_id = %s ORDER BY id
        """,
        (order_id,),
    )
    return {
        "ok": True,
        "order": {
            "id": int(order["id"]),
            "orderNo": order["order_no"],
            "user": order.get("user_name") or "-",
            "phone": order.get("user_phone") or "",
            "type": ORDER_TYPE_LABEL.get(order["order_type_code"], order["order_type_code"]),
            "statusCode": order["status_code"],
            "status": ORDER_STATUS_LABEL.get(order["status_code"], order["status_code"]),
            "payable": round(_num(order["payable_amount"]), 2),
            "paid": round(_num(order["paid_amount"]), 2),
            "refunded": round(_num(order.get("refunded_amount")), 2),
            "settlement": round(_num(order.get("settlement_amount")), 2),
            "createdAt": str(order["created_at"])[:19] if order.get("created_at") else "",
            "paidAt": str(order["paid_at"])[:19] if order.get("paid_at") else "",
        },
        "items": [
            {
                "id": int(r["id"]),
                "productName": r["product_name"],
                "statusCode": r["status_code"],
                "status": ITEM_STATUS_LABEL.get(r["status_code"], r["status_code"]),
                "saleAmount": round(_num(r["sale_amount"]), 2),
                "refundedAmount": round(_num(r.get("refunded_amount")), 2),
                "settlementAmount": round(_num(r.get("settlement_amount")), 2),
                "travelTime": str(r["travel_time"])[:19] if r.get("travel_time") else "",
            }
            for r in items
        ],
        "payments": [
            {
                "paymentNo": r["payment_no"],
                "method": r["payment_method_code"],
                "amount": round(_num(r["amount"]), 2),
                "statusCode": r["status_code"],
                "status": PAYMENT_STATUS_LABEL.get(r["status_code"], r["status_code"]),
                "paidAt": str(r["paid_at"])[:19] if r.get("paid_at") else "",
            }
            for r in payments
        ],
        "refunds": [
            {
                "id": int(r["id"]),
                "no": r["refund_request_no"],
                "requested": round(_num(r["requested_amount"]), 2),
                "approved": round(_num(r.get("approved_amount")), 2),
                "statusCode": r["status_code"],
                "requestedAt": str(r["requested_at"])[:19] if r.get("requested_at") else "",
            }
            for r in refunds
        ],
    }


@router.post("/orders/{orderId}/cancel")
def cancel_order_admin(
    order_id: Annotated[int, Path(alias="orderId")],
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
) -> dict[str, Any]:
    """运营取消待支付订单：释放占用的库存。"""
    from . import orders as orders_router

    with db_cursor() as (_, cursor):
        cursor.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (order_id,))
        order = cursor.fetchone()
        if order is None:
            raise not_found("订单不存在")
        if order["status_code"] != "pending_payment":
            raise conflict("只有待支付订单可以取消；已支付订单请走退款")
        done = orders_router._cancel_pending_order_in_tx(
            cursor, order, "admin_cancel", local_now()
        )
    if not done:
        raise conflict("取消失败，订单状态可能已变化")
    _audit(principal, "order.cancel", "取消订单", "order", order_id,
           f"运营取消待支付订单 {order['order_no']}")
    return {"ok": True, "message": "订单已取消，库存已释放"}


@router.post("/orders/{orderId}/refund-all")
def refund_order_admin(
    order_id: Annotated[int, Path(alias="orderId")],
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
) -> dict[str, Any]:
    """后台整单退款：给所有可退明细建申请并立即审批，一条命令把钱退干净。"""
    order = fetch_one("SELECT * FROM orders WHERE id = %s", (order_id,))
    if order is None:
        raise not_found("订单不存在")
    if order["status_code"] in {"pending_payment", "cancelled"}:
        raise conflict("该订单没有已支付的款项")

    items = fetch_all(
        """
        SELECT id, user_id, sale_amount, status_code
        FROM order_items
        WHERE order_id = %s AND status_code IN ('paid', 'ticketed', 'completed')
        ORDER BY id
        """,
        (order_id,),
    )
    if not items:
        raise conflict("该订单没有可退明细")

    now = local_now()
    created: list[int] = []
    for item in items:
        pending = fetch_one(
            """SELECT id FROM refund_requests
               WHERE order_item_id = %s AND status_code IN ('pending', 'approved') LIMIT 1""",
            (item["id"],),
        )
        if pending is not None:
            continue
        done = fetch_one(
            """SELECT COALESCE(SUM(amount), 0) AS t FROM refund_records
               WHERE order_item_id = %s AND status_code = 'success'""",
            (item["id"],),
        )
        remaining = round(float(item["sale_amount"]) - float((done or {}).get("t") or 0), 2)
        if remaining <= 0:
            continue
        with db_cursor() as (_, cursor):
            cursor.execute(
                """
                INSERT INTO refund_requests (
                    refund_request_no, order_id, order_item_id, user_id, requested_amount,
                    approved_amount, status_code, requested_at, processed_at, created_at, updated_at
                ) VALUES (%s,%s,%s,%s,%s,NULL,'pending',%s,NULL,%s,%s)
                """,
                (make_no("RR"), order_id, item["id"], item["user_id"], remaining, now, now, now),
            )
            created.append(int(cursor.lastrowid))

    results = []
    for rid in created:
        try:
            res = approve_refund_request(RefundDecisionBody(note="后台代退款"), rid)
            results.append({"refundRequestId": rid, "ok": True,
                            "refundChannel": (res or {}).get("refundChannel")})
        except Exception as exc:  # noqa: BLE001
            results.append({"refundRequestId": rid, "ok": False,
                            "message": getattr(exc, "detail", str(exc))})

    ok_count = sum(1 for r in results if r["ok"])
    _audit(principal, "order.refund_all", "整单退款", "order", order_id,
           f"整单退款 {order['order_no']}：新建 {len(created)} 条申请，成功 {ok_count} 条")
    return {
        "ok": True,
        "message": f"已处理 {len(created)} 条明细，成功退款 {ok_count} 条",
        "created": len(created),
        "approved": ok_count,
        "results": results,
    }
