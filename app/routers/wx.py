"""订阅消息配置与测试下发。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from .. import wx_service
from ..dependencies import get_login_user_id
from ..errors import bad_request
from ..utils import local_now

router = APIRouter(prefix="/api/v1/wx", tags=["wx"])


@router.get("/subscribe/config")
def subscribe_config() -> dict[str, Any]:
    """前端启动时拉一次：拿到各场景的模板 ID，requestSubscribeMessage 要用。"""
    order_tmpl = wx_service.template_id("wx_tmpl_order")
    templates = {
        "order": order_tmpl,
        "trip": order_tmpl,
        "guide": order_tmpl,
    }
    return {
        "enabled": bool(wx_service.enabled() and any(templates.values())),
        "templates": {k: v for k, v in templates.items() if v},
        "state": wx_service.mp_state(),
    }


@router.post("/subscribe/test")
def subscribe_test(
    current_user_id: Annotated[int, Depends(get_login_user_id)],
) -> dict[str, Any]:
    """给当前登录用户发一条测试消息，用于联调订阅授权是否真的通了。"""
    openid = wx_service.user_openid(current_user_id)
    if not openid:
        raise bad_request("当前账号没有微信 openid，无法下发订阅消息")
    tmpl = wx_service.template_id("wx_tmpl_order")
    if not tmpl:
        raise bad_request("尚未配置订阅消息模板 ID")
    now = local_now()
    data = {
        "character_string4": {"value": "TEST" + now.strftime("%H%M%S")},
        "phrase1": {"value": "测试通知"},
        "time3": {"value": now.strftime("%Y-%m-%d %H:%M")},
        "thing5": {"value": "这是一条订阅消息连通性测试"},
    }
    result = wx_service.send_subscribe(openid, tmpl, data, page="pages/orders/orders")
    return {
        "ok": result.get("ok"),
        "errcode": result.get("errcode"),
        "errmsg": result.get("errmsg"),
        "hint": result.get("hint"),
        "openidTail": openid[-6:],
    }
