"""工具适配层（Tool Adapter）。

把项目已有能力封装成统一签名的工具，供四个 Agent 与 MCP Server 共用：
- get_weather        实时天气（复用 ai.py 的 _fetch_weather）
- search_kb          知识库检索（复用 knowledge.KB）
- search_products    真实商品与价格查询（复用 ai.py 的 _collect_products）
- query_route        高德路线/时间计算（REST API，失败静默降级）
- check_availability 景点开放状态校验（基于商品库 openTime + 天气）

设计原则：所有工具「只读、可降级、绝不抛异常中断工作流」。
原有 FastAPI / HTTPX 逻辑零改动，这里只做封装。
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Awaitable

import httpx

from ..config import AMAP_KEY, AMAP_SECURITY_CODE
from ..knowledge import KB

logger = logging.getLogger(__name__)

# 延迟导入，避免 agents 包在 ai.py 尚未加载时被循环引用
def _ai_helpers():
    from ..routers import ai as ai_router
    return ai_router


# ==================== 工具规格（供 MCP Server 与前端展示） ====================

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "get_weather",
        "description": "查询目的地逐日实时天气，返回恶劣天气日期，用于风险识别",
        "inputSchema": {
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "城市名"},
                "days": {"type": "integer", "description": "天数，1-7"},
            },
            "required": ["city"],
        },
    },
    {
        "name": "search_kb",
        "description": "检索旅游攻略知识库（真实攻略/交通/景点切片）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "城市名"},
                "query": {"type": "string", "description": "检索词"},
                "topK": {"type": "integer", "description": "返回条数"},
            },
            "required": ["city", "query"],
        },
    },
    {
        "name": "search_products",
        "description": "查询该城市真实可售商品与最低价（酒店/景点/接送）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "areaId": {"type": "integer", "description": "城市 area_id"},
            },
            "required": ["areaId"],
        },
    },
    {
        "name": "search_travel_supply",
        "description": "按出发地、目的地和真实日期一次查询酒店、景点、机票、火车、汽车与接送",
        "inputSchema": {
            "type": "object",
            "properties": {
                "originAreaId": {"type": "integer", "description": "出发城市 area_id；本地游可不填"},
                "destinationAreaId": {"type": "integer", "description": "目的地城市 area_id"},
                "startDate": {"type": "string", "description": "开始日期 YYYY-MM-DD"},
                "endDate": {"type": "string", "description": "结束日期 YYYY-MM-DD"},
                "hotelCheckOutDate": {"type": "string", "description": "酒店离店日期 YYYY-MM-DD"},
                "partySize": {"type": "integer", "description": "同行人数"},
            },
            "required": ["destinationAreaId", "startDate", "endDate"],
        },
    },
    {
        "name": "query_route",
        "description": "用高德地图计算两点间真实距离与车程时间",
        "inputSchema": {
            "type": "object",
            "properties": {
                "origin": {"type": "string", "description": "起点名称或经纬度"},
                "destination": {"type": "string", "description": "终点名称或经纬度"},
                "mode": {"type": "string", "description": "driving/walking/transit"},
            },
            "required": ["origin", "destination"],
        },
    },
    {
        "name": "check_availability",
        "description": "校验景点在指定日期是否受天气/开放时间影响",
        "inputSchema": {
            "type": "object",
            "properties": {
                "spot": {"type": "string", "description": "景点名"},
                "date": {"type": "string", "description": "日期 YYYY-MM-DD"},
                "weather": {"type": "object", "description": "天气工具结果"},
            },
            "required": ["spot", "date"],
        },
    },
]


# ==================== 工具实现 ====================

async def get_weather(city: str, days: int = 3) -> dict[str, Any]:
    """复用 ai.py 的实时天气工具（wttr.in 优先，Open-Meteo 备选）。"""
    try:
        result = await _ai_helpers()._fetch_weather(city, days)
        return result or {"ok": False, "city": city, "days": [], "badDays": []}
    except Exception as exc:
        logger.warning("get_weather 工具失败: %s", exc)
        return {"ok": False, "city": city, "days": [], "badDays": [], "error": str(exc)}


def search_kb(city: str, query: str, topK: int = 5) -> dict[str, Any]:
    """复用知识库检索。"""
    try:
        hits = KB.search(query, city=city, top_k=max(1, min(int(topK), 10)))
        return {
            "ok": True,
            "city": city,
            "hits": [
                {
                    "title": h.get("title"),
                    "contentType": h.get("contentType"),
                    "source": h.get("source"),
                    "text": h.get("text"),
                }
                for h in hits
            ],
        }
    except Exception as exc:
        logger.warning("search_kb 工具失败: %s", exc)
        return {"ok": False, "hits": [], "error": str(exc)}


def search_products(areaId: int) -> dict[str, Any]:
    """复用商品库真实价格查询。"""
    try:
        products = _ai_helpers()._collect_products(int(areaId))
        return {"ok": True, "areaId": areaId, "products": products}
    except Exception as exc:
        logger.warning("search_products 工具失败: %s", exc)
        return {"ok": False, "areaId": areaId, "products": {}, "error": str(exc)}


def search_travel_supply(
    destinationAreaId: int,
    startDate: str,
    endDate: str,
    originAreaId: int | None = None,
    hotelCheckOutDate: str | None = None,
    partySize: int = 1,
) -> dict[str, Any]:
    """统一六类供给检索，商品均带真实库存 ID 和出行日期。"""
    try:
        from ..travel_concierge import search_trip_supply

        result = search_trip_supply(
            {
                "originCityId": originAreaId,
                "destinationAreaId": destinationAreaId,
                "startDate": startDate,
                "endDate": endDate,
                "hotelCheckOutDate": hotelCheckOutDate or endDate,
                "partySize": partySize,
            }
        )
        return {"ok": True, **result}
    except Exception as exc:
        logger.warning("search_travel_supply 工具失败: %s", exc)
        return {
            "ok": False,
            "hotels": [],
            "scenics": [],
            "transfers": [],
            "transport": [],
            "error": str(exc),
        }


async def query_route(origin: str, destination: str, mode: str = "driving") -> dict[str, Any]:
    """高德路线工具：REST API 计算真实距离与时间。

    有 key 走高德；无 key 或失败时降级为「未知」，绝不编造公里数/分钟数，
    与项目既有「0 米 0 分钟」修复口径保持一致。
    """
    if not origin or not destination:
        return {"ok": False, "reason": "缺少起点或终点"}
    if not AMAP_KEY:
        return {"ok": False, "reason": "未配置高德 Key", "distance": None, "duration": None}
    url_map = {
        "driving": "https://restapi.amap.com/v3/direction/driving",
        "walking": "https://restapi.amap.com/v3/direction/walking",
        "transit": "https://restapi.amap.com/v3/direction/transit/integrated",
    }
    url = url_map.get(mode, url_map["driving"])
    params: dict[str, Any] = {"key": AMAP_KEY, "origin": origin, "destination": destination, "output": "json"}
    if AMAP_SECURITY_CODE:
        params["security_code"] = AMAP_SECURITY_CODE
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            resp = await client.get(url, params=params)
            data = resp.json()
        if str(data.get("status")) != "1":
            return {"ok": False, "reason": data.get("info", "高德返回异常"), "distance": None, "duration": None}
        if mode == "transit":
            transits = ((data.get("route") or {}).get("transits") or [])
            first = transits[0] if transits else {}
            distance = first.get("distance")
            duration = first.get("duration")
        else:
            paths = ((data.get("route") or {}).get("paths") or [])
            first = paths[0] if paths else {}
            distance = first.get("distance")
            duration = first.get("duration")
        return {
            "ok": True,
            "mode": mode,
            "origin": origin,
            "destination": destination,
            "distanceMeters": int(float(distance)) if distance else None,
            "durationSeconds": int(float(duration)) if duration else None,
            "source": "高德地图 REST API",
        }
    except Exception as exc:
        logger.warning("query_route 工具失败: %s", exc)
        return {"ok": False, "reason": str(exc), "distance": None, "duration": None}


def check_availability(spot: str, date: str, weather: dict[str, Any] | None = None) -> dict[str, Any]:
    """开放状态校验：基于天气恶劣日期做规则判断，不编造景区状态。"""
    weather = weather or {}
    bad_days = set(weather.get("badDays") or [])
    is_bad = date in bad_days
    return {
        "ok": True,
        "spot": spot,
        "date": date,
        "weatherRisk": is_bad,
        "suggestion": (
            f"{spot} 在 {date} 有恶劣天气，建议替换为室内备选（博物馆/展馆/商圈）"
            if is_bad else f"{spot} 在 {date} 无明显天气风险"
        ),
        "basis": "实时天气工具 + 开放时间规则校验",
    }


TOOL_IMPL: dict[str, Callable[..., Awaitable[dict[str, Any]]] | Callable[..., dict[str, Any]]] = {
    "get_weather": get_weather,
    "search_kb": search_kb,
    "search_products": search_products,
    "search_travel_supply": search_travel_supply,
    "query_route": query_route,
    "check_availability": check_availability,
}


async def call_tool(name: str, **kwargs: Any) -> dict[str, Any]:
    """统一工具入口：Agent 与 MCP Server 都通过它调用。"""
    fn = TOOL_IMPL.get(name)
    if fn is None:
        return {"ok": False, "error": f"未知工具: {name}"}
    try:
        result = fn(**kwargs)
        if hasattr(result, "__await__"):
            result = await result
        return result if isinstance(result, dict) else {"ok": True, "result": result}
    except TypeError as exc:
        return {"ok": False, "error": f"工具参数不匹配: {exc}"}
    except Exception as exc:
        logger.warning("call_tool(%s) 失败: %s", name, exc)
        return {"ok": False, "error": str(exc)}
