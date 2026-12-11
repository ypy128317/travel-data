from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header

from .database import fetch_one
from .errors import forbidden, unauthorized
from .security import bearer_token, hash_session_token, resolve_auth_session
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


@dataclass(frozen=True)
class AdminPrincipal:
    account_id: int
    username: str
    display_name: str
    role_code: str


def _user_id_from_token(authorization: str | None) -> int | None:
    token = bearer_token(authorization)
    if not token:
        return None
    row = fetch_one(
        """SELECT s.user_id FROM user_sessions s JOIN users u ON u.id=s.user_id
           WHERE s.token=%s AND s.expires_at > %s AND u.status_code <> 'inactive'""",
        (hash_session_token(token), local_now()),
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


def get_optional_user_id(
    authorization: AuthorizationHeader = None,
) -> int | None:
    """可选登录：有有效 token 返回 user_id，否则返回 None，不抛 401。

    用于问答类接口：未登录也能用，登录后可读取本人业务数据。
    """
    return _user_id_from_token(authorization)


def get_current_user_id(
    x_user_id: UserIdHeader = None,
    authorization: AuthorizationHeader = None,
) -> int:
    """读取类登录接口也只接受服务端会话，不再信任可伪造的 X-User-Id。"""
    del x_user_id
    return get_login_user_id(authorization)


# 后台三种角色。admin_audit / admin_catalog 都按这套常量判权限，
# 常量必须和 admin_accounts.role_code 里存的值完全一致。
ROLE_SUPER = "super_admin"
ROLE_OPERATOR = "operator"
ROLE_CS = "cs"

ROLE_LABELS = {
    ROLE_SUPER: "超级管理员",
    ROLE_OPERATOR: "运营",
    ROLE_CS: "客服",
}


def require_admin(
    authorization: AuthorizationHeader = None,
) -> AdminPrincipal:
    token = bearer_token(authorization)
    if not token:
        raise unauthorized("请先登录管理员账号")
    session = resolve_auth_session(token, subject_type="admin")
    if session is None:
        raise unauthorized("管理员登录已失效，请重新登录")
    account = fetch_one(
        """
        SELECT id, username, display_name, role_code, status_code
        FROM admin_accounts
        WHERE id = %s AND status_code = 'active'
        """,
        (session["subject_id"],),
    )
    if account is None:
        raise unauthorized("管理员账号不存在或已停用")
    return AdminPrincipal(
        account_id=int(account["id"]),
        username=str(account["username"]),
        display_name=str(account["display_name"]),
        role_code=str(account["role_code"]),
    )


def require_admin_operator(
    principal: Annotated[AdminPrincipal, Depends(require_admin)],
) -> AdminPrincipal:
    if principal.role_code not in {"super_admin", "operator"}:
        raise forbidden("当前管理员账号没有写操作权限")
    return principal


def require_super_admin(
    principal: Annotated[AdminPrincipal, Depends(require_admin)],
) -> AdminPrincipal:
    """操作日志、账号管理这类接口只给超管。

    前端虽然按角色隐藏了菜单，但绕过菜单直接调接口仍然能拿到数据，
    所以权限必须在服务端也拦一道。
    """
    if principal.role_code != "super_admin":
        raise forbidden("仅超级管理员可访问")
    return principal


def get_guide_id(
    authorization: AuthorizationHeader = None,
) -> int:
    token = bearer_token(authorization)
    if not token:
        raise unauthorized("导游未登录")
    session = resolve_auth_session(token, subject_type="guide")
    if session is None:
        raise unauthorized("导游登录已失效，请重新登录")
    guide = fetch_one(
        """
        SELECT id
        FROM guides
        WHERE id = %s AND status_code <> 'inactive'
        """,
        (session["subject_id"],),
    )
    if guide is None:
        raise unauthorized("导游账号不存在或已停用")
    return int(guide["id"])
