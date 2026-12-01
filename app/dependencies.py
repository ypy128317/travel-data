from typing import Annotated

from fastapi import Header

from .database import fetch_one
from .errors import not_found, unauthorized
from .utils import local_now


UserIdHeader = Annotated[
    str | None,
    Header(
        alias="X-User-Id",
        description=(
            "演示环境用户标识，直接传 users.id，例如 10001。"
            "需要用户身份的接口必填；登录后也可用 Authorization: Bearer <token> 代替。"
        ),
    ),
]

AuthorizationHeader = Annotated[
    str | None,
    Header(alias="Authorization", description="登录令牌，格式 Bearer <token>，优先于 X-User-Id。"),
]


def _user_id_from_token(authorization: str | None) -> int | None:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    row = fetch_one(
        """SELECT s.user_id FROM user_sessions s JOIN users u ON u.id=s.user_id
           WHERE s.token=%s AND s.expires_at > %s AND u.status_code <> 'inactive'""",
        (token, local_now()),
    )
    return int(row["user_id"]) if row else None


def get_login_user_id(
    authorization: AuthorizationHeader = None,
) -> int:
    """强制登录：只接受 Bearer token，不认游客 X-User-Id。

    用于会写入个人数据 / 查个人资产的场景（下单、支付、退款、会员、预约）。
    未登录返回 401，前端收到后弹登录框。
    """
    uid = _user_id_from_token(authorization)
    if uid is None:
        raise unauthorized("请先登录后再操作")
    return uid


def get_current_user_id(
    x_user_id: UserIdHeader = None,
    authorization: AuthorizationHeader = None,
) -> int:
    # 登录令牌优先：登录后全站接口自动用真实账号身份
    token_uid = _user_id_from_token(authorization)
    if token_uid is not None:
        return token_uid
    # 游客演示模式：兼容原有 X-User-Id
    if x_user_id is None or not x_user_id.strip():
        raise unauthorized("缺少登录令牌或请求头 X-User-Id")
    if not x_user_id.isdigit():
        raise unauthorized("X-User-Id 必须为合法数字")
    user_id = int(x_user_id)
    user = fetch_one(
        """
        SELECT id, status_code
        FROM users
        WHERE id = %s
        """,
        (user_id,),
    )
    if user is None:
        raise not_found("当前用户不存在")
    if user["status_code"] == "inactive":
        raise unauthorized("当前用户状态不可用")
    return user_id
