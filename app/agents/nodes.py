"""四个 Agent 节点 + Supervisor + 行程约束验证 + 人工审批。

协作模型（对应评审截图）：
    Supervisor Agent  —— 理解意图、分配任务、协调决策
        ├── Risk Agent      天气 / 景区 / 交通风险
        ├── Route Agent     路线优化、时间计算（高德）
        ├── Budget Agent    预算分析、费用控制
        └── Itinerary Agent 行程生成、约束检查（复用原有 HTTPX 模型调用）
    人工审批 —— 写回原行程前等待用户确认

每个节点都从共享 State 读取上游结果、写入自己的结论，做到「共享状态、协作、纠错」。
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from langgraph.types import interrupt

from ..knowledge import KB
from .tools import call_tool

logger = logging.getLogger(__name__)


def _trace(agent: str, action: str, detail: str = "") -> dict[str, Any]:
    return {"agent": agent, "action": action, "detail": detail, "ts": "__NOW__"}


# ==================== Supervisor：意图识别与任务分发 ====================

async def supervisor(state: dict[str, Any]) -> dict[str, Any]:
    """理解用户意图，决定是否需要风险重排。不调模型，规则识别，稳定可控。"""
    req = state.get("request") or {}
    text = f"{req.get('rawInput') or ''} {req.get('preferences') or ''}"
    revise_words = ("改", "换", "重新", "调整", "修改", "替换", "不要", "改成", "取消")
    risk_words = ("下雨", "暴雨", "雨", "雪", "台风", "天气", "高温", "雾霾", "恶劣")

    if any(w in text for w in risk_words):
        intent = "risk_replan"
    elif any(w in text for w in revise_words):
        intent = "revise"
    else:
        intent = "new_plan"

    return {
        "intent": intent,
        "trace": [_trace("Supervisor", "intent", f"识别为 {intent}；分发给四个 Agent 协作")],
    }


# ==================== Risk Agent ====================

async def risk_agent(state: dict[str, Any]) -> dict[str, Any]:
    """拉取实时天气 + 开放状态，识别风险景点。"""
    req = state.get("request") or {}
    city = req.get("city") or ""
    days = int(req.get("days") or 3)

    weather, kb = await asyncio.gather(
        call_tool("get_weather", city=city, days=days),
        call_tool("search_kb", city=city, query=f"{city} 景点 开放时间 室内 备选", topK=4),
    )

    risks: list[dict[str, Any]] = []
    bad_days = weather.get("badDays") or []
    if bad_days:
        risks.append({
            "type": "weather",
            "level": "high",
            "dates": bad_days,
            "desc": f"检测到 {len(bad_days)} 天恶劣天气（{'、'.join(bad_days)}）",
            "advice": "户外景点替换为室内备选，并在贴士中说明调整原因",
        })
    # 知识库命中但含"闭馆/维护/修缮"字样的，作为开放风险
    if kb.get("ok"):
        for hit in kb.get("hits") or []:
            txt = hit.get("text") or ""
            if any(w in txt for w in ("闭馆", "维护", "修缮", "暂停开放")):
                risks.append({
                    "type": "opening",
                    "level": "medium",
                    "spot": hit.get("title"),
                    "desc": f"{hit.get('title')} 可能存在开放时间调整",
                    "advice": "出行前二次确认开放状态",
                })
                break

    if not risks:
        risks.append({
            "type": "none",
            "level": "low",
            "desc": "未检测到显著天气/开放风险",
            "advice": "按常规行程安排",
        })

    return {
        "weather": weather,
        "risks": risks,
        "trace": [_trace("RiskAgent", "analyze", f"天气 {len(weather.get('days') or [])} 天，风险 {len(risks)} 项")],
    }


# ==================== Route Agent ====================

async def route_agent(state: dict[str, Any]) -> dict[str, Any]:
    """用高德工具计算关键路段的真实距离与时间。"""
    req = state.get("request") or {}
    city = req.get("city") or ""
    products = await call_tool("search_products", areaId=int(req.get("areaId") or 2))
    scenics = ((products.get("products") or {}).get("scenics") or [])[:3]

    segments: list[dict[str, Any]] = []
    for i in range(len(scenics) - 1):
        a, b = scenics[i], scenics[i + 1]
        origin = a.get("latitude") and a.get("longitude")
        dest = b.get("latitude") and b.get("longitude")
        if origin and dest:
            seg = await call_tool(
                "query_route",
                origin=f"{a['longitude']},{a['latitude']}",
                destination=f"{b['longitude']},{b['latitude']}",
                mode="driving",
            )
        else:
            seg = {"ok": False, "reason": "缺少坐标"}
        segments.append({
            "from": a.get("name"),
            "to": b.get("name"),
            "distanceMeters": seg.get("distanceMeters"),
            "durationSeconds": seg.get("durationSeconds"),
            "source": seg.get("source", "高德地图（未返回）"),
        })

    ok_count = sum(1 for s in segments if s.get("distanceMeters"))
    return {
        "route": {
            "ok": True,
            "city": city,
            "segments": segments,
            "amapCalls": ok_count,
            "note": "距离/时间来自高德 REST API；无 Key 时留空，不编造 0 米 0 分钟",
        },
        "trace": [_trace("RouteAgent", "route", f"计算 {len(segments)} 段，高德成功 {ok_count} 段")],
    }


# ==================== Budget Agent ====================

async def budget_agent(state: dict[str, Any]) -> dict[str, Any]:
    """用真实商品价格做预算核查。"""
    req = state.get("request") or {}
    budget = float(req.get("budget") or 2000)
    products = await call_tool("search_products", areaId=int(req.get("areaId") or 2))
    p = products.get("products") or {}

    def prices(key: str) -> list[float]:
        out = []
        for item in p.get(key) or []:
            v = item.get("price")
            if isinstance(v, (int, float)) and v > 0:
                out.append(float(v))
        return out

    hotel = prices("hotels")
    scenic = prices("scenics")
    hotel_low = min(hotel) if hotel else None
    scenic_low = min(scenic) if scenic else None
    days = int(req.get("days") or 3)
    estimate = None
    if hotel_low is not None:
        estimate = round(hotel_low * days + (scenic_low or 0), 2)

    within = estimate is not None and estimate <= budget
    return {
        "budget": {
            "ok": True,
            "budget": budget,
            "hotelLow": hotel_low,
            "scenicLow": scenic_low,
            "estimate": estimate,
            "withinBudget": within,
            "note": "基于平台真实可售最低价估算，未取到价格时不编造",
        },
        "trace": [_trace("BudgetAgent", "budget", f"估算 {'¥'+str(estimate) if estimate else '暂无'} / 预算 ¥{budget:.0f}")],
    }


# ==================== Itinerary Agent：复用原有 HTTPX 模型调用 ====================

async def itinerary_agent(state: dict[str, Any]) -> dict[str, Any]:
    """生成行程草案：复用原有 ai.py 的 _call_qwen（HTTPX），并注入上游 Agent 结论。"""
    req = state.get("request") or {}
    risks = state.get("risks") or []
    route = state.get("route") or {}
    budget = state.get("budget") or {}

    from ..routers import ai as ai_router  # 原有 AI 能力，纯 Python 导入不会失败

    try:
        products = ai_router._collect_products(int(req.get("areaId") or 2))
        kb_text, kb_sources = ai_router._kb_context(
            req.get("city") or "",
            f"{req.get('city')} {req.get('preferences')} {req.get('days')}日 线路 景点",
            top_k=5,
        )
        weather = state.get("weather") or {}
        wx_prompt = ai_router._weather_prompt(weather)

        context = (
            f"目的地：{req.get('city')}，{req.get('days')} 天，预算 {req.get('budget')} 元，"
            f"偏好：{req.get('preferences') or '无'}。\n"
            f"用户原话：{req.get('rawInput') or ''}\n\n"
            "=== 平台真实商品 ===\n" + json.dumps(products, ensure_ascii=False) + "\n"
        )
        if kb_text:
            context += "\n=== 攻略知识 ===\n" + kb_text + "\n"
        if wx_prompt:
            context += "\n" + wx_prompt + "\n"
        # 注入其它 Agent 的协作结论，让模型据此纠错
        risk_lines = "；".join(f"{r.get('desc')}→{r.get('advice')}" for r in risks)
        context += (
            "\n=== 多 Agent 协作结论（必须采纳）===\n"
            f"风险判断：{risk_lines}\n"
            f"路线：高德计算 {route.get('amapCalls', 0)} 段真实车程，距离时间以工具结果为准，禁止编造。\n"
            f"预算：{budget.get('estimate')} 元估算，{'符合' if budget.get('withinBudget') else '超出'}用户预算。\n"
        )

        if not ai_router.DASHSCOPE_API_KEY:
            raise RuntimeError("未配置模型 Key")

        content = await ai_router._call_qwen(
            [
                {"role": "system", "content": ai_router.SYSTEM_PROMPT},
                {"role": "user", "content": context},
            ],
            max_tokens=1200 + int(req.get("days") or 3) * 400,
        )
        data = json.loads(content)
    except Exception as exc:
        logger.warning("ItineraryAgent 模型调用失败，使用本地兜底: %s", exc)
        # 兜底必须自带商品数据：若数据库也不可用，用空商品列表走 _fallback_plan，
        # 避免二次调用 _collect_products 再次抛错导致整个工作流中断。
        try:
            products_fb = ai_router._collect_products(int(req.get("areaId") or 2))
        except Exception:
            products_fb = {"hotels": [], "scenics": [], "transfers": []}
        data = ai_router._fallback_plan(
            ai_router.PlanRequest(
                areaId=int(req.get("areaId") or 2),
                city=req.get("city") or "北京",
                days=int(req.get("days") or 3),
                budget=float(req.get("budget") or 2000),
                preferences=req.get("preferences") or "",
                raw_input=req.get("rawInput") or "",
            ),
            products_fb,
        )
        data["notice"] = f"模型不可用，已用本地规划兜底（{type(exc).__name__}）"

    data["city"] = req.get("city") or data.get("city")
    data["days"] = int(req.get("days") or 3)
    data["budget"] = float(req.get("budget") or 2000)
    data["ai_powered"] = bool(data.get("ai_powered")) or not bool(data.get("notice"))
    data["agent_powered"] = True
    data["collaboration"] = {
        "risk": risks,
        "route": route.get("segments"),
        "budget": budget,
        "kb_sources": (state.get("weather") or {}).get("source"),
    }
    return {
        "itinerary": data,
        "trace": [_trace("ItineraryAgent", "generate", "生成行程草案（复用原有 HTTPX 模型调用）")],
    }


# ==================== 行程约束验证 ====================

async def validate_itinerary(state: dict[str, Any]) -> dict[str, Any]:
    """约束校验：天数、预算、风险景点是否已被处理。"""
    req = state.get("request") or {}
    plan = state.get("itinerary") or {}
    risks = state.get("risks") or []
    days = int(req.get("days") or 3)
    budget = float(req.get("budget") or 2000)

    issues: list[str] = []
    days_plan = plan.get("days_plan") or []
    if len(days_plan) != days:
        issues.append(f"天数不符：要求 {days} 天，实际 {len(days_plan)} 天")

    # 预算校验（容错：模型可能把金额写进 recommendations）
    estimate = (state.get("budget") or {}).get("estimate")
    if estimate and estimate > budget * 1.15:
        issues.append(f"预算超出：估算 ¥{estimate} > 预算 ¥{budget:.0f}")

    bad_days = set((state.get("weather") or {}).get("badDays") or [])
    if bad_days:
        # 检查恶意天气日是否仍安排了大量户外关键词
        outdoor_words = ("登山", "爬山", "公园", "观景", "徒步", "户外")
        for d in days_plan:
            date = str(d.get("date") or "")
            if any(bd in date for bd in bad_days):
                blob = json.dumps(d, ensure_ascii=False)
                if any(w in blob for w in outdoor_words):
                    issues.append(f"{date} 恶劣天气仍安排户外项目，需替换")
                    break

    passed = not issues
    return {
        "validation": {"ok": passed, "issues": issues},
        "trace": [_trace("Validator", "validate", "约束校验通过" if passed else f"发现 {len(issues)} 项问题")],
    }


# ==================== 人工审批（interrupt 中断点） ====================

async def human_approval(state: dict[str, Any]) -> dict[str, Any]:
    """写回原行程前的中断点：等待用户确认（LangGraph interrupt）。"""
    plan = state.get("itinerary") or {}
    validation = state.get("validation") or {}
    answer = interrupt({
        "type": "approval",
        "question": "是否应用这份 AI 行程方案？",
        "city": (state.get("request") or {}).get("city"),
        "days": (state.get("request") or {}).get("days"),
        "budget": (state.get("request") or {}).get("budget"),
        "validation": validation,
        "preview": {
            "days_plan": (plan.get("days_plan") or [])[:2],
            "collaboration": plan.get("collaboration"),
        },
    })
    approved = str(answer).lower() in ("yes", "y", "approve", "true", "1", "同意", "确认", "应用")
    return {
        "approval": "approved" if approved else "rejected",
        "final_plan": plan if approved else {},
        "trace": [_trace("HumanApproval", "decision", "用户确认应用" if approved else "用户拒绝")],
    }
