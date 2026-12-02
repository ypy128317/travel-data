"""导游工作台（导游端）：导游登录、接单、拒单、完成服务、收入统计。

与游客端（/api/v1/guide-bookings）和运营后台（/api/admin）三方隔离：
- 游客端：创建预约、查看自己的预约、取消
- 导游端（本模块）：导游用导游工号登录，只处理分派给自己的预约
- 运营后台：全局只读统计

登录为演示级：工号 + 统一演示密码，token 用 HMAC 签名（服务端校验，不可伪造）。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Path, Query
from pydantic import BaseModel, Field

from ..config import GUIDE_DEMO_PASSWORD, GUIDE_SESSION_HOURS
from ..database import db_cursor, fetch_one
from ..dependencies import get_guide_id
from ..errors import bad_request, conflict, not_found, unauthorized
from ..guide_dispatch_service import (
    accept_dispatch,
    complete_service,
    decline_dispatch,
    expire_dispatch_tasks,
    mask_contact,
    start_service,
)
from ..security import (
    audit_login,
    bearer_token,
    hash_password,
    issue_auth_session,
    revoke_auth_session,
    revoke_subject_sessions,
    verify_password,
)
from ..utils import fix_mojibake, format_datetime, local_now, money

router = APIRouter(prefix="/api/v1/guide-portal", tags=["guide-portal"])

MAX_LOGIN_ATTEMPTS = 5
LOCK_MINUTES = 15

LEVEL_LABEL = {"gold": "金牌导游", "senior": "高级导游", "standard": "标准导游"}
STATUS_LABEL = {
    "pending_payment": "游客待支付",
    "pending": "待接单",
    "confirmed": "已接单",
    "in_service": "服务中",
    "completed": "已完成",
    "cancelled": "已取消",
    "refunding": "退款处理中",
}


class LoginBody(BaseModel):
    guideNo: str = Field(description="导游工号，如 G1001")
    password: str = Field(description="演示密码")


class ActionBody(BaseModel):
    reply: str | None = Field(default=None, description="接单/拒单回复")


class ChangePasswordBody(BaseModel):
    oldPassword: str
    newPassword: str


def current_guide(
    authorization: Annotated[str | None, Header(description="Bearer导游token")] = None,
) -> int:
    return get_guide_id(authorization)


def _guide_payload(row: dict[str, Any]) -> dict[str, Any]:
    import json
    tags = row.get("tags_payload")
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except Exception:
            tags = []
    return {
        "guideId": row["id"],
        "guideNo": fix_mojibake(row["guide_no"]),
        "guideName": fix_mojibake(row["guide_name"]),
        "levelLabel": LEVEL_LABEL.get(row["level_code"], row["level_code"]),
        "cityName": fix_mojibake(row["city_name"]),
        "rating": float(row["rating"] or 0),
        "reviewCount": int(row["review_count"] or 0),
        "serviceCount": int(row["service_count"] or 0),
        "yearsExperience": int(row["years_experience"] or 0),
        "pricePerDay": money(row["price_per_day"]),
        "tags": tags or [],
    }


def _booking_payload(row: dict[str, Any]) -> dict[str, Any]:
    status_code = row["status_code"]
    contact_visible = status_code in {"confirmed", "in_service", "completed"}
    phone = row["contact_phone"]
    return {
        "bookingId": row["id"],
        "dispatchTaskId": row.get("dispatch_task_id"),
        "bookingNo": row["booking_no"],
        "cityName": fix_mojibake(row["city_name"]),
        "serviceDate": str(row["service_date"]),
        "days": int(row["days"]),
        "peopleCount": int(row["people_count"]),
        "totalAmount": money(row["total_amount"]),
        "statusCode": status_code,
        "statusLabel": STATUS_LABEL.get(status_code, status_code),
        "contactName": row["contact_name"],
        "contactPhone": phone if contact_visible else mask_contact(phone),
        "contactVisible": contact_visible,
        "remark": row["remark"],
        "planSummary": row["plan_summary"],
        "guideReply": row["guide_reply"],
        "allocationMode": row.get("allocation_mode") or "direct",
        "orderId": row.get("order_id"),
        "guideIncome": money(row.get("guide_income")),
        "platformFee": money(row.get("platform_fee")),
        "settlementStatus": row.get("settlement_status") or "unsettled",
        "dispatchExpiresAt": format_datetime(row.get("dispatch_expires_at")),
        "createdAt": format_datetime(row["created_at"]),
    }


_BOOKING_SELECT = """
    SELECT
        b.*,
        t.id AS dispatch_task_id,
        t.expires_at AS dispatch_expires_at
    FROM guide_dispatch_tasks t
    JOIN guide_bookings b ON b.id = t.booking_id
    WHERE t.guide_id = %s
      AND t.status_code IN ('pending', 'accepted')
"""


@router.post("/login")
def login(
    body: LoginBody,
    user_agent: Annotated[str | None, Header(alias="User-Agent")] = None,
) -> dict[str, Any]:
    """导游使用个人工号和密码登录，成功后签发可撤销的服务端会话。"""
    guide_no = body.guideNo.strip()
    login_failed = False
    with db_cursor() as (_, cursor):
        cursor.execute(
            "SELECT * FROM guides WHERE guide_no = %s FOR UPDATE",
            (guide_no,),
        )
        row = cursor.fetchone()
        if row is None or row["status_code"] == "inactive":
            raise unauthorized("工号或密码错误")
        now = local_now()
        if row["locked_until"] is not None and row["locked_until"] > now:
            raise unauthorized("登录失败次数过多，请稍后再试")
        stored = row.get("password_hash")
        password_ok = verify_password(body.password, stored)
        if not stored and body.password == GUIDE_DEMO_PASSWORD:
            password_ok = True
            cursor.execute(
                "UPDATE guides SET password_hash = %s WHERE id = %s",
                (hash_password(body.password), row["id"]),
            )
        if not password_ok:
            attempts = int(row["failed_login_attempts"] or 0) + 1
            locked_until = (
                now + timedelta(minutes=LOCK_MINUTES)
                if attempts >= MAX_LOGIN_ATTEMPTS
                else None
            )
            cursor.execute(
                """
                UPDATE guides
                SET failed_login_attempts = %s,
                    locked_until = %s,
                    updated_at = %s
                WHERE id = %s
                """,
                (attempts, locked_until, now, row["id"]),
            )
            login_failed = True
        else:
            cursor.execute(
                """
                UPDATE guides
                SET failed_login_attempts = 0,
                    locked_until = NULL,
                    last_login_at = %s,
                    updated_at = %s
                WHERE id = %s
                """,
                (now, now, row["id"]),
            )
    if login_failed:
        audit_login(
            subject_type="guide",
            identifier=guide_no,
            success=False,
            reason="工号或密码错误",
            user_agent=user_agent,
        )
        raise unauthorized("工号或密码错误")
    token, expires_at = issue_auth_session(
        subject_type="guide",
        subject_id=int(row["id"]),
        ttl_hours=GUIDE_SESSION_HOURS,
        user_agent=user_agent,
    )
    audit_login(
        subject_type="guide",
        identifier=guide_no,
        success=True,
        user_agent=user_agent,
    )
    return {
        "ok": True,
        "token": token,
        "expiresAt": expires_at.strftime("%Y-%m-%d %H:%M:%S"),
        "guide": _guide_payload(row),
    }


@router.post("/logout")
def logout(authorization: Annotated[str | None, Header()] = None) -> dict[str, bool]:
    token = bearer_token(authorization)
    if token:
        revoke_auth_session(token)
    return {"ok": True}


@router.post("/change-password")
def change_password(
    body: ChangePasswordBody,
    guide_id: Annotated[int, Depends(current_guide)],
) -> dict[str, bool]:
    if len(body.newPassword) < 8:
        raise bad_request("新密码至少 8 位")
    row = fetch_one(
        "SELECT password_hash FROM guides WHERE id = %s",
        (guide_id,),
    )
    if row is None:
        raise unauthorized("导游账号不存在")
    if not verify_password(body.oldPassword, row["password_hash"]):
        raise bad_request("原密码错误")
    with db_cursor() as (_, cursor):
        cursor.execute(
            "UPDATE guides SET password_hash = %s, updated_at = %s WHERE id = %s",
            (hash_password(body.newPassword), local_now(), guide_id),
        )
    revoke_subject_sessions("guide", guide_id)
    return {"ok": True}


@router.get("/me")
def me(guide_id: Annotated[int, Depends(current_guide)]) -> dict[str, Any]:
    row = fetch_one("SELECT * FROM guides WHERE id = %s", (guide_id,))
    if row is None:
        raise not_found("导游不存在")
    return _guide_payload(row)


@router.get("/bookings")
def list_bookings(
    guide_id: Annotated[int, Depends(current_guide)],
    statusCode: Annotated[str | None, Query(alias="statusCode", description="状态筛选")] = None,
) -> dict[str, Any]:
    """分派给当前导游的预约单，按创建时间倒序。"""
    expire_dispatch_tasks()
    sql = _BOOKING_SELECT
    params: list[Any] = [guide_id]
    if statusCode:
        sql += " AND b.status_code = %s"
        params.append(statusCode)
    sql += " ORDER BY b.created_at DESC, b.id DESC LIMIT 200"
    from ..database import fetch_all
    rows = fetch_all(sql, tuple(params))
    return {"list": [_booking_payload(r) for r in rows], "total": len(rows)}


@router.get("/stats")
def stats(guide_id: Annotated[int, Depends(current_guide)]) -> dict[str, Any]:
    """当前导游的接单工作台统计。"""
    from ..database import fetch_all
    expire_dispatch_tasks()
    rows = fetch_all(
        """SELECT
               b.status_code,
               COUNT(*) AS c,
               COALESCE(SUM(b.guide_income), 0) AS amt
           FROM guide_dispatch_tasks t
           JOIN guide_bookings b ON b.id = t.booking_id
           WHERE t.guide_id = %s
             AND t.status_code IN ('pending', 'accepted')
           GROUP BY b.status_code""",
        (guide_id,),
    )
    data = {r["status_code"]: {"count": int(r["c"]), "amount": money(r["amt"])} for r in rows}
    def g(code: str) -> dict[str, Any]:
        return data.get(code, {"count": 0, "amount": 0.0})
    return {
        "pending": g("pending"), "confirmed": g("confirmed"),
        "inService": g("in_service"),
        "completed": g("completed"), "cancelled": g("cancelled"),
        "income": money(
            sum(
                float(v["amount"] or 0)
                for status_code, v in data.items()
                if status_code in ("confirmed", "in_service", "completed")
            )
        ),
    }


@router.post("/bookings/{bookingId}/accept")
def accept_booking(
    body: ActionBody,
    booking_id: Annotated[int, Path(alias="bookingId", description="预约单 ID")],
    guide_id: Annotated[int, Depends(current_guide)],
) -> dict[str, Any]:
    with db_cursor() as (_, cursor):
        accept_dispatch(
            cursor,
            booking_id=booking_id,
            guide_id=guide_id,
            reply=body.reply,
            now=local_now(),
        )
    row = fetch_one(_BOOKING_SELECT + " AND b.id = %s", (guide_id, booking_id))
    if row is None:
        raise conflict("接单成功但读取预约失败")
    return _booking_payload(row)


@router.post("/bookings/{bookingId}/decline")
def decline_booking(
    body: ActionBody,
    booking_id: Annotated[int, Path(alias="bookingId", description="预约单 ID")],
    guide_id: Annotated[int, Depends(current_guide)],
) -> dict[str, Any]:
    with db_cursor() as (_, cursor):
        result = decline_dispatch(
            cursor,
            booking_id=booking_id,
            guide_id=guide_id,
            reason=body.reply or "导游婉拒：时间冲突",
            now=local_now(),
        )
    return result


@router.post("/bookings/{bookingId}/start")
def start_booking(
    body: ActionBody,
    booking_id: Annotated[int, Path(alias="bookingId", description="预约单 ID")],
    guide_id: Annotated[int, Depends(current_guide)],
) -> dict[str, Any]:
    with db_cursor() as (_, cursor):
        start_service(
            cursor,
            booking_id=booking_id,
            guide_id=guide_id,
            now=local_now(),
        )
    row = fetch_one(_BOOKING_SELECT + " AND b.id = %s", (guide_id, booking_id))
    if row is None:
        raise conflict("服务开始后读取预约失败")
    return _booking_payload(row)


@router.post("/bookings/{bookingId}/complete")
def complete_booking(
    body: ActionBody,
    booking_id: Annotated[int, Path(alias="bookingId", description="预约单 ID")],
    guide_id: Annotated[int, Depends(current_guide)],
) -> dict[str, Any]:
    with db_cursor() as (_, cursor):
        complete_service(
            cursor,
            booking_id=booking_id,
            guide_id=guide_id,
            remark=body.reply or "服务已完成，感谢同行！",
            now=local_now(),
        )
    row = fetch_one(_BOOKING_SELECT + " AND b.id = %s", (guide_id, booking_id))
    if row is None:
        raise conflict("服务完成后读取预约失败")
    return _booking_payload(row)
