"""支付宝沙箱支付：RSA2 签名/验签与电脑网站支付参数组装。

不依赖官方 SDK，直接用 cryptography 实现，兼容 Python 3.13。
签名规则（支付宝开放平台标准）：
  1. 除去 sign，按参数名 ASCII 字典序排序
  2. 拼成 key1=value1&key2=value2...
  3. 用应用私钥做 SHA256withRSA 签名，base64 编码
验签规则：用支付宝公钥对通知参数做同样的拼接后验签。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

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
