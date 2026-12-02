"""运营管理后台：给工作人员查看平台数据的只读统计接口。

与 C 端（游客）接口区分：统一前缀 /api/admin/*，只读为主，登录为演示级鉴权。
所有统计基于真实业务表；单表查询失败时降级为 0/空，不影响整体返回。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel

from ..config import ADMIN_SESSION_HOURS
from ..database import db_cursor, fetch_all, fetch_one
from ..dependencies import AdminPrincipal, require_admin, require_admin_operator
from ..errors import bad_request, unauthorized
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
from ..utils import local_now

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


@router.get("/refunds", dependencies=[Depends(require_admin)])
def refunds_list(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
    """退款申请列表。"""
    rows = _safe_all(
        """SELECT rr.refund_request_no, rr.status_code, rr.requested_amount,
                  rr.approved_amount, rr.requested_at
           FROM refund_requests rr ORDER BY rr.requested_at DESC LIMIT %s""",
        (limit,),
    )
    items = [
        {
            "no": r["refund_request_no"],
            "status": REFUND_STATUS_LABEL.get(r["status_code"], r["status_code"]),
            "requested": round(_num(r["requested_amount"]), 2),
            "approved": round(_num(r["approved_amount"]), 2),
            "requestedAt": str(r["requested_at"])[:19] if r.get("requested_at") else "",
        }
        for r in rows
    ]
    return {"items": items, "total": len(items)}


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
