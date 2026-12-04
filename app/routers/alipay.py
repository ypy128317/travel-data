"""支付宝沙箱支付接口。

- POST /api/v1/alipay/pay         发起支付，返回收银台跳转 URL
- POST /api/v1/alipay/notify      异步通知（支付宝服务器调用），验签后入账
- GET  /api/v1/alipay/return      同步跳转返回页（浏览器跳转）
- GET  /api/v1/alipay/config      前端查询沙箱是否可用
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Annotated, Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .. import alipay_service
from ..config import (
    ALIPAY_APPID,
    ALIPAY_ENABLED,
    ALIPAY_NOTIFY_URL,
    ALIPAY_PRIVATE_KEY,
    ALIPAY_PUBLIC_KEY,
    ALIPAY_RETURN_URL,
)
from ..database import db_cursor, fetch_one
from ..dependencies import get_login_user_id
from ..errors import bad_request, conflict, not_found, unauthorized
from ..utils import format_datetime, local_now, parse_datetime
from .orders import (
    _complete_successful_payment,
    _cursor_fetchone_dict,
    _decimal,
)

router = APIRouter(prefix="/api/v1/alipay", tags=["alipay"])


def _alipay_ready() -> bool:
    return bool(ALIPAY_ENABLED and ALIPAY_APPID and ALIPAY_PRIVATE_KEY and ALIPAY_PUBLIC_KEY)


class AlipayPayRequest(BaseModel):
    paymentMethodCode: str = Field(default="alipay", description="固定 alipay")
    subject: str | None = Field(default=None, description="订单标题，可选")


@router.get("/config")
def alipay_config() -> dict[str, Any]:
    """让前端判断走真实沙箱还是 mock。不暴露任何密钥。"""
    return {
        "enabled": _alipay_ready(),
        "appId": ALIPAY_APPID[:6] + "***" if ALIPAY_APPID else "",
        "gatewayMode": "sandbox",
        "tip": "支付宝沙箱支付" if _alipay_ready() else "沙箱未配置，使用演示支付",
    }


@router.post("/orders/{orderId}/pay")
def create_alipay_payment(
    body: AlipayPayRequest,
    order_id: Annotated[int, Path(alias="orderId")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
) -> dict[str, Any]:
    """为已存在的待支付订单生成支付宝沙箱收银台链接。

    复用现有 payments 记录（与 mock 支付同一张表），支付成功后回调走同一入账逻辑。
    """
    if not _alipay_ready():
        raise conflict("支付宝沙箱未配置，请使用演示支付")

    order = fetch_one("SELECT * FROM orders WHERE id = %s", (order_id,))
    if order is None or int(order["user_id"]) != current_user_id:
        raise not_found("订单不存在")
    if order["status_code"] != "pending_payment":
        raise conflict("当前订单状态不允许发起支付")

    payment = fetch_one(
        """
        SELECT * FROM payments
        WHERE order_id = %s AND user_id = %s AND status_code = 'pending'
        ORDER BY id DESC LIMIT 1
        """,
        (order_id, current_user_id),
    )
    if payment is None:
        raise not_found("没有待支付的支付单，请先创建订单")

    notify_url = ALIPAY_NOTIFY_URL
    return_url = ALIPAY_RETURN_URL
    if not notify_url or not return_url:
        raise conflict("支付宝回调地址未配置（ALIPAY_NOTIFY_URL / ALIPAY_RETURN_URL）")

    subject = body.subject or f"云游旅行订单 #{order_id}"
    pay_url = alipay_service.build_page_pay_url(
        payment_no=payment["payment_no"],
        amount=str(_decimal(payment["amount"])),
        subject=subject,
        notify_url=notify_url,
        return_url=return_url,
    )
    return {
        "payUrl": pay_url,
        "paymentNo": payment["payment_no"],
        "orderId": order_id,
        "amount": float(_decimal(payment["amount"])),
        "mode": "alipay_sandbox",
    }


def _verify_notify(form: dict[str, str]) -> dict[str, str]:
    """验证支付宝异步通知签名，返回清洗后的参数字典。"""
    sign = form.get("sign", "")
    if not sign:
        raise unauthorized("支付通知缺少签名")
    # 验签参数：去掉 sign / sign_type，且支付宝通知里 charset 值可能带引号
    sign_params = {
        k: v
        for k, v in form.items()
        if k not in {"sign", "sign_type"}
    }
    if not alipay_service.verify(sign_params, sign):
        raise unauthorized("支付通知验签失败")
    return form


@router.post("/notify")
async def alipay_notify(request: Request) -> str:
    """支付宝异步通知：验签成功后复用现有入账逻辑，幂等返回 success。"""
    raw = (await request.body()).decode("utf-8", errors="replace")
    # 支付宝以 form-urlencoded 提交；同时兼容带引号的 charset
    form = {
        k: v[0]
        for k, v in parse_qs(raw, keep_blank_values=True).items()
    }
    form = _verify_notify(form)

    trade_status = form.get("trade_status", "")
    if trade_status not in {"TRADE_SUCCESS", "TRADE_FINISHED"}:
        # 未支付/关闭等状态不入账，直接回 success 避免支付宝重试
        return "success"

    out_trade_no = form.get("out_trade_no", "")
    total_amount = form.get("total_amount", "")
    if not out_trade_no or not total_amount:
        raise bad_request("支付通知缺少 out_trade_no 或 total_amount")

    now = local_now()
    paid_at_raw = form.get("gmt_payment") or form.get("timestamp")
    paid_at = parse_datetime(paid_at_raw, "gmt_payment") if paid_at_raw else now

    with db_cursor() as (_, cursor):
        cursor.execute(
            "SELECT * FROM payments WHERE payment_no = %s FOR UPDATE",
            (out_trade_no,),
        )
        payment = _cursor_fetchone_dict(cursor)
        if payment is None:
            raise not_found("支付单不存在")
        if _decimal(payment["amount"]) != _decimal(total_amount):
            raise conflict("支付金额与支付单不一致")
        if payment["status_code"] == "success":
            return "success"  # 幂等
        if payment["status_code"] in {"failed", "closed"}:
            raise conflict("支付单已是终态")

        # 标记该单为真实沙箱支付：审批退款时据此决定是否调用支付宝退款 API
        cursor.execute(
            """UPDATE payments
               SET payment_channel = 'alipay_sandbox', trade_no = %s, updated_at = %s
               WHERE id = %s""",
            (form.get("trade_no", ""), now, int(payment["id"])),
        )
        _complete_successful_payment(cursor, int(payment["id"]), paid_at, now)

    return "success"


@router.get("/return", response_class=HTMLResponse)
def alipay_return(request: Request) -> str:
    """同步跳转返回页：支付成功后自动带订单号回首页的电子凭证。"""
    params = dict(request.query_params)
    out_trade_no = params.get("out_trade_no", "")
    trade_status = params.get("trade_status", "")
    success = trade_status in {"TRADE_SUCCESS", "TRADE_FINISHED"}

    # 只做展示与跳转，不写库：入账仍以异步通知 notify 为准。
    # 用支付单号反查订单号，前端拿到 ?voucher=<orderId> 直接进凭证页。
    order_id = None
    if success and out_trade_no:
        row = fetch_one(
            "SELECT order_id FROM payments WHERE payment_no = %s LIMIT 1",
            (out_trade_no,),
        )
        if row is not None:
            order_id = int(row["order_id"])

    voucher_url = f"/?voucher={order_id}" if order_id else "/"
    link_text = "查看电子凭证" if order_id else "返回云游旅行"
    # 通知可能比 return 稍晚到账，前端凭证页会延迟复查订单状态
    hint = (
        "支付成功，正在为你打开电子凭证…"
        if order_id
        else ("订单已生效，请返回页面查看行程进度。" if success else "支付结果以异步通知为准，请稍后刷新订单。")
    )
    # 普通字符串拼接，避免 f-string 里 JS 大括号转义问题
    auto_jump = (
        '<script>setTimeout(function(){location.replace("' + voucher_url + '");},1500);</script>'
        if order_id
        else ""
    )
    title = "支付成功" if success else "支付处理中"
    color = "#16a34a" if success else "#d97706"
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · 云游旅行</title>
<style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#f8fafc;
font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;color:#1e293b}}
.card{{background:#fff;border-radius:20px;padding:48px 40px;box-shadow:0 20px 60px -20px rgba(15,23,42,.25);
text-align:center;max-width:460px;width:90%}}
.icon{{width:64px;height:64px;border-radius:50%;display:grid;place-items:center;margin:0 auto 20px;
font-size:32px;background:{color}18;color:{color}}}
h1{{margin:0 0 10px;font-size:22px}}p{{margin:6px 0;color:#64748b;font-size:14px;line-height:1.7}}
a{{display:inline-block;margin-top:24px;padding:12px 28px;background:#4f46e5;color:#fff;
border-radius:10px;text-decoration:none;font-size:14px;font-weight:600}}
code{{background:#f1f5f9;padding:2px 8px;border-radius:6px;font-size:12px}}
</style></head><body><div class="card">
<div class="icon">{'✓' if success else '⏳'}</div>
<h1>{title}</h1>
<p>支付单号：<code>{html.escape(out_trade_no) if out_trade_no else '-'}</code></p>
<p>{hint}</p>
<a href="{voucher_url}">{link_text}</a>
</div></body>{auto_jump}</html>"""
