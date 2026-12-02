"""支付宝 RSA2 签名/验签单元测试：现场生成密钥对，不依赖真实沙箱密钥。"""

import base64
import json

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.alipay_service import (
    build_page_pay_url,
    _extract_response_object,
    sign,
    trade_refund,
    verify,
    verify_raw,
)


def _key_pair():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    pub_pem = private.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    return priv_pem, pub_pem


def test_sign_and_verify_round_trip():
    priv, pub = _key_pair()
    params = {"app_id": "2021000000000001", "total_amount": "88.00", "method": "alipay.trade.page.pay"}
    signature = sign(params, private_key=priv)
    assert verify(params, signature, public_key=pub) is True


def test_verify_rejects_tampered_params():
    priv, pub = _key_pair()
    params = {"app_id": "2021000000000001", "amount": "10.00"}
    signature = sign(params, private_key=priv)
    tampered = {**params, "amount": "999.00"}
    assert verify(tampered, signature, public_key=pub) is False


def test_signature_is_base64_rsa2():
    priv, _ = _key_pair()
    signature = sign({"a": "1", "b": "2"}, private_key=priv)
    raw = base64.b64decode(signature)
    assert len(raw) == 256  # 2048 位 RSA 签名长度


def test_build_page_pay_url_contains_required_params():
    priv, _ = _key_pair()
    url = build_page_pay_url(
        payment_no="PAYTEST001",
        amount="88.50",
        subject="测试订单",
        notify_url="http://example.com/notify",
        return_url="http://example.com/return",
        app_id="2021000000000001",
        gateway="https://openapi-sandbox.dl.alipaydev.com/gateway.do",
        now_str="2026-12-02 09:00:00",
        private_key=priv,
    )
    for expected in [
        "app_id=2021000000000001",
        "method=alipay.trade.page.pay",
        "sign_type=RSA2",
        "out_trade_no",
        "PAYTEST001",
        "88.50",
        "sign=",
    ]:
        assert expected in url, expected


def _sign_raw_object(raw_object: str, private_pem: str) -> str:
    """模拟支付宝：用支付宝私钥（PEM）对原始响应对象 JSON 文本签名。"""
    key = serialization.load_pem_private_key(private_pem.encode(), password=None)
    sig = key.sign(raw_object.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    return base64.b64encode(sig).decode()


def _fake_refund_response(private, *, code="10000", refund_fee="2296.00", sub_code=None):
    body = {
        "code": code,
        "msg": "Success" if code == "10000" else "Failed",
        "trade_no": "2026120222001404660000000001",
        "out_trade_no": "PAYTEST001",
        "refund_fee": refund_fee,
    }
    if sub_code:
        body["sub_code"] = sub_code
        body["sub_msg"] = "交易不存在"
    raw_object = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    sign_value = _sign_raw_object(raw_object, private)
    return (
        '{"alipay_trade_refund_response":'
        + raw_object
        + ',"sign":"'
        + sign_value
        + '"}'
    )


class _FakeResponse:
    def __init__(self, text):
        self.text = text


def test_extract_response_object_raw_text():
    raw = '{"alipay_trade_refund_response":{"code":"10000","msg":"Success"},"sign":"abc"}'
    raw_object, parsed = _extract_response_object(raw, "alipay_trade_refund_response")
    assert raw_object == '{"code":"10000","msg":"Success"}'
    assert parsed["code"] == "10000"


def test_verify_raw_round_trip_and_tamper():
    priv, pub = _key_pair()
    raw_object = '{"code":"10000","refund_fee":"10.00"}'
    signature = _sign_raw_object(raw_object, priv)
    assert verify_raw(raw_object, signature, public_key=pub) is True
    assert verify_raw('{"code":"10000","refund_fee":"99.00"}', signature, public_key=pub) is False


def test_trade_refund_success(monkeypatch):
    priv, pub = _key_pair()
    _, app_private = None, None
    # 业务侧用应用私钥签名，响应用支付宝私钥（此处用同一对演示）
    captured = {}

    def fake_post(url, data=None, timeout=None):
        captured["url"] = url
        captured["data"] = data
        return _FakeResponse(_fake_refund_response(priv))

    monkeypatch.setattr("app.alipay_service.httpx.post", fake_post)
    result = trade_refund(
        payment_no="PAYTEST001",
        refund_no="RF123",
        amount="2296.00",
        app_id="2021000000000001",
        private_key=priv,
        public_key=pub,
    )
    assert captured["data"]["method"] == "alipay.trade.refund"
    biz = json.loads(captured["data"]["biz_content"])
    assert biz["out_trade_no"] == "PAYTEST001"
    assert biz["out_request_no"] == "RF123"
    assert biz["refund_amount"] == "2296.00"
    assert result["tradeNo"].startswith("2026")
    assert result["refundFee"] == 2296.0


def test_trade_refund_response_sign_failure(monkeypatch):
    priv, pub = _key_pair()
    raw_ok = _fake_refund_response(priv)
    raw_tampered = raw_ok.replace("2296.00", "1.00")  # 破坏签名覆盖的原始内容

    monkeypatch.setattr(
        "app.alipay_service.httpx.post",
        lambda *a, **k: _FakeResponse(raw_tampered),
    )
    from fastapi import HTTPException

    try:
        trade_refund(
            payment_no="PAYTEST001",
            refund_no="RF123",
            amount="2296.00",
            app_id="2021000000000001",
            private_key=priv,
            public_key=pub,
        )
    except HTTPException as exc:
        assert "验签失败" in str(exc.detail)
    else:
        raise AssertionError("验签失败应抛出异常")


def test_trade_refund_business_error(monkeypatch):
    priv, pub = _key_pair()
    raw = _fake_refund_response(priv, code="40004", sub_code="ACQ.TRADE_NOT_EXIST")

    monkeypatch.setattr(
        "app.alipay_service.httpx.post",
        lambda *a, **k: _FakeResponse(raw),
    )
    from fastapi import HTTPException

    try:
        trade_refund(
            payment_no="PAYTEST001",
            refund_no="RF123",
            amount="2296.00",
            app_id="2021000000000001",
            private_key=priv,
            public_key=pub,
        )
    except HTTPException as exc:
        assert "交易不存在" in str(exc.detail)
        assert "验签" not in str(exc.detail)  # 业务错误不应误报成验签失败
    else:
        raise AssertionError("业务错误应抛出异常")


def test_trade_refund_business_error_skips_bad_signature(monkeypatch):
    """沙箱业务错误响应的 sign 不稳定；即便签名无效也应返回业务错误而非验签失败。"""
    priv, pub = _key_pair()
    raw = _fake_refund_response(priv, code="40004", sub_code="ACQ.TRADE_NOT_EXIST")
    raw = raw.replace('"sign":"', '"sign":"INVALID', 1)  # 破坏签名

    monkeypatch.setattr(
        "app.alipay_service.httpx.post",
        lambda *a, **k: _FakeResponse(raw),
    )
    from fastapi import HTTPException

    try:
        trade_refund(
            payment_no="PAYTEST001",
            refund_no="RF123",
            amount="2296.00",
            app_id="2021000000000001",
            private_key=priv,
            public_key=pub,
        )
    except HTTPException as exc:
        assert "交易不存在" in str(exc.detail)
        assert "验签" not in str(exc.detail)
    else:
        raise AssertionError("业务错误应抛出异常")
