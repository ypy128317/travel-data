"""真人导游对接：导游档案查询、AI 匹配、预约下单、预约管理。"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field

from ..guide_dispatch_service import (
    BOOKING_PAYMENT_TTL_MINUTES,
    GUIDE_SERVICE_PRODUCT_TYPE,
    cancel_booking as cancel_booking_service,
    commission_split,
    reserve_guide_locks,
)
from ..database import db_cursor, fetch_all, fetch_one
from ..dependencies import get_login_user_id
from ..errors import bad_request, conflict, forbidden, not_found
from ..utils import fix_mojibake, format_date, format_datetime, local_now, make_no, money, parse_date

router = APIRouter(prefix="/api/v1", tags=["guides"])

LEVEL_LABEL = {"gold": "金牌导游", "senior": "高级导游", "standard": "标准导游"}
BOOKING_STATUS_LABEL = {
    "pending_payment": "待支付",
    "pending": "待导游确认",
    "confirmed": "已确认",
    "in_service": "服务中",
    "completed": "已完成",
    "cancelled": "已取消",
    "refunding": "退款处理中",
}
GUIDE_STATUS_LABEL = {"active": "可预约", "busy": "繁忙", "inactive": "已停用"}


def _loads(value: Any, default: Any) -> Any:
    if value in (None, ""):
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


class BookingCreateRequest(BaseModel):
    guideId: int = Field(description="导游 ID，对应 guides.id")
    allocationMode: str = Field(
        default="direct",
        description="派单方式：direct=指定该导游，platform=平台匹配多名候选导游",
    )
    serviceDate: str = Field(description="服务日期，格式 YYYY-MM-DD")
    days: int = Field(default=1, ge=1, le=15, description="服务天数")
    peopleCount: int = Field(default=1, ge=1, le=30, description="出行人数")
    contactName: str | None = Field(default=None, description="联系人姓名")
    contactPhone: str | None = Field(default=None, description="联系电话")
    remark: str | None = Field(default=None, description="游玩需求备注")
    planSummary: str | None = Field(default=None, description="关联的 AI 行程摘要（联动）")


class BookingCancelRequest(BaseModel):
    reason: str = Field(default="游客主动取消", description="取消原因")


class BookingConfirmRequest(BaseModel):
    reply: str = Field(default="已确认，期待为您服务！", description="导游确认回复")


class BookingCompleteRequest(BaseModel):
    remark: str = Field(default="服务已完成，期待下次同行！", description="服务完成备注")


def _guide_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "guideId": row["id"],
        "guideNo": row["guide_no"],
        "guideName": fix_mojibake(row["guide_name"]),
        "areaId": row["area_id"],
        "cityName": fix_mojibake(row["city_name"]),
        "levelCode": row["level_code"],
        "levelLabel": LEVEL_LABEL.get(row["level_code"], row["level_code"]),
        "rating": float(row["rating"]),
        "reviewCount": int(row["review_count"]),
        "serviceCount": int(row["service_count"]),
        "yearsExperience": int(row["years_experience"]),
        "pricePerDay": money(row["price_per_day"]),
        "languages": fix_mojibake(row["languages"]),
        "specialties": fix_mojibake(row["specialties"]),
        "intro": fix_mojibake(row["intro"]),
        "avatarUrl": row["avatar_url"],
        "tags": _loads(row["tags_payload"], []),
        "statusCode": row["status_code"],
        "statusLabel": GUIDE_STATUS_LABEL.get(row["status_code"], row["status_code"]),
    }


def _booking_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "bookingId": row["id"],
        "bookingNo": row["booking_no"],
        "userId": row["user_id"],
        "guideId": row["guide_id"],
        "guideName": fix_mojibake(row.get("guide_name")) or "平台匹配中",
        "guideLevel": LEVEL_LABEL.get(
            str(row.get("level_code") or ""), row.get("level_code")
        ),
        "guideAvatar": row.get("avatar_url"),
        "areaId": row["area_id"],
        "cityName": fix_mojibake(row["city_name"]),
        "serviceDate": str(row["service_date"]),
        "days": int(row["days"]),
        "peopleCount": int(row["people_count"]),
        "totalAmount": money(row["total_amount"]),
        "statusCode": row["status_code"],
        "statusLabel": BOOKING_STATUS_LABEL.get(row["status_code"], row["status_code"]),
        "contactName": row["contact_name"],
        "contactPhone": row["contact_phone"],
        "remark": row["remark"],
        "planSummary": row["plan_summary"],
        "guideReply": row["guide_reply"],
        "allocationMode": row.get("allocation_mode") or "direct",
        "orderId": row.get("order_id"),
        "orderNo": row.get("order_no"),
        "orderStatusCode": row.get("order_status_code"),
        "paymentStatusCode": row.get("payment_status_code"),
        "payableAmount": money(row.get("payable_amount")),
        "platformFee": money(row.get("platform_fee")),
        "guideIncome": money(row.get("guide_income")),
        "settlementStatus": row.get("settlement_status") or "unsettled",
        "acceptDeadline": format_datetime(row.get("accept_deadline")),
        "acceptedAt": format_datetime(row.get("accepted_at")),
        "serviceStartedAt": format_datetime(row.get("service_started_at")),
        "serviceFinishedAt": format_datetime(row.get("service_finished_at")),
        "canPay": row["status_code"] == "pending_payment",
        "createdAt": format_datetime(row["created_at"]),
    }


_BOOKING_SELECT = """
    SELECT
        b.*,
        g.guide_name,
        g.level_code,
        g.avatar_url,
        o.order_no,
        o.status_code AS order_status_code,
        o.payable_amount,
        (
            SELECT p.status_code
            FROM payments AS p
            WHERE p.order_id = o.id
            ORDER BY p.id DESC
            LIMIT 1
        ) AS payment_status_code
    FROM guide_bookings b
    LEFT JOIN guides g ON g.id = b.guide_id
    LEFT JOIN orders o ON o.id = b.order_id
"""


@router.get("/guides")
def list_guides(
    current_user_id: Annotated[int, Depends(get_login_user_id)],
    area_id: Annotated[int | None, Query(alias="areaId", description="服务城市 area_id")] = None,
    city_name: Annotated[str | None, Query(alias="cityName", description="城市名模糊匹配")] = None,
    level_code: Annotated[str | None, Query(alias="levelCode", description="等级筛选：gold/senior/standard")] = None,
    keyword: Annotated[str | None, Query(description="姓名/擅长领域关键字")] = None,
    status_code: Annotated[str, Query(alias="statusCode", description="状态筛选，默认 active")] = "active",
):
    """导游列表：按城市/等级/关键字筛选。"""
    conditions = ["g.status_code = %s"]
    params: list[Any] = [status_code]
    if area_id:
        conditions.append("g.area_id = %s")
        params.append(area_id)
    if city_name:
        conditions.append("g.city_name LIKE %s")
        params.append(f"%{city_name}%")
    if level_code:
        conditions.append("g.level_code = %s")
        params.append(level_code)
    if keyword:
        conditions.append(
            "(g.guide_name LIKE %s OR g.specialties LIKE %s OR g.intro LIKE %s)"
        )
        params.extend([f"%{keyword}%"] * 3)
    where = " AND ".join(conditions)
    rows = fetch_all(
        f"""
        SELECT g.* FROM guides g
        WHERE {where}
        ORDER BY FIELD(g.level_code,'gold','senior','standard'), g.rating DESC, g.service_count DESC
        LIMIT 60
        """,
        tuple(params),
    )
    return {"list": [_guide_payload(r) for r in rows], "total": len(rows)}


@router.get("/guides/{guideId}")
def get_guide_detail(
    guide_id: Annotated[int, Path(alias="guideId", description="导游 ID")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    row = fetch_one("SELECT * FROM guides WHERE id = %s", (guide_id,))
    if row is None:
        raise not_found("导游不存在")
    return _guide_payload(row)


@router.post("/guides/match")
def match_guides(
    body: dict[str, Any],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    """按城市 + 偏好关键词匹配导游（供 AI 行程一键匹配）。返回带匹配分的列表。"""
    city = str(body.get("city") or "").replace("市", "").replace("省", "")
    pref = str(body.get("preferences") or "")
    area_id = body.get("areaId")
    conditions = ["status_code = 'active'"]
    params: list[Any] = []
    if area_id:
        conditions.append("area_id = %s")
        params.append(area_id)
    elif city:
        conditions.append("city_name LIKE %s")
        params.append(f"%{city}%")
    rows = fetch_all(
        f"SELECT * FROM guides WHERE {' AND '.join(conditions)} "
        "ORDER BY FIELD(level_code,'gold','senior','standard'), rating DESC LIMIT 20",
        tuple(params),
    )
    # 偏好关键词命中加分：让"亲子/美食/摄影/文化"等偏好影响排序
    kw = [w for w in pref.replace("，", ",").replace("、", ",").split(",") if w.strip()]
    scored = []
    for r in rows:
        text = (r["specialties"] or "") + (r["intro"] or "") + (r["tags_payload"] or "")
        hits = sum(1 for w in kw if w.strip() in text)
        level_bonus = {"gold": 2, "senior": 1, "standard": 0}.get(r["level_code"], 0)
        score = round(float(r["rating"]) + hits * 0.6 + level_bonus * 0.3, 2)
        item = _guide_payload(r)
        item["matchScore"] = score
        item["matchReasons"] = ([f"擅长{w.strip()}" for w in kw if w.strip() in text] or ["评分高", "经验足"])[:3]
        scored.append(item)
    scored.sort(key=lambda x: x["matchScore"], reverse=True)
    return {"list": scored[:3], "city": city, "total": len(scored)}


@router.post("/guide-bookings")
def create_booking(
    body: BookingCreateRequest,
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    """创建导游预约并生成待支付订单；支付成功后才进入导游派单。"""
    service_date = parse_date(body.serviceDate, "serviceDate")
    if service_date < local_now().date():
        raise bad_request("服务日期不能早于今天")
    if body.allocationMode not in {"direct", "platform"}:
        raise bad_request("allocationMode 只能是 direct 或 platform")
    guide = fetch_one(
        "SELECT * FROM guides WHERE id = %s AND status_code = 'active'",
        (body.guideId,),
    )
    if guide is None:
        raise not_found("导游不存在或当前不可预约")
    total = (Decimal(str(guide["price_per_day"])) * body.days).quantize(Decimal("0.01"))
    platform_fee, guide_income = commission_split(total)
    now = local_now()
    payment_expires_at = now + timedelta(minutes=BOOKING_PAYMENT_TTL_MINUTES)
    with db_cursor() as (_, cursor):
        booking_no = make_no("GB")
        cursor.execute(
            """
            INSERT INTO guide_bookings (
                booking_no, user_id, guide_id, area_id, city_name, service_date, days,
                people_count, total_amount, status_code, contact_name, contact_phone,
                remark, plan_summary, guide_reply, confirmed_at, cancelled_at,
                order_id, allocation_mode, platform_fee, guide_income,
                settlement_status, dispatch_round, created_at, updated_at
            ) VALUES (
                %s,%s,%s,%s,%s,%s,%s,%s,%s,'pending_payment',%s,%s,%s,%s,
                NULL,NULL,NULL,NULL,%s,%s,%s,'unsettled',0,%s,%s
            )
            """,
            (
                booking_no,
                current_user_id,
                guide["id"],
                guide["area_id"],
                guide["city_name"],
                service_date,
                body.days,
                body.peopleCount,
                total,
                body.contactName,
                body.contactPhone,
                body.remark,
                body.planSummary,
                body.allocationMode,
                platform_fee,
                guide_income,
                now,
                now,
            ),
        )
        booking_id = cursor.lastrowid
        if body.allocationMode == "direct":
            reserve_guide_locks(
                cursor,
                booking_id=int(booking_id),
                guide_id=int(guide["id"]),
                service_date=service_date,
                days=body.days,
                expires_at=payment_expires_at,
                now=now,
            )
        cursor.execute(
            """
            INSERT INTO orders (
                order_no, user_id, order_type_code, status_code, currency_code,
                goods_amount, marketing_discount_amount, coupon_discount_amount,
                point_discount_amount, payable_amount, paid_amount, refunded_amount,
                settlement_amount, source_channel_code, cancel_reason, paid_at,
                finalized_at, created_at, updated_at
            ) VALUES (
                %s, %s, %s, 'pending_payment', 'CNY',
                %s, 0.00, 0.00, 0.00, %s, NULL, NULL, %s, 'web',
                NULL, NULL, NULL, %s, %s
            )
            """,
            (
                make_no("TR"),
                current_user_id,
                GUIDE_SERVICE_PRODUCT_TYPE,
                total,
                total,
                guide_income,
                now,
                now,
            ),
        )
        order_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO order_items (
                order_id, user_id, traveler_id, product_type_code, product_id,
                product_name, sale_amount, refunded_amount, settlement_amount,
                status_code, travel_time, travel_end_time, cancelled_at,
                paid_at, refunded_at, completed_at, created_at, updated_at
            ) VALUES (
                %s, %s, NULL, %s, %s,
                %s, %s, NULL, %s,
                'pending_payment', %s, %s, NULL,
                NULL, NULL, NULL, %s, %s
            )
            """,
            (
                order_id,
                current_user_id,
                GUIDE_SERVICE_PRODUCT_TYPE,
                booking_id,
                f"{fix_mojibake(guide['guide_name'])} {body.days}日导游服务",
                total,
                guide_income,
                datetime.combine(service_date, time.min),
                datetime.combine(service_date, time.min)
                + timedelta(days=body.days),
                now,
                now,
            ),
        )
        cursor.execute(
            "UPDATE guide_bookings SET order_id = %s WHERE id = %s",
            (order_id, booking_id),
        )
        cursor.execute(
            """
            INSERT INTO guide_booking_events (
                booking_id, event_type, guide_id, operator_role, note, created_at
            ) VALUES (%s, 'booking_created', %s, 'customer', %s, %s)
            """,
            (
                booking_id,
                guide["id"],
                f"创建待支付订单 {order_id}，派单方式 {body.allocationMode}",
                now,
            ),
        )
    row = fetch_one(_BOOKING_SELECT + " WHERE b.id = %s", (booking_id,))
    if row is None:
        raise conflict("预约单创建失败")
    return _booking_payload(row)


@router.get("/guide-bookings")
def list_bookings(
    current_user_id: Annotated[int, Depends(get_login_user_id)],
    status_code: Annotated[str | None, Query(alias="statusCode", description="状态筛选")] = None,
):
    """当前用户的导游预约列表。"""
    conditions = ["b.user_id = %s"]
    params: list[Any] = [current_user_id]
    if status_code:
        conditions.append("b.status_code = %s")
        params.append(status_code)
    rows = fetch_all(
        _BOOKING_SELECT
        + f" WHERE {' AND '.join(conditions)} ORDER BY b.service_date DESC, b.id DESC LIMIT 100",
        tuple(params),
    )
    return {"list": [_booking_payload(r) for r in rows], "total": len(rows)}


@router.get("/guide-bookings/{bookingId}")
def get_booking_detail(
    booking_id: Annotated[int, Path(alias="bookingId", description="预约单 ID")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    row = fetch_one(
        _BOOKING_SELECT + " WHERE b.id = %s AND b.user_id = %s",
        (booking_id, current_user_id),
    )
    if row is None:
        raise not_found("预约单不存在")
    return _booking_payload(row)


@router.post("/guide-bookings/{bookingId}/cancel")
def cancel_booking(
    body: BookingCancelRequest,
    booking_id: Annotated[int, Path(alias="bookingId", description="预约单 ID")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    with db_cursor() as (_, cursor):
        result = cancel_booking_service(
            cursor,
            booking_id=booking_id,
            user_id=current_user_id,
            reason=body.reason,
            now=local_now(),
        )
    row = fetch_one(_BOOKING_SELECT + " WHERE b.id = %s", (booking_id,))
    payload = _booking_payload(row)
    payload["refundRequestId"] = result.get("refundRequestId")
    return payload


@router.post("/guide-bookings/{bookingId}/confirm")
def confirm_booking(
    body: BookingConfirmRequest,
    booking_id: Annotated[int, Path(alias="bookingId", description="预约单 ID")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    """游客端不能代替导游执行接单。"""
    raise forbidden("导游接单必须由导游本人登录 /guide 工作台操作")


@router.post("/guide-bookings/{bookingId}/complete")
def complete_booking(
    body: BookingCompleteRequest,
    booking_id: Annotated[int, Path(alias="bookingId", description="预约单 ID")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    """游客不能代替导游提交服务完成。"""
    raise forbidden("服务完成必须由导游工作台操作，游客后续通过评价与售后处理异常")


# ==================== 服务评价：完成服务 → 游客评价 → 更新导游评分 ====================

class ReviewCreateRequest(BaseModel):
    rating: int = Field(ge=1, le=5, description="星级 1-5")
    comment: str = Field(default="", max_length=1000, description="评价内容")
    tags: list[str] | None = Field(default=None, description="评价标签，如 讲解专业/准时")
    imageUrls: list[str] | None = Field(default=None, description="晒图 data URL，最多 3 张")


@router.post("/guide-bookings/{bookingId}/review")
def create_guide_review(
    body: ReviewCreateRequest,
    booking_id: Annotated[int, Path(alias="bookingId", description="预约单 ID")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    """游客对已完成的服务评价，一单一评；评价后重新计算导游评分。"""
    now = local_now()
    comment = (body.comment or "").strip()
    tags_raw = [str(x) for x in (body.tags or [])][:5]
    if any(len(x) > 20 for x in tags_raw):
        raise bad_request("每个评价标签最多 20 个字符")
    tags_json = json.dumps(tags_raw, ensure_ascii=False) if tags_raw else None
    images = [str(x) for x in (body.imageUrls or []) if str(x).startswith("data:image/")][:3]
    if any(len(x) > 400_000 for x in images):
        raise bad_request("单张图片过大，请重新选择")
    images_json = json.dumps(images, ensure_ascii=False) if images else None

    with db_cursor() as (_, cursor):
        cursor.execute(
            "SELECT * FROM guide_bookings WHERE id = %s FOR UPDATE",
            (booking_id,),
        )
        booking = cursor.fetchone()
        if booking is None:
            raise not_found("预约单不存在")
        if int(booking["user_id"]) != int(current_user_id):
            raise forbidden("只能评价自己的预约")
        if booking["status_code"] != "completed":
            raise conflict("服务完成后才能评价")
        guide_id = booking.get("guide_id")
        if not guide_id:
            raise conflict("该预约未分配导游，无法评价")

        cursor.execute(
            "SELECT id FROM guide_reviews WHERE booking_id = %s",
            (booking_id,),
        )
        if cursor.fetchone() is not None:
            raise conflict("该预约已评价，不能重复评价")

        cursor.execute(
            """INSERT INTO guide_reviews
                   (booking_id, guide_id, user_id, order_id, rating, comment, tags, image_urls,
                    status_code, created_at, updated_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'active', %s, %s)""",
            (
                booking_id,
                guide_id,
                current_user_id,
                booking.get("order_id"),
                body.rating,
                comment,
                tags_json,
                images_json,
                now,
                now,
            ),
        )
        review_id = int(cursor.lastrowid)

        # 评分 = 种子基线 + 真实评价加权，避免第一条评价把历史评分清零。
        cursor.execute(
            "SELECT base_rating, base_review_count FROM guides WHERE id = %s",
            (guide_id,),
        )
        base_row = cursor.fetchone()
        base_rating = float(base_row["base_rating"] or 5.00) if base_row else 5.00
        base_count = int(base_row["base_review_count"] or 0) if base_row else 0

        cursor.execute(
            """SELECT COUNT(*) AS cnt, AVG(rating) AS avg_rating
               FROM guide_reviews WHERE guide_id = %s AND status_code = 'active'""",
            (guide_id,),
        )
        stat = cursor.fetchone()
        real_count = int(stat["cnt"] or 0)
        real_avg = float(stat["avg_rating"] or 0)
        total_count = base_count + real_count
        if total_count > 0:
            new_rating = round(
                (base_rating * base_count + real_avg * real_count) / total_count, 2
            )
        else:
            new_rating = base_rating
        new_rating = min(5.00, max(1.00, new_rating))
        cursor.execute(
            "UPDATE guides SET rating = %s, review_count = %s WHERE id = %s",
            (new_rating, total_count, guide_id),
        )

    # 通知导游收到评价
    try:
        from ..notification_service import notify
        with db_cursor() as (_, cursor):
            notify(
                cursor,
                recipient_type="guide",
                recipient_id=int(guide_id),
                type_code="guide_review",
                title="⭐ 收到一条服务评价",
                body=f"游客对预约 #{booking_id} 评价 {body.rating} 星" + (f"：{comment[:60]}" if comment else ""),
                target_url="guide:work",
                ref_id=booking_id,
                now=now,
            )
    except Exception:
        pass  # 通知失败不影响评价本身

    return {
        "reviewId": review_id,
        "bookingId": booking_id,
        "guideId": int(guide_id),
        "rating": body.rating,
        "comment": comment,
        "imageUrls": images,
        "guideRating": new_rating,
        "guideReviewCount": review_count,
    }


@router.get("/guides/{guideId}/reviews")
def list_guide_reviews(
    guide_id: Annotated[int, Path(alias="guideId", description="导游 ID")],
    limit: int = Query(default=20, ge=1, le=100),
):
    """导游评价列表，用于展示评分明细。"""
    rows = fetch_all(
        """SELECT r.rating, r.comment, r.tags, r.image_urls, r.created_at, u.nickname
           FROM guide_reviews r
           LEFT JOIN users u ON u.id = r.user_id
           WHERE r.guide_id = %s AND r.status_code = 'active'
           ORDER BY r.created_at DESC LIMIT %s""",
        (guide_id, limit),
    )
    return {
        "items": [
            {
                "rating": int(r["rating"]),
                "comment": r["comment"],
                "tags": _loads(r["tags"], []),
                "imageUrls": _loads(r.get("image_urls"), []),
                "createdAt": format_datetime(r["created_at"]),
                "nickname": r["nickname"] or "游客",
            }
            for r in rows
        ]
    }


@router.get("/guide-bookings/{bookingId}/review")
def get_my_review(
    booking_id: Annotated[int, Path(alias="bookingId", description="预约单 ID")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    """游客查询自己某笔预约的评价，用于前端回填"已评价"状态。"""
    row = fetch_one(
        """SELECT r.rating, r.comment, r.tags, r.image_urls, r.created_at
           FROM guide_reviews r
           WHERE r.booking_id = %s AND r.user_id = %s AND r.status_code = 'active'""",
        (booking_id, current_user_id),
    )
    if row is None:
        return {"reviewed": False}
    return {
        "reviewed": True,
        "rating": int(row["rating"]),
        "comment": row["comment"],
        "tags": _loads(row["tags"], []),
        "imageUrls": _loads(row.get("image_urls"), []),
        "createdAt": format_datetime(row["created_at"]),
    }
