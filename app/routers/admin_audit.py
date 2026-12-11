"""运营后台 · 操作日志与管理员账号。

- 操作日志：所有后台写操作留痕，只有超级管理员可查。
- 账号管理：超级管理员创建运营/客服账号、调整角色、停用账号。

角色边界由 dependencies.require_roles 统一约束，这里只做业务校验（如不能停用最后一个超管）。
"""
from __future__ import annotations

from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel

from ..audit_log import client_ip, record_admin_action
from ..database import db_cursor, fetch_all, fetch_one
from ..dependencies import (
    ROLE_LABELS,
    ROLE_CS,
    ROLE_OPERATOR,
    ROLE_SUPER,
    AdminPrincipal,
    require_super_admin,
)
from ..errors import bad_request, conflict, not_found
from ..security import hash_password, password_problem, revoke_subject_sessions
from ..utils import local_now

router = APIRouter(prefix="/api/admin", tags=["admin-audit"])

VALID_ROLES = {ROLE_SUPER, ROLE_OPERATOR, ROLE_CS}


# ---------------------------------------------------------------- 操作日志
@router.get("/operation-logs", dependencies=[Depends(require_super_admin)])
def list_operation_logs(
    action: str = Query("", description="动作前缀，例如 hotel. 或 refund."),
    accountId: int = Query(0),
    page: int = Query(1, ge=1),
    size: int = Query(30, ge=1, le=200),
) -> dict[str, Any]:
    where = "WHERE 1=1"
    params: list[Any] = []
    if action.strip():
        where += " AND action_code LIKE %s"
        params.append(action.strip()[:40] + "%")
    if accountId:
        where += " AND account_id = %s"
        params.append(int(accountId))
    total_row = fetch_one(f"SELECT COUNT(*) AS n FROM admin_operation_logs {where}", params)
    rows = fetch_all(
        f"""SELECT id, account_id, username, role_code, action_code, action_label,
                   target_type, target_id, summary, before_payload, after_payload,
                   client_ip, created_at
            FROM admin_operation_logs {where}
            ORDER BY id DESC LIMIT %s OFFSET %s""",
        params + [size, (page - 1) * size],
    )
    items = []
    for r in rows:
        items.append(
            {
                "id": r["id"],
                "username": r["username"],
                "roleCode": r["role_code"],
                "roleLabel": ROLE_LABELS.get(r["role_code"], r["role_code"]),
                "actionCode": r["action_code"],
                "actionLabel": r["action_label"],
                "targetType": r["target_type"],
                "targetId": r["target_id"],
                "summary": r["summary"],
                "before": r["before_payload"],
                "after": r["after_payload"],
                "ip": r["client_ip"],
                "createdAt": str(r["created_at"])[:19],
            }
        )
    return {
        "ok": True,
        "items": items,
        "total": int(total_row["n"]) if total_row else 0,
        "page": page,
        "size": size,
    }


# ---------------------------------------------------------------- 登录尝试
@router.get("/login-attempts", dependencies=[Depends(require_super_admin)])
def list_login_attempts(
    onlyFailed: int = Query(1, description="1=只看失败，0=全部"),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
) -> dict[str, Any]:
    """后台登录尝试流水，用来发现撞库/爆破。

    表里既有 C 端也有后台的记录，这里只取 admin 身份的那部分。
    """
    where = "WHERE subject_type = 'admin'"
    params: list[Any] = []
    if onlyFailed:
        where += " AND success = 0"

    total_row = fetch_one(f"SELECT COUNT(*) AS n FROM auth_login_audit {where}", params)
    rows = fetch_all(
        f"""SELECT identifier, success, reason, client_ip, user_agent, created_at
            FROM auth_login_audit {where}
            ORDER BY id DESC LIMIT %s OFFSET %s""",
        params + [size, (page - 1) * size],
    )
    items = [
        {
            "username": r["identifier"],
            "success": bool(r["success"]),
            "reason": r["reason"] or "",
            "ip": r.get("client_ip") or "—",
            "userAgent": (r.get("user_agent") or "")[:80],
            "createdAt": str(r["created_at"])[:19],
        }
        for r in rows
    ]

    # 近 24 小时概况：失败次数、独立来源 IP、被尝试的账号数
    stat = fetch_one(
        """SELECT COUNT(*) AS fails,
                  COUNT(DISTINCT client_ip) AS ips,
                  COUNT(DISTINCT identifier) AS accounts
           FROM auth_login_audit
           WHERE subject_type = 'admin' AND success = 0
             AND created_at >= %s""",
        (local_now() - timedelta(hours=24),),
    ) or {}
    return {
        "ok": True,
        "items": items,
        "total": int(total_row["n"]) if total_row else 0,
        "page": page,
        "size": size,
        "last24h": {
            "fails": int(stat.get("fails") or 0),
            "ips": int(stat.get("ips") or 0),
            "accounts": int(stat.get("accounts") or 0),
        },
    }


# ---------------------------------------------------------------- 管理员账号
class AccountCreateBody(BaseModel):
    username: str
    password: str
    displayName: str = ""
    roleCode: str = ROLE_CS


class AccountUpdateBody(BaseModel):
    displayName: str | None = None
    roleCode: str | None = None
    statusCode: str | None = None
    newPassword: str | None = None


def _super_count(exclude_id: int = 0) -> int:
    row = fetch_one(
        "SELECT COUNT(*) AS n FROM admin_accounts WHERE role_code = %s AND status_code = 'active' AND id <> %s",
        (ROLE_SUPER, exclude_id),
    )
    return int(row["n"]) if row else 0


@router.get("/accounts", dependencies=[Depends(require_super_admin)])
def list_accounts() -> dict[str, Any]:
    rows = fetch_all(
        """SELECT id, username, display_name, role_code, status_code,
                  failed_login_attempts, locked_until, last_login_at, created_at
           FROM admin_accounts ORDER BY id"""
    )
    for r in rows:
        # 前端 admin.js 按驼峰字段读取，这里统一转换，避免状态判断取不到值
        r["displayName"] = r.get("display_name") or ""
        r["roleCode"] = r.get("role_code") or ""
        r["statusCode"] = r.get("status_code") or ""
        r["roleLabel"] = ROLE_LABELS.get(r["role_code"], r["role_code"])
        r["lastLoginAt"] = str(r["last_login_at"])[:19] if r["last_login_at"] else ""
        r["lockedUntil"] = str(r["locked_until"])[:19] if r["locked_until"] else ""
        r.pop("last_login_at", None)
        r.pop("locked_until", None)
    return {"ok": True, "items": rows, "roles": [{"code": k, "label": v} for k, v in ROLE_LABELS.items()]}


@router.post("/accounts", dependencies=[Depends(require_super_admin)])
def create_account(
    body: AccountCreateBody,
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_super_admin)],
) -> dict[str, Any]:
    username = (body.username or "").strip().lower()
    if len(username) < 3:
        raise bad_request("账号至少 3 位")
    problem = password_problem(body.password)
    if problem:
        raise bad_request(problem)
    if body.roleCode not in VALID_ROLES:
        raise bad_request("角色只能是 super_admin / operator / cs")
    if fetch_one("SELECT id FROM admin_accounts WHERE username = %s", (username,)):
        raise conflict("该账号已存在")
    now = local_now()
    with db_cursor() as (_, cursor):
        cursor.execute(
            """INSERT INTO admin_accounts
               (username, password_hash, display_name, role_code, status_code,
                failed_login_attempts, created_at, updated_at)
               VALUES (%s,%s,%s,%s,'active',0,%s,%s)""",
            (
                username,
                hash_password(body.password),
                (body.displayName or username)[:100],
                body.roleCode,
                now,
                now,
            ),
        )
        new_id = cursor.lastrowid
    record_admin_action(
        principal,
        "account.create",
        "新增后台账号",
        "admin_account",
        new_id,
        f"新增账号 {username}（{ROLE_LABELS.get(body.roleCode, body.roleCode)}）",
        None,
        {"username": username, "roleCode": body.roleCode},
        client_ip(request),
    )
    return {"ok": True, "id": new_id}


@router.put("/accounts/{account_id}", dependencies=[Depends(require_super_admin)])
def update_account(
    body: AccountUpdateBody,
    account_id: int,
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_super_admin)],
) -> dict[str, Any]:
    target = fetch_one(
        "SELECT id, username, display_name, role_code, status_code FROM admin_accounts WHERE id = %s",
        (account_id,),
    )
    if target is None:
        raise not_found("账号不存在")

    changes: dict[str, Any] = {}
    if body.displayName is not None:
        changes["display_name"] = body.displayName.strip()[:100]
    if body.roleCode is not None:
        if body.roleCode not in VALID_ROLES:
            raise bad_request("角色不合法")
        if target["role_code"] == ROLE_SUPER and body.roleCode != ROLE_SUPER and _super_count(account_id) == 0:
            raise conflict("系统必须保留至少一个可用的超级管理员")
        changes["role_code"] = body.roleCode
    if body.statusCode is not None:
        if body.statusCode not in {"active", "inactive"}:
            raise bad_request("状态只能是 active 或 inactive")
        if account_id == principal.account_id and body.statusCode == "inactive":
            raise conflict("不能停用当前登录的账号")
        if body.statusCode == "inactive" and target["role_code"] == ROLE_SUPER and _super_count(account_id) == 0:
            raise conflict("系统必须保留至少一个可用的超级管理员")
        changes["status_code"] = body.statusCode
    if body.newPassword:
        problem = password_problem(body.newPassword)
        if problem:
            raise bad_request(problem)
        changes["password_hash"] = hash_password(body.newPassword)
    if not changes:
        raise bad_request("没有需要修改的内容")

    changes["updated_at"] = local_now()
    cols = ", ".join(f"{c} = %s" for c in changes)
    with db_cursor() as (_, cursor):
        cursor.execute(
            f"UPDATE admin_accounts SET {cols} WHERE id = %s",
            list(changes.values()) + [account_id],
        )
    if body.statusCode == "inactive" or body.newPassword:
        revoke_subject_sessions("admin", account_id)

    record_admin_action(
        principal,
        "account.update",
        "修改后台账号",
        "admin_account",
        account_id,
        f"修改账号 {target['username']}："
        + "，".join(f"{k}={v}" for k, v in changes.items() if k not in {"password_hash", "updated_at"}),
        target,
        {k: v for k, v in changes.items() if k != "password_hash"},
        client_ip(request),
    )
    return {"ok": True}
