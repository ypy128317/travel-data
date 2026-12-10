from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field

from ..database import db_cursor, fetch_all, fetch_one
from ..dependencies import get_login_user_id
from ..errors import bad_request, conflict, not_found
from ..utils import count_total, format_datetime, local_now, make_no, money, parse_datetime, offset_limit

router = APIRouter(prefix="/api/v1", tags=["refunds"])

REFUND_REQUEST_STATUS_ENUM_DESC = "取值：pending=待处理，approved=审核通过，rejected=审核驳回，success=退款完成。"


class RefundRequestCreate(BaseModel):
    requestedAmount: float = Field(description="本次申请退款金额，单位元；必须大于 0 且不能超过订单明细剩余可退金额。")
    reason: str = Field(description="退款原因，用于前台提交说明；当前演示接口只做接收，不落单独原因字段。")


def _ensure_order_owned(order_id: int, current_user_id: int) -> dict[str, Any]:
    order = fetch_one(
        """
        SELECT *
        FROM orders
        WHERE id = %s AND user_id = %s
        """,
        (order_id, current_user_id),
    )
    if order is None:
        raise not_found("订单不存在")
    return order


def _ensure_order_item_owned(order_id: int, item_id: int, current_user_id: int) -> dict[str, Any]:
    row = fetch_one(
        """
        SELECT *
        FROM order_items
        WHERE id = %s AND order_id = %s AND user_id = %s
        """,
        (item_id, order_id, current_user_id),
    )
    if row is None:
        raise not_found("订单明细不存在")
    return row


@router.post("/orders/{orderId}/items/{itemId}/refund-requests")
def create_refund_request(
    body: RefundRequestCreate,
    order_id: Annotated[int, Path(alias="orderId", description="订单 ID，对应 orders.id；必须属于当前请求头用户。")],
    item_id: Annotated[int, Path(alias="itemId", description="订单明细 ID，对应 order_items.id；必须属于当前订单和当前用户。")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    _ensure_order_owned(order_id, current_user_id)
    item = _ensure_order_item_owned(order_id, item_id, current_user_id)
    if item["status_code"] not in {"paid", "ticketed", "completed"}:
        raise conflict("当前订单明细状态不允许申请退款")
    in_progress = fetch_one(
        """
        SELECT id
        FROM refund_requests
        WHERE order_item_id = %s AND user_id = %s AND status_code IN ('pending', 'approved')
        LIMIT 1
        """,
        (item_id, current_user_id),
    )
    if in_progress is not None:
        raise conflict("该订单明细存在进行中的退款申请")
    successful_refund = fetch_one(
        """
        SELECT COALESCE(SUM(amount), 0) AS total_amount
        FROM refund_records
        WHERE order_item_id = %s AND user_id = %s AND status_code = 'success'
        """,
        (item_id, current_user_id),
    )
    refunded_amount = float(successful_refund["total_amount"]) if successful_refund else 0.0
    remaining_amount = float(item["sale_amount"]) - refunded_amount
    if body.requestedAmount <= 0:
        raise bad_request("requestedAmount 必须大于 0")
    if body.requestedAmount > remaining_amount:
        raise conflict("requestedAmount 超过该明细剩余可退金额")
    now = local_now()
    with db_cursor() as (_, cursor):
        cursor.execute(
            """
            INSERT INTO refund_requests (
                refund_request_no, order_id, order_item_id, user_id, requested_amount,
                approved_amount, status_code, requested_at, processed_at, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, NULL, 'pending', %s, NULL, %s, %s)
            """,
            (make_no("RR"), order_id, item_id, current_user_id, body.requestedAmount, now, now, now),
        )
        refund_request_id = cursor.lastrowid
        # 站内通知：管理员后台退款管理立即出现待审批提醒
        from ..notification_service import notify

        notify(
            cursor,
            recipient_type="admin",
            recipient_id=0,
            type_code="refund_request",
            title="💰 新的退款申请待审批",
            body=f"订单 #{order_id} 申请退款 ¥{float(body.requestedAmount):.2f}，请及时处理",
            target_url="admin:refunds",
            ref_id=int(refund_request_id),
            now=now,
        )
    row = fetch_one(
        """
        SELECT id, refund_request_no, order_id, order_item_id, requested_amount, status_code, requested_at
        FROM refund_requests
        WHERE id = %s
        """,
        (refund_request_id,),
    )
    if row is None:
        raise conflict("退款申请创建失败")
    return {
        "refundRequestId": row["id"],
        "refundRequestNo": row["refund_request_no"],
        "orderId": row["order_id"],
        "orderItemId": row["order_item_id"],
        "requestedAmount": money(row["requested_amount"]),
        "statusCode": row["status_code"],
        "requestedAt": format_datetime(row["requested_at"]),
    }


class RefundAllRequest(BaseModel):
    reason: str = Field(default="", description="整单退款原因。")


@router.post("/orders/{orderId}/refund-all")
def create_refund_all(
    body: RefundAllRequest,
    order_id: Annotated[int, Path(alias="orderId", description="订单 ID；联程/多明细订单一次退全款。")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    """整单退款：一次为该订单所有剩余可退明细创建退款申请。

    联程航班等「一单多明细、一次支付」的订单，逐条明细单独退款会漏退，
    这里在同一事务里遍历全部明细：已全额退过的、已有在途申请的自动跳过，
    其余按各自剩余可退金额发起申请，返回整单合计供前端展示。
    """
    _ensure_order_owned(order_id, current_user_id)
    items = fetch_all(
        """
        SELECT id, product_name, sale_amount, status_code
        FROM order_items
        WHERE order_id = %s AND user_id = %s
          AND status_code IN ('paid', 'ticketed', 'completed')
        ORDER BY id
        """,
        (order_id, current_user_id),
    )
    if not items:
        raise conflict("该订单没有可退明细")

    state_rows = fetch_all(
        """
        SELECT oi.id AS itemId,
               COALESCE(r.refunded, 0) AS refunded,
               COALESCE(p.pending, 0) AS pending
        FROM order_items oi
        LEFT JOIN (
            SELECT order_item_id, SUM(amount) AS refunded
            FROM refund_records WHERE status_code = 'success' GROUP BY order_item_id
        ) r ON r.order_item_id = oi.id
        LEFT JOIN (
            SELECT order_item_id, SUM(requested_amount) AS pending
            FROM refund_requests WHERE status_code IN ('pending', 'approved')
            GROUP BY order_item_id
        ) p ON p.order_item_id = oi.id
        WHERE oi.order_id = %s AND oi.user_id = %s
        """,
        (order_id, current_user_id),
    )
    state = {int(row["itemId"]): row for row in state_rows}

    now = local_now()
    created: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    total_new = 0.0
    total_in_progress = 0.0
    with db_cursor() as (_, cursor):
        for idx, item in enumerate(items, 1):
            item_id = int(item["id"])
            st = state.get(item_id, {})
            refunded = float(st.get("refunded") or 0)
            pending = float(st.get("pending") or 0)
            remaining = round(float(item["sale_amount"]) - refunded, 2)
            base = {
                "orderItemId": item_id,
                "productName": item["product_name"],
                "saleAmount": money(item["sale_amount"]),
            }
            if remaining <= 0:
                skipped.append({**base, "reason": "该明细已全额退款"})
                continue
            if pending > 0:
                total_in_progress += pending
                skipped.append({**base, "reason": "已有进行中的退款申请", "pendingAmount": money(pending)})
                continue
            refund_no = f"{make_no('RR')}{idx}"
            cursor.execute(
                """
                INSERT INTO refund_requests (
                    refund_request_no, order_id, order_item_id, user_id, requested_amount,
                    approved_amount, status_code, requested_at, processed_at, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, NULL, 'pending', %s, NULL, %s, %s)
                """,
                (refund_no, order_id, item_id, current_user_id, remaining, now, now, now),
            )
            total_new += remaining
            created.append({
                **base,
                "refundRequestId": cursor.lastrowid,
                "refundRequestNo": refund_no,
                "requestedAmount": money(remaining),
                "statusCode": "pending",
            })

        if created:
            # 站内通知必须在同一游标/事务内写入；移到 with 外会使用已关闭的 cursor。
            from ..notification_service import notify

            notify(
                cursor,
                recipient_type="admin",
                recipient_id=0,
                type_code="refund_request",
                title="💰 新的整单退款申请待审批",
                body=(
                    f"订单 #{order_id} 整单退款 ¥{float(total_new):.2f}"
                    f"（{len(created)} 项明细），请及时处理"
                ),
                target_url="admin:refunds",
                ref_id=int(order_id),
                now=now,
            )
    return {
        "orderId": order_id,
        "orderItemCount": len(items),
        "orderTotalAmount": money(sum(float(i["sale_amount"]) for i in items)),
        "requestedAmount": money(total_new),
        "inProgressAmount": money(total_in_progress),
        "createdCount": len(created),
        "skippedCount": len(skipped),
        "items": created,
        "skipped": skipped,
    }


@router.get("/ai/auto-refund/candidates")
def ai_auto_refund_candidates(
    current_user_id: Annotated[int, Depends(get_login_user_id)],
) -> dict[str, Any]:
    """AI 一键退预览：列出当前用户可自动退款的订单（纯查询，无任何副作用）。

    确认页先展示这些订单，默认选最近一笔作为 AI 推荐，用户看清商品/金额/时间
    后再确认，避免「盲退最近一笔不知道退的是哪单」。
    """
    rows = fetch_all(
        """
        SELECT o.id, o.order_no, o.payable_amount, o.paid_at, o.created_at,
               o.order_type_code,
               COUNT(*) AS item_count,
               GROUP_CONCAT(oi.product_name SEPARATOR '、') AS product_names,
               SUM(
                   oi.sale_amount - COALESCE((
                       SELECT SUM(rr.amount) FROM refund_records rr
                       WHERE rr.order_item_id = oi.id AND rr.status_code = 'success'
                   ), 0)
               ) AS refundable_amount
        FROM orders o
        JOIN order_items oi ON oi.order_id = o.id AND oi.user_id = o.user_id
        WHERE o.user_id = %s AND o.status_code = 'paid'
          AND oi.status_code IN ('paid', 'ticketed', 'completed')
          AND oi.sale_amount > COALESCE((
              SELECT SUM(rr.amount) FROM refund_records rr
              WHERE rr.order_item_id = oi.id AND rr.status_code = 'success'
          ), 0)
          AND NOT EXISTS (
              SELECT 1 FROM refund_requests rq
              WHERE rq.order_item_id = oi.id AND rq.status_code IN ('pending', 'approved')
          )
        GROUP BY o.id, o.order_no, o.payable_amount, o.paid_at, o.created_at, o.order_type_code
        ORDER BY o.id DESC
        LIMIT 8
        """,
        (current_user_id,),
    )
    candidates: list[dict[str, Any]] = []
    for r in rows or []:
        when = r.get("paid_at") or r.get("created_at")
        candidates.append({
            "orderId": int(r["id"]),
            "orderNo": r.get("order_no") or "",
            "payableAmount": money(r.get("payable_amount") or 0),
            "refundableAmount": money(r.get("refundable_amount") or 0),
            "itemCount": int(r.get("item_count") or 0),
            "productNames": r.get("product_names") or "",
            "paidAt": format_datetime(when) if when else "",
            "orderTypeCode": r.get("order_type_code") or "",
        })
    return {
        "ok": True,
        "candidates": candidates,
        "recommendedOrderId": candidates[0]["orderId"] if candidates else 0,
    }


class AutoRefundBody(BaseModel):
    orderId: int | None = Field(default=None, description="指定要退的订单 ID；不传则由 AI 自动选最近一笔可退款订单。")
    reason: str = Field(default="行程取消，AI 一键退款", description="退款原因。")


@router.post("/ai/auto-refund")
def ai_auto_refund(
    body: AutoRefundBody,
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    """AI 一键退：一句话触发，自动完成「选单 → 申请 → 审批 → 打款 → 回补」。

    把原本需要「用户填申请 + 管理员后台点通过」两步收成一次调用：
    - 未指定订单时，AI 自动挑最近一笔「有可退明细且无在途申请」的订单；
    - 复用整单退款规则创建申请，再复用管理员审批逻辑完成真实副作用
      （流水、积分回退、库存回补、用户通知），不另写一套退款规则；
    - 沙箱支付单仍走支付宝真实退款接口，演示支付单走本地演示通道。
    """
    order_id = body.orderId
    if order_id is not None:
        _ensure_order_owned(order_id, current_user_id)
    else:
        candidate = fetch_one(
            """
            SELECT o.id
            FROM orders o
            WHERE o.user_id = %s AND o.status_code = 'paid'
              AND EXISTS (
                  SELECT 1 FROM order_items oi
                  WHERE oi.order_id = o.id AND oi.user_id = %s
                    AND oi.status_code IN ('paid', 'ticketed', 'completed')
                    AND oi.sale_amount > COALESCE((
                        SELECT SUM(rr.amount) FROM refund_records rr
                        WHERE rr.order_item_id = oi.id AND rr.status_code = 'success'
                    ), 0)
                    AND NOT EXISTS (
                        SELECT 1 FROM refund_requests rq
                        WHERE rq.order_item_id = oi.id AND rq.status_code IN ('pending', 'approved')
                    )
              )
            ORDER BY o.id DESC LIMIT 1
            """,
            (current_user_id, current_user_id),
        )
        if candidate is None:
            raise conflict("没有找到可自动退款的订单")
        order_id = int(candidate["id"])

    applied = create_refund_all(
        RefundAllRequest(reason=body.reason), order_id, current_user_id
    )
    created = applied.get("items") or []
    if not created:
        raise conflict("该订单没有可退款的明细，或已有在途退款申请")

    # 局部导入：管理员审批里已封装好流水/积分/库存/通知的全部副作用，直接复用
    from .admin import RefundDecisionBody, approve_refund_request
    from ..dependencies import AdminPrincipal

    # 一键退是用户自助的系统自动审批，不是客服人工操作：
    # 用系统身份（super_admin）绕过客服单笔额度限制，审计日志会记为 system:ai 操作。
    system_principal = AdminPrincipal(
        account_id=0,
        username="system:ai",
        display_name="AI 自动审批",
        role_code="super_admin",
    )
    approved: list[dict[str, Any]] = []
    for item in created:
        approved.append(
            approve_refund_request(
                RefundDecisionBody(note="AI 自动审批 · " + (body.reason or "一键退款")),
                int(item["refundRequestId"]),
                None,  # request：C 端调用无管理端 IP，client_ip 已容错返回空串
                system_principal,
            )
        )

    total = round(sum(float(r["approvedAmount"]) for r in approved), 2)
    return {
        "orderId": order_id,
        "refundCount": len(approved),
        "refundedAmount": money(total),
        "refundNos": [r["refundNo"] for r in approved],
        "orderStatusCode": approved[-1]["orderStatusCode"],
        "refundChannel": approved[-1]["refundChannel"],
        "alipayRefundNo": approved[-1]["alipayRefundNo"],
        "pointsRevoked": sum(int(r.get("pointsRevoked") or 0) for r in approved),
        "inventoryRestored": any(bool(r.get("inventoryRestored")) for r in approved),
        "note": body.reason,
        "aiCoverage": 100,
        "humanActions": 0,
    }


@router.get("/refund-requests")
def list_refund_requests(
    current_user_id: Annotated[int, Depends(get_login_user_id)],
    status_code: Annotated[str | None, Query(alias="statusCode", description=f"退款申请状态筛选，{REFUND_REQUEST_STATUS_ENUM_DESC}")] = None,
    requested_from: Annotated[str | None, Query(alias="requestedFrom", description="退款申请时间下限，格式 YYYY-MM-DD HH:mm:ss 或 YYYY-MM-DDTHH:mm:ss，筛选 requested_at >= requestedFrom。")] = None,
    requested_to: Annotated[str | None, Query(alias="requestedTo", description="退款申请时间上限，格式 YYYY-MM-DD HH:mm:ss 或 YYYY-MM-DDTHH:mm:ss，筛选 requested_at <= requestedTo。")] = None,
    page_no: Annotated[int, Query(alias="pageNo", description="页码，从 1 开始。")] = 1,
    page_size: Annotated[int, Query(alias="pageSize", description="每页数量，默认 20，服务端最大限制 100。")] = 20,
):
    offset, limit = offset_limit(page_no, page_size)
    conditions = ["user_id = %s"]
    params: list[Any] = [current_user_id]
    if status_code:
        conditions.append("status_code = %s")
        params.append(status_code)
    if requested_from:
        conditions.append("requested_at >= %s")
        params.append(parse_datetime(requested_from, "requestedFrom"))
    if requested_to:
        conditions.append("requested_at <= %s")
        params.append(parse_datetime(requested_to, "requestedTo"))
    where_clause = " AND ".join(conditions)
    rows = fetch_all(
        f"""
        SELECT
            id, refund_request_no, order_id, order_item_id, requested_amount,
            approved_amount, status_code, requested_at, processed_at
        FROM refund_requests
        WHERE {where_clause}
        ORDER BY requested_at DESC, id DESC
        LIMIT %s OFFSET %s
        """,
        tuple(params + [limit, offset]),
    )
    total = count_total(
        f"""
        SELECT COUNT(*) AS total
        FROM refund_requests
        WHERE {where_clause}
        """,
        tuple(params),
    )
    return {
        "list": [
            {
                "refundRequestId": row["id"],
                "refundRequestNo": row["refund_request_no"],
                "orderId": row["order_id"],
                "orderItemId": row["order_item_id"],
                "requestedAmount": money(row["requested_amount"]),
                "approvedAmount": money(row["approved_amount"]),
                "statusCode": row["status_code"],
                "requestedAt": format_datetime(row["requested_at"]),
                "processedAt": format_datetime(row["processed_at"]),
            }
            for row in rows
        ],
        "pageNo": page_no,
        "pageSize": page_size,
        "total": total,
    }


@router.get("/refund-requests/{refundRequestId}")
def get_refund_request_detail(
    refund_request_id: Annotated[int, Path(alias="refundRequestId", description="退款申请 ID，对应 refund_requests.id；必须属于当前请求头用户。")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    row = fetch_one(
        """
        SELECT
            rr.id, rr.refund_request_no, rr.order_id, rr.order_item_id, rr.requested_amount,
            rr.approved_amount, rr.status_code, rr.requested_at, rr.processed_at,
            r.id AS refund_id, r.refund_no, r.amount, r.status_code AS refund_status_code, r.processed_at AS refund_processed_at
        FROM refund_requests rr
        LEFT JOIN refund_records r ON r.refund_request_id = rr.id
        WHERE rr.id = %s AND rr.user_id = %s
        """,
        (refund_request_id, current_user_id),
    )
    if row is None:
        raise not_found("退款申请不存在")
    return {
        "refundRequestId": row["id"],
        "refundRequestNo": row["refund_request_no"],
        "orderId": row["order_id"],
        "orderItemId": row["order_item_id"],
        "requestedAmount": money(row["requested_amount"]),
        "approvedAmount": money(row["approved_amount"]),
        "statusCode": row["status_code"],
        "requestedAt": format_datetime(row["requested_at"]),
        "processedAt": format_datetime(row["processed_at"]),
        "refundRecord": {
            "refundId": row["refund_id"],
            "refundNo": row["refund_no"],
            "amount": money(row["amount"]),
            "statusCode": row["refund_status_code"],
            "processedAt": format_datetime(row["refund_processed_at"]),
        }
        if row["refund_id"] is not None
        else None,
    }


@router.get("/orders/{orderId}/refund-records")
def list_order_refund_records(
    order_id: Annotated[int, Path(alias="orderId", description="订单 ID，对应 orders.id；必须属于当前请求头用户。")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
):
    _ensure_order_owned(order_id, current_user_id)
    rows = fetch_all(
        """
        SELECT
            id, refund_no, refund_request_id, order_item_id, amount, status_code, processed_at, created_at
        FROM refund_records
        WHERE order_id = %s AND user_id = %s
        ORDER BY created_at DESC, id DESC
        """,
        (order_id, current_user_id),
    )
    return {
        "list": [
            {
                "refundId": row["id"],
                "refundNo": row["refund_no"],
                "refundRequestId": row["refund_request_id"],
                "orderItemId": row["order_item_id"],
                "amount": money(row["amount"]),
                "statusCode": row["status_code"],
                "processedAt": format_datetime(row["processed_at"]),
            }
            for row in rows
        ]
    }
