"""Agent 共享状态（LangGraph State）。

四个 Agent（Risk / Route / Budget / Itinerary）通过同一个 State 读写数据，
实现「共享状态、协作、纠错、执行」，而不是各自孤立地调一次大模型。
"""

from __future__ import annotations

from typing import Annotated, Any, TypedDict


def _merge_list(left: list[Any] | None, right: list[Any] | None) -> list[Any]:
    """把节点 append 的列表增量并入状态（避免后写覆盖前写）。"""
    return list(left or []) + list(right or [])


class AgentState(TypedDict, total=False):
    """工作流共享状态。

    字段说明：
    - request: 原始请求（city/areaId/days/budget/preferences/rawInput）
    - intent: Supervisor 识别出的意图（new_plan / revise / risk_replan）
    - weather: 天气工具结果
    - risks: Risk Agent 输出的风险点列表
    - route: Route Agent 输出的路线/时间分析
    - budget: Budget Agent 输出的预算核查
    - itinerary: Itinerary Agent 生成的行程草案
    - validation: 行程约束验证结果
    - approval: 人工审批状态（pending / approved / rejected）
    - final_plan: 审批通过后落定的行程
    - trace: 结构化执行步骤（供答辩演示展示 Agent 协作过程）
    - error: 工作流异常信息
    """

    request: dict[str, Any]
    intent: str
    weather: dict[str, Any]
    risks: Annotated[list[dict[str, Any]], _merge_list]
    route: dict[str, Any]
    budget: dict[str, Any]
    itinerary: dict[str, Any]
    validation: dict[str, Any]
    approval: str
    final_plan: dict[str, Any]
    trace: Annotated[list[dict[str, Any]], _merge_list]
    error: str
