"""游客与导游的预约订单内聊天接口。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field

from ..database import db_cursor
from ..dependencies import get_guide_id, get_login_user_id
from ..guide_chat_service import (
    conversation_for_customer,
    conversation_for_guide,
    conversation_payload,
    send_message,
    unread_summary,
)
from ..utils import ttl_cache, ttl_invalidate, ttl_set
router = APIRouter(prefix="/api/v1", tags=["guide-chat"])


class ChatMessageBody(BaseModel):
    content: str = Field(description="聊天消息正文，最多 1000 个字符")


def _load_customer_chat(
    *,
    booking_id: int,
    user_id: int,
    after_id: int,
    limit: int,
) -> dict[str, Any]:
    with db_cursor() as (_, cursor):
        booking, conversation = conversation_for_customer(
            cursor,
            booking_id,
            user_id,
        )
        return conversation_payload(
            cursor,
            booking,
            conversation,
            actor_role="customer",
            after_id=after_id,
            limit=limit,
        )


def _load_guide_chat(
    *,
    booking_id: int,
    guide_id: int,
    after_id: int,
    limit: int,
) -> dict[str, Any]:
    with db_cursor() as (_, cursor):
        booking, conversation = conversation_for_guide(
            cursor,
            booking_id,
            guide_id,
        )
        return conversation_payload(
            cursor,
            booking,
            conversation,
            actor_role="guide",
            after_id=after_id,
            limit=limit,
        )


@router.get("/guide-chat/bookings/{bookingId}")
def get_customer_chat(
    booking_id: Annotated[int, Path(alias="bookingId")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
    after_id: Annotated[int, Query(alias="afterId", ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:
    return _load_customer_chat(
        booking_id=booking_id,
        user_id=current_user_id,
        after_id=after_id,
        limit=limit,
    )


@router.post("/guide-chat/bookings/{bookingId}/messages")
def post_customer_message(
    body: ChatMessageBody,
    booking_id: Annotated[int, Path(alias="bookingId")],
    current_user_id: Annotated[int, Depends(get_login_user_id)],
) -> dict[str, Any]:
    with db_cursor() as (_, cursor):
        booking, conversation = conversation_for_customer(
            cursor,
            booking_id,
            current_user_id,
        )
        result = send_message(
            cursor,
            booking,
            conversation,
            actor_role="customer",
            actor_id=current_user_id,
            content=body.content,
        )
    # 新消息到达，立即失效聊天未读缓存，让对方下次轮询就能看到
    ttl_invalidate("chat_unread:")
    return result


@router.get("/guide-chat/unread")
def get_customer_unread(
    current_user_id: Annotated[int, Depends(get_login_user_id)],
) -> dict[str, Any]:
    # 3 秒 TTL：多标签页轮询时只查一次库
    key = f"chat_unread:customer:{current_user_id}"
    hit, cached = ttl_cache(key, ttl=3.0)
    if hit:
        return cached
    with db_cursor() as (_, cursor):
        result = unread_summary(
            cursor,
            actor_role="customer",
            actor_id=current_user_id,
        )
    ttl_set(key, result)
    return result


@router.get("/guide-portal/chat/bookings/{bookingId}")
def get_guide_chat(
    booking_id: Annotated[int, Path(alias="bookingId")],
    guide_id: Annotated[int, Depends(get_guide_id)],
    after_id: Annotated[int, Query(alias="afterId", ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:
    return _load_guide_chat(
        booking_id=booking_id,
        guide_id=guide_id,
        after_id=after_id,
        limit=limit,
    )


@router.post("/guide-portal/chat/bookings/{bookingId}/messages")
def post_guide_message(
    body: ChatMessageBody,
    booking_id: Annotated[int, Path(alias="bookingId")],
    guide_id: Annotated[int, Depends(get_guide_id)],
) -> dict[str, Any]:
    with db_cursor() as (_, cursor):
        booking, conversation = conversation_for_guide(
            cursor,
            booking_id,
            guide_id,
        )
        result = send_message(
            cursor,
            booking,
            conversation,
            actor_role="guide",
            actor_id=guide_id,
            content=body.content,
        )
    ttl_invalidate("chat_unread:")
    return result


@router.get("/guide-portal/chat/unread")
def get_guide_unread(
    guide_id: Annotated[int, Depends(get_guide_id)],
) -> dict[str, Any]:
    key = f"chat_unread:guide:{guide_id}"
    hit, cached = ttl_cache(key, ttl=3.0)
    if hit:
        return cached
    with db_cursor() as (_, cursor):
        result = unread_summary(
            cursor,
            actor_role="guide",
            actor_id=guide_id,
        )
    ttl_set(key, result)
    return result
