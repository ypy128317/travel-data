"""LangGraph 工作流编排。

图结构（对应评审截图的 Agent 架构）：
    START → Supervisor → Risk → Route → Budget → Itinerary → Validate → HumanApproval → END

关键能力：
- 共享 State：四个 Agent 读写同一状态，实现协作与纠错
- 人工审批：validate 后用 interrupt 中断，等用户确认才写回
- checkpoint：用 MemorySaver 保存中断现场，支持 resume 恢复

对外入口：
- run_workflow(request)  → 首次运行，返回待审批预览 + threadId
- resume_workflow(thread_id, answer) → 用户确认/拒绝后恢复，返回最终方案
- describe_graph() → 返回图结构，供答辩演示
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from . import nodes
from .state import AgentState

logger = logging.getLogger(__name__)

# 单个工作流实例的记忆（进程内）。答辩/演示场景足够；
# 若需跨实例持久化可替换为数据库 checkpointer。
_memory = MemorySaver()

GRAPH_NODES = [
    ("supervisor", "Supervisor Agent · 意图识别与任务分发"),
    ("risk_agent", "Risk Agent · 天气/景区/交通风险"),
    ("route_agent", "Route Agent · 高德路线与时间计算"),
    ("budget_agent", "Budget Agent · 预算分析"),
    ("itinerary_agent", "Itinerary Agent · 行程生成"),
    ("validate", "Validator · 行程约束验证"),
    ("human_approval", "HumanApproval · 人工审批中断点"),
]


def _build_graph():
    builder = StateGraph(AgentState)
    builder.add_node("supervisor", nodes.supervisor)
    builder.add_node("risk_agent", nodes.risk_agent)
    builder.add_node("route_agent", nodes.route_agent)
    builder.add_node("budget_agent", nodes.budget_agent)
    builder.add_node("itinerary_agent", nodes.itinerary_agent)
    builder.add_node("validate", nodes.validate_itinerary)
    builder.add_node("human_approval", nodes.human_approval)

    builder.add_edge(START, "supervisor")
    builder.add_edge("supervisor", "risk_agent")
    builder.add_edge("risk_agent", "route_agent")
    builder.add_edge("route_agent", "budget_agent")
    builder.add_edge("budget_agent", "itinerary_agent")
    builder.add_edge("itinerary_agent", "validate")
    # 校验发现问题时可回到 Itinerary Agent 自我纠错（最多由 max_iterations 限制）
    builder.add_conditional_edges(
        "validate",
        lambda s: "itinerary_agent" if (s.get("validation") or {}).get("ok") is False
                  and s.get("_retry", 0) < 1 else "human_approval",
        {"itinerary_agent": "itinerary_agent", "human_approval": "human_approval"},
    )
    builder.add_edge("human_approval", END)
    return builder.compile(checkpointer=_memory)


_graph = _build_graph()


def _fill_trace_ts(state: dict[str, Any]) -> dict[str, Any]:
    now = datetime.now().strftime("%H:%M:%S")
    for t in state.get("trace") or []:
        if t.get("ts") == "__NOW__":
            t["ts"] = now
    return state


def _unwrap_interrupt(result: dict[str, Any]) -> tuple[bool, Any]:
    """LangGraph interrupt 后返回值形如 {'__interrupt__': (Interrupt(...),)}。"""
    if "__interrupt__" in result:
        intr = result["__interrupt__"]
        value = intr[0].value if isinstance(intr, (list, tuple)) and intr else intr
        return True, value
    return False, None


async def run_workflow(request: dict[str, Any]) -> dict[str, Any]:
    """首次运行工作流，执行到人工审批中断点后返回。"""
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}
    initial: AgentState = {
        "request": request,
        "risks": [],
        "trace": [],
        "approval": "pending",
    }
    try:
        result = await _graph.ainvoke(initial, config=config, debug=False)
        interrupted, value = _unwrap_interrupt(result)
        if interrupted:
            return {
                "ok": True,
                "status": "pending_approval",
                "threadId": thread_id,
                "approval": value,
                "trace": _fill_trace_ts(result).get("trace", []),
                "intent": result.get("intent"),
                "risks": result.get("risks", []),
                "validation": result.get("validation", {}),
            }
        # 未触发中断（理论上不会发生）：直接返回终态
        return {
            "ok": True,
            "status": "completed",
            "threadId": thread_id,
            "plan": result.get("final_plan") or result.get("itinerary"),
            "trace": _fill_trace_ts(result).get("trace", []),
        }
    except Exception as exc:
        logger.exception("workflow 运行失败")
        return {"ok": False, "error": str(exc), "threadId": thread_id}


async def resume_workflow(thread_id: str, answer: str) -> dict[str, Any]:
    """用户确认/拒绝后恢复工作流，返回最终行程。"""
    config = {"configurable": {"thread_id": thread_id}}
    try:
        result = await _graph.ainvoke(Command(resume=answer), config=config)
        approval = result.get("approval")
        if approval == "rejected":
            return {
                "ok": True,
                "status": "rejected",
                "threadId": thread_id,
                "plan": None,
                "trace": _fill_trace_ts(result).get("trace", []),
            }
        plan = result.get("final_plan") or result.get("itinerary") or {}
        return {
            "ok": True,
            "status": "applied",
            "threadId": thread_id,
            "plan": plan,
            "trace": _fill_trace_ts(result).get("trace", []),
            "validation": result.get("validation", {}),
        }
    except Exception as exc:
        logger.exception("workflow 恢复失败")
        return {"ok": False, "error": str(exc), "threadId": thread_id}


def describe_graph() -> dict[str, Any]:
    """返回工作流结构，供答辩演示与前端展示 Agent 协作链。"""
    return {
        "ok": True,
        "framework": f"langgraph {_langgraph_version()}",
        "architecture": "Supervisor + 4 Agents + Validator + HumanApproval",
        "state": "共享 AgentState（risks/route/budget/itinerary/validation 协作）",
        "checkpoint": "MemorySaver（支持 interrupt 中断与 resume 恢复）",
        "nodes": [{"id": nid, "label": label} for nid, label in GRAPH_NODES],
        "tools": [
            "get_weather", "search_kb", "search_products", "search_travel_supply",
            "query_route", "check_availability",
        ],
    }


def _langgraph_version() -> str:
    try:
        from importlib.metadata import version
        return version("langgraph")
    except Exception:
        return "unknown"
