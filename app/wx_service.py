"""微信小程序服务端能力：access_token 缓存、订阅消息下发。

只依赖标准库，避免额外装包。token 缓存 6000 秒（微信有效期 7200，留安全余量）。
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from typing import Any

from .database import db_cursor, fetch_one

# 与 auth.py 保持一致：直接从环境变量取，避免配置模块没有这两个键时导入失败
WX_APPID = (os.environ.get("WX_APPID") or "").strip()
WX_APP_SECRET = (os.environ.get("WX_APP_SECRET") or "").strip()

_TOKEN_CACHE: dict[str, Any] = {"token": "", "expires_at": 0.0, "state": ""}
_DEFAULT_STATE = "formal"

# 订阅消息常见错误码，附带可读说明，便于日志定位
_WX_ERRORS = {
    40003: "openid 不合法",
    40037: "订阅消息模板 ID 不正确",
    41030: "跳转页面不存在（page 路径错误或页面未发布）",
    43101: "用户拒收该模板消息（未完成一次性订阅授权）",
    47003: "模板参数不匹配或为空",
    45009: "接口调用超过限额",
}


def enabled() -> bool:
    return bool(WX_APPID and WX_APP_SECRET)


def mp_state() -> str:
    """小程序版本状态：formal/developer/trial。41030 时自动降级到 developer。"""
    cached = _TOKEN_CACHE.get("state")
    if cached:
        return cached
    row = fetch_one(
        "SELECT setting_value FROM app_settings WHERE setting_key = 'wx_mp_state'"
    )
    value = (row or {}).get("setting_value") or _DEFAULT_STATE
    value = value.strip() or _DEFAULT_STATE
    _TOKEN_CACHE["state"] = value
    return value


def _set_state(value: str) -> None:
    _TOKEN_CACHE["state"] = value
    with db_cursor() as (_, cursor):
        cursor.execute(
            """
            INSERT INTO app_settings (setting_key, setting_value, updated_at)
            VALUES ('wx_mp_state', %s, NOW())
            ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value), updated_at = NOW()
            """,
            (value,),
        )


def access_token(force: bool = False) -> str:
    if not enabled():
        return ""
    now = time.time()
    if not force and _TOKEN_CACHE["token"] and _TOKEN_CACHE["expires_at"] > now:
        return _TOKEN_CACHE["token"]

    url = (
        "https://api.weixin.qq.com/cgi-bin/token"
        f"?grant_type=client_credential&appid={urllib.parse.quote(WX_APPID)}"
        f"&secret={urllib.parse.quote(WX_APP_SECRET)}"
    )
    try:
        with urllib.request.urlopen(url, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return ""
    token = data.get("access_token") or ""
    if token:
        _TOKEN_CACHE["token"] = token
        _TOKEN_CACHE["expires_at"] = now + min(int(data.get("expires_in") or 7200) - 600, 6000)
    return token


def _post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # 网络异常也要返回结构化结果，不抛给调用方
        return {"errcode": -1, "errmsg": f"请求微信接口失败: {exc}"}


def send_subscribe(
    openid: str,
    template_id: str,
    data: dict[str, Any],
    page: str | None = None,
) -> dict[str, Any]:
    """下发一条订阅消息。返回 {ok, errcode, errmsg, hint}。"""
    if not enabled():
        return {"ok": False, "errcode": -2, "errmsg": "服务端未配置微信登录", "hint": ""}
    if not openid:
        return {"ok": False, "errcode": -3, "errmsg": "缺少 openid", "hint": ""}
    if not template_id:
        return {"ok": False, "errcode": -4, "errmsg": "未配置模板 ID", "hint": ""}

    token = access_token()
    if not token:
        return {"ok": False, "errcode": -5, "errmsg": "获取 access_token 失败", "hint": ""}

    payload: dict[str, Any] = {
        "touser": openid,
        "template_id": template_id,
        "data": data,
        "miniprogram_state": mp_state(),
        "lang": "zh_CN",
    }
    if page:
        payload["page"] = page.lstrip("/")

    result = _post(
        f"https://api.weixin.qq.com/cgi-bin/message/subscribe/send?access_token={token}",
        payload,
    )
    errcode = int(result.get("errcode") or 0)

    # 41030：跳转页面不存在。多半是页面还没发布到正式版，切到开发者版再试一次
    if errcode == 41030 and mp_state() != "developer":
        _set_state("developer")
        payload["miniprogram_state"] = "developer"
        result = _post(
            f"https://api.weixin.qq.com/cgi-bin/message/subscribe/send?access_token={token}",
            payload,
        )
        errcode = int(result.get("errcode") or 0)

    if errcode == 40001:  # token 失效，强制刷新重试一次
        token = access_token(force=True)
        result = _post(
            f"https://api.weixin.qq.com/cgi-bin/message/subscribe/send?access_token={token}",
            payload,
        )
        errcode = int(result.get("errcode") or 0)

    return {
        "ok": errcode == 0,
        "errcode": errcode,
        "errmsg": result.get("errmsg", ""),
        "hint": _WX_ERRORS.get(errcode, ""),
    }


def template_id(key: str = "wx_tmpl_order") -> str:
    row = fetch_one(
        "SELECT setting_value FROM app_settings WHERE setting_key = %s", (key,)
    )
    return ((row or {}).get("setting_value") or "").strip()


def user_openid(user_id: int) -> str:
    row = fetch_one("SELECT wx_openid FROM users WHERE id = %s", (user_id,))
    return ((row or {}).get("wx_openid") or "").strip()
