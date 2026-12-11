"""AI 管家 Agent：自然语言 → 自主选择工具 → 连续执行 → 汇总。

不是固定 if-else，而是一个最多 3 步的 ReAct 循环：
模型每步输出 {thought, action, args} 或 {final}，服务端执行工具并把观察结果喂回去，
直到模型给出最终答复。工具覆盖：查订单、自动退款、批量支付、查攻略、查天气。
所有写操作复用已有业务逻辑（refunds / orders），不另写规则。
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import time
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field

from ..database import fetch_all, fetch_one
from ..dependencies import get_login_user_id, get_optional_user_id
from ..errors import bad_request
from ..knowledge import KB
from ..travel_concierge import plan_trip_task
from ..utils import money
from .ai import ChatRequest, VisionGuideRequest, _call_qwen, _fetch_weather, ai_chat, vision_guide
from .orders import (
    OrderPayRequest,
    PaymentCallbackRequest,
    handle_payment_callback,
    pay_order,
)
from .refunds import AutoRefundBody, ai_auto_refund, ai_auto_refund_candidates

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/ai", tags=["concierge"])

TOOL_DOC = """可用工具（只能选这些）：
1. list_orders  参数 {"status":"待支付|已支付|全部"}  用途：查当前用户订单
2. refund_auto  参数 {"orderId":0,"reason":""}  用途：自动退款；orderId=0 表示让 AI 自己选最近可退订单
3. pay_pending  参数 {}  用途：把当前用户所有待支付订单全部支付掉
4. search_kb    参数 {"query":"","city":""}  用途：查旅游攻略知识库
5. check_weather 参数 {"city":"","days":3}  用途：查目的地天气
6. open_page    参数 {"page":"ai|orders|coupons|tickets|guides|map|kb"}  用途：需要用户去某个页面继续时使用
7. plan_trip    参数 {"message":"用户原话"}  用途：用户要规划/安排/去某地玩时，直接生成可下单行程"""

SYSTEM = """你是「云游旅行」的执行型 AI 管家 Agent。你能真正替用户办事，而不只是回答问题。

""" + TOOL_DOC + """

每一步只输出一个 JSON，二选一：
- 调用工具：{"thought":"为什么这么做","action":"工具名","args":{...}}
- 直接回答：{"final":"给用户的中文答复","action2":{"page":"需要跳转的页面或空"}}

规则：
- 用户说取消行程/不去了/退票 → refund_auto（orderId 可填 0 让系统自动选）
- 用户说把待支付的都付了 → 先 list_orders 确认，再 pay_pending
- 用户问订单/退款进度 → list_orders
- 用户问景点/美食/攻略 → search_kb；问天气 → check_weather
- 用户要规划、重新规划、安排几天行程 → plan_trip，message 填用户原话
- 最多 3 步，能答就直接答，不要为了用工具而用工具
- 只有拿到工具结果后，才可以声称已完成某事，严禁编造
- 工具返回「需要登录」，就直接说「请先登录账号」，然后给登录入口；
  不要把"没登录"说成"没有待支付订单/没有订单"——那是编造
- 最终答复 120 字以内，说清楚做了什么、结果如何
只输出 JSON，不要 markdown。"""

PAGE_MAP = {
    "ai": "/pages/ai/ai",
    "orders": "/pages/orders/orders",
    "coupons": "/pages/coupons/coupons",
    "tickets": "/pages/tickets/tickets",
    "guides": "/pages/guides/guides",
    "map": "/pages/map/map",
    "kb": "/pages/kb/kb",
}

STATUS_MAP = {
    "待支付": "pending_payment",
    "已支付": "paid",
    "已完成": "finished",
    "已取消": "cancelled",
    "全部": "",
}


class ConciergeBody(BaseModel):
    message: str = Field(description="用户自然语言指令")
    history: list[dict[str, str]] = Field(default_factory=list)


class AgentContext(BaseModel):
    user_id: int | None = None
    trace: list[dict[str, Any]] = Field(default_factory=list)
    final: str = ""
    action: dict[str, Any] | None = None


def _step(tool: str, label: str, detail: str, status: str = "done") -> dict[str, str]:
    return {"tool": tool, "label": label, "detail": detail, "status": status}


# ---------------- 工具实现 ----------------

def _tool_list_orders(user_id: int | None, args: dict[str, Any]) -> dict[str, Any]:
    if not user_id:
        return {"ok": False, "needLogin": True, "error": "查询订单需要登录"}
    status = STATUS_MAP.get(str(args.get("status") or "全部"), "")
    sql = "SELECT id, order_no, order_type_code, status_code, payable_amount, created_at FROM orders WHERE user_id=%s"
    params: list[Any] = [user_id]
    if status:
        sql += " AND status_code=%s"
        params.append(status)
    sql += " ORDER BY id DESC LIMIT 8"
    rows = fetch_all(sql, tuple(params)) or []
    return {
        "ok": True,
        "count": len(rows),
        "orders": [
            {
                "orderId": r["id"],
                "orderNo": r["order_no"],
                "type": r["order_type_code"],
                "status": r["status_code"],
                "amount": money(r["payable_amount"]),
            }
            for r in rows
        ],
    }


def _tool_refund(user_id: int | None, args: dict[str, Any]) -> dict[str, Any]:
    if not user_id:
        return {"ok": False, "needLogin": True, "error": "退款需要登录"}
    preview = ai_auto_refund_candidates(user_id)
    candidates = preview.get("candidates") or []
    if not candidates:
        return {"ok": False, "error": "当前没有可自动退款的已支付订单", "candidates": 0}
    wanted = int(args.get("orderId") or 0)
    chosen = next((c for c in candidates if int(c["orderId"]) == wanted), None)
    if chosen is None:
        rec = int(preview.get("recommendedOrderId") or 0)
        chosen = next((c for c in candidates if int(c["orderId"]) == rec), None) or candidates[0]
    reason = str(args.get("reason") or "行程取消，AI 自动办理")[:100]
    result = ai_auto_refund(AutoRefundBody(orderId=int(chosen["orderId"]), reason=reason), user_id)
    return {"ok": True, "chosen": chosen, "result": result}


def _tool_pay_pending(user_id: int | None, args: dict[str, Any]) -> dict[str, Any]:
    if not user_id:
        return {"ok": False, "needLogin": True, "error": "支付需要登录"}
    rows = fetch_all(
        "SELECT id, order_no, payable_amount FROM orders WHERE user_id=%s AND status_code='pending_payment' ORDER BY id DESC",
        (user_id,),
    ) or []
    if not rows:
        return {"ok": True, "paid": 0, "failed": 0, "amount": "0", "message": "没有待支付订单"}
    paid, failed, amount = 0, 0, 0.0
    for r in rows:
        try:
            res = pay_order(
                OrderPayRequest(paymentMethodCode="wechat", clientType="miniapp"),
                int(r["id"]),
                user_id,
            )
            token = (res.get("paymentPayload") or {}).get("callbackToken")
            handle_payment_callback(
                PaymentCallbackRequest(
                    paymentNo=res["paymentNo"],
                    orderId=int(r["id"]),
                    paymentMethodCode="wechat",
                    amount=res["amount"],
                    statusCode="success",
                    paidAt=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
                token,
            )
            paid += 1
            amount += float(res.get("amount") or 0)
        except Exception:
            logger.exception("AI 批量支付失败 order=%s", r["id"])
            failed += 1
    return {"ok": True, "paid": paid, "failed": failed, "amount": money(amount), "total": len(rows)}


def _tool_search_kb(user_id: int | None, args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query") or "")[:80]
    city = str(args.get("city") or "")[:20] or None
    hits = KB.search(query=query, city=city, top_k=3)
    return {
        "ok": True,
        "count": len(hits),
        "chunks": [
            {"title": h.get("title"), "source": h.get("source"), "text": (h.get("text") or "")[:160]}
            for h in hits
        ],
    }


async def _tool_weather(user_id: int | None, args: dict[str, Any]) -> dict[str, Any]:
    city = str(args.get("city") or "")[:20]
    if not city:
        return {"ok": False, "error": "缺少城市"}
    days = max(1, min(5, int(args.get("days") or 3)))
    data = await _fetch_weather(city, days)
    if not data:
        return {"ok": False, "error": "天气服务不可用"}
    return data


TOOLS = {
    "list_orders": (_tool_list_orders, False),
    "refund_auto": (_tool_refund, True),
    "pay_pending": (_tool_pay_pending, True),
    "search_kb": (_tool_search_kb, False),
    "check_weather": (_tool_weather, False),
    # plan_trip 在循环里单独处理（结果太大，不回喂模型）
    "plan_trip": (None, False),
}


def _describe(tool: str, result: dict[str, Any]) -> str:
    """把工具结果压成一句人能看懂的进度。"""
    if not result.get("ok"):
        return str(result.get("error") or "未完成")
    if tool == "list_orders":
        return "查到 %d 笔订单" % int(result.get("count") or 0)
    if tool == "refund_auto":
        r = result.get("result") or {}
        return "已退 %s 条，¥%s" % (r.get("refundCount"), r.get("refundedAmount"))
    if tool == "pay_pending":
        return "支付 %s 笔，合计 ¥%s" % (result.get("paid"), result.get("amount"))
    if tool == "search_kb":
        return "命中 %d 条攻略" % int(result.get("count") or 0)
    if tool == "check_weather":
        return str(result.get("summary") or result.get("desc") or "已获取天气")
    return "完成"


async def _act(tool: str, args: dict[str, Any], user_id: int | None) -> dict[str, Any]:
    fn, needs_login = TOOLS[tool]
    if needs_login and not user_id:
        return {"ok": False, "needLogin": True, "error": "这项操作需要先登录"}
    try:
        if tool == "check_weather":
            return await fn(user_id, args)
        return fn(user_id, args)
    except Exception as exc:
        logger.exception("工具 %s 执行失败", tool)
        return {"ok": False, "error": str(exc)[:120]}


def _plan_bookable(result: dict[str, Any], plan: dict[str, Any]) -> float | None:
    """行程的「可订合计」。优先真实报价，其次预算适配后的合计。

    注意 plan 里没有 cost.bookable 这个字段（历史上按它取过，导致永远显示 ¥—），
    也不要把 AI 估的 estimated_cost 当可订金额——那是估算，不是能下单的总额。
    """
    quote = result.get("quote") or plan.get("quote") or {}
    if isinstance(quote, dict) and quote.get("available") and quote.get("payableAmount") is not None:
        try:
            return float(quote["payableAmount"])
        except (TypeError, ValueError):
            pass
    for fit in (result.get("budgetFit"), result.get("budget_fit"), plan.get("budget_fit")):
        if isinstance(fit, dict) and fit.get("after") is not None:
            try:
                value = float(fit["after"])
                if value > 0:
                    return value
            except (TypeError, ValueError):
                continue
    cost = plan.get("cost") or {}
    if isinstance(cost, dict) and cost.get("bookable") is not None:
        try:
            return float(cost["bookable"])
        except (TypeError, ValueError):
            pass
    return None


async def _answer_without_plan(
    message: str,
    missing: list[str],
    hint: str,
    result: dict[str, Any],
) -> str:
    """规划没成功时给一句有用的话，而不是「行程生成好了：0 天」。

    最常见的是「推荐几个三天假能去的地方」这类没给目的地的问法：
    这时正确做法是回答推荐，而不是硬排一份空行程。
    """
    missing_dest = any(("目的地" in item) or ("城市" in item) for item in missing)
    if missing_dest:
        try:
            answer = await _call_qwen(
                [
                    {
                        "role": "system",
                        "content": (
                            "你是旅行顾问。用户还没定目的地，问题里给了天数/预算/同行人约束。"
                            "请用 120 字以内的口语化中文回答：给出 3 个符合约束的目的地，"
                            "每个一句「大概花多少 + 适合什么样的人」；最后一句问他想去哪座城市，"
                            "好继续排详细行程。不要编造具体票价，不要输出 JSON。"
                        ),
                    },
                    {"role": "user", "content": message},
                ],
                max_tokens=500,
                json_mode=False,
            )
            text = (answer or "").strip()
            if text:
                return text
        except Exception:
            logger.warning("无目的地的推荐回答失败，改用兜底文案", exc_info=True)
        return (
            "还没定目的地的话，告诉我你更想海边还是山里、预算大概多少，我给你挑 2-3 个；"
            "有了城市我就直接把行程排出来。"
        )
    if hint:
        return hint
    return "这次没能排出行程，换个说法再试一次？比如「杭州三天，预算 3000」。"


@router.post("/concierge")
async def ai_concierge(
    body: ConciergeBody,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> dict[str, Any]:
    """AI 管家主入口：ReAct 循环，自主调工具并执行。"""
    message = (body.message or "").strip()
    if not message:
        raise bad_request("说一句你想让我做什么，比如「行程取消了，帮我退掉」")

    user_id = get_optional_user_id(authorization)
    messages: list[dict[str, str]] = [{"role": "system", "content": SYSTEM}]
    for item in (body.history or [])[-6:]:
        role = item.get("role") if item.get("role") in ("user", "assistant") else "user"
        content = str(item.get("content") or "").strip()
        if content:
            messages.append({"role": role, "content": content[:300]})
    messages.append({"role": "user", "content": message})

    trace: list[dict[str, Any]] = []
    need_login = False
    final = ""
    action: dict[str, Any] | None = None

    for _ in range(3):
        try:
            raw = await _call_qwen(messages, max_tokens=400, json_mode=True)
            data = json.loads(raw)
        except Exception:
            logger.exception("管家推理失败")
            break

        if data.get("final"):
            final = str(data["final"])[:500]
            a2 = data.get("action2") or {}
            page = str(a2.get("page") or "") if isinstance(a2, dict) else ""
            if page in PAGE_MAP:
                action = {"type": "navigate", "url": PAGE_MAP[page]}
            break

        tool = str(data.get("action") or "")
        if tool not in TOOLS:
            break
        args = data.get("args") if isinstance(data.get("args"), dict) else {}

        # 规划是重操作：单独处理，不把整份行程 JSON 再喂回模型
        if tool == "plan_trip":
            trace.append(_step("plan_trip", "生成行程", "正在编排…"))
            try:
                result = await plan_trip_task(
                    str(args.get("message") or message),
                    history=[],
                    travelers=[],
                    user_id=user_id,
                )
            except Exception:
                logger.exception("管家规划失败")
                return {"ok": False, "needLogin": False, "reply": "规划时服务异常，稍后再试。", "trace": trace}
            result = result or {}
            plan = result.get("plan") or {}
            task = result.get("task") or {}

            # 没排出行程（最常见：用户没说目的地，只说"推荐几个地方"）：
            # 不能报"行程生成好了：0 天"，那是在骗人；改为直接回答用户的问题。
            if not result.get("ok") or not (plan.get("days_plan") or []):
                missing = [str(x) for x in (result.get("missing") or []) if x]
                hint = str(result.get("message") or "").strip()
                trace[-1] = _step("plan_trip", "生成行程", "未完成：" + (hint or "信息不足"), "warn")
                reply = await _answer_without_plan(message, missing, hint, result)
                return {
                    "ok": True,
                    "needLogin": False,
                    "reply": reply,
                    "trace": trace,
                    "action": None,
                    "plan": None,
                }

            days = len(plan.get("days_plan") or []) or int(plan.get("days") or task.get("days") or 0)
            cost = _plan_bookable(result, plan)
            cost_text = "" if cost is None else ("¥%d" % int(round(cost)))
            trace[-1] = _step(
                "plan_trip",
                "生成行程",
                "%s · %s 天 · 可订 %s" % (plan.get("city") or "", days, cost_text or "—"),
            )
            return {
                "ok": True,
                "needLogin": False,
                "reply": "行程生成好了：%s %s 天，可订 %s%s。"
                % (
                    plan.get("city") or "",
                    days,
                    cost_text or "—",
                    "" if user_id else "（登录后可一键下单）",
                ),
                "trace": trace,
                "action": {"type": "plan"},
                "plan": result,
            }

        result = await _act(tool, args, user_id)
        if result.get("needLogin"):
            need_login = True

        label = {
            "list_orders": "查询订单",
            "refund_auto": "自动退款",
            "pay_pending": "批量支付",
            "search_kb": "检索攻略",
            "check_weather": "查询天气",
        }.get(tool, tool)
        trace.append(_step(tool, label, _describe(tool, result), "done" if result.get("ok") else "warn"))
        if tool == "refund_auto" and result.get("ok"):
            r = result.get("result") or {}
            if r.get("refundCount"):
                trace.append(_step(tool, "原路退款", "¥%s · %s" % (r.get("refundedAmount"), r.get("refundChannel") or "演示通道")))
        messages.append({"role": "assistant", "content": raw})
        messages.append({"role": "user", "content": "工具结果：" + json.dumps(result, ensure_ascii=False)[:900]})

    if not final:
        # 兜底：用已有 AI 客服给一个自然回答
        try:
            ans = await ai_chat(ChatRequest(message=message), authorization)
            final = ans.get("answer") or "我暂时没能处理这个请求。"
        except Exception:
            final = "我暂时没能处理这个请求，换个说法再试一次？"

    return {
        "ok": not need_login,
        "needLogin": need_login,
        "reply": final,
        "trace": trace,
        "action": action,
    }


@router.get("/todo")
def ai_todo(
    current_user_id: Annotated[int, Depends(get_login_user_id)],
) -> dict[str, Any]:
    """AI 主动待办：登录后自动扫描「现在就能替你办掉的事」。

    这是「AI 主动」的入口：用户不用想该干嘛，打开首页就看到 AI 已经发现了什么。
    """
    items: list[dict[str, Any]] = []

    # 1. 待支付订单
    try:
        pending = fetch_one(
            """SELECT COUNT(*) AS n, COALESCE(SUM(payable_amount), 0) AS amt
               FROM orders
               WHERE user_id = %s AND status_code = 'pending_payment'""",
            (current_user_id,),
        ) or {}
        n = int(pending.get("n") or 0)
        if n:
            items.append(
                {
                    "type": "pay",
                    "icon": "💳",
                    "title": "%d 笔订单待支付" % n,
                    "detail": "合计 ¥%s" % money(pending.get("amt") or 0),
                    "cta": "AI 一键支付",
                    "message": "把待支付的订单都付了",
                }
            )
    except Exception:
        logger.exception("待办：待支付查询失败")

    # 2. 可自动退款的订单
    try:
        preview = ai_auto_refund_candidates(current_user_id)
        candidates = preview.get("candidates") or []
        if candidates:
            items.append(
                {
                    "type": "refund",
                    "icon": "💰",
                    "title": "%d 笔订单可退款" % len(candidates),
                    "detail": "最高可退 ¥%s" % (candidates[0].get("refundableAmount") or "0"),
                    "cta": "AI 自动退款",
                    "message": "行程取消了，帮我退掉",
                }
            )
    except Exception:
        logger.exception("待办：可退订单查询失败")

    # 3. 待评价订单
    try:
        review = fetch_one(
            """SELECT COUNT(*) AS n
               FROM orders o
               WHERE o.user_id = %s AND o.status_code IN ('paid', 'finished')
                 AND NOT EXISTS (
                     SELECT 1 FROM order_reviews r
                     WHERE r.order_id = o.id AND r.user_id = o.user_id
                 )""",
            (current_user_id,),
        ) or {}
        n = int(review.get("n") or 0)
        if n:
            items.append(
                {
                    "type": "review",
                    "icon": "⭐",
                    "title": "%d 笔订单待评价" % n,
                    "detail": "评价会展示在景点详情页",
                    "cta": "去评价",
                    "page": "/pages/orders/orders",
                }
            )
    except Exception:
        logger.exception("待办：待评价查询失败")

    return {"ok": True, "count": len(items), "items": items}


# ---------------- 行程沙盘推演 ----------------

def _hhmm(value: Any) -> int | None:
    try:
        parts = str(value).split(":")
        return int(parts[0]) * 60 + int(parts[1] or 0)
    except Exception:
        return None


def _hm(minutes: int) -> str:
    minutes = int(minutes)
    return "%02d:%02d" % (minutes // 60, minutes % 60)


def _dist_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


class SimulateBody(BaseModel):
    plan: dict[str, Any] = Field(default_factory=dict, description="要推演的行程对象")


@router.post("/simulate")
def simulate_trip(body: SimulateBody) -> dict[str, Any]:
    """把行程放到虚拟时间轴上跑一遍：算通勤、游玩、吃饭、闭馆，输出可行性。"""
    plan = body.plan or {}
    raw_days = plan.get("days_plan") or []
    if not raw_days:
        raise bad_request("没有可推演的行程")

    days_out: list[dict[str, Any]] = []
    all_conflicts: list[dict[str, Any]] = []
    total_walk = 0.0
    total_minutes = 0

    for di, day in enumerate(raw_days):
        cursor = 8 * 60 + 30  # 08:30 出发
        prev: tuple[float, float] | None = None
        stops: list[dict[str, Any]] = []
        walk = 0.0
        conflicts: list[dict[str, Any]] = []

        for r in day.get("recommendations") or []:
            if not r or not r.get("name"):
                continue
            name = str(r.get("name")).split("-")[0]
            lat, lng = r.get("latitude"), r.get("longitude")
            travel = 0
            if prev and lat and lng:
                d = _dist_m(prev[0], prev[1], float(lat), float(lng)) * 1.3
                if d < 2000:
                    travel = int(d / 75)   # 步行约 4.5km/h
                    walk += d
                else:
                    travel = int(d / 333) + 8  # 车行约 20km/h + 等车
            cursor += travel

            dur = int(r.get("visitMinutes") or 90)
            start, end = cursor, cursor + dur
            if start < 12 * 60 < end:
                end += 60  # 午饭
                conflicts.append({"type": "meal", "text": "%s 的午餐被挤在景点里" % name})
            if start < 18 * 60 < end:
                end += 60

            open_t = _hhmm(r.get("openTime"))
            close_t = _hhmm(r.get("closeTime"))
            if close_t and end > close_t:
                conflicts.append({
                    "type": "close",
                    "text": "%s 计划玩到 %s，但 %s 就闭馆了" % (name, _hm(end), _hm(close_t)),
                })
            elif open_t and start < open_t:
                conflicts.append({
                    "type": "early",
                    "text": "%s 还没开门（%s 开），要等 %d 分钟" % (name, _hm(open_t), open_t - start),
                })

            stops.append({
                "name": name,
                "start": _hm(start),
                "end": _hm(end),
                "travel": travel,
                "duration": dur,
            })
            cursor = end + 15
            if lat and lng:
                prev = (float(lat), float(lng))

        if cursor > 20 * 60:
            conflicts.append({"type": "late", "text": "第 %d 天排到 %s，太赶了" % (di + 1, _hm(cursor))})
        if walk > 8000:
            conflicts.append({"type": "walk", "text": "第 %d 天步行约 %.1f 公里，体力消耗大" % (di + 1, walk / 1000)})

        total_walk += walk
        total_minutes += cursor - (8 * 60 + 30)
        all_conflicts.extend(conflicts)
        days_out.append({
            "day": day.get("day") or di + 1,
            "title": day.get("title") or ("第 %d 天" % (di + 1)),
            "stops": stops,
            "conflicts": conflicts,
            "walkKm": round(walk / 1000, 1),
            "endAt": _hm(cursor),
            "intensity": min(100, round((cursor - 8 * 60 - 30) / (12 * 60) * 100)),
        })

    score = 100
    score -= len(all_conflicts) * 12
    score -= 8 if total_walk > 12000 else 0
    if total_minutes > len(raw_days) * 10 * 60:
        score -= 8
    score = max(40, min(100, score))

    if score >= 85:
        level, tone = "很稳，照着走就行", "good"
    elif score >= 70:
        level, tone = "基本可行，有 1–2 处要留意", "ok"
    else:
        level, tone = "偏赶，建议调整", "bad"

    suggestions: list[str] = []
    for c in all_conflicts[:4]:
        if c["type"] == "close":
            suggestions.append("把闭馆冲突的景点挪到当天上午")
        elif c["type"] == "late":
            suggestions.append("删掉当天最后 1 个景点，或拆到次日")
        elif c["type"] == "walk":
            suggestions.append("把步行距离远的景点换成同片区的")
        elif c["type"] == "meal":
            suggestions.append("在景点附近预留 1 小时午饭")
        elif c["type"] == "early":
            suggestions.append("把开门晚的景点往后排，先去开放早的")
    suggestions = list(dict.fromkeys(suggestions))[:4]

    budget = plan.get("budget") or 0
    # 可订合计同样取真实口径：预算适配后的 after 优先，其次才是 AI 估算
    fit = plan.get("budget_fit") if isinstance(plan.get("budget_fit"), dict) else {}
    cost = (
        float(fit.get("after") or 0)
        or (plan.get("cost") or {}).get("bookable")
        or plan.get("estimated_cost")
        or 0
    )

    return {
        "ok": True,
        "score": score,
        "level": level,
        "tone": tone,
        "days": days_out,
        "conflicts": all_conflicts,
        "conflictCount": len(all_conflicts),
        "walkKm": round(total_walk / 1000, 1),
        "budget": {"total": cost, "budget": budget},
        "suggestions": suggestions,
    }


# ---------------- AI 镜头（识景流水线） ----------------

class LensBody(BaseModel):
    image: str | None = Field(default=None, description="base64 data URL")
    spotId: int | None = Field(default=None, description="已知景点 ID（追问时传）")
    city: str = Field(default="", description="城市，用于缩小候选")
    question: str = Field(default="", description="对已识别景点的追问")
    history: list[dict[str, str]] = Field(default_factory=list, description="追问上下文")


_lens_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_LENS_TTL = 600
_LENS_MAX = 200


@router.post("/lens")
async def ai_lens(body: LensBody) -> dict[str, Any]:
    """识景统一入口：感知 → 接地 → 理解 → 行动，并把每一步的真实数据回给前端。"""
    key = ""
    if body.image:
        key = hashlib.sha256(body.image.encode("utf-8")).hexdigest()[:24]
        hit = _lens_cache.get(key)
        if hit and time.time() - hit[0] < _LENS_TTL:
            cached = json.loads(json.dumps(hit[1]))
            meta = cached.get("meta") or {}
            meta["cached"] = True
            meta["latencyMs"] = 0
            cached["meta"] = meta
            return cached

    started = time.time()
    res = await vision_guide(
        VisionGuideRequest(
            image=body.image,
            spotId=body.spotId,
            city=body.city,
            question=body.question,
            history=body.history,
        )
    )
    latency_ms = int((time.time() - started) * 1000)

    cands = res.get("candidates") or []
    kb = res.get("kb_sources") or []
    recognized = bool(res.get("recognized"))
    spot = res.get("spot") or {}

    if recognized and cands:
        ground = "命中 %d 个候选 · %s" % (len(cands), spot.get("name") or "")
    elif cands:
        ground = "库内 %d 个候选，待确认" % len(cands)
    elif spot.get("name"):
        ground = "库外景点 · 通用讲解"
    else:
        ground = "未命中，已提示重拍"

    if body.question:
        steps = [
            {"key": "recall", "label": "召回", "detail": "已锁定 %s" % (spot.get("name") or "")},
            {"key": "retrieve", "label": "检索", "detail": "%d 条攻略" % len(kb)},
            {"key": "answer", "label": "作答", "detail": "%d ms" % latency_ms},
        ]
    else:
        steps = [
            {"key": "perceive", "label": "感知", "detail": "qwen3-vl-plus · %d ms" % latency_ms},
            {"key": "ground", "label": "接地", "detail": ground},
            {"key": "understand", "label": "理解", "detail": "%d 条攻略" % len(kb)},
            {"key": "act", "label": "行动", "detail": "语音讲解 · 导航 · 买票"},
        ]

    meta = {
        "model": "qwen3-vl-plus",
        "latencyMs": latency_ms,
        "cached": False,
        "grounded": recognized,
        "confidence": res.get("confidence") or 0,
        "candidateCount": len(cands),
        "kbSourceCount": len(kb),
        "steps": steps,
    }
    res["meta"] = meta

    if key and res.get("ok") and (recognized or spot.get("name")):
        _lens_cache[key] = (time.time(), json.loads(json.dumps(res)))
        if len(_lens_cache) > _LENS_MAX:
            oldest = sorted(_lens_cache.items(), key=lambda kv: kv[1][0])[:50]
            for k, _ in oldest:
                _lens_cache.pop(k, None)

    return res
