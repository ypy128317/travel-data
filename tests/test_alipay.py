"""支付宝 RSA2 签名/验签单元测试：现场生成密钥对，不依赖真实沙箱密钥。"""

import base64

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.alipay_service import build_page_pay_url, sign, verify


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
