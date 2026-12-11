"""行程分享：生成短码，别人打开只读查看，不给下单入口。"""

from __future__ import annotations

import json
import secrets
import string
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..database import db_cursor, fetch_one
from ..dependencies import get_login_user_id
from ..errors import not_found
from ..utils import local_now

router = APIRouter(prefix="/api/v1/trips", tags=["trip-share"])

_ALPHABET = string.ascii_lowercase + string.digits
_CODE_LEN = 8
_TTL_DAYS = 90


class ShareBody(BaseModel):
    plan: dict[str, Any] = Field(default_factory=dict)
    title: str = Field(default="", max_length=80)


def _make_code(length: int = _CODE_LEN) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def _plan_meta(plan: dict[str, Any]) -> tuple[str, str, int, float, str]:
    """从 plan 里抽出用于列表展示的元信息，字段命名要做多重兼容。"""
    city = str(plan.get("city") or plan.get("cityName") or plan.get("destination") or "")[:40]
    days_plan = plan.get("days_plan") or plan.get("daysPlan") or []
    days = len(days_plan) if isinstance(days_plan, list) else int(plan.get("days") or 0)
    budget = plan.get("budget") or plan.get("budgetTotal") or plan.get("budgetCeiling") or 0
    try:
        budget_val = float(budget)
    except (TypeError, ValueError):
        budget_val = 0.0

    spot_names: list[str] = []
    if isinstance(days_plan, list):
        for day in days_plan:
            if not isinstance(day, dict):
                continue
            items = day.get("items") or day.get("spots") or []
            if isinstance(items, list):
                for it in items:
                    if isinstance(it, dict):
                        name = it.get("name") or it.get("title") or it.get("spotName")
                        if name and str(name) not in spot_names:
                            spot_names.append(str(name)[:30])
                    elif isinstance(it, str) and it not in spot_names:
                        spot_names.append(it[:30])
    spots = ",".join(spot_names[:12])
    default_title = f"{city} {days}天行程" if city else f"{days}天行程"
    return city, default_title, days, budget_val, spots


@router.post("/share")
def create_trip_share(
    body: ShareBody,
    current_user_id: Annotated[int, Depends(get_login_user_id)],
) -> dict[str, Any]:
    plan = body.plan or {}
    city, default_title, days, budget, spots = _plan_meta(plan)
    title = (body.title or "").strip()[:80] or default_title
    plan_json = json.dumps(plan, ensure_ascii=False)[:60000]
    now = local_now()

    with db_cursor() as (_, cursor):
        code = ""
        for _ in range(5):
            candidate = _make_code()
            cursor.execute("SELECT id FROM trip_shares WHERE share_code = %s", (candidate,))
            if cursor.fetchone() is None:
                code = candidate
                break
        if not code:
            code = _make_code(12)
        cursor.execute(
            """
            INSERT INTO trip_shares (
                share_code, title, city, days, budget, spot_names,
                plan_json, creator_user_id, view_count, created_at, expires_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, %s, %s)
            """,
            (
                code,
                title,
                city,
                days,
                budget,
                spots,
                plan_json,
                current_user_id,
                now,
                now + timedelta(days=_TTL_DAYS),
            ),
        )
        share_id = cursor.lastrowid
    return {
        "shareId": share_id,
        "shareCode": code,
        "title": title,
        "expiresAt": (now + timedelta(days=_TTL_DAYS)).strftime("%Y-%m-%d %H:%M:%S"),
    }


@router.get("/share/{share_code}")
def get_trip_share(
    share_code: str,
) -> dict[str, Any]:
    row = fetch_one(
        """
        SELECT id, share_code, title, city, days, budget, spot_names,
               plan_json, view_count, created_at, expires_at
        FROM trip_shares
        WHERE share_code = %s
        """,
        (share_code,),
    )
    if row is None:
        raise not_found("分享不存在或已失效")

    expires_at = row.get("expires_at")
    if expires_at is not None and expires_at < local_now():
        raise not_found("分享已过期")

    try:
        plan = json.loads(row["plan_json"] or "{}")
    except (TypeError, ValueError):
        plan = {}

    with db_cursor() as (_, cursor):
        cursor.execute(
            "UPDATE trip_shares SET view_count = view_count + 1 WHERE id = %s",
            (row["id"],),
        )

    return {
        "shareCode": row["share_code"],
        "title": row["title"],
        "city": row["city"],
        "days": row["days"],
        "budget": float(row["budget"] or 0),
        "spotNames": (row["spot_names"] or "").split(",") if row["spot_names"] else [],
        "plan": plan,
        "viewCount": int(row["view_count"] or 0) + 1,
        "createdAt": str(row["created_at"]),
    }


@router.get("/share/{share_code}/meta")
def get_trip_share_meta(share_code: str) -> dict[str, Any]:
    """只要元信息，不返回整份行程，用于分享卡片预览。"""
    row = fetch_one(
        """
        SELECT share_code, title, city, days, budget, spot_names, view_count
        FROM trip_shares WHERE share_code = %s
        """,
        (share_code,),
    )
    if row is None:
        raise not_found("分享不存在或已失效")
    return {
        "shareCode": row["share_code"],
        "title": row["title"],
        "city": row["city"],
        "days": row["days"],
        "budget": float(row["budget"] or 0),
        "spotNames": (row["spot_names"] or "").split(",") if row["spot_names"] else [],
        "viewCount": int(row["view_count"] or 0),
    }
