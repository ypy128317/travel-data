"""C 端营销闭环：领券中心、领券、我的券包、活动列表。

只使用已有表 coupon_templates / user_coupons / promotions / promotion_bindings，
不新建表；领券做总量与每人限领双重校验，事务内插入，避免超发。
"""
from __future__ import annotations

import secrets
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from ..database import db_cursor, fetch_all
from ..dependencies import get_login_user_id
from ..errors import bad_request, not_found
from ..utils import local_now

router = APIRouter(prefix="/api/v1", tags=["coupons"])


@router.get("/coupon-center/templates")
def coupon_templates(current_user_id: Annotated[int, Depends(get_login_user_id)]):
    """领券中心：展示当前有效、未过期的券模板，并带出已领取数量与是否可领。"""
    now = local_now()
    rows = fetch_all(
        """
        SELECT
            t.id AS templateId,
            t.template_code AS templateCode,
            t.template_name AS templateName,
            t.coupon_type_code AS couponTypeCode,
            t.applicable_product_type AS applicableProductType,
            t.currency_code AS currencyCode,
            t.min_spend_amount AS minSpendAmount,
            t.discount_amount AS discountAmount,
            t.max_discount_amount AS maxDiscountAmount,
            t.valid_from AS validFrom,
            t.valid_until AS validUntil,
            t.total_quantity AS totalQuantity,
            t.per_user_limit AS perUserLimit,
            COUNT(uc.id) AS claimedCount
        FROM coupon_templates t
        LEFT JOIN user_coupons uc ON uc.template_id = t.id
        WHERE t.status_code = 'active'
          AND t.valid_from <= %s AND t.valid_until >= %s
        GROUP BY t.id
        ORDER BY t.discount_amount DESC, t.id ASC
        """,
        (now, now),
    )
    list_data = []
    for r in rows:
        claimed = int(r["claimedCount"] or 0)
        mine = fetch_all(
            "SELECT COUNT(*) AS c FROM user_coupons WHERE template_id=%s AND user_id=%s",
            (r["templateId"], current_user_id),
        )[0]["c"]
        mine = int(mine or 0)
        sold_out = r["totalQuantity"] > 0 and claimed >= int(r["totalQuantity"])
        limit_reached = int(r["perUserLimit"] or 1) > 0 and mine >= int(r["perUserLimit"])
        list_data.append({
            **r,
            "claimedCount": claimed,
            "myClaimedCount": mine,
            "claimable": not (sold_out or limit_reached),
            "reason": "已领完" if sold_out else ("已达每人限领" if limit_reached else ""),
        })
    return {"ok": True, "list": list_data}


@router.post("/coupon-center/claim")
def claim_coupon(
    templateId: int,
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    """领券：校验模板有效性、总量、每人限领，在事务内写入 user_coupons。"""
    now = local_now()
    with db_cursor() as (_, cursor):
        cursor.execute(
            """
            SELECT * FROM coupon_templates
            WHERE id=%s AND status_code='active' AND valid_from<=%s AND valid_until>=%s
            FOR UPDATE
            """,
            (templateId, now, now),
        )
        tpl = cursor.fetchone()
        if tpl is None:
            raise not_found("优惠券不存在或已过领取期")

        cursor.execute(
            "SELECT COUNT(*) AS c FROM user_coupons WHERE template_id=%s",
            (templateId,),
        )
        claimed = int(cursor.fetchone()["c"] or 0)
        total = int(tpl["total_quantity"] or 0)
        if total > 0 and claimed >= total:
            raise bad_request("优惠券已领完")

        cursor.execute(
            "SELECT COUNT(*) AS c FROM user_coupons WHERE template_id=%s AND user_id=%s",
            (templateId, current_user_id),
        )
        mine = int(cursor.fetchone()["c"] or 0)
        limit = int(tpl["per_user_limit"] or 1)
        if limit > 0 and mine >= limit:
            raise bad_request("已达到该券的每人限领数量")

        coupon_code = "UCN" + secrets.token_hex(6).upper()
        cursor.execute(
            """
            INSERT INTO user_coupons (
                template_id, user_id, coupon_code, currency_code,
                min_spend_amount, discount_amount, max_discount_amount,
                valid_from, valid_until, status_code, used_at, created_at, updated_at
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'available',NULL,%s,%s)
            """,
            (
                templateId,
                current_user_id,
                coupon_code,
                tpl["currency_code"],
                tpl["min_spend_amount"],
                tpl["discount_amount"],
                tpl["max_discount_amount"],
                tpl["valid_from"],
                tpl["valid_until"],
                now,
                now,
            ),
        )
        coupon_id = int(cursor.lastrowid)

    return {
        "ok": True,
        "couponId": coupon_id,
        "couponCode": coupon_code,
        "message": "领取成功，已放入我的券包",
    }


@router.get("/me/coupons")
def my_coupons(
    statusCode: str | None = Query(default=None, description="按状态筛选：available/used/expired"),
    current_user_id: Annotated[int, Depends(get_login_user_id)] = None,
):
    """我的券包：领取的券统一从 user_coupons 读，包含模板名与折扣信息。"""
    now = local_now()
    sql = """
        SELECT
            uc.id AS couponId,
            uc.coupon_code AS couponCode,
            uc.template_id AS templateId,
            t.template_name AS templateName,
            t.coupon_type_code AS couponTypeCode,
            t.applicable_product_type AS applicableProductType,
            uc.min_spend_amount AS minSpendAmount,
            uc.discount_amount AS discountAmount,
            uc.max_discount_amount AS maxDiscountAmount,
            uc.currency_code AS currencyCode,
            uc.valid_from AS validFrom,
            uc.valid_until AS validUntil,
            uc.status_code AS statusCode,
            uc.used_at AS usedAt
        FROM user_coupons uc
        LEFT JOIN coupon_templates t ON t.id = uc.template_id
        WHERE uc.user_id = %s
    """
    params: list[Any] = [current_user_id]
    if statusCode:
        sql += " AND uc.status_code = %s"
        params.append(statusCode)
    sql += " ORDER BY (uc.status_code='available') DESC, uc.valid_until ASC, uc.id DESC"
    rows = fetch_all(sql, tuple(params))
    # 过期的可用券在展示上标记为 expired（与下单校验行为一致）
    list_data = []
    for r in rows:
        item = dict(r)
        if item["statusCode"] == "available" and item["validUntil"] and item["validUntil"] < now:
            item["statusCode"] = "expired"
        list_data.append(item)
    return {"ok": True, "list": list_data}


@router.get("/promotions")
def promotions(current_user_id: Annotated[int, Depends(get_login_user_id)] = None):
    """活动列表：当前有效且在时间窗内的促销活动，带适用商品绑定。"""
    now = local_now()
    rows = fetch_all(
        """
        SELECT
            p.id AS promotionId,
            p.promotion_code AS promotionCode,
            p.promotion_name AS promotionName,
            p.promotion_type_code AS promotionTypeCode,
            p.currency_code AS currencyCode,
            p.start_time AS startTime,
            p.end_time AS endTime,
            p.config_payload AS configPayload
        FROM promotions p
        WHERE p.status_code = 'active'
          AND p.start_time <= %s AND p.end_time >= %s
        ORDER BY p.end_time ASC, p.id ASC
        """,
        (now, now),
    )
    list_data = []
    for r in rows:
        bindings = fetch_all(
            """
            SELECT product_type_code AS productTypeCode, target_id AS targetId
            FROM promotion_bindings
            WHERE promotion_id=%s AND status_code='active'
            """,
            (r["promotionId"],),
        )
        list_data.append({**r, "bindings": bindings})
    return {"ok": True, "list": list_data}
