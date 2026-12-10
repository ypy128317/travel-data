"""后台操作审计：所有写操作留痕。

设计原则：
- 审计失败绝不阻断业务主流程（记录不上就吞掉），避免日志表异常拖垮退款/改价。
- 只记录「人做的写操作」，系统自动流转（支付回调、自动退款规则）不记。
"""
from __future__ import annotations

import json
from typing import Any

from .database import execute
from .utils import local_now


def _json_text(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return json.dumps(value, ensure_ascii=False, default=str)[:4000]
    except Exception:
        return None


def record_admin_action(
    principal: Any,
    action_code: str,
    action_label: str = "",
    target_type: str = "",
    target_id: Any = "",
    summary: str = "",
    before: Any = None,
    after: Any = None,
    client_ip: str = "",
) -> None:
    try:
        execute(
            """INSERT INTO admin_operation_logs
               (account_id, username, role_code, action_code, action_label,
                target_type, target_id, summary, before_payload, after_payload,
                client_ip, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                int(getattr(principal, "account_id", 0) or 0),
                str(getattr(principal, "username", "") or "")[:64],
                str(getattr(principal, "role_code", "") or "")[:20],
                str(action_code)[:40],
                (action_label or action_code)[:60],
                str(target_type or "")[:30],
                str(target_id or "")[:64],
                (summary or "")[:500],
                _json_text(before),
                _json_text(after),
                (client_ip or "")[:60],
                local_now(),
            ),
        )
    except Exception:
        pass


def client_ip(request: Any) -> str:
    """优先取反向代理透传的真实 IP。"""
    try:
        forwarded = request.headers.get("x-forwarded-for") or ""
        if forwarded:
            return forwarded.split(",")[0].strip()[:60]
        return (request.client.host if request.client else "")[:60]
    except Exception:
        return ""


def ensure_log_table() -> None:
    """启动时确保审计表存在，老环境无需手工执行建表 SQL。"""
    try:
        execute(
            """CREATE TABLE IF NOT EXISTS admin_operation_logs (
                 id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
                 account_id BIGINT UNSIGNED NOT NULL DEFAULT 0,
                 username VARCHAR(64) NOT NULL DEFAULT '',
                 role_code VARCHAR(20) NOT NULL DEFAULT '',
                 action_code VARCHAR(40) NOT NULL DEFAULT '',
                 action_label VARCHAR(60) NOT NULL DEFAULT '',
                 target_type VARCHAR(30) NOT NULL DEFAULT '',
                 target_id VARCHAR(64) NOT NULL DEFAULT '',
                 summary VARCHAR(500) NOT NULL DEFAULT '',
                 before_payload JSON NULL,
                 after_payload JSON NULL,
                 client_ip VARCHAR(60) NOT NULL DEFAULT '',
                 created_at DATETIME NOT NULL,
                 PRIMARY KEY (id),
                 KEY idx_created (created_at),
                 KEY idx_action (action_code),
                 KEY idx_account (account_id)
               ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""
        )
    except Exception:
        pass
