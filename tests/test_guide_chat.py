from datetime import datetime

import pytest
from fastapi import HTTPException

from app.guide_chat_service import normalized_content, send_message


class ChatCursor:
    def __init__(self):
        self.lastrowid = 0
        self.statements = []
        self.result = None

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        if params is not None:
            assert sql.count("%s") == len(params), sql
        if "INSERT INTO guide_messages" in sql:
            self.lastrowid = 77
        if "SELECT * FROM guide_messages WHERE id" in sql:
            self.result = {
                "id": 77,
                "sender_role": "customer",
                "message_type": "text",
                "content": "明天九点在酒店大堂见",
                "created_at": datetime(2026, 12, 1, 20, 0, 0),
            }
        return 1

    def fetchone(self):
        return self.result


def test_blank_message_is_rejected():
    with pytest.raises(HTTPException) as exc_info:
        normalized_content("   ")

    assert exc_info.value.status_code == 400


def test_message_length_limit():
    with pytest.raises(HTTPException) as exc_info:
        normalized_content("a" * 1001)

    assert exc_info.value.status_code == 400


def test_customer_can_send_message_in_active_booking():
    cursor = ChatCursor()
    booking = {
        "id": 10,
        "status_code": "confirmed",
        "guide_name": "测试导游",
        "customer_name": "测试游客",
    }
    conversation = {"id": 20, "status_code": "active"}

    message = send_message(
        cursor,
        booking,
        conversation,
        actor_role="customer",
        actor_id=9,
        content="  明天九点在酒店大堂见  ",
    )

    assert message["messageId"] == 77
    assert message["content"] == "明天九点在酒店大堂见"
    assert message["isMine"] is True
    assert message["senderName"] == "测试游客"


def test_completed_booking_is_read_only():
    with pytest.raises(HTTPException) as exc_info:
        send_message(
            ChatCursor(),
            {"id": 10, "status_code": "completed"},
            {"id": 20, "status_code": "closed"},
            actor_role="guide",
            actor_id=7,
            content="你好",
        )

    assert exc_info.value.status_code == 409
