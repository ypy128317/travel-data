"""站内通知接口：三端共用一个入口，按 token 自动识别身份。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Path, Query

from .. import notification_service as ns
from ..database import db_cursor, fetch_one
from ..dependencies import AuthorizationHeader
from ..errors import not_found, unauthorized
from ..security import bearer_token, hash_session_token, resolve_auth_session
from ..utils import local_now, ttl_cache, ttl_invalidate, ttl_set

router = APIRouter(prefix="/api", tags=["notifications"])


def notification_identity(
    authorization: AuthorizationHeader = None,
) -> tuple[str, int]:
    """从 Bearer token 解析通知接收方，自动识别 user / guide / admin 三种会话。"""
    token = bearer_token(authorization)
    if not token:
        raise unauthorized("请先登录后再查看通知")

    # 管理员 / 导游：统一会话表 auth_sessions，按 subject_type 区分
    for subject_type, table, active_clause in (
        ("admin", "admin_accounts", "status_code = 'active'"),
        ("guide", "guides", "status_code <> 'inactive'"),
    ):
        session = resolve_auth_session(token, subject_type=subject_type)
        if session is None:
            continue
        row = fetch_one(
            f"SELECT id FROM {table} WHERE id = %s AND {active_clause}",
            (session["subject_id"],),
        )
        if row is not None:
            if subject_type == "admin":
                # 管理员共享一条通知，recipient_id 统一 0
                return "admin", 0
            return "guide", int(row["id"])

    # 游客：独立会话表 user_sessions
    row = fetch_one(
        """
        SELECT s.user_id FROM user_sessions s JOIN users u ON u.id = s.user_id
        WHERE s.token = %s AND s.expires_at > %s AND u.status_code <> 'inactive'
        """,
        (hash_session_token(token), local_now()),
    )
    if row is not None:
        return "user", int(row["user_id"])

    raise unauthorized("登录已失效，请重新登录")


Identity = Annotated[tuple[str, int], Depends(notification_identity)]


@router.get("/notifications")
def list_notifications(
    identity: Identity,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:
    recipient_type, recipient_id = identity
    with db_cursor() as (_, cursor):
        return ns.list_notifications(
            cursor,
            recipient_type=recipient_type,
            recipient_id=recipient_id,
            limit=limit,
        )


@router.get("/notifications/unread")
def get_unread_count(identity: Identity) -> dict[str, Any]:
    recipient_type, recipient_id = identity
    # 3 秒 TTL：多标签页/多端同时轮询时只查一次库，降低小内存机器的连接与 IO 压力
    cache_key = f"noti_unread:{recipient_type}:{recipient_id}"
    hit, cached = ttl_cache(cache_key, ttl=3.0)
    if hit:
        return cached
    with db_cursor() as (_, cursor):
        result = {
            "unreadCount": ns.unread_count(
                cursor,
                recipient_type=recipient_type,
                recipient_id=recipient_id,
            )
        }
    ttl_set(cache_key, result)
    return result


@router.post("/notifications/{notificationId}/read")
def read_notification(
    notification_id: Annotated[int, Path(alias="notificationId", ge=1)],
    identity: Identity,
) -> dict[str, Any]:
    recipient_type, recipient_id = identity
    with db_cursor() as (_, cursor):
        ok = ns.mark_read(
            cursor,
            notification_id=notification_id,
            recipient_type=recipient_type,
            recipient_id=recipient_id,
        )
        if not ok:
            raise not_found("通知不存在或已读")
        ttl_invalidate(f"noti_unread:{recipient_type}:{recipient_id}")
        return {"ok": True, "id": notification_id}


@router.post("/notifications/read-all")
def read_all_notifications(identity: Identity) -> dict[str, Any]:
    recipient_type, recipient_id = identity
    with db_cursor() as (_, cursor):
        changed = ns.mark_all_read(
            cursor,
            recipient_type=recipient_type,
            recipient_id=recipient_id,
        )
        ttl_invalidate(f"noti_unread:{recipient_type}:{recipient_id}")
        return {"ok": True, "changed": changed}
