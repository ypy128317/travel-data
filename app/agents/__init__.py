"""智能编排层（Agent Orchestration）。

设计原则（对应升级方案）：
- 只新增智能编排层与必要的工具适配层，不重写原有旅游业务。
- 原有 FastAPI API / HTTPX 模型调用 / 旅游规划逻辑全部保留，作为工具被调用。
- 本包提供：LangGraph State + Supervisor + 四个 Agent 节点 + MCP 工具层
  + 人工审批中断点 + 行程约束验证。

对外入口：
    from .workflow import run_workflow, resume_workflow, describe_graph
    from .mcp_server import build_mcp_server, TOOL_SPECS
"""

from .state import AgentState
from .tools import TOOL_SPECS, call_tool

__all__ = ["AgentState", "TOOL_SPECS", "call_tool"]
