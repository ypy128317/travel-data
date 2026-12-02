import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import dependencies
from app.main import app
from app.security import bearer_token, hash_password, hash_session_token, verify_password


def test_password_hash_round_trip_and_rejects_wrong_password():
    stored = hash_password("new-password-123")

    assert stored.startswith("pbkdf2_sha256$")
    assert verify_password("new-password-123", stored) is True
    assert verify_password("wrong-password", stored) is False


def test_session_token_is_stored_as_sha256():
    token = "example-session-token"

    assert bearer_token(f"Bearer {token}") == token
    assert len(hash_session_token(token)) == 64
    assert token not in hash_session_token(token)


def test_admin_endpoints_reject_anonymous_requests():
    client = TestClient(app)

    assert client.get("/api/admin/overview").status_code == 401
    assert client.get("/api/admin/orders").status_code == 401
    assert client.post("/api/admin/guide-dispatch/expire").status_code == 401


def test_guide_endpoints_reject_anonymous_requests():
    client = TestClient(app)

    assert client.get("/api/v1/guide-portal/me").status_code == 401
    assert client.get("/api/v1/guide-portal/bookings").status_code == 401
    assert client.get("/api/v1/guide-chat/unread").status_code == 401


def test_forged_user_header_is_not_trusted(monkeypatch):
    with pytest.raises(HTTPException) as exc_info:
        dependencies.get_current_user_id(
            x_user_id="303",
            authorization=None,
        )

    assert exc_info.value.status_code == 401


def test_admin_role_permission(monkeypatch):
    monkeypatch.setattr(
        dependencies,
        "resolve_auth_session",
        lambda token, subject_type: {"subject_id": 1},
    )
    monkeypatch.setattr(
        dependencies,
        "fetch_one",
        lambda sql, params: {
            "id": 1,
            "username": "viewer",
            "display_name": "只读管理员",
            "role_code": "viewer",
            "status_code": "active",
        },
    )

    principal = dependencies.require_admin("Bearer test-token")
    assert principal.role_code == "viewer"
    with pytest.raises(HTTPException) as exc_info:
        dependencies.require_admin_operator(principal)
    assert exc_info.value.status_code == 403


def test_guide_session_resolves_to_active_guide(monkeypatch):
    monkeypatch.setattr(
        dependencies,
        "resolve_auth_session",
        lambda token, subject_type: {"subject_id": 7}
        if subject_type == "guide"
        else None,
    )
    monkeypatch.setattr(
        dependencies,
        "fetch_one",
        lambda sql, params: {"id": 7},
    )

    assert dependencies.get_guide_id("Bearer guide-token") == 7
