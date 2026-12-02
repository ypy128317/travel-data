"""支付宝沙箱支付：RSA2 签名/验签与电脑网站支付参数组装。

不依赖官方 SDK，直接用 cryptography 实现，兼容 Python 3.13。
签名规则（支付宝开放平台标准）：
  1. 除去 sign，按参数名 ASCII 字典序排序
  2. 拼成 key1=value1&key2=value2...
  3. 用应用私钥做 SHA256withRSA 签名，base64 编码
验签规则：用支付宝公钥对通知参数做同样的拼接后验签。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from .config import (
    ALIPAY_APPID,
    ALIPAY_GATEWAY,
    ALIPAY_PRIVATE_KEY,
    ALIPAY_PUBLIC_KEY,
)
from .errors import bad_request


def _load_private_key(pem: str) -> rsa.RSAPrivateKey:
    """同时兼容 PKCS#1(RSA PRIVATE KEY) 与 PKCS#8(PRIVATE KEY) 两种格式。"""
    if not pem or "PRIVATE KEY" not in pem:
        raise bad_request("支付宝应用私钥未配置或格式错误")
    try:
        key = serialization.load_pem_private_key(pem.encode(), password=None)
    except Exception as exc:  # noqa: BLE001
        raise bad_request(f"支付宝应用私钥解析失败：{exc}") from exc
    if not isinstance(key, rsa.RSAPrivateKey):
        raise bad_request("支付宝应用私钥必须是 RSA 私钥")
    return key


def _load_public_key(pem: str) -> rsa.RSAPublicKey:
    if not pem or "PUBLIC KEY" not in pem:
        raise bad_request("支付宝公钥未配置或格式错误")
    try:
        key = serialization.load_pem_public_key(pem.encode())
    except Exception as exc:  # noqa: BLE001
        raise bad_request(f"支付宝公钥解析失败：{exc}") from exc
    if not isinstance(key, rsa.RSAPublicKey):
        raise bad_request("支付宝公钥必须是 RSA 公钥")
    return key


def _sorted_string(params: dict[str, Any]) -> str:
    """把参数按 key 排序拼成待签名字符串（空值不参与签名）。"""
    items = []
    for key in sorted(params.keys()):
        value = params[key]
        if value is None or value == "":
            continue
        items.append(f"{key}={value}")
    return "&".join(items)


def sign(params: dict[str, Any], *, private_key: str | None = None) -> str:
    """用应用私钥对参数签名，返回 base64 字符串。"""
    key = _load_private_key(private_key if private_key is not None else ALIPAY_PRIVATE_KEY)
    message = _sorted_string(params).encode("utf-8")
    signature = key.sign(message, padding.PKCS1v15(), hashes.SHA256())
    import base64

    return base64.b64encode(signature).decode()


def verify(params: dict[str, Any], signature: str, *, public_key: str | None = None) -> bool:
    """用支付宝公钥验证异步通知签名。params 需已剔除 sign / sign_type。"""
    import base64

    key = _load_public_key(public_key if public_key is not None else ALIPAY_PUBLIC_KEY)
    message = _sorted_string(params).encode("utf-8")
    try:
        key.verify(
            base64.b64decode(signature),
            message,
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        return True
    except Exception:  # noqa: BLE001
        return False


def verify_raw(message: str, signature: str, *, public_key: str | None = None) -> bool:
    """对同步 API 响应里原始 JSON 片段验签（不能用重序列化后的字符串）。"""
    import base64

    key = _load_public_key(public_key if public_key is not None else ALIPAY_PUBLIC_KEY)
    try:
        key.verify(
            base64.b64decode(signature),
            message.encode("utf-8"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        return True
    except Exception:  # noqa: BLE001
        return False


def _extract_response_object(raw: str, key: str) -> tuple[str, dict[str, Any]]:
    """从同步响应 JSON 中取出某个对象的原始文本和解析结果。

    支付宝同步响应验签要求使用返回的原始字节，重新 json.dumps 会因空格/转义变化导致验签失败。
    """
    marker = f'"{key}":'
    idx = raw.find(marker)
    if idx < 0:
        raise bad_request(f"支付宝响应缺少 {key}")
    start = raw.find("{", idx + len(marker))
    if start < 0:
        raise bad_request(f"支付宝响应 {key} 格式错误")
    depth = 0
    in_string = False
    escaped = False
    end = -1
    for pos in range(start, len(raw)):
        ch = raw[pos]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = pos + 1
                break
    if end < 0:
        raise bad_request(f"支付宝响应 {key} 格式错误")
    raw_object = raw[start:end]
    try:
        return raw_object, json.loads(raw_object)
    except json.JSONDecodeError as exc:
        raise bad_request(f"支付宝响应 {key} 解析失败：{exc}") from exc


def _now_str() -> str:
    """支付宝要求时间格式 yyyy-MM-dd HH:mm:ss，用东八区。"""
    tz = timezone(timedelta(hours=8))
    return datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S")


def build_page_pay_url(
    *,
    payment_no: str,
    amount: str,
    subject: str,
    notify_url: str,
    return_url: str,
    app_id: str | None = None,
    gateway: str | None = None,
    now_str: str | None = None,
    private_key: str | None = None,
) -> str:
    """生成电脑网站支付（alipay.trade.page.pay）收银台跳转 URL。"""
    appid = app_id if app_id is not None else ALIPAY_APPID
    if not appid:
        raise bad_request("支付宝 APPID 未配置")

    biz_content = {
        "out_trade_no": payment_no,
        "total_amount": f"{float(amount):.2f}",
        "subject": subject[:256] or "云游旅行订单",
        "product_code": "FAST_INSTANT_TRADE_PAY",
    }
    import json

    params: dict[str, Any] = {
        "app_id": appid,
        "method": "alipay.trade.page.pay",
        "format": "JSON",
        "charset": "utf-8",
        "sign_type": "RSA2",
        "timestamp": now_str or _now_str(),
        "version": "1.0",
        "notify_url": notify_url,
        "return_url": return_url,
        "biz_content": json.dumps(biz_content, ensure_ascii=False, separators=(",", ":")),
    }
    params["sign"] = sign(params, private_key=private_key)
    # URL 编码每个参数值
    query = "&".join(
        f"{quote(str(k), safe='')}={quote(str(v), safe='')}"
        for k, v in params.items()
    )
    base = gateway if gateway is not None else ALIPAY_GATEWAY
    return f"{base}?{query}"


def trade_refund(
    *,
    payment_no: str,
    refund_no: str,
    amount: str,
    reason: str = "用户申请退款",
    app_id: str | None = None,
    gateway: str | None = None,
    now_str: str | None = None,
    private_key: str | None = None,
    public_key: str | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """调用 alipay.trade.refund 申请真实沙箱退款，返回支付宝退款结果。

    - out_trade_no 用支付单号 payment_no（与发起支付时的 out_trade_no 一致）
    - out_request_no 用本地退款单号 refund_no，保证重复审批时支付宝侧幂等
    - 业务错误响应（code != 10000）不验签，直接返回支付宝错误信息
    - 成功响应用原始 JSON 片段严格验签，避免伪造成功回执
    """
    appid = app_id if app_id is not None else ALIPAY_APPID
    if not appid:
        raise bad_request("支付宝 APPID 未配置")

    biz_content = {
        "out_trade_no": payment_no,
        "out_request_no": refund_no,
        "refund_amount": f"{float(amount):.2f}",
        "refund_reason": reason[:256] or "用户申请退款",
    }
    params: dict[str, Any] = {
        "app_id": appid,
        "method": "alipay.trade.refund",
        "format": "JSON",
        "charset": "utf-8",
        "sign_type": "RSA2",
        "timestamp": now_str or _now_str(),
        "version": "1.0",
        "biz_content": json.dumps(biz_content, ensure_ascii=False, separators=(",", ":")),
    }
    params["sign"] = sign(params, private_key=private_key)

    base = gateway if gateway is not None else ALIPAY_GATEWAY
    try:
        response = httpx.post(base, data=params, timeout=timeout)
    except httpx.HTTPError as exc:
        raise bad_request(f"支付宝退款请求失败：{exc}") from exc

    raw = response.text.strip()
    raw_object, result = _extract_response_object(raw, "alipay_trade_refund_response")
    response_sign = ""
    try:
        response_sign = json.loads(raw).get("sign", "")
    except json.JSONDecodeError:
        response_sign = ""
    # 业务错误响应（如 ACQ.TRADE_NOT_EXIST）支付宝沙箱的 sign 不稳定，且不涉及资金，
    # 直接按业务错误返回即可。只有成功响应才需要严格验签，防止伪造退款成功回执。
    if result.get("code") != "10000":
        sub_code = result.get("sub_code") or ""
        sub_msg = result.get("sub_msg") or result.get("msg") or "退款失败"
        raise bad_request(f"支付宝退款失败：{sub_code} {sub_msg}".strip())

    if not response_sign or not verify_raw(
        raw_object, response_sign, public_key=public_key
    ):
        raise bad_request("支付宝退款响应验签失败，已拒绝该退款回执")

    return {
        "tradeNo": result.get("trade_no") or "",
        "outTradeNo": result.get("out_trade_no") or payment_no,
        "refundFee": float(result.get("refund_fee") or result.get("refund_amount") or amount),
        "raw": result,
    }
