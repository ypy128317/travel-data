"""MCP Server：把工具适配层暴露成标准 MCP 工具。

评审方案要求「新增 MCP Server」。这里用官方 mcp SDK 的 FastMCP 构造一个
可被 stdio/SSE 挂载的服务器实例；同时提供 TOOL_SPECS 描述，供 FastAPI 路由
以 HTTP 形式列出/调用工具，方便答辩演示与前端对接。

设计：工具真正的实现只有一份（tools.py 的 call_tool），
MCP 与 LangGraph Agent 共用，避免两套逻辑不一致。
"""

from __future__ import annotations

import logging
from typing import Any

from .tools import TOOL_SPECS, call_tool

logger = logging.getLogger(__name__)

_mcp_instance = None
_mcp_error: str | None = None


def build_mcp_server():
    """构造并缓存 FastMCP 实例；mcp 未安装时返回 None（不阻断主流程）。"""
    global _mcp_instance, _mcp_error
    if _mcp_instance is not None:
        return _mcp_instance
    if _mcp_error is not None:
        return None
    try:
        # mcp 1.x 用 FastMCP；2.x 改名为 MCPServer，这里做兼容，避免版本漂移导致不可用
        try:
            from mcp.server.fastmcp import FastMCP as _Server
        except ImportError:  # mcp 2.x
            from mcp.server.mcpserver import MCPServer as _Server

        mcp = _Server("yunyou-travel-tools")

        @mcp.tool(name="get_weather", description="查询目的地逐日实时天气与恶劣天气日期")
        async def _get_weather(city: str, days: int = 3) -> dict[str, Any]:
            return await call_tool("get_weather", city=city, days=days)

        @mcp.tool(name="search_kb", description="检索旅游攻略知识库")
        async def _search_kb(city: str, query: str, topK: int = 5) -> dict[str, Any]:
            return await call_tool("search_kb", city=city, query=query, topK=topK)

        @mcp.tool(name="search_products", description="查询城市真实可售商品与最低价")
        async def _search_products(areaId: int) -> dict[str, Any]:
            return await call_tool("search_products", areaId=areaId)

        @mcp.tool(name="search_travel_supply", description="按日期一次查询六类真实旅行供给")
        async def _search_travel_supply(
            destinationAreaId: int,
            startDate: str,
            endDate: str,
            originAreaId: int | None = None,
            hotelCheckOutDate: str | None = None,
            partySize: int = 1,
        ) -> dict[str, Any]:
            return await call_tool(
                "search_travel_supply",
                destinationAreaId=destinationAreaId,
                startDate=startDate,
                endDate=endDate,
                originAreaId=originAreaId,
                hotelCheckOutDate=hotelCheckOutDate,
                partySize=partySize,
            )

        @mcp.tool(name="query_route", description="用高德地图计算路线距离与车程时间")
        async def _query_route(origin: str, destination: str, mode: str = "driving") -> dict[str, Any]:
            return await call_tool("query_route", origin=origin, destination=destination, mode=mode)

        @mcp.tool(name="check_availability", description="校验景点在指定日期的天气/开放风险")
        async def _check_availability(spot: str, date: str, weather: dict[str, Any] | None = None) -> dict[str, Any]:
            return await call_tool("check_availability", spot=spot, date=date, weather=weather)

        _mcp_instance = mcp
        return mcp
    except Exception as exc:
        _mcp_error = str(exc)
        logger.warning("MCP Server 构造失败（不影响主流程）: %s", exc)
        return None


def mcp_status() -> dict[str, Any]:
    """返回 MCP Server 状态，供路由展示。"""
    mcp = build_mcp_server()
    return {
        "available": mcp is not None,
        "error": _mcp_error,
        "toolCount": len(TOOL_SPECS),
        "tools": [t["name"] for t in TOOL_SPECS],
    }
