"""手机号短信验证码登录 / 注册（兼容原有密码登录接口）。

设计原则：
- 不引入新依赖，全部用 Python 标准库（hashlib / secrets / hmac / threading）。
- 验证码 6 位数字，5 分钟有效，60 秒重发间隔，验证一次即失效，错误 5 次作废。
- 演示环境无短信网关：验证码通过 devCode 直接返回并在页面提示（看代码里的 _dispatch_sms，接真实短信只改这一处）。
- 短信登录即注册：未注册手机号验证通过后自动建号并送 100 积分。
- 登录态存 user_sessions 表，token 由 secrets.token_urlsafe 生成，服务端可随时失效；
  库中只保存 SHA-256 哈希，明文 token 仅返回给客户端一次，数据库泄露也无法直接重放。
- X-User-Id 演示头已废弃，所有身份接口统一使用 Authorization: Bearer <token>。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from ..config import (
    ALIYUN_SMS_ACCESS_KEY_ID,
    ALIYUN_SMS_ACCESS_KEY_SECRET,
    ALIYUN_SMS_SIGN_NAME,
    ALIYUN_SMS_TEMPLATE_CODE,
    SMS_DEV_CODE_ENABLED,
)
from ..database import db_cursor, fetch_one
from ..errors import bad_request, conflict, unauthorized
from ..security import hash_password, hash_session_token, verify_password
from ..utils import local_now

router = APIRouter(prefix="/api/auth", tags=["auth"])

SESSION_HOURS = 72
PHONE_RE = re.compile(r"^1\d{10}$")
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

# ---- 短信验证码：进程内存储（单 worker 可用；多副本需换 Redis / DB）----
SMS_TTL = 300          # 验证码有效期 5 分钟
SMS_RESEND_SECONDS = 60  # 重发间隔
SMS_MAX_ATTEMPTS = 5
_sms_codes: dict[str, dict[str, Any]] = {}
_sms_lock = threading.Lock()


class SmsCodeBody(BaseModel):
    phone: str = Field(description="11 位手机号")
    scene: str = Field(default="login", description="login / register，仅用于提示文案")


class SmsLoginBody(BaseModel):
    phone: str = Field(description="11 位手机号")
    code: str = Field(description="6 位短信验证码")


class RegisterBody(BaseModel):
    nickname: str = Field(default="", description="用户昵称，为空时用手机号后四位")
    phone: str = Field(description="手机号，11 位")
    email: str = Field(default="", description="邮箱，可为空；为空时自动生成占位邮箱")
    password: str = Field(description="密码，至少 6 位")
    code: str = Field(default="", description="兼容旧版短信注册，已忽略")


class LoginBody(BaseModel):
    account: str = Field(description="手机号或邮箱")
    password: str = Field(description="密码")


logger = logging.getLogger(__name__)


def sms_real_enabled() -> bool:
    """四项配置齐全才走真实短信，否则保持演示模式（页面直接显示验证码）。"""
    return all([ALIYUN_SMS_ACCESS_KEY_ID, ALIYUN_SMS_ACCESS_KEY_SECRET,
                ALIYUN_SMS_SIGN_NAME, ALIYUN_SMS_TEMPLATE_CODE])


def _pe(value: Any) -> str:
    """阿里云 RPC 签名专用 URL 编码（空格转 %20，不编码 -_.~）。"""
    return urllib.parse.quote(str(value), safe="-_.~")


def _send_aliyun_pnvs(phone: str, code: str) -> dict[str, Any]:
    """调用阿里云「短信认证服务 PNVS」SendSmsVerifyCode，个人实名即可，免签名模板审核。"""
    params: dict[str, Any] = {
        "Action": "SendSmsVerifyCode",
        "Version": "2017-05-25",
        "Format": "JSON",
        "Timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "SignatureNonce": secrets.token_hex(8),
        "SignatureMethod": "HMAC-SHA1",
        "SignatureVersion": "1.0",
        "AccessKeyId": ALIYUN_SMS_ACCESS_KEY_ID,
        "PhoneNumber": phone,
        "SignName": ALIYUN_SMS_SIGN_NAME,
        "TemplateCode": ALIYUN_SMS_TEMPLATE_CODE,
        # 验证码由我们自己生成并校验，直接把值传给阿里云模板下发
        "TemplateParam": json.dumps({"code": code, "min": str(SMS_TTL // 60)},
                                    ensure_ascii=False, separators=(",", ":")),
        "CodeLength": 6,
        "ValidTime": SMS_TTL,
        "CodeType": 1,
        "Interval": SMS_RESEND_SECONDS,
        "DuplicatePolicy": 1,
    }
    canonical = "&".join(f"{_pe(k)}={_pe(v)}" for k, v in sorted(params.items()))
    string_to_sign = "POST&%2F&" + _pe(canonical)
    signature = base64.b64encode(
        hmac.new((ALIYUN_SMS_ACCESS_KEY_SECRET + "&").encode("utf-8"),
                 string_to_sign.encode("utf-8"), hashlib.sha1).digest()
    ).decode("ascii")
    body = ("Signature=" + _pe(signature) + "&" + canonical).encode("utf-8")
    req = urllib.request.Request(
        "https://dypnsapi.aliyuncs.com/", data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        result = json.load(resp)
    if str(result.get("Code")) != "OK" or not result.get("Success"):
        raise RuntimeError(f"阿里云短信返回失败：{result.get('Code')} {result.get('Message')}")
    return result


def _dispatch_sms(phone: str, code: str) -> bool:
    """演示模式不下发；配置齐全则真实发短信。返回是否发送成功。"""
    if not sms_real_enabled():
        return True
    try:
        _send_aliyun_pnvs(phone, code)
        return True
    except Exception:
        logger.exception("短信发送失败 phone=%s", phone)
        return False


@router.post("/sms-code")
def send_sms_code(body: SmsCodeBody) -> dict[str, Any]:
    """发送短信验证码。返回 devCode 仅用于本地/答辩演示，真实上线时删掉该字段。"""
    phone = (body.phone or "").strip()
    if not PHONE_RE.match(phone):
        raise bad_request("手机号必须为 11 位数字")
    now = time.time()
    with _sms_lock:
        old = _sms_codes.get(phone)
        if old and now - old["last_sent"] < SMS_RESEND_SECONDS:
            wait = int(SMS_RESEND_SECONDS - (now - old["last_sent"])) + 1
            raise bad_request(f"发送太频繁，请 {wait} 秒后再试")
        code = f"{secrets.randbelow(1_000_000):06d}"
        _sms_codes[phone] = {"code": code, "expires": now + SMS_TTL, "last_sent": now, "attempts": 0}
    if not _dispatch_sms(phone, code):
        with _sms_lock:
            _sms_codes.pop(phone, None)  # 发送失败就释放，用户可以立即重试
        raise bad_request("短信发送失败，请稍后重试")
    result = {"ok": True, "expiresIn": SMS_TTL, "resendIn": SMS_RESEND_SECONDS}
    if not sms_real_enabled() and SMS_DEV_CODE_ENABLED:
        # 仅显式开启演示模式时才回显验证码；公网默认关闭，避免任意手机号账号接管。
        result["devCode"] = code
    return result


def verify_sms_code(phone: str, code: str) -> bool:
    """校验验证码：一次性消费、过期作废、错误次数超限作废。"""
    if not PHONE_RE.match(phone or "") or not code:
        return False
    with _sms_lock:
        entry = _sms_codes.get(phone)
        if entry is None:
            return False
        if time.time() > entry["expires"] or entry["attempts"] >= SMS_MAX_ATTEMPTS:
            _sms_codes.pop(phone, None)
            return False
        entry["attempts"] += 1
        ok = hmac.compare_digest(str(entry["code"]), str(code).strip())
        if ok:
            _sms_codes.pop(phone, None)  # 验证成功即失效，防重放
        return ok


def _ensure_user_by_phone(phone: str, nickname: str = "") -> tuple[dict[str, Any], bool]:
    """短信登录即注册：用户不存在则自动建号（含 100 积分会员账户）。"""
    with db_cursor() as (_, cursor):
        cursor.execute("SELECT * FROM users WHERE phone=%s", (phone,))
        row = cursor.fetchone()
        if row:
            return dict(row), False
        display = (nickname or "").strip() or f"用户{phone[-4:]}"
        email = f"user{phone}@yunyou.local"  # 完整手机号做占位，避免与旧数据的后四位邮箱撞唯一键
        cursor.execute(
            """INSERT INTO users (nickname, phone, email, gender_code, register_area_id, status_code, password_hash)
               VALUES (%s,%s,%s,'unknown',2,'normal',%s)""",
            (display, phone, email, hash_password(secrets.token_urlsafe(18))),
        )
        user_id = int(cursor.lastrowid)
        cursor.execute(
            """INSERT INTO member_accounts (user_id, member_level_code, points_balance, total_points, growth_value)
               VALUES (%s,'normal',100,100,0)""",
            (user_id,),
        )
        return ({"id": user_id, "nickname": display, "phone": phone, "email": email,
                 "status_code": "normal"}, True)


def _ensure_user_by_openid(openid: str, nickname: str = "") -> tuple[dict[str, Any], bool]:
    """微信登录即注册：openid 不存在就建号（users.phone 是 NOT NULL，用 wx_ 开头的占位值）。"""
    with db_cursor() as (_, cursor):
        cursor.execute("SELECT * FROM users WHERE wx_openid=%s", (openid,))
        row = cursor.fetchone()
        if row:
            return dict(row), False
        display = (nickname or "").strip() or "微信用户"
        # 占位手机号 / 邮箱都要唯一，且不能撞真实的 11 位手机号
        tag = hashlib.sha1(openid.encode("utf-8")).hexdigest()[:12]
        phone = f"wx_{tag}"
        email = f"wx{tag}@wechat.local"
        cursor.execute(
            """INSERT INTO users (nickname, phone, email, gender_code, register_area_id, status_code,
                                  password_hash, wx_openid)
               VALUES (%s,%s,%s,'unknown',2,'normal',%s,%s)""",
            (display, phone, email, hash_password(secrets.token_urlsafe(18)), openid),
        )
        user_id = int(cursor.lastrowid)
        cursor.execute(
            """INSERT INTO member_accounts (user_id, member_level_code, points_balance, total_points, growth_value)
               VALUES (%s,'normal',100,100,0)""",
            (user_id,),
        )
        return ({"id": user_id, "nickname": display, "phone": phone, "email": email,
                 "status_code": "normal"}, True)


# ---- 微信小程序登录 ----
WX_APPID = os.environ.get("WX_APPID", "").strip()
WX_APP_SECRET = os.environ.get("WX_APP_SECRET", "").strip()


class WxLoginBody(BaseModel):
    code: str = Field(description="wx.login 返回的临时 code，5 分钟内有效且只能用一次")
    nickname: str | None = None


@router.get("/wx-config")
def wx_config() -> dict[str, Any]:
    """前端启动时问一次：微信登录开没开。没配置 appid/secret 就返回 false，页面走密码登录。"""
    return {"enabled": bool(WX_APPID and WX_APP_SECRET)}


@router.post("/wx-login")
def wx_login(body: WxLoginBody) -> dict[str, Any]:
    if not (WX_APPID and WX_APP_SECRET):
        raise bad_request("服务端未配置微信登录")
    code = (body.code or "").strip()
    if not code:
        raise bad_request("缺少微信登录 code")
    url = (
        "https://api.weixin.qq.com/sns/jscode2session"
        f"?appid={urllib.parse.quote(WX_APPID)}"
        f"&secret={urllib.parse.quote(WX_APP_SECRET)}"
        f"&js_code={urllib.parse.quote(code)}"
        "&grant_type=authorization_code"
    )
    try:
        with urllib.request.urlopen(url, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        raise bad_request("微信服务器暂时连不上，请稍后重试")
    openid = (data or {}).get("openid")
    if not openid:
        # 常见：40029 code 无效（被重复使用或已过期）、40163 code 已被使用
        raise unauthorized("微信登录失败：" + str((data or {}).get("errmsg") or "未知错误"))
    row, created = _ensure_user_by_openid(openid, body.nickname)
    if row.get("status_code") == "inactive":
        raise unauthorized("账号已被禁用")
    token = _create_session(int(row["id"]))
    return {"ok": True, "token": token, "user": _user_public(row), "created": created}


def _create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = local_now()
    expires = now + timedelta(hours=SESSION_HOURS)
    with db_cursor() as (_, cursor):
        cursor.execute(
            "INSERT INTO user_sessions (token, user_id, expires_at, created_at) VALUES (%s,%s,%s,%s)",
            (hash_session_token(token), user_id, expires, now),
        )
    return token


def _user_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "userId": row["id"],
        "nickname": row["nickname"],
        "phone": row["phone"],
        "email": row["email"],
        "statusCode": row["status_code"],
    }


@router.post("/login-sms")
def login_by_sms(body: SmsLoginBody) -> dict[str, Any]:
    """短信登录：手机号 + 验证码，未注册手机号自动注册。"""
    phone = (body.phone or "").strip()
    if not verify_sms_code(phone, body.code):
        raise bad_request("验证码错误、已过期或已使用，请重新获取")
    row, created = _ensure_user_by_phone(phone)
    if row["status_code"] == "inactive":
        raise unauthorized("账号已被禁用")
    token = _create_session(int(row["id"]))
    return {"ok": True, "token": token, "user": _user_public(row), "created": created}


@router.post("/register")
def register(body: RegisterBody) -> dict[str, Any]:
    """账号密码注册：手机号 + 密码，昵称/邮箱选填。"""
    phone = (body.phone or "").strip()
    if not PHONE_RE.match(phone):
        raise bad_request("手机号必须为 11 位数字")
    if len(body.password) < 6:
        raise bad_request("密码至少 6 位")
    email = (body.email or "").strip().lower()
    if email and not EMAIL_RE.match(email):
        raise bad_request("邮箱格式不正确")
    with db_cursor() as (_, cursor):
        cursor.execute("SELECT id FROM users WHERE phone=%s", (phone,))
        if cursor.fetchone():
            raise conflict("该手机号已注册，请直接短信登录")
        if not email:
            email = f"user{phone}@yunyou.local"
        cursor.execute("SELECT id FROM users WHERE email=%s", (email,))
        if cursor.fetchone():
            raise conflict("该邮箱已被使用")
        nickname = (body.nickname or "").strip() or f"用户{phone[-4:]}"
        password = body.password
        cursor.execute(
            """INSERT INTO users (nickname, phone, email, gender_code, register_area_id, status_code, password_hash)
               VALUES (%s,%s,%s,'unknown',2,'normal',%s)""",
            (nickname, phone, email, hash_password(password)),
        )
        user_id = int(cursor.lastrowid)
        cursor.execute(
            """INSERT INTO member_accounts (user_id, member_level_code, points_balance, total_points, growth_value)
               VALUES (%s,'normal',100,100,0)""",
            (user_id,),
        )
    token = _create_session(user_id)
    return {"ok": True, "token": token, "user": {"userId": user_id, "nickname": nickname, "phone": phone, "email": email, "statusCode": "normal"}}


@router.post("/login")
def login(body: LoginBody) -> dict[str, Any]:
    """兼容旧版密码登录（页面主要走短信登录）。"""
    account = (body.account or "").strip().lower()
    if not account or not body.password:
        raise bad_request("请输入账号和密码")
    if PHONE_RE.match(account):
        row = fetch_one("SELECT * FROM users WHERE phone=%s", (account,))
    elif EMAIL_RE.match(account):
        row = fetch_one("SELECT * FROM users WHERE email=%s", (account,))
    else:
        row = fetch_one("SELECT * FROM users WHERE phone=%s OR email=%s", (account, account))
    if row is None:
        raise unauthorized("账号不存在")
    if row["status_code"] == "inactive":
        raise unauthorized("账号已被禁用")
    if not verify_password(body.password, row.get("password_hash")):
        raise unauthorized("密码错误")
    token = _create_session(int(row["id"]))
    return {"ok": True, "token": token, "user": _user_public(row)}


@router.post("/logout")
def logout(authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    token = _token_from_header(authorization)
    if token:
        with db_cursor() as (_, cursor):
            cursor.execute("DELETE FROM user_sessions WHERE token=%s", (hash_session_token(token),))
    return {"ok": True}


def _token_from_header(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def resolve_token(authorization: str | None) -> dict[str, Any] | None:
    """供其他依赖调用：解析 Bearer token，返回用户行；无效返回 None。"""
    token = _token_from_header(authorization)
    if not token:
        return None
    return fetch_one(
        """SELECT u.* FROM user_sessions s JOIN users u ON u.id=s.user_id
           WHERE s.token=%s AND s.expires_at > %s AND u.status_code <> 'inactive'""",
        (hash_session_token(token), local_now()),
    )


@router.get("/me")
def me(authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    row = resolve_token(authorization)
    if row is None:
        raise unauthorized("登录已过期，请重新登录")
    return _user_public(row)


class ChangePasswordBody(BaseModel):
    oldPassword: str = Field(description="当前密码")
    newPassword: str = Field(description="新密码，至少 6 位")


@router.post("/change-password")
def change_password(
    body: ChangePasswordBody,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    row = resolve_token(authorization)
    if row is None:
        raise unauthorized("登录已过期，请重新登录")
    if len(body.newPassword) < 6:
        raise bad_request("新密码至少 6 位")
    if not verify_password(body.oldPassword, row.get("password_hash")):
        raise bad_request("原密码错误")
    with db_cursor() as (_, cursor):
        cursor.execute("UPDATE users SET password_hash=%s WHERE id=%s", (hash_password(body.newPassword), row["id"]))
        cursor.execute("DELETE FROM user_sessions WHERE user_id=%s", (row["id"],))
    return {"ok": True, "message": "密码已修改，请重新登录"}
