"""一句话旅行任务接口。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from ..dependencies import get_optional_user_id
from ..travel_concierge import plan_trip_task

router = APIRouter(prefix="/api/ai", tags=["ai-trip"])


class TripTraveler(BaseModel):
    name: str = Field(default="同行者")
    preferences: str = Field(default="")


class TripRequest(BaseModel):
    message: str = Field(min_length=2, max_length=2000, description="用户一句话旅行需求")
    history: list[dict[str, str]] = Field(default_factory=list)
    travelers: list[TripTraveler] = Field(default_factory=list)


@router.post("/trip")
async def create_trip_plan(
    body: TripRequest,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> dict[str, Any]:
    """自然语言进入，返回真实供给、行程、订单草案和统一报价。"""
    user_id = get_optional_user_id(authorization)
    return await plan_trip_task(
        body.message,
        history=body.history[-8:],
        travelers=[item.model_dump() for item in body.travelers],
        user_id=user_id,
    )
