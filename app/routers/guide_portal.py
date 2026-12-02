"""导游工作台（导游端）：导游登录、接单、拒单、完成服务、收入统计。

与游客端（/api/v1/guide-bookings）和运营后台（/api/admin）三方隔离：
- 游客端：创建预约、查看自己的预约、取消
- 导游端（本模块）：导游用导游工号登录，只处理分派给自己的预约
- 运营后台：全局只读统计

登录为演示级：工号 + 统一演示密码，token 用 HMAC 签名（服务端校验，不可伪造）。
"""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Path, Query
from pydantic import BaseModel, Field

from ..config import GUIDE_DEMO_PASSWORD, GUIDE_TOKEN_SECRET
from ..database import db_cursor, fetch_one
from ..errors import conflict, not_found, unauthorized
from ..guide_dispatch_service import (
    accept_dispatch,
    complete_service,
    decline_dispatch,
    expire_dispatch_tasks,
    mask_contact,
    start_service,
)
from ..utils import fix_mojibake, format_datetime, local_now, money

router = APIRouter(prefix="/api/v1/guide-portal", tags=["guide-portal"])

# 演示级配置（真实项目应接服务端账号体系）
DEMO_PASSWORD = GUIDE_DEMO_PASSWORD
TOKEN_SECRET = GUIDE_TOKEN_SECRET
TOKEN_TTL_SECONDS = 7 * 24 * 3600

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


# ---------- token：guideId + 过期时间 + HMAC 签名 ----------

def _sign(payload: str) -> str:
    return hmac.new(TOKEN_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()


def _make_token(guide_id: int) -> str:
    payload = f"{guide_id}|{int(time.time()) + TOKEN_TTL_SECONDS}"
    return f"{payload}|{_sign(payload)}"


def _parse_token(token: str) -> int | None:
    try:
        parts = token.split("|")
        if len(parts) != 3:
            return None
        payload = f"{parts[0]}|{parts[1]}"
        if not hmac.compare_digest(_sign(payload), parts[2]):
            return None
        if int(parts[1]) < int(time.time()):
            return None
        return int(parts[0])
    except Exception:
        return None


def current_guide(
    authorization: Annotated[str | None, Header(description="Bearer导游token")] = None,
) -> int:
    if not authorization or not authorization.startswith("Bearer "):
        raise unauthorized("导游未登录")
    guide_id = _parse_token(authorization[7:].strip())
    if guide_id is None:
        raise unauthorized("登录已失效，请重新登录")
    return guide_id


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
def login(body: LoginBody) -> dict[str, Any]:
    """导游用导游工号登录（演示密码统一）。"""
    row = fetch_one(
        "SELECT * FROM guides WHERE guide_no = %s AND status_code = 'active'",
        (body.guideNo.strip(),),
    )
    if row is None or body.password != DEMO_PASSWORD:
        raise unauthorized("工号或密码错误")
    return {
        "ok": True,
        "token": _make_token(int(row["id"])),
        "guide": _guide_payload(row),
    }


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
