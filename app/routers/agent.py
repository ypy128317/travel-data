"""智能编排层 HTTP 接口（新增，不改原有 AI 接口）。

提供：
- POST /api/agent/workflow/run     启动工作流（跑到人工审批中断点）
- POST /api/agent/workflow/resume  用户确认/拒绝后恢复
- GET  /api/agent/workflow/graph   查看图结构（答辩演示）
- GET  /api/agent/tools            MCP 工具清单
- POST /api/agent/tools/call       调试工具调用
- GET  /api/agent/mcp/status       MCP Server 状态
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from ..agents.mcp_server import mcp_status
from ..agents.tools import TOOL_SPECS, call_tool
from ..agents.workflow import describe_graph, resume_workflow, run_workflow
from ..dependencies import get_optional_user_id

router = APIRouter(prefix="/api/agent", tags=["agent"])


class WorkflowRunBody(BaseModel):
    city: str = Field(default="北京", description="目的地城市")
    areaId: int = Field(default=2, description="城市 area_id")
    days: int = Field(default=3, ge=1, le=7)
    budget: float = Field(default=2000, gt=0)
    preferences: str = Field(default="")
    rawInput: str = Field(default="", description="用户原始一句话，含隐含约束")


class WorkflowResumeBody(BaseModel):
    threadId: str = Field(description="工作流线程 ID")
    answer: str = Field(description="approve / reject / 同意 / 拒绝")


class ToolCallBody(BaseModel):
    name: str = Field(description="工具名")
    args: dict[str, Any] = Field(default_factory=dict, description="工具参数")


@router.post("/workflow/run")
async def agent_workflow_run(
    body: WorkflowRunBody,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    get_optional_user_id(authorization)  # 可选：登录用户携带，未登录也可演示
    return await run_workflow({
        "city": body.city,
        "areaId": body.areaId,
        "days": body.days,
        "budget": body.budget,
        "preferences": body.preferences,
        "rawInput": body.rawInput,
    })


@router.post("/workflow/resume")
async def agent_workflow_resume(body: WorkflowResumeBody) -> dict[str, Any]:
    return await resume_workflow(body.threadId, body.answer)


@router.get("/workflow/graph")
async def agent_workflow_graph() -> dict[str, Any]:
    return describe_graph()


@router.get("/tools")
async def agent_tools() -> dict[str, Any]:
    return {"ok": True, "tools": TOOL_SPECS}


@router.post("/tools/call")
async def agent_tool_call(body: ToolCallBody) -> dict[str, Any]:
    result = await call_tool(body.name, **body.args)
    return {"ok": result.get("ok", False), "result": result}


@router.get("/mcp/status")
async def agent_mcp_status() -> dict[str, Any]:
    return mcp_status()
