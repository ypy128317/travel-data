"""AI 智能行程助手：结合库内真实商品数据，用通义千问生成结构化行程。"""

from __future__ import annotations

import base64
import json
import logging
import re
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from ..config import (
    ASR_BASE_URL,
    ASR_MODEL,
    DASHSCOPE_API_KEY,
    DASHSCOPE_BASE_URL,
    MODEL_NAME,
)
from ..database import fetch_all
from ..dependencies import get_optional_user_id
from ..knowledge import KB
from ..utils import fix_mojibake

router = APIRouter(prefix="/api/ai", tags=["ai"])
logger = logging.getLogger(__name__)


def _kb_city(city: str) -> str | None:
    """把前端城市名映射到知识库城市键（如'成都市'→'成都'）。"""
    if not city:
        return None
    for kb_city in KB.cities:
        if kb_city in city or city in kb_city:
            return kb_city
    return None


def _kb_context(city: str, query: str, top_k: int = 5) -> tuple[str, list[dict[str, Any]]]:
    """检索知识库，返回(拼好的文本, 引用来源列表)。失败时静默降级为空。"""
    kb_city = _kb_city(city)
    if not kb_city:
        return "", []
    try:
        # 行程类优先线路推荐，问答类全类型
        hits = KB.search(query, city=kb_city, top_k=top_k)
        if not hits:
            return "", []
        lines = []
        for h in hits:
            lines.append(f"【{h['contentType']}｜{h['title']}｜出处:{h['source']}】\n{h['text']}")
        sources = [
            {"title": h["title"], "contentType": h["contentType"], "source": h["source"]}
            for h in hits
        ]
        return "\n\n".join(lines), sources
    except Exception:
        return "", []


def _as_list(value: Any) -> list[Any]:
    """把可能是 JSON 字符串 / list / None 的 payload 统一成 list。"""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else [parsed]
        except Exception:
            return [value]
    return [value]


# ==================== 实时天气注入（工具调用 / MCP 思路） ====================
# 免费公开天气 API（无需 Key）。国内服务器访问 api.open-meteo.com 常超时，
# 因此优先用 wttr.in（国内稳定、中文城市名直接可用），Open-Meteo 作为备选。
# 任何失败都静默降级为空，绝不让天气查询拖垮主行程生成流程。

# wttr.in 天气描述(英文) → 中文；值里含 rain/snow/storm 等关键词的视为恶劣天气
_BAD_WORDS = ("rain", "drizzle", "shower", "thunder", "storm", "snow", "sleet", "hail", "fog", "mist")
_WX_ZH = [
    ("sunny", "晴"), ("clear", "晴"), ("partly cloudy", "多云"),
    ("cloudy", "阴"), ("overcast", "阴"), ("patchy rain", "局部有雨"),
    ("light rain", "小雨"), ("moderate rain", "中雨"), ("heavy rain", "大雨"),
    ("rain", "有雨"), ("drizzle", "毛毛雨"), ("shower", "阵雨"),
    ("thunder", "雷阵雨"), ("snow", "有雪"), ("fog", "有雾"), ("mist", "薄雾"),
]


def _wx_zh(desc: str) -> tuple[str, bool]:
    d = (desc or "").strip()
    low = d.lower()
    bad = any(w in low for w in _BAD_WORDS)
    zh = d
    for key, val in _WX_ZH:
        if key in low:
            zh = val
            break
    return zh, bad


async def _fetch_wttr(city: str, days: int) -> dict[str, Any] | None:
    """主数据源：wttr.in，中文城市名直接可用。"""
    try:
        async with httpx.AsyncClient(timeout=9) as client:
            r = await client.get(
                f"https://wttr.in/{city}",
                params={"format": "j1", "lang": "zh"},
            )
            r.raise_for_status()
            data = r.json() or {}
            weather = data.get("weather") or []
            if not weather:
                return None
            out_days = []
            for day in weather[: max(1, min(int(days), 7))]:
                hourly = day.get("hourly") or []
                # 取当天出现过的天气描述，挑第一个恶劣天气作为代表
                bad_desc = None
                any_desc = None
                for h in hourly:
                    dd = ((h.get("weatherDesc") or [{}])[0].get("value") or "").strip()
                    if not dd:
                        continue
                    any_desc = any_desc or dd
                    _, bad = _wx_zh(dd)
                    if bad and not bad_desc:
                        bad_desc = dd
                raw = bad_desc or any_desc or "晴"
                zh, bad = _wx_zh(raw)
                tmin = day.get("mintempC")
                tmax = day.get("maxtempC")
                out_days.append({
                    "date": day.get("date"), "desc": zh, "bad": bad,
                    "tempMax": int(float(tmax)) if tmax not in (None, "") else None,
                    "tempMin": int(float(tmin)) if tmin not in (None, "") else None,
                })
            if not out_days:
                return None
            bad_days = [d["date"] for d in out_days if d["bad"]]
            return {
                "ok": True, "city": city, "source": "wttr.in 实时天气 API",
                "days": out_days, "badDays": bad_days,
            }
    except Exception:
        return None


async def _fetch_weather(city: str, days: int) -> dict[str, Any] | None:
    """拉取目的地逐日天气：wttr.in 优先，Open-Meteo 备选；失败返回 None。"""
    if not city:
        return None
    wx = await _fetch_wttr(city, days)
    if wx:
        return wx
    # 备选：Open-Meteo（部分网络环境可达）
    try:
        async with httpx.AsyncClient(timeout=6) as client:
            geo = await client.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": city, "count": 1, "language": "zh", "format": "json"},
            )
            geo.raise_for_status()
            results = (geo.json() or {}).get("results") or []
            if not results:
                return None
            lat, lon = results[0]["latitude"], results[0]["longitude"]
            fc = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat, "longitude": lon,
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min",
                    "timezone": "Asia/Shanghai", "forecast_days": max(1, min(int(days), 7)),
                },
            )
            fc.raise_for_status()
            daily = (fc.json() or {}).get("daily") or {}
            times = daily.get("time") or []
            codes = daily.get("weather_code") or []
            tmaxs = daily.get("temperature_2m_max") or []
            tmins = daily.get("temperature_2m_min") or []
            out_days = []
            for i, t in enumerate(times):
                code = int(codes[i]) if i < len(codes) else 0
                desc = "有雨/雪" if code >= 51 else ("阴" if code == 3 else "晴")
                bad = code >= 45
                out_days.append({
                    "date": t, "desc": desc, "bad": bad,
                    "tempMax": round(tmaxs[i]) if i < len(tmaxs) and tmaxs[i] is not None else None,
                    "tempMin": round(tmins[i]) if i < len(tmins) and tmins[i] is not None else None,
                })
            if not out_days:
                return None
            return {
                "ok": True, "city": city, "source": "Open-Meteo 实时天气 API",
                "days": out_days, "badDays": [d["date"] for d in out_days if d["bad"]],
            }
    except Exception:
        return None


def _weather_prompt(weather: dict[str, Any] | None) -> str:
    """把天气数据转成注入 prompt 的指令文本。"""
    if not weather or not weather.get("days"):
        return ""
    lines = [f"{d['date']} {d['desc']}" + (f" {d['tempMin']}~{d['tempMax']}℃" if d.get("tempMax") is not None else "") for d in weather["days"]]
    bad = weather.get("badDays") or []
    s = "【实时天气数据（工具调用获取，非静态知识库）】\n" + "\n".join(lines) + "\n"
    if bad:
        s += ("注意：以下日期有降雨/降雪/雾/雷暴等天气：" + "、".join(bad) +
              "。请把这些天的【户外景点】替换为【室内备选】（博物馆、美术馆、室内展馆、商圈、温泉、影院等），"
              "并在对应安排和小贴士里说明是因为天气原因做的调整。晴天则优先安排观景、登山、公园等户外项目。\n")
    else:
        s += "未来几天天气良好，可正常安排户外景点与观景项目，注意早晚温差。\n"
    return s


class PlanRequest(BaseModel):
    areaId: int = Field(default=2, description="目的地城市 area_id（level=2）")
    city: str = Field(default="北京", description="目的地城市名，仅用于提示词")
    days: int = Field(default=3, ge=1, le=7, description="行程天数")
    budget: float = Field(default=2000, gt=0, description="总预算（元）")
    preferences: str = Field(default="", description="偏好，如'历史文化、美食'")
    raw_input: str = Field(default="", description="用户原始一句话（用于隐式需求识别，如'带老人去三亚'）")


class ChatRequest(BaseModel):
    message: str = Field(description="用户消息")
    areaId: int = Field(default=2, description="关联城市 area_id")
    city: str = Field(default="", description="城市名（用于知识库检索）")


_ORDER_STATUS_LABEL = {
    "pending_payment": "待支付", "paid": "已支付", "in_progress": "进行中",
    "finished": "已结束", "cancelled": "已取消", "refunded": "已退款",
}
_REFUND_STATUS_LABEL = {
    "pending": "待审批", "approved": "已通过", "rejected": "已驳回", "success": "退款完成",
}
_BOOKING_STATUS_LABEL = {
    "pending_payment": "待支付", "pending": "待导游确认", "confirmed": "已确认",
    "in_service": "服务中", "completed": "已完成", "cancelled": "已取消",
    "refunding": "退款处理中",
}


def _money(value: Any) -> str:
    try:
        return f"¥{float(value or 0):.2f}"
    except (TypeError, ValueError):
        return "¥0.00"


def _short_time(value: Any) -> str:
    return str(value or "")[:16]


def _account_context(user_id: int | None) -> tuple[str, bool]:
    """登录用户本人的订单/退款/导游预约摘要；未登录返回空。

    所有查询强制 user_id 过滤，AI 看不到他人数据。
    """
    if not user_id:
        return "", False
    lines: list[str] = []
    try:
        orders = fetch_all(
            """SELECT id, order_no, order_type_code, status_code, payable_amount, created_at
               FROM orders WHERE user_id = %s
               ORDER BY created_at DESC, id DESC LIMIT 8""",
            (user_id,),
        )
        if orders:
            lines.append("【我的订单（最近 8 条）】")
            for r in orders:
                label = _ORDER_STATUS_LABEL.get(str(r["status_code"]), str(r["status_code"]))
                lines.append(
                    f"- 订单 #{r['id']}（{r['order_no']}，{r['order_type_code']}）：{label}，"
                    f"应付 {_money(r['payable_amount'])}，下单 {_short_time(r['created_at'])}"
                )

        refunds = fetch_all(
            """SELECT r.id, r.refund_request_no, r.order_id, r.status_code,
                      r.requested_amount, r.approved_amount, r.requested_at, o.order_no
               FROM refund_requests r LEFT JOIN orders o ON o.id = r.order_id
               WHERE r.user_id = %s
               ORDER BY r.requested_at DESC, r.id DESC LIMIT 8""",
            (user_id,),
        )
        if refunds:
            lines.append("【我的退款申请（最近 8 条）】")
            for r in refunds:
                label = _REFUND_STATUS_LABEL.get(str(r["status_code"]), str(r["status_code"]))
                lines.append(
                    f"- 退款 #{r['id']}（{r['refund_request_no']}，订单 #{r['order_id']}）：{label}，"
                    f"申请 {_money(r['requested_amount'])}，核准 {_money(r['approved_amount'])}，"
                    f"申请时间 {_short_time(r['requested_at'])}"
                )

        bookings = fetch_all(
            """SELECT b.id, b.booking_no, b.service_date, b.status_code, b.total_amount,
                      g.guide_name,
                      (SELECT p.status_code FROM payments p WHERE p.order_id = b.order_id
                       ORDER BY p.id DESC LIMIT 1) AS payment_status_code
               FROM guide_bookings b LEFT JOIN guides g ON g.id = b.guide_id
               WHERE b.user_id = %s
               ORDER BY b.service_date DESC, b.id DESC LIMIT 8""",
            (user_id,),
        )
        if bookings:
            lines.append("【我的导游预约（最近 8 条）】")
            for r in bookings:
                label = _BOOKING_STATUS_LABEL.get(str(r["status_code"]), str(r["status_code"]))
                guide_name = fix_mojibake(r.get("guide_name")) or "平台匹配中"
                pay_label = {"paid": "已支付", "pending": "待支付"}.get(
                    str(r.get("payment_status_code") or ""), ""
                )
                lines.append(
                    f"- 预约 #{r['id']}（{r['booking_no']}，{guide_name}）：{label}，"
                    f"服务日期 {r['service_date']}，金额 {_money(r['total_amount'])}"
                    + (f"，支付{pay_label}" if pay_label else "")
                )
    except Exception:
        return "", False
    if not lines:
        return "【我的账户】该用户目前没有订单、退款申请或导游预约记录。", True
    return "\n".join(lines), True


def _collect_products(area_id: int, limit: int = 6) -> dict[str, list[dict[str, Any]]]:
    """从库里检索该城市真实可售商品，作为 AI 的素材。

    数据库抖动/未连接时不抛异常，返回空商品列表，保证行程接口不 500。
    """
    result: dict[str, list[dict[str, Any]]] = {"hotels": [], "scenics": [], "transfers": []}
    try:
        return _collect_products_inner(area_id, limit)
    except Exception:
        logger.exception("商品查询失败，已降级为空商品列表 area_id=%s", area_id)
        return result


def _collect_products_inner(area_id: int, limit: int = 6) -> dict[str, list[dict[str, Any]]]:
    """真正的商品查询实现（可能抛数据库异常，由外层兜底）。"""
    result: dict[str, list[dict[str, Any]]] = {"hotels": [], "scenics": [], "transfers": []}
    # 酒店（房型级，可直接下单）：每个房型取未来可售最低价
    hotels = fetch_all(
        """
        SELECT rt.id AS refId, CONCAT(h.hotel_name,'-',rt.room_type_name) AS name,
               lp.price AS price, h.star_rating_code AS rating, h.address,
               h.facility_payload, rt.room_type_name
        FROM hotel_room_types rt
        JOIN hotels h ON h.id=rt.hotel_id AND h.status_code='active'
        JOIN (
            SELECT room_type_id, MIN(sale_price_amount) AS price
            FROM hotel_room_daily
            WHERE status_code='active' AND available_inventory>0 AND business_date>=CURDATE()
            GROUP BY room_type_id
        ) lp ON lp.room_type_id=rt.id
        WHERE h.area_id=%s
        ORDER BY lp.price ASC LIMIT %s
        """,
        (area_id, limit),
    )
    for h in hotels:
        result["hotels"].append(
            {
                "refId": h["refId"], "name": h["name"],
                "price": float(h["price"]), "rating": h.get("rating"),
                "tags": _as_list(h.get("facility_payload")), "address": h.get("address"),
                "type": "hotel",
            }
        )
    # 景点（票种级）：每个票种取未来可售最低价
    scenics = fetch_all(
        """
        SELECT t.id AS refId, s.id AS scenicSpotId,
               CONCAT(s.scenic_name,'-',t.ticket_type_name) AS name,
               lp.price AS price, s.rating_code AS rating,
               s.tag_payload, s.address, s.latitude, s.longitude,
               DATE_FORMAT(s.open_time,'%%H:%%i') AS open_time,
               DATE_FORMAT(s.close_time,'%%H:%%i') AS close_time
        FROM scenic_ticket_types t
        JOIN scenic_spots s ON s.id=t.scenic_spot_id AND s.status_code='active'
        JOIN (
            SELECT ticket_type_id, MIN(sale_price_amount) AS price
            FROM scenic_ticket_daily
            WHERE status_code='active' AND available_inventory>0 AND business_date>=CURDATE()
            GROUP BY ticket_type_id
        ) lp ON lp.ticket_type_id=t.id
        WHERE s.area_id=%s
        ORDER BY lp.price ASC LIMIT %s
        """,
        (area_id, limit),
    )
    for s in scenics:
        result["scenics"].append(
            {
                "refId": s["refId"], "name": s["name"],
                "price": float(s["price"]), "rating": s.get("rating"),
                "tags": _as_list(s.get("tag_payload")), "address": s.get("address"),
                "type": "scenic",
                # 开放时间：携程式行程卡片要展示（如 09:00-16:30）
                "openTime": (s.get("open_time") or "") + "-" + (s.get("close_time") or "")
                            if s.get("open_time") else "",
                # 地图打点用真实数据库坐标，避免靠城市硬编码/地理编码猜位置
                "scenicSpotId": s.get("scenicSpotId"),
                "latitude": float(s["latitude"]) if s.get("latitude") is not None else None,
                "longitude": float(s["longitude"]) if s.get("longitude") is not None else None,
            }
        )
    # 接送服务
    transfers = fetch_all(
        """
        SELECT s.id AS refId, s.service_name AS name, s.service_type_code, s.vehicle_type_code,
               s.passenger_capacity, MIN(r.price_amount) AS min_price
        FROM transfer_services s
        LEFT JOIN transfer_service_area_rules r
          ON r.transfer_service_id = s.id AND r.status_code='active'
        WHERE s.area_id=%s AND s.status_code='active'
        GROUP BY s.id, s.service_name, s.service_type_code, s.vehicle_type_code, s.passenger_capacity
        ORDER BY s.id LIMIT 4
        """,
        (area_id,),
    )
    for t in transfers:
        price = float(t["min_price"]) if t.get("min_price") is not None else None
        result["transfers"].append(
            {
                "refId": t["refId"], "name": t["name"], "price": price,
                "tags": [t.get("service_type_code"), t.get("vehicle_type_code")]
                        + ([] if price and price > 0 else ["价格需咨询"]),
                "type": "transfer",
            }
        )
    return result


def _local_infer_needs(req: "PlanRequest") -> list[dict[str, str]]:
    """本地关键词兜底：从原话/偏好里识别隐性需求（AI 不可用或漏识别时用）。"""
    text = f"{req.raw_input or ''} {req.preferences or ''}"
    rules = [
        (("老人", "长辈", "父母", "老年人", "带爸妈", "带老人"), "减少步行强度",
         "长辈同行，体力有限", "避免爬山与长距离换乘，每天打卡不超过 3 个景点，安排午休与接驳"),
        (("小孩", "儿童", "亲子", "带孩子", "带娃", "宝宝"), "亲子友好节奏",
         "带孩子出行需要照顾作息", "安排午休时段、亲子友好景点，避免过晚活动与重辣餐饮"),
        (("轮椅", "腿脚不便", "行动不便", "拄拐"), "无障碍通行",
         "行动不便需无障碍设施", "优先无障碍景点、少台阶，优先安排接驳车"),
        (("预算紧", "省钱", "学生", "穷游", "性价比", "便宜"), "性价比优先",
         "预算有限要花在刀刃上", "优先免费/低价景点与性价比酒店，避开高价项目"),
        (("怕爬山", "不想走太多", "轻松", "慢节奏", "休闲"), "轻松慢节奏",
         "用户偏好轻松不赶路", "减少每日打卡数量，优先平地景点，留足自由活动时间"),
        (("拍照", "摄影", "出片", "打卡"), "观景出片时段",
         "用户重视拍照体验", "安排观景平台，把观景项目放在光线好的时段"),
    ]
    out: list[dict[str, str]] = []
    for words, need, reason, adjusted in rules:
        hit = next((w for w in words if w in text), None)
        if hit:
            out.append({"need": need, "from": f'识别到「{hit}」', "reason": reason, "adjusted": adjusted})
        if len(out) >= 3:
            break
    return out


# ---------- 本地降级行程：按天错开主题/文案/商品，避免 N 天全是同一张票 ----------

_CITY_HIGHLIGHTS: dict[str, list[str]] = {
    "上海": ["外滩滨江", "豫园与城隍庙", "武康路梧桐街区", "南京路步行街", "陆家嘴滨江", "田子坊老弄堂"],
    "北京": ["天安门广场", "什刹海胡同", "颐和园昆明湖", "798 艺术区", "前门大街", "景山公园"],
    "三亚": ["椰梦长廊", "亚龙湾沙滩", "蜈支洲岛", "天涯镇", "后海村", "鹿回头"],
    "厦门": ["鼓浪屿", "环岛路", "曾厝垵", "沙坡尾", "中山路", "南普陀寺"],
    "成都": ["宽窄巷子", "锦里古街", "人民公园", "春熙路", "东郊记忆", "浣花溪"],
    "杭州": ["西湖断桥", "灵隐寺", "河坊街", "龙井村", "京杭大运河", "宋城"],
    "云南": ["滇池海埂", "大理古城", "丽江古城", "洱海环线", "束河古镇", "玉龙雪山远景"],
    "张家界": ["国家森林公园", "天门山", "十里画廊", "金鞭溪", "玻璃栈道", "溪布街"],
    "西安": ["城墙", "回民街", "大雁塔", "大唐不夜城", "兵马俑", "钟鼓楼"],
    "重庆": ["洪崖洞", "解放碑", "磁器口", "长江索道", "李子坝", "南山一棵树"],
    "南京": ["中山陵", "夫子庙秦淮河", "玄武湖", "老门东", "先锋书店", "总统府"],
    "青岛": ["栈桥", "八大关", "五四广场", "小麦岛", "啤酒街", "崂山"],
    "苏州": ["拙政园", "平江路", "山塘街", "金鸡湖", "虎丘", "诚品书店"],
    "广州": ["沙面", "上下九", "珠江夜游", "陈家祠", "越秀公园", "永庆坊"],
    "桂林": ["象鼻山", "两江四湖", "东西巷", "遇龙河", "十里画廊", "兴坪古镇"],
}
_DAY_THEMES = ["地标初访", "深度体验", "夜色慢游", "城市漫游", "文化寻味", "休闲拾遗", "返程留白"]
_MORNING_POOL = [
    "酒店早餐后出发，先走一段城市慢路线，感受{town}的晨间氛围",
    "睡到自然醒，从一顿{town}本地早点开始，避开人流高峰",
    "上午留给{h1}一带，边走边拍，节奏放轻",
    "先去老街或市集逛一圈，看看{town}人的日常",
    "安排一段短途接驳，把体力留给下午的重点项目",
    "不赶行程，上午在住处周边自由活动、补给休息",
    "整理行李，留半天弹性时间应对返程",
]
_EVENING_POOL = [
    "晚餐挑一家本地风味小馆，饭后沿{h1}散步消食",
    "入夜后看{town}的灯光，找一处观景位慢慢坐一会儿",
    "尝尝当地夜市与小吃，早点回酒店休息",
    "安排一顿正式的本地菜，给这天收个尾",
    "晚间不排硬性项目，自由活动或体验酒店设施",
    "沿水岸或老街夜游，拍几张夜景再回去",
    "提前收拾行李，确认次日交通，早点休息",
]


def _pick_scenic(scenics: list[dict[str, Any]], idx: int,
                 used_refs: set[Any]) -> tuple[dict[str, Any] | None, str]:
    """按天挑一个不同景点；景点不够时换同景点的不同票型，并标注体验差异。"""
    if not scenics:
        return None, ""
    groups: dict[str, list[dict[str, Any]]] = {}
    for s in scenics:
        groups.setdefault(str(s.get("name", "")).split("-")[0], []).append(s)
    keys = list(groups.keys())
    group = groups[keys[idx % len(keys)]]
    round_no = idx // len(keys)
    fresh = [x for x in group if x.get("refId") not in used_refs]
    pool = fresh or group
    spot = pool[round_no % len(pool)]
    variant = str(spot.get("name", "")).split("-", 1)[-1]
    if round_no > 0 and len(keys) > 1:
        note = f"（{variant}）"
    else:
        note = ""  # 商品全名里已含票型，不再重复
    return spot, note


def _build_local_days(req: PlanRequest, products: dict[str, list[dict[str, Any]]],
                      start: int = 1, used_refs: set[Any] | None = None) -> list[dict[str, Any]]:
    """生成本地降级行程：主题、文案、景点、票型都按天错开。"""
    scenics = products.get("scenics") or []
    hotels = products.get("hotels") or []
    used: set[Any] = set(used_refs or ())
    town = (req.city or "当地").replace("市", "")
    highlights = _CITY_HIGHLIGHTS.get(town, [f"{town}特色街区"])
    distinct_spots = len({str(s.get("name", "")).split("-")[0] for s in scenics})
    out: list[dict[str, Any]] = []
    for d in range(start, req.days + 1):
        idx = d - 1
        spot, note = _pick_scenic(scenics, idx, used)
        if spot is not None:
            used.add(spot.get("refId"))
        h1 = highlights[idx % len(highlights)]
        theme = _DAY_THEMES[idx % len(_DAY_THEMES)]
        morning = _MORNING_POOL[idx % len(_MORNING_POOL)].format(town=town, h1=h1)
        evening = _EVENING_POOL[idx % len(_EVENING_POOL)].format(town=town, h1=h1)
        if spot is not None:
            price = float(spot.get("price") or 0)
            name = str(spot.get("name", ""))
            if distinct_spots == 1:
                # 该城市只有一处可售景点：让城市街区当每天主线，避免三天都写同一个塔
                afternoon = (f"主线路：{h1} 深度慢逛与街拍；"
                             f"当日可下单 {name}（¥{price:.0f}）作为打卡项目")
            else:
                afternoon = f"重点游览 {name}（¥{price:.0f}）{note}；顺路把 {h1} 一带走透"
            recs: list[dict[str, Any]] = [spot]
            title = f"第{d}天 · {theme} · {name.split('-')[0]}"
            if distinct_spots == 1:
                title += f"（{name.split('-', 1)[-1]}）"
        else:
            afternoon = f"城市漫步：{h1} 与周边街区自由探索"
            recs = []
            title = f"第{d}天 · {theme}"
        if d == 1 and hotels:
            recs = recs + hotels[:1]
        out.append({
            "day": d, "title": title,
            "morning": morning, "afternoon": afternoon, "evening": evening,
            "recommendations": recs,
        })
    return out


def _fallback_plan(req: PlanRequest, products: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """无 Key / 调用失败时的本地降级行程，保证演示不中断。"""
    hotels = products["hotels"][:1]
    days_plan = _build_local_days(req, products)
    picked = [r for day in days_plan for r in day["recommendations"]]
    return {
        "city": req.city, "days": req.days, "budget": req.budget,
        "summary": f"为您规划{req.city}{req.days}日游（本地推荐模式），按天错开主题与体验。",
        "days_plan": days_plan,
        "hotels": hotels,
        "estimated_cost": round(sum(float(r.get("price") or 0) for r in picked), 2),
        "ai_powered": False,
        "inferred_needs": _local_infer_needs(req),  # 降级也能展示隐式需求识别
    }


def _spot_core(name: str) -> str:
    """提取景点核心名，用于叙述匹配与去重。
    例：'都江堰景区-学生票' / '都江堰景区门票（成人票）' -> '都江堰'
    """
    s = str(name or "").strip()
    for sep in ("-", "－", "—", "（", "(", "(", ")"):
        if sep in s:
            s = s.split(sep)[0]
            break
    for suf in ("景区门票", "风景区门票", "风景名胜区门票", "门票", "风景名胜区", "风景区", "景区"):
        if s.endswith(suf) and len(s) > len(suf) + 1:
            s = s[: -len(suf)]
            break
    return s.strip()


def _normalize_coords(data: dict[str, Any]) -> dict[str, Any]:
    """规范化推荐商品坐标：只有【成对且落在国内范围】的坐标才保留，否则清空。

    AI 偶尔只回传一半坐标（如 latitude 有值、longitude 为 null），或编造超出
    国境的数值。前端地图 validPlan 会因此判定整份行程无效并丢弃。这里统一清洗，
    保证传给前端的每一行坐标要么成对有效、要么都为 None（交给地理编码兜底）。
    """
    for day in data.get("days_plan") or []:
        if not isinstance(day, dict):
            continue
        for r in (day.get("recommendations") or []):
            if not isinstance(r, dict):
                continue
            try:
                lat = float(r["latitude"]) if r.get("latitude") is not None else None
                lng = float(r["longitude"]) if r.get("longitude") is not None else None
            except (TypeError, ValueError):
                lat = lng = None
            if lat is not None and lng is not None and 3 < lat < 54 and 73 < lng < 135:
                r["latitude"], r["longitude"] = lat, lng
            else:
                r["latitude"] = None
                r["longitude"] = None
            # 同步 hotels 之外的 hotel 类推荐（hotel 通常无坐标，保持 None 即可）
    return data


def _align_route_order(data: dict[str, Any]) -> dict[str, Any]:
    """兜底校正：让当天商品顺序 = 文字里景点首次出现顺序，并去掉重复景点。

    地图完全按 recommendations 顺序连线。AI 有时文字写 A→B、商品却给 B→A，
    或把同一景点两个票型都塞进来导致来回折返。这里在返回前强行对齐。
    """
    for day in data.get("days_plan") or []:
        if not isinstance(day, dict):
            continue
        recs = day.get("recommendations") or []
        if not isinstance(recs, list) or len(recs) < 2:
            continue
        narrative = " ".join(str(day.get(k) or "") for k in ("morning", "afternoon", "evening"))
        # 1) 去重：同一景点（核心名相同 / scenicSpotId 相同，或一个是另一个的子串）只保留首次
        dedup: list[dict[str, Any]] = []
        seen_names: list[str] = []
        seen_ids: set[Any] = set()
        for r in recs:
            if not isinstance(r, dict):
                continue
            core = _spot_core(r.get("name"))
            sid = r.get("scenicSpotId")
            if sid is not None and sid in seen_ids:
                continue
            hit = False
            for old in seen_names:
                if core and old and (core == old or core in old or old in core):
                    hit = True
                    break
            if hit:
                continue
            if core:
                seen_names.append(core)
            if sid is not None:
                seen_ids.add(sid)
            dedup.append(r)
        # 2) 按叙述中首次出现位置排序；没在文字里出现的保持原相对顺序、放最后
        indexed = list(enumerate(dedup))

        def sort_key(item: tuple[int, dict[str, Any]]) -> tuple[int, int]:
            i, r = item
            core = _spot_core(r.get("name"))
            pos = narrative.find(core) if core else -1
            if pos < 0 and core:
                # 文字里写简称时再找一次（如"熊猫基地" vs "成都大熊猫繁育研究基地"）
                short = core.replace("风景区", "").replace("景区", "").replace("公园", "")
                if len(short) >= 2:
                    pos = narrative.find(short)
            return (pos if pos >= 0 else 10**6, i)

        day["recommendations"] = [r for _, r in sorted(indexed, key=sort_key)]
    return data


def _force_day_count(data: dict[str, Any], req: PlanRequest,
                     products: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """兜底校正：无论 AI 返回几天，都强制 days_plan 恰好为 req.days 天。"""
    plan = data.get("days_plan") or []
    if not isinstance(plan, list):
        plan = []
    target = req.days
    # 天数不足：补的天同样按主题/商品错开，不复制硬编码模板
    if len(plan) < target:
        used = {
            r.get("refId")
            for day in plan if isinstance(day, dict)
            for r in (day.get("recommendations") or []) if isinstance(r, dict)
        }
        plan.extend(_build_local_days(req, products, start=len(plan) + 1, used_refs=used))
    # 天数超出：截断
    elif len(plan) > target:
        plan = plan[:target]
    # 重新编号，保证 day 字段连续 1..N
    for i, day in enumerate(plan, 1):
        if isinstance(day, dict):
            day["day"] = i
    data["days_plan"] = plan
    data["days"] = target
    return data


SYSTEM_PROMPT = """你是一位专业旅游规划师。基于我提供的真实商品数据，为用户生成一份结构与内容都合理的旅行行程。
严格输出 JSON（不要 markdown 代码块），格式如下：
{
  "summary": "一句话行程概述，60字以内",
  "days_plan": [
    {"day":1,"title":"第1天主题","morning":"上午安排","afternoon":"下午安排","evening":"晚上安排",
     "recommendations":[{"refId":商品ID,"name":"商品名","type":"hotel/scenic/transfer","price":数字,
       "scenicSpotId":景点ID,"latitude":纬度,"longitude":经度,"openTime":"09:00-17:00","visitMinutes":建议游玩分钟数}]}
  ],
  "hotels":[{"refId":商品ID,"name":"酒店名","type":"hotel","price":数字}],
  "estimated_cost": 预估总花费数字,
  "tips": "出行小贴士",
  "inferred_needs": [
    {"need":"识别出的隐性需求（如 减少步行强度）","from":"从用户哪句话/哪个词推断的（原话摘录，如 带老人）",
     "reason":"为什么这句话意味着这个需求（一句话解释，让用户能看懂你的推理）",
     "adjusted":"行程里为此做了什么具体调整（一句话，如 每天步行控制在3个景点内、安排接驳车）"}
  ],
  "references":["引用的攻略出处字符串，如 三亚线路推荐.md"]
}
规则：
0. 【实时数据优先】若我提供了【实时天气数据】，必须严格遵守其中的雨天/恶劣天气调整指令：有雨雪雾雷暴的日期把户外景点改为室内备选，并在安排或 tips 中说明；这是最高优先级的实时约束，优先于静态攻略里的户外推荐。
0b. 【隐式需求识别·重要】仔细读用户输入和同行者描述，从字面之外推断没说出口的约束，输出到 inferred_needs。常见映射：
   - "老人/长辈/父母(年纪大)" → 减少步行强度、避免爬山和长距离换乘、安排接驳车和午休、避开深夜转机；
   - "小孩/儿童/亲子/带孩子" → 安排午休与亲子友好景点、避免过晚活动、餐饮口味温和；
   - "轮椅/腿脚不便/行动不便" → 无障碍设施、少台阶、优先接驳；
   - "预算紧/省钱/学生" → 优先性价比商品、免费景点、避开高价项目；
   - "怕爬山/不想走太多/轻松点" → 平地景点、减少每日打卡数量；
   - "拍照/摄影/出片" → 观景平台和光线好的时段。
   只输出确实能从原话推断出的项（一般 1-3 条），不要凭空捏造；每条的 from 必须是用户原话里的词或短句，reason 要让普通用户一眼看懂推理逻辑。没有明显隐性需求时给空数组 []。
   识别出的需求必须真正体现在 days_plan 的安排里（adjusted 要与行程一致），不能只说不做。
1. 我会提供两类素材：【平台商品】(含可下单的 refId/价格) 和【旅游攻略知识】(景点特色、线路安排、交通美食等经验)。
2. recommendations 和 hotels 中的 refId、name、price 必须来自【平台商品】，不得编造；若某类商品为空则给空数组。
2b. recommendations 中 type=scenic 的商品必须原样带上平台商品里的 scenicSpotId、latitude、longitude，不要编造或估算坐标；地图要用这些真实坐标打点。若平台商品提供了 openTime，必须原样带回（行程卡片要展示开放时间）；visitMinutes 填该景点建议游玩分钟数（按常识估，如博物馆90、大型景区180-480）。
2c. 【硬性·顺序一致】每天 recommendations 里 scenic 的先后顺序，必须与该天 morning/afternoon/evening 文字中景点【首次出现的先后顺序】完全一致——文字先写熊猫基地就先列熊猫基地，后写都江堰就后列都江堰。地图完全按 recommendations 顺序连线打点，顺序不一致会导致"文字讲 A→B、地图却画 B→A"的严重错误。
2d. 【硬性·同点不重复】同一个景点（含同一景点的不同票型，如"都江堰景区-学生票"与"都江堰景区-成人票"）在一天的 recommendations 里只能出现一次；选一个最合适的票型即可。严禁把同一景点拆成多站，否则地图会来回折返、里程翻倍。
2e. 【硬性·文图一致】morning/afternoon/evening 文字里提到的【每一个景点名】，都必须且只能来自当天 recommendations 里已有的商品景点（可以用简称，如商品"成都大熊猫繁育研究基地"文字里写"熊猫基地"）。严禁在文字里出现 recommendations 之外的景点（若当天商品里没有"玉林路""人民公园"，文字里就不许写它们）。这样文字讲的每个地方，地图上都恰好有一个对应的点，用户才不会觉得"讲的和画的对不上"。
3. 每天的具体安排、游览顺序、体验亮点、注意事项，要充分吸收【旅游攻略知识】，让行程有理有据、有画面感。
4. references 填写你实际参考过的攻略出处（就是【】里"出处:"后的文件名），没有则空数组。
5. 控制总费用尽量不超过预算，结合用户偏好。
6. 只输出纯 JSON。
7. 【最重要·硬性】days_plan 必须【恰好】包含用户指定的天数 N 个对象（我会在输入中写明"行程 N 天"），
   day 编号从 1 连续排到 N，一天都不能少、也不能多。绝不允许只输出 3 天而用户要求更多天。
   即使景点素材不足，也要把每一天都排满（可安排周边小镇、深度体验、自由活动、美食探索等），
   必须保证 days_plan 数组长度 == N。"""


def _loads_ai_json(content: str) -> Any:
    """解析模型返回的 JSON：容忍 ```json 围栏、前后说明文字和尾随逗号。

    模型并不总是只输出 JSON：偶尔包一层 markdown 代码块、前面加一句
    "好的，调整如下"，或者末尾多一个逗号。直接 json.loads 会抛
    JSONDecodeError，整个 /refine 就降级成"没改成"。这里先清洗再解析。
    """
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    text = re.sub(r",\s*([}\]])", r"\1", text)
    return json.loads(text)


async def _call_qwen(messages: list[dict[str, str]], max_tokens: int = 1200,
                     json_mode: bool = True, timeout: float = 28.0) -> str:
    payload: dict[str, Any] = {
        "model": MODEL_NAME,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.7,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    # 用 AsyncClient：等待大模型响应时不阻塞事件循环，多个用户请求互不排队
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            f"{DASHSCOPE_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {DASHSCOPE_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


@router.post("/plan")
async def ai_plan(req: PlanRequest) -> dict[str, Any]:
    products = _collect_products(req.areaId)
    # 实时天气：工具调用注入（失败静默降级，不影响主流程）
    weather = await _fetch_weather(req.city, req.days)
    if not DASHSCOPE_API_KEY:
        fb = _fallback_plan(req, products)
        fb["weather"] = weather
        return fb

    # 检索旅游攻略知识库（与城市商品数据互补）
    kb_text, kb_sources = _kb_context(
        req.city, f"{req.city} {req.preferences} {req.days}日 线路 景点 行程安排", top_k=6
    )
    context = (
        f"目的地：{req.city}（areaId={req.areaId}），行程 {req.days} 天，"
        f"预算 {req.budget:.0f} 元，用户偏好：{req.preferences or '无特殊偏好'}。\n"
        f"用户原始描述（隐式需求识别的关键依据，请逐字分析其中的隐含约束）："
        f"{req.raw_input or req.preferences or '无'}。\n\n"
        "=== 平台商品（可下单，refId 来自这里）===\n"
        "可选酒店：" + json.dumps(products["hotels"], ensure_ascii=False) + "\n"
        "可选景点：" + json.dumps(products["scenics"], ensure_ascii=False) + "\n"
        "可选接送：" + json.dumps(products["transfers"], ensure_ascii=False)
    )
    if kb_text:
        context += "\n\n=== 旅游攻略知识（行程安排与体验亮点参考）===\n" + kb_text
    wx_prompt = _weather_prompt(weather)
    if wx_prompt:
        context += "\n\n" + wx_prompt
    try:
        content = await _call_qwen(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": context},
            ],
            # 每天的 days_plan + recommendations 约需 400 token，按天数动态给足，
            # 避免 5 日行程 JSON 被默认 1200 截断导致 JSONDecodeError 降级。
            max_tokens=1200 + req.days * 400,
        )
        data = _loads_ai_json(content)
        data["city"] = req.city
        data["days"] = req.days
        data["budget"] = req.budget
        data["ai_powered"] = True
        data["weather"] = weather
        data["weather_used"] = bool(wx_prompt)
        # 合并知识库引用来源（AI 自报 + 检索命中，去重）
        refs = list(data.get("references") or [])
        for s in kb_sources:
            label = s["source"]
            if label not in refs:
                refs.append(label)
        data["references"] = refs
        data["kb_sources"] = kb_sources
        # 隐式需求：AI 没给或格式不对时用本地关键词兜底，保证一定有可解释输出
        inferred = data.get("inferred_needs")
        if not isinstance(inferred, list) or not inferred:
            inferred = _local_infer_needs(req)
        else:
            cleaned = []
            for item in inferred:
                if isinstance(item, dict) and item.get("need"):
                    cleaned.append({
                        "need": str(item.get("need", ""))[:60],
                        "from": str(item.get("from", ""))[:60],
                        "reason": str(item.get("reason", ""))[:160],
                        "adjusted": str(item.get("adjusted", ""))[:160],
                    })
                if len(cleaned) >= 4:
                    break
            inferred = cleaned or _local_infer_needs(req)
        data["inferred_needs"] = inferred
        # 硬性校正：保证返回的天数严格等于用户请求天数
        data = _force_day_count(data, req, products)
        # 硬性校正：商品顺序对齐文字叙述顺序 + 去除重复景点（地图按此顺序连线）
        data = _align_route_order(data)
        data = _normalize_coords(data)
        return data
    except Exception as exc:  # 超时 / 解析失败 / 额度问题 → 降级
        fb = _fallback_plan(req, products)
        fb["weather"] = weather
        fb["notice"] = f"AI 服务暂时不可用，已切换本地推荐（{type(exc).__name__}）"
        return fb


def _align_days_to(data: dict[str, Any], ref_plan: dict[str, Any]) -> dict[str, Any]:
    """微调后对齐天数：以原行程天数为准，缺天从原行程补回，多余截断。"""
    target = int(ref_plan.get("days") or len(ref_plan.get("days_plan") or []) or 3)
    plan = data.get("days_plan") or []
    if not isinstance(plan, list):
        plan = []
    ref_days = ref_plan.get("days_plan") or []
    if len(plan) < target:
        for d in range(len(plan) + 1, target + 1):
            src = ref_days[d - 1] if d - 1 < len(ref_days) else None
            if isinstance(src, dict):
                restored = json.loads(json.dumps(src))
                restored["day"] = d
                plan.append(restored)
            else:
                plan.append({"day": d, "title": f"第{d}天", "morning": "自由活动",
                             "afternoon": "城市漫步", "evening": "品尝当地美食",
                             "recommendations": []})
    elif len(plan) > target:
        plan = plan[:target]
    for i, day in enumerate(plan, 1):
        if isinstance(day, dict):
            day["day"] = i
    data["days_plan"] = plan
    data["days"] = target
    return data


@router.post("/chat")
async def ai_chat(
    req: ChatRequest,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> dict[str, Any]:
    """自由问答：旅游/商品问答；登录后还能查询本人订单、退款、导游预约进度。"""
    if not DASHSCOPE_API_KEY:
        return {"ok": False, "answer": "未配置 AI Key，请先在 .env 配置 DASHSCOPE_API_KEY。", "ai_powered": False}
    # 可选登录：没登录也能问旅游问题；登录后才注入「本人的」业务数据
    account_ctx, account_scoped = _account_context(get_optional_user_id(authorization))
    products = _collect_products(req.areaId, limit=4)
    ctx = json.dumps(products, ensure_ascii=False)
    # 优先用前端传入的城市，否则从消息里识别
    msg_city = req.city or ""
    if not msg_city:
        for kb_city in KB.cities:
            if kb_city in req.message:
                msg_city = kb_city
                break
    kb_text, kb_sources = _kb_context(msg_city, req.message, top_k=4) if msg_city else ("", [])
    system = (
        "你是云游旅行平台的智能客服。基于提供的真实商品数据和旅游攻略知识回答用户问题，"
        "语气友好专业，回答简洁（250字内），可引用商品名、价格和攻略里的实用建议，不要编造数据。\n"
        "平台商品：" + ctx
    )
    if kb_text:
        system += "\n\n旅游攻略知识（回答的依据）：\n" + kb_text
    if account_ctx:
        system += (
            "\n\n【当前登录用户本人的业务数据（仅这些属于该用户，禁止编造其它记录）】\n"
            + account_ctx
            + "\n如果用户问自己的订单、导游是否接单、退款进度，必须只依据这里的数据回答，"
              "用中文说明状态并带上订单号/预约号；不要臆测这里没有的记录，也不要透露任何他人的数据。"
        )
    try:
        answer = await _call_qwen(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": req.message},
            ],
            max_tokens=500,
            json_mode=False,
        )
        return {
            "ok": True, "answer": answer, "ai_powered": True,
            "kb_sources": kb_sources, "accountScoped": account_scoped,
        }
    except Exception:
        logger.exception("AI 客服调用失败")
        return {"ok": False, "answer": "AI 服务暂时不可用，请稍后重试", "ai_powered": False}


# ==================== 多轮对话式改行程 ====================

class RefineRequest(BaseModel):
    plan: dict[str, Any] = Field(description="当前完整行程对象")
    message: str = Field(description="用户的修改指令")
    city: str = Field(default="", description="城市名")
    history: list[dict[str, str]] = Field(default_factory=list, description="对话历史")


REFINE_SYSTEM_PROMPT = """你是一位专业旅游规划师，正在帮用户调整一份已经生成好的旅行行程。
我会给你【当前行程】的 JSON 和用户的【修改要求】。你要输出【修改后的完整行程 JSON】。

输出格式与输入行程完全一致（保留 summary / days_plan / hotels / estimated_cost / tips / references 等字段），并额外增加两个字段：
{
  "changed_days": [被改动的天数编号数组，如 [2]],
  "changes": "一句话说明这次改了什么，40字以内"
}

铁律：
1. recommendations 和 hotels 中的 refId、name、price 必须原样来自【当前行程】中已出现的商品，绝对不要编造新的 refId 或商品名。用户要求"换掉某商品"时，只能在当前行程已有的商品里替换，或删掉，不能新增没出现过的商品。
2. 只改动用户明确提到的部分，其它天、其它安排、预算数字尽量保持不变。
3. days_plan 的天数、day 编号保持不变。
4. 每天仍含 day/title/morning/afternoon/evening/recommendations。
5. 只输出纯 JSON，不要 markdown 代码块。"""


def _valid_refs(plan: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """收集当前行程里出现过的所有合法商品，用于清洗 AI 结果，防止编造。"""
    valid: dict[str, dict[str, Any]] = {}
    for x in (plan.get("hotels") or []):
        if x and x.get("refId") is not None:
            valid[str(x["refId"])] = x
    for day in (plan.get("days_plan") or []):
        for x in (day.get("recommendations") or []):
            if x and x.get("refId") is not None:
                valid[str(x["refId"])] = x
    return valid


def _clean_refs(data: dict[str, Any], valid: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """剔除 AI 结果里 refId 不在合法集合中的商品，避免下单错配。"""
    def clean(lst: Any) -> list[Any]:
        out = []
        for x in (lst or []):
            if x and x.get("refId") is not None and str(x["refId"]) in valid:
                out.append(x)
        return out
    for day in (data.get("days_plan") or []):
        day["recommendations"] = clean(day.get("recommendations"))
    data["hotels"] = clean(data.get("hotels"))
    return data


def _fallback_refine(req: RefineRequest) -> dict[str, Any]:
    d = json.loads(json.dumps(req.plan or {}))
    d["changed_days"] = []
    d["changes"] = "AI 服务暂不可用，本次未做修改"
    d["ai_powered"] = False
    d["notice"] = "未配置 AI Key 或调用失败，行程保持原样"
    return d


@router.post("/refine")
async def ai_refine(req: RefineRequest) -> dict[str, Any]:
    """多轮改行程：把当前行程 + 用户指令 + 历史交给 AI，返回调整后的完整行程。"""
    if not DASHSCOPE_API_KEY:
        return _fallback_refine(req)
    plan = req.plan or {}
    valid = _valid_refs(plan)
    messages: list[dict[str, str]] = [{"role": "system", "content": REFINE_SYSTEM_PROMPT}]
    messages.append({"role": "system", "content": "【当前行程 JSON】\n" + json.dumps(plan, ensure_ascii=False)})
    for h in (req.history or [])[-6:]:
        if h.get("content"):
            messages.append({"role": h.get("role", "user"), "content": h["content"]})
    messages.append({"role": "user", "content": req.message})
    try:
        content = await _call_qwen(messages, max_tokens=4000, json_mode=True, timeout=90.0)
        try:
            data = _loads_ai_json(content)
        except Exception:
            # 输出被截断 / 夹带说明文字时重试一次，并明确要求"只给完整 JSON"。
            # 真实日志里失败大多是 "Expecting ',' delimiter" —— 输出在中间断掉了。
            logger.warning("refine JSON 解析失败，重试一次（输出 %s 字符）", len(content))
            retry_messages = messages + [
                {
                    "role": "user",
                    "content": "上一次输出不是完整合法的 JSON。请重新输出完整 JSON："
                               "不要解释、不要 markdown 代码块、不要在结尾省略。",
                }
            ]
            content = await _call_qwen(
                retry_messages, max_tokens=4000, json_mode=True, timeout=90.0
            )
            data = _loads_ai_json(content)
        data = _clean_refs(data, valid)
        data = _align_days_to(data, plan)
        data = _normalize_coords(data)
        data["city"] = req.city or plan.get("city", "")
        data["budget"] = plan.get("budget")
        data["ai_powered"] = True
        if not data.get("references"):
            data["references"] = plan.get("references", [])
        return data
    except Exception as exc:
        fb = _fallback_refine(req)
        logger.warning("行程微调失败: %s", exc)
        fb["notice"] = "AI 这次没给出可用的调整（可能超时或返回格式异常），已保留原行程，稍后再试一次"
        return fb


# ==================== AI 随行导游（景点 RAG 讲解） ====================

class GuideRequest(BaseModel):
    spot: str = Field(description="景点名")
    city: str = Field(default="", description="城市名")
    question: str = Field(default="", description="追问；为空则是首次讲解")
    history: list[dict[str, str]] = Field(default_factory=list, description="对话历史")
    context: str = Field(default="", description="当天行程安排原文，供知识库未覆盖城市时讲解")
    brief: bool = Field(default=False, description="现场速讲模式：用户站在景点前听，只讲一百多字")


GUIDE_SYSTEM_PROMPT = """你是景区的 AI 随行导游"小云"，正在给站在景点前的游客做现场讲解。
你要基于我提供的【景点资料】（来自平台旅游攻略知识库）来讲，语气亲切、生动、口语化，像真人导游一样。
讲解要有画面感，包含：这个景点是什么、有什么历史或传说、最值得看的点、实用的游玩小贴士。
控制在 220 字以内。资料里没有的信息不要编造具体史实，可用"据说""流传"等说法带过。
游客追问时针对问题回答，同样基于资料。"""


@router.post("/guide")
async def ai_guide(req: GuideRequest) -> dict[str, Any]:
    """AI 随行导游：用知识库 RAG 为任意景点生成讲解，支持连续追问。"""
    if not DASHSCOPE_API_KEY:
        return {"ok": False, "answer": "未配置 AI Key，无法提供随行讲解。", "ai_powered": False}
    kb_text = ""
    sources: list[dict[str, Any]] = []
    city_raw = (req.city or "").strip()
    city = _kb_city(city_raw) if city_raw else None
    query = f"{req.spot} {req.spot} 景点 介绍 特色"
    try:
        # 明确给了城市但知识库没收录（如武汉）→ 不查全库，避免拿杭州/三亚攻略冒充。
        # 只有完全没给城市时，才按景点名全库检索。
        if city_raw:
            hits = KB.search(query, city=city, top_k=4) if city else []
        else:
            hits = KB.search(query, top_k=4)
        for h in hits:
            kb_text += f"【{h['contentType']}｜{h['title']}｜出处:{h['source']}】\n{h['text']}\n\n"
            sources.append({"title": h["title"], "source": h["source"], "contentType": h["contentType"]})
    except Exception:
        pass
    system = GUIDE_SYSTEM_PROMPT
    if kb_text:
        system += "\n\n【景点资料】\n" + kb_text
    elif city_raw:
        system += (
            f"\n\n【资料情况】本站旅游攻略暂未收录「{city_raw}」的内容，知识库里没有这个城市的可靠资料。"
            "请基于通用旅游常识和下面提供的【当天行程安排】做简短讲解，开头明确说明"
            "「本站暂无该城市攻略，以下为通用讲解」。严禁引用、暗示或对比"
            "杭州、三亚、厦门、成都、张家界、云南等其它城市的具体景点。"
        )
    else:
        system += "\n\n（知识库暂无该景点资料，请用通用常识做简短介绍，并提醒游客资料有限。）"
    if (req.context or "").strip():
        system += "\n\n【当天行程安排（本次行程原文，讲解要围绕它）】\n" + req.context.strip()
    # 现场速讲：用户就站在景点前、一边看一边听，长段历史念完人已经走了
    if getattr(req, "brief", False):
        system += (
            "\n\n【现场速讲】游客正站在景点前用手机听，请把讲解压到 110~140 字："
            "第一句说清这是什么，第二句只讲一个最值得看的点，最后一句给一条实用提示。"
            "不要展开完整历史脉络，不要罗列多个小景点。"
        )
    messages: list[dict[str, str]] = [{"role": "system", "content": system}]
    for h in (req.history or [])[-6:]:
        if h.get("content"):
            messages.append({"role": h.get("role", "user"), "content": h["content"]})
    messages.append({"role": "user", "content": req.question or f"请给我讲解「{req.spot}」这个景点。"})
    try:
        answer = await _call_qwen(messages, max_tokens=500, json_mode=False)
        return {"ok": True, "answer": answer, "spot": req.spot, "ai_powered": True, "kb_sources": sources}
    except Exception:
        logger.exception("景点讲解调用失败")
        return {"ok": False, "answer": "讲解服务暂时不可用，请稍后重试", "ai_powered": False}


# ==================== 多人偏好协作规划（差异化亮点） ====================
# 痛点：家庭/朋友多人出行，各人诉求冲突（A想爬山、B想逛街、C预算紧、D带孩子），
# 现有工具多假设单一用户输入偏好。这里让每位同行者各填偏好，由 AI 生成折中方案，
# 并明确告诉每个人「保留了什么 / 让了什么 / 换来了什么」，把协作过程可视化。
# 返回结构与 /plan 完全一致，因此地图联动、下单、海报均可直接复用。

class TravelerPref(BaseModel):
    name: str = Field(default="同行者", description="同行者称呼")
    preferences: str = Field(default="", description="此人的游玩偏好或诉求")


class GroupPlanRequest(BaseModel):
    areaId: int = Field(default=2, description="目的地城市 area_id")
    city: str = Field(default="北京", description="目的地城市名")
    days: int = Field(default=3, ge=1, le=7, description="行程天数")
    budget: float = Field(default=3000, gt=0, description="总预算")
    travelers: list[TravelerPref] = Field(default_factory=list, description="同行者及各自偏好")


GROUP_SYSTEM_PROMPT = """你是一位擅长协调多人出行诉求的专业旅游规划师。多位同行者各有不同甚至冲突的偏好（如有人想爬山、有人想逛街、有人预算紧、有人带孩子），你的任务是在一份行程里尽量兼顾所有人，给出让大家都认可的折中方案。
严格输出 JSON（不要 markdown 代码块），格式如下：
{
  "summary": "一句话行程概述，60字以内，体现这是多人折中方案",
  "days_plan": [
    {"day":1,"title":"第1天主题","morning":"上午安排","afternoon":"下午安排","evening":"晚上安排",
     "recommendations":[{"refId":商品ID,"name":"商品名","type":"hotel/scenic/transfer","price":数字,
       "scenicSpotId":景点ID,"latitude":纬度,"longitude":经度,"openTime":"09:00-17:00","visitMinutes":建议游玩分钟数}]}
  ],
  "hotels":[{"refId":商品ID,"name":"酒店名","type":"hotel","price":数字}],
  "estimated_cost": 预估总花费数字,
  "tips": "给这群人的出行小贴士",
  "references":["引用的攻略出处字符串"],
  "consensus": "所有人都能共同接受的诉求，一句话，30字内",
  "compromises": [
    {"name":"同行者称呼","kept":"TA被保留满足的偏好，一句话","gaveUp":"TA做出的让步，一句话","gained":"TA换来的替代体验或补偿，一句话"}
  ],
  "balance_note": "整体如何平衡大家诉求的说明，50字内"
}
协调规则：
0. 【最重要】compromises 数组必须为每一位同行者生成一项，name 原样使用我提供的称呼，一位都不能少；每项都要真诚说明 TA 保留了什么、让步了什么、换来了什么，不要写空话。
1. 找出大家的共同点写进 consensus；对冲突的诉求用「分时段满足」「分组活动后汇合」「用相近体验替代」等手法折中，尽量让每个人的核心诉求都被照顾到。
2. 【实时数据优先】若提供了【实时天气数据】，必须遵守雨天/恶劣天气调整指令，把恶劣天气当天的户外景点换成室内备选，并在安排或 tips 中说明。
3. recommendations 和 hotels 中的 refId、name、price 必须来自【平台商品】，不得编造；某类商品为空则给空数组。
3b. recommendations 中 type=scenic 的商品必须原样带上平台商品里的 scenicSpotId、latitude、longitude，不要编造或估算坐标；地图要用这些真实坐标打点。
4. 每天的具体安排要吸收【旅游攻略知识】，让行程有理有据、有画面感；references 填实际参考的攻略出处。
5. 控制总费用尽量不超过预算，尤其照顾提出预算诉求的成员。
6. 只输出纯 JSON。
7. 【硬性】days_plan 必须【恰好】包含指定天数 N 个对象，day 从 1 连续排到 N，一天不能少也不能多；即使素材不足也要排满每天。"""


def _fallback_group_plan(req: GroupPlanRequest, products: dict[str, list[dict[str, Any]]],
                         weather: dict[str, Any] | None) -> dict[str, Any]:
    """多人协作降级：用基础行程 + 程序化生成的折中说明，保证演示不中断。"""
    base_req = PlanRequest(areaId=req.areaId, city=req.city, days=req.days,
                           budget=req.budget, preferences="多人折中")
    data = _fallback_plan(base_req, products)
    data["weather"] = weather
    data["consensus"] = "大家一起看风景、尝美食、留下美好回忆"
    data["compromises"] = [
        {
            "name": (t.name or f"同行者{i + 1}"),
            "kept": f"偏好「{t.preferences or '休闲观光'}」已纳入行程考虑",
            "gaveUp": "部分时段需与同行者共同安排",
            "gained": "体验了更丰富的整体行程",
        }
        for i, t in enumerate(req.travelers or [])
    ]
    data["balance_note"] = "AI 服务暂不可用，已按通用折中规则生成（本地推荐模式）"
    data["ai_powered"] = False
    return data


@router.post("/group-plan")
async def ai_group_plan(req: GroupPlanRequest) -> dict[str, Any]:
    """多人偏好协作规划：各同行者填偏好，AI 生成兼顾所有人的折中行程。"""
    travelers = req.travelers or []
    # 数据库临时不可用时降级为空商品，避免整个协作接口 500（不影响 AI 折中逻辑）
    try:
        products = _collect_products(req.areaId)
    except Exception:
        products = {"hotels": [], "scenics": [], "transfers": []}
    weather = await _fetch_weather(req.city, req.days)
    if not DASHSCOPE_API_KEY:
        return _fallback_group_plan(req, products, weather)

    pref_text = "\n".join(
        f"- {i + 1}. {t.name or ('同行者' + str(i + 1))}：{t.preferences or '无特别偏好'}"
        for i, t in enumerate(travelers)
    ) or "- 无具体同行者偏好"
    kb_text, kb_sources = _kb_context(
        req.city, f"{req.city} {' '.join(t.preferences for t in travelers)} {req.days}日 线路 景点 行程", top_k=6
    )
    context = (
        f"目的地：{req.city}（areaId={req.areaId}），行程 {req.days} 天，总预算 {req.budget:.0f} 元。\n\n"
        "=== 同行者及各自偏好 ===\n" + pref_text + "\n"
        "请为每一位同行者生成 compromises 中的一项，务必兼顾各方诉求。\n\n"
        "=== 平台商品（可下单，refId 来自这里）===\n"
        "可选酒店：" + json.dumps(products["hotels"], ensure_ascii=False) + "\n"
        "可选景点：" + json.dumps(products["scenics"], ensure_ascii=False) + "\n"
        "可选接送：" + json.dumps(products["transfers"], ensure_ascii=False)
    )
    if kb_text:
        context += "\n\n=== 旅游攻略知识（行程安排与体验亮点参考）===\n" + kb_text
    wx_prompt = _weather_prompt(weather)
    if wx_prompt:
        context += "\n\n" + wx_prompt
    try:
        content = await _call_qwen(
            [
                {"role": "system", "content": GROUP_SYSTEM_PROMPT},
                {"role": "user", "content": context},
            ],
            max_tokens=2000,
        )
        data = _loads_ai_json(content)
        data["city"] = req.city
        data["days"] = req.days
        data["budget"] = req.budget
        data["ai_powered"] = True
        data["weather"] = weather
        data["weather_used"] = bool(wx_prompt)
        data["travelers"] = [{"name": t.name or f"同行者{i + 1}", "preferences": t.preferences}
                             for i, t in enumerate(travelers)]
        # 复用商品校验 + 天数校正，防止编造 refId 与天数错乱
        # 注意：可信源必须是数据库真实商品 products，不能用 AI 自己的返回校验自己
        real_valid: dict[str, dict[str, Any]] = {}
        for group in (products.get("hotels") or []) + (products.get("scenics") or []) + (products.get("transfers") or []):
            if group and group.get("refId") is not None:
                real_valid[str(group["refId"])] = group
        base_req = PlanRequest(areaId=req.areaId, city=req.city, days=req.days,
                               budget=req.budget, preferences="多人折中")
        data = _clean_refs(data, real_valid)
        data = _force_day_count(data, base_req, products)
        data = _normalize_coords(data)
        # 合并知识库引用来源
        refs = list(data.get("references") or [])
        for s in kb_sources:
            if s["source"] not in refs:
                refs.append(s["source"])
        data["references"] = refs
        data["kb_sources"] = kb_sources
        return data
    except Exception as exc:
        fb = _fallback_group_plan(req, products, weather)
        fb["notice"] = f"AI 服务暂时不可用，已切换本地折中推荐（{type(exc).__name__}）"
        return fb


# ==================== 讲解语音合成（镜头识景 → 自动播报） ====================
class TtsRequest(BaseModel):
    text: str = Field(description="要播报的讲解文本，服务端会截断到 800 字以内。")
    voice: str = Field(default="Cherry", description="音色，默认 Cherry（女声）。")


_TTS_MODEL = "qwen3-tts-flash"
_TTS_ENDPOINT = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"


@router.post("/tts")
async def ai_tts(req: TtsRequest) -> dict[str, Any]:
    """把讲解文本转成语音，返回 base64 音频（小程序存本地文件播放，绕开域名白名单）。

    DashScope 给的是外部 OSS 链接，小程序真机既不允许 http、也没把该域名加进白名单，
    所以后端直接把音频下载下来转 base64 返回，前端落盘后用 InnerAudioContext 播放本地文件。
    失败时返回 ok=false 而不是抛异常：语音是增强体验，不能让识别主流程失败。
    """
    text = (req.text or "").strip()[:800]
    if not text:
        return {"ok": False, "message": "没有可播报的内容"}
    if not DASHSCOPE_API_KEY:
        return {"ok": False, "message": "语音合成未配置"}
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            resp = await client.post(
                _TTS_ENDPOINT,
                headers={
                    "Authorization": f"Bearer {DASHSCOPE_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": _TTS_MODEL,
                    "input": {"text": text, "voice": req.voice or "Cherry"},
                },
            )
            payload = resp.json()
            audio = ((payload.get("output") or {}).get("audio") or {})
            url = audio.get("url")
            if resp.status_code != 200 or not url:
                return {
                    "ok": False,
                    "message": (payload.get("message") or "语音合成失败")[:120],
                }
            # 下载真实音频并转 base64；单条讲解 wav 约 100~400KB，base64 后仍在云函数返回上限内
            audio_resp = await client.get(url, timeout=30)
            audio_resp.raise_for_status()
            raw = audio_resp.content
            if not raw:
                return {"ok": False, "message": "音频内容为空"}
            return {
                "ok": True,
                "audioBase64": base64.b64encode(raw).decode("ascii"),
                "bytes": len(raw),
                "format": "wav",
            }
    except Exception as exc:
        logger.warning("TTS 合成失败: %s", exc)
        return {"ok": False, "message": "语音合成暂时不可用"}


# ==================== 语音识别（按住说话 → 文本） ====================
class AsrRequest(BaseModel):
    audio: str = Field(default="", description="音频 base64 或 data URL（data:audio/wav;base64,...）。")
    format: str = Field(default="wav", description="音频格式：wav / mp3 / m4a。")


@router.post("/asr")
async def ai_asr(req: AsrRequest) -> dict[str, Any]:
    """把一段录音转成文字，供「按住说话」使用。

    走 DashScope 兼容端点的 qwen3-asr-flash：input_audio 只认 data URL，
    传纯 base64 会被当成 URL 解析而报 400，所以这里统一补成 data:audio/...;base64,。
    """
    audio = (req.audio or "").strip()
    if not audio:
        return {"ok": False, "text": "", "message": "没有音频"}
    if not DASHSCOPE_API_KEY:
        return {"ok": False, "text": "", "message": "语音识别未配置"}
    data = audio if audio.startswith("data:") else (
        f"data:audio/{req.format or 'wav'};base64,{audio}"
    )
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                ASR_BASE_URL + "/chat/completions",
                headers={
                    "Authorization": f"Bearer {DASHSCOPE_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": ASR_MODEL,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "input_audio", "input_audio": {"data": data}}
                            ],
                        }
                    ],
                },
            )
            payload = resp.json()
        if resp.status_code != 200:
            message = ((payload.get("error") or {}).get("message")
                       or payload.get("message") or "识别失败")
            logger.warning("ASR 失败: %s", str(message)[:200])
            return {"ok": False, "text": "", "message": str(message)[:120]}
        text = (
            ((payload.get("choices") or [{}])[0].get("message", {}) or {}).get("content")
            or ""
        ).strip()
        return {"ok": True, "text": text}
    except Exception as exc:
        logger.warning("ASR 调用异常: %s", exc)
        return {"ok": False, "text": "", "message": "语音识别暂时不可用"}


# ==================== 镜头识景（拍照 → 视觉识别 → 库内核对 → 讲解） ====================
class VisionGuideRequest(BaseModel):
    image: str | None = Field(default=None, description="拍照图片的 base64 data URL（data:image/jpeg;base64,...）。")
    spotId: int | None = Field(default=None, description="直接指定库内景点 ID，跳过视觉识别。")
    city: str = Field(default="", description="城市名，用于缩小候选范围。")


_VISION_MODEL = "qwen3-vl-plus"


def _match_spots(names: list[str], city: str = "") -> list[dict[str, Any]]:
    """把视觉模型给出的景点名候选与库内景点模糊匹配，返回可点击候选。

    视觉模型常说「XX入口」「XX度假区」这类带后缀的名字，库里是「XX」，
    所以用 2~6 字的滑窗片段做 LIKE，再按命中片段数 + 城市一致度排序。
    """
    if not names:
        return []
    suffixes = ("入口", "度假区", "景区", "公园", "风景区", "旅游区", "大门", "园区")
    frags: list[str] = []
    for n in names[:6]:
        key = (n or "").strip()
        for suf in suffixes:
            key = key.replace(suf, "")
        key = key.strip()
        if len(key) >= 2:
            frags.append(key)
        # 再切一段连续 2~6 字的核心词，容忍前后缀差异
        for size in (6, 5, 4, 3, 2):
            if len(key) >= size:
                frags.append(key[:size])
    frags = list(dict.fromkeys(f for f in frags if len(f) >= 2))[:12]
    if not frags:
        return []

    params: list[Any] = list(frags)
    where = "s.status_code = 'active' AND (" + " OR ".join("s.scenic_name LIKE %s" for _ in frags) + ")"
    rows = fetch_all(
        f"""
        SELECT s.id, s.scenic_name, s.area_id, s.cover_image_url,
               (SELECT a.area_name FROM areas a WHERE a.id = s.area_id) AS area_name
        FROM scenic_spots s
        WHERE {where}
        LIMIT 200
        """,
        tuple(params),
    )
    kb_city = _kb_city(city) if city else None
    scored: list[tuple[int, int, dict[str, Any]]] = []
    for r in rows:
        name = r["scenic_name"] or ""
        hit = sum(1 for f in frags if f in name)
        if hit <= 0:
            continue
        city_bonus = 1 if (kb_city and (kb_city in name or kb_city in (r["area_name"] or ""))) else 0
        scored.append((hit + city_bonus, city_bonus, {
            "id": int(r["id"]),
            "name": name,
            "city": r["area_name"] or "",
            "cover": r["cover_image_url"] or "",
        }))
    scored.sort(key=lambda x: (-x[0], x[1], x[2]["id"]))
    return [item for _, _, item in scored[:8]]


@router.post("/vision-guide")
async def vision_guide(req: VisionGuideRequest) -> dict[str, Any]:
    """AI 镜头识景：拍照 → 视觉模型识别画面 → 与平台景点库核对 → 生成讲解。

    识别不出来时不硬编，返回候选让用户点选；库外景点走通用讲解并明确标注来源。
    讲解复用 /guide 的知识库 RAG 逻辑，前端拿到后可直接语音播报。
    """
    scene = ""
    candidates: list[dict[str, Any]] = []
    spot: dict[str, Any] | None = None
    confidence = 0.0
    vision_names: list[str] = []

    # 1) 指定景点：直接查库
    if req.spotId:
        rows = fetch_all(
            """SELECT s.id, s.scenic_name, s.area_id, s.cover_image_url,
                      (SELECT a.area_name FROM areas a WHERE a.id = s.area_id) AS area_name
               FROM scenic_spots s WHERE s.id = %s AND s.status_code = 'active'""",
            (req.spotId,),
        )
        if rows:
            r = rows[0]
            spot = {"id": int(r["id"]), "name": r["scenic_name"],
                    "city": r["area_name"] or "", "cover": r["cover_image_url"] or ""}
            confidence = 1.0
            candidates = [spot]

    # 2) 图片：视觉模型识别
    elif req.image:
        image = req.image
        if not image.startswith("data:image/"):
            return {"ok": True, "recognized": False, "answer": "图片格式不对，请重新拍一张", "candidates": []}
        if not DASHSCOPE_API_KEY:
            return {"ok": True, "recognized": False, "answer": "未配置 AI Key，无法识图", "candidates": []}
        prompt = (
            "你在帮游客识别眼前的景点。仔细观察图片，判断这是哪里。"
            "严格输出 JSON：{\"scene\":\"画面里看到的景象，30字内\","
            "\"names\":[\"最可能的景点名\",\"其他可能的景点名\"],\"confidence\":0到1的数字}。"
            "只输出 JSON，不要 markdown。"
        )
        try:
            async with httpx.AsyncClient(timeout=40) as client:
                resp = await client.post(
                    f"{DASHSCOPE_BASE_URL}/chat/completions",
                    headers={"Authorization": f"Bearer {DASHSCOPE_API_KEY}", "Content-Type": "application/json"},
                    json={
                        "model": _VISION_MODEL,
                        "messages": [{
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {"type": "image_url", "image_url": {"url": image}},
                            ],
                        }],
                        "max_tokens": 300,
                        "temperature": 0.2,
                    },
                )
            raw = resp.json()["choices"][0]["message"]["content"]
            # 模型偶尔带 ```json 包裹，剥掉
            raw = raw.strip().replace("```json", "").replace("```", "").strip()
            data = json.loads(raw)
            scene = str(data.get("scene") or "")[:120]
            confidence = float(data.get("confidence") or 0)
            vision_names = [str(x) for x in (data.get("names") or []) if x][:6]
        except Exception as exc:
            logger.warning("视觉识别失败: %s", exc)
            return {
                "ok": True, "recognized": False, "answer": "没看清这张图，换个角度再拍一张试试",
                "scene": "", "candidates": [], "confidence": 0,
            }

        candidates = _match_spots(vision_names, req.city)
        if candidates:
            spot = candidates[0]

    else:
        return {"ok": True, "recognized": False, "answer": "请拍一张景点照片", "candidates": []}

    # 3) 命中库内景点 → 复用 /guide 生成讲解
    if spot:
        # 讲解必须用「这个景点自己所在的城市」，不能用客户端传进来的城市。
        # 用错城市会拿别的城市的攻略去讲，模型看到不一致就会开口纠正用户
        # （"您可能记错了哦～亚龙湾其实在三亚"），实测每一张图都会这样。
        guide_city = (spot.get("city") or "").strip() if isinstance(spot, dict) else ""
        guided = await ai_guide(GuideRequest(
            spot=spot["name"], city=guide_city,
            question="", history=[], context="", brief=True,
        ))
        answer = guided.get("answer") or ""
        return {
            "ok": True,
            "recognized": bool(req.spotId) or confidence >= 0.4,
            "spot": spot,
            "answer": answer,
            "scene": scene,
            "confidence": confidence,
            "candidates": candidates,
            "visionCandidates": candidates,
            "sources": guided.get("kb_sources") or [],
            "kb_sources": guided.get("kb_sources") or [],
        }

    # 4) 库里没匹配到，但模型有高置信名字：直接用它做通用讲解（明确标注未收录）
    if vision_names and confidence >= 0.55:
        guess = vision_names[0]
        # 库里没有这个景点，就不知道它在哪个城市。此时绝不能拿 req.city 当它的城市，
        # 否则讲解会变成"你拍的不是这里的，这里应该是XX"。
        guided = await ai_guide(GuideRequest(
            spot=guess, city="", question="", history=[], context="", brief=True,
        ))
        return {
            "ok": True,
            "recognized": False,
            "spot": {"id": 0, "name": guess, "city": "", "cover": ""},
            "answer": guided.get("answer") or "",
            "scene": scene,
            "confidence": confidence,
            "candidates": [],
            "visionCandidates": [],
            "sources": guided.get("kb_sources") or [],
            "kb_sources": guided.get("kb_sources") or [],
            "notice": "平台景点库未收录，以下为 AI 通用讲解",
        }

    # 5) 名都没有就说明没认出来
    return {
        "ok": True,
        "recognized": False,
        "spot": None,
        "answer": (
            "画面里可能是这些地方，点一下我按它讲" if candidates
            else "这张图认不出是哪里，试试对准景点的牌匾或标志建筑再拍一张"
        ),
        "scene": scene,
        "confidence": confidence,
        "candidates": candidates,
        "visionCandidates": candidates,
        "sources": [],
    }


# ==================== AI 主动待办 ====================

@router.get("/todo")
async def ai_todo(
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """AI 主动待办：不等用户问，先把「现在需要动手的事」列出来。

    只做三类判据明确的：
    1. 待支付订单（有支付时限，最紧急）
    2. 48 小时内要出行、票已付但还没用
    3. 7 天内过期的优惠券

    每一类单独 try：某一类查询失败（字段变动/表缺失）不影响其余两类，
    避免整块功能因为一个字段消失而静默变空。
    """
    user_id = get_optional_user_id(authorization)
    if not user_id:
        return {"ok": True, "items": [], "login_required": True}

    items: list[dict[str, Any]] = []

    # 1) 待支付：按「下单后 30 分钟内需完成支付」估算剩余时间
    try:
        rows = fetch_all(
            """
            SELECT order_no, payable_amount,
                   TIMESTAMPDIFF(MINUTE, created_at, NOW()) AS elapsed
            FROM orders
            WHERE user_id = %s AND status_code = 'pending_payment'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (user_id,),
        )
        if rows:
            r = rows[0]
            left = max(0, 30 - int(r.get("elapsed") or 0))
            amount = float(r.get("payable_amount") or 0)
            # 关单任务并未常驻运行，所以只在这单还在 30 分钟内时才敢说"会自动关闭"，
            # 超时的老单据只陈述"待支付"，不承诺系统会替它收尾。
            tail = f"{left} 分钟后自动关闭" if left > 0 else "待支付"
            items.append({
                "type": "pay",
                "icon": "💳",
                "title": f"有 ¥{amount:.0f} 的订单还没付",
                "detail": f"订单 {r.get('order_no')} · {tail}",
                "cta": "去支付",
                "page": "/pages/orders/orders",
            })
    except Exception as exc:  # noqa: BLE001
        logger.warning("todo 待支付查询失败: %s", exc)

    # 2) 48 小时内出行
    try:
        rows = fetch_all(
            """
            SELECT o.order_no, i.product_name,
                   DATE_FORMAT(i.travel_time, '%%m-%%d %%H:%%i') AS travel_text,
                   TIMESTAMPDIFF(HOUR, NOW(), i.travel_time) AS hours
            FROM order_items i
            JOIN orders o ON o.id = i.order_id
            WHERE i.user_id = %s
              AND i.status_code IN ('paid', 'ticketed')
              AND i.travel_time IS NOT NULL
              AND i.travel_time BETWEEN NOW() AND DATE_ADD(NOW(), INTERVAL 48 HOUR)
            ORDER BY i.travel_time ASC
            LIMIT 1
            """,
            (user_id,),
        )
        if rows:
            r = rows[0]
            h = int(r.get("hours") or 0)
            when = "今天" if h < 12 else ("明天" if h < 36 else "后天")
            items.append({
                "type": "trip",
                "icon": "🎒",
                "title": f"{when}就要出发了",
                "detail": f"{r.get('travel_text') or ''} · {r.get('product_name') or '行程项目'}",
                "cta": "看订单",
                "page": "/pages/orders/orders",
            })
    except Exception as exc:  # noqa: BLE001
        logger.warning("todo 出行查询失败: %s", exc)

    # 3) 券将过期
    try:
        rows = fetch_all(
            """
            SELECT COUNT(*) AS n, DATEDIFF(MIN(valid_until), NOW()) AS days
            FROM user_coupons
            WHERE user_id = %s AND status_code = 'available'
              AND valid_until BETWEEN NOW() AND DATE_ADD(NOW(), INTERVAL 7 DAY)
            """,
            (user_id,),
        )
        if rows and int(rows[0].get("n") or 0) > 0:
            n = int(rows[0]["n"])
            days = int(rows[0].get("days") or 0)
            when = "今天" if days <= 0 else f"{days} 天后"
            items.append({
                "type": "coupon",
                "icon": "🎁",
                "title": f"{n} 张券快过期了",
                "detail": f"最晚{when}到期，别浪费",
                "cta": "去用券",
                "page": "/pages/coupons/coupons",
            })
    except Exception as exc:  # noqa: BLE001
        logger.warning("todo 优惠券查询失败: %s", exc)

    return {"ok": True, "items": items}


# ==================== 出行前检查：闭馆日 / 预约窗口 ====================

class PlanCheckBody(BaseModel):
    startDate: str = Field(default="", description="出发日期 YYYY-MM-DD；缺省则按今天算")
    daysPlan: list[dict[str, Any]] = Field(default_factory=list, description="days_plan 原样传入")
    rawInput: str = Field(default="", description="用户原始需求，用来识别同行人群（老人/小孩等）")
    weatherBadDays: list[str] = Field(default_factory=list, description="天气接口返回的恶劣天气日期")


_WEEK_CN = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六", 7: "周日"}

# 同行人群与景点类型的冲突规则。
# 这是"识别到了却做不到"的补丁：提示词里写了"减少步行强度"，但没有任何一处真的拦住。
_ELDERLY_WORDS = ("老人", "长辈", "父母", "爸妈", "老年", "轮椅", "腿脚", "行动不便", "拄拐")
_KID_WORDS = ("小孩", "孩子", "亲子", "儿童", "带娃", "宝宝", "婴儿", "婴儿车")

# 需要坐船/涉水、长距离步行、爬升的类别，对老人不友好
_ELDERLY_RISK = {"beach", "theme_water", "mountain", "snow", "forest"}
# 高强度爬升，对小孩不友好
_KID_RISK = {"mountain", "snow"}
# 恶劣天气下不宜安排的户外类别
_OUTDOOR_RISK = {"beach", "mountain", "forest", "wetland", "snow", "ecological", "theme_water"}

_TYPE_CN = {
    "beach": "海滨（多需乘船/涉水）",
    "theme_water": "水上乐园",
    "mountain": "山地（需爬升）",
    "snow": "冰雪景区",
    "forest": "森林公园（步行距离长）",
    "wetland": "湿地公园",
    "ecological": "生态景区",
}


def _parse_day(value: Any) -> Any:
    """把 'YYYY-MM-DD' 解析成 date；解析不了返回 None。"""
    from datetime import datetime as _dt

    text = str(value or "").strip()[:10]
    if not text:
        return None
    try:
        return _dt.strptime(text.replace("/", "-"), "%Y-%m-%d").date()
    except ValueError:
        return None


@router.post("/plan-check")
async def plan_check(body: PlanCheckBody) -> dict[str, Any]:
    """行程体检：每个景点在安排的那天闭不闭馆、预约窗口够不够。

    只对库里有规则的景点下结论；没收录的明确说"未收录"，
    不拿"应该是开放的"去糊弄——用户按错误提示跑一趟的代价太大。
    """
    from datetime import date as _date
    from datetime import timedelta as _td

    start = _parse_day(body.startDate) or _date.today()
    days = body.daysPlan or []

    # 收集所有要检查的景点 id
    wanted: list[tuple[int, str]] = []  # (spotId, name)
    plan_rows: list[dict[str, Any]] = []
    for i, d in enumerate(days):
        if not isinstance(d, dict):
            continue
        day_no = int(d.get("day") or (i + 1))
        # 优先用行程里已经算好的日期；没有就按出发日 + (天-1) 推
        day_date = _parse_day(d.get("date")) or (start + _td(days=day_no - 1))
        for r in (d.get("recommendations") or []):
            if not isinstance(r, dict):
                continue
            if (r.get("type") or "") != "scenic":
                continue
            sid = int(r.get("scenicSpotId") or 0)
            name = str(r.get("name") or "未命名景点")
            plan_rows.append({"day": day_no, "date": day_date, "sid": sid, "name": name})
            if sid > 0:
                wanted.append((sid, name))

    rules: dict[int, dict[str, Any]] = {}
    if wanted:
        ids = sorted({sid for sid, _ in wanted})
        placeholders = ",".join(["%s"] * len(ids))
        rows = fetch_all(
            f"""
            SELECT s.id, s.scenic_name, s.scenic_type_code,
                   r.closed_weekdays, r.advance_days_min,
                   r.reservation_note, r.verified
            FROM scenic_spots s
            LEFT JOIN scenic_visit_rules r ON r.scenic_spot_id = s.id
            WHERE s.id IN ({placeholders})
            """,
            tuple(ids),
        )
        for r in rows:
            rules[int(r["id"])] = r

    today = _date.today()
    issues: list[dict[str, Any]] = []
    unknown = 0

    # 同行人群：从用户原话里识别，识别不到就当没有
    text = body.rawInput or ""
    has_elderly = any(w in text for w in _ELDERLY_WORDS)
    has_kid = any(w in text for w in _KID_WORDS)
    bad_days = {str(x)[:10] for x in (body.weatherBadDays or [])}

    for item in plan_rows:
        sid = item["sid"]
        name = item["name"]
        day_no = item["day"]
        day_date = item["date"]
        row = rules.get(sid)
        where = f"第 {day_no} 天（{day_date.strftime('%m-%d')} {_WEEK_CN[day_date.isoweekday()]}）"

        if not row or row.get("closed_weekdays") is None and row.get("advance_days_min") is None:
            unknown += 1
            issues.append({
                "level": "unknown",
                "day": day_no,
                "name": name,
                "msg": f"{where}「{name}」未收录闭馆与预约规则，出行前请自行确认",
            })
            continue

        closed = str(row.get("closed_weekdays") or "")
        if closed:
            days_off = {int(x) for x in closed.split(",") if x.strip().isdigit()}
            if day_date.isoweekday() in days_off:
                issues.append({
                    "level": "error",
                    "day": day_no,
                    "name": name,
                    "msg": f"{where}「{name}」闭馆，这天去会白跑，建议挪一天",
                })

        adv = row.get("advance_days_min")
        if adv is not None:
            left = (day_date - today).days
            if 0 <= left < int(adv):
                issues.append({
                    "level": "warn",
                    "day": day_no,
                    "name": name,
                    "msg": f"「{name}」需提前 {int(adv)} 天预约，现在只剩 {left} 天，可能已约满",
                })

        stype = str((row or {}).get("scenic_type_code") or "")

        # 人群约束：以前只在提示词里写"减少步行强度"，实际没有任何地方拦，
        # 结果就是"带老人"的行程照样排海岛、爬山。这里把它变成硬检查。
        if stype:
            if has_elderly and stype in _ELDERLY_RISK:
                issues.append({
                    "level": "warn",
                    "day": day_no,
                    "name": name,
                    "msg": f"{where}「{name}」是{_TYPE_CN.get(stype, stype)}，同行有老人，建议换成省力的点",
                })
            elif has_kid and stype in _KID_RISK:
                issues.append({
                    "level": "warn",
                    "day": day_no,
                    "name": name,
                    "msg": f"{where}「{name}」是{_TYPE_CN.get(stype, stype)}，带小孩走完全程偏累",
                })

        # 天气：这天有恶劣天气，却仍排了户外项目
        if day_date.strftime("%Y-%m-%d") in bad_days and stype in _OUTDOOR_RISK:
            issues.append({
                "level": "error",
                "day": day_no,
                "name": name,
                "msg": f"{where}有恶劣天气，但「{name}」是户外项目，建议换成室内备选",
            })

    errors = sum(1 for x in issues if x["level"] == "error")
    warns = sum(1 for x in issues if x["level"] == "warn")

    return {
        "ok": True,
        "checked": len(plan_rows),
        "errors": errors,
        "warns": warns,
        "unknown": unknown,
        "issues": issues,
        "note": "闭馆与预约信息来自库内规则，兜底提示仅供参考，最终以景区公告为准",
    }



# ==================== 当日路线讲解（地图页） ====================
# 小程序地图页把「今天这几个点 + 段与段的实测距离」发过来，这里讲成人话：
# 先干嘛、怎么过去、哪一步容易踩坑。没配 Key 或模型抽风时用本地模板兜底，不抛错。

class RouteGuideSpot(BaseModel):
    name: str = Field(default="", description="景点名")
    kmFromPrev: float = Field(default=0, description="与上一站的直线/驾车距离，公里；第一站为 0")
    minsFromPrev: int = Field(default=0, description="与上一站的预计耗时，分钟；第一站为 0")


class RouteGuideRequest(BaseModel):
    city: str = Field(default="", description="城市名")
    day: int = Field(default=1, description="第几天")
    dayTitle: str = Field(default="", description="当天主题，如「地标初访」")
    totalKm: float = Field(default=0, description="当天总里程，公里")
    totalMinutes: int = Field(default=0, description="当天在路上的总耗时，分钟")
    weather: str = Field(default="", description="当天天气概述")
    spots: list[RouteGuideSpot] = Field(default_factory=list, description="当天按顺序的景点")


def _route_how(km: float, mins: int) -> str:
    """按距离给一句怎么走的建议，和真实耗时一起说，避免「2 公里建议打车」这种。"""
    if km <= 0:
        return "就是这一站，慢慢逛"
    if km <= 1.2:
        return f"步行约 {km:.1f} 公里，{max(mins, 5)} 分钟左右，沿途就是风景"
    if km <= 5:
        return f"打车约 {km:.1f} 公里、{max(mins, 10)} 分钟，地铁/公交也顺路"
    return f"开车约 {km:.1f} 公里，留 {max(mins, 20)} 分钟，路上别卡太紧"


def _fallback_route_guide(req: "RouteGuideRequest") -> dict[str, Any]:
    """没有模型时的兜底：用距离和顺序拼一段照样能读的讲解。"""
    spots = [s for s in (req.spots or []) if (s.name or "").strip()]
    if not spots:
        return {
            "overview": "这一天没有可以连线的景点，先回行程页看看安排。",
            "segments": [],
            "tip": "",
            "aiPowered": False,
        }
    names = [s.name for s in spots]
    overhead = "、".join(names[:3]) + ("等" if len(names) > 3 else "")
    overview = (
        f"第 {req.day} 天{('（' + req.dayTitle + '）') if req.dayTitle else ''}"
        f"主要走 {overhead}，一天下来约 {req.totalKm or 0:.1f} 公里、"
        f"路上花 {req.totalMinutes or 0} 分钟。"
    )
    if req.weather:
        overview += f"当天{req.weather}，出门前看一眼实时天气。"
    segments = []
    for idx, spot in enumerate(spots):
        if idx == 0:
            segments.append({
                "from": "住处",
                "to": spot.name,
                "how": "建议早点出发，开园前后人最少",
                "tip": "",
            })
            continue
        segments.append({
            "from": spots[idx - 1].name,
            "to": spot.name,
            "how": _route_how(float(spot.kmFromPrev or 0), int(spot.minsFromPrev or 0)),
            "tip": "",
        })
    tip = "把最想去的放在上午，下午的行程留 30 分钟余量，临时有变动也不慌。"
    return {"overview": overview, "segments": segments, "tip": tip, "aiPowered": False}


ROUTE_GUIDE_SYSTEM_PROMPT = """你是本地向导，正在给游客讲今天这一条路线怎么走。
用户会给你按顺序的景点、相邻两站的实测距离与耗时、当天总里程和天气。
请输出 JSON：{"overview": "一两句话概括今天的路线节奏", "segments": [{"from": "上一站或住处", "to": "景点名", "how": "怎么过去 + 大概多久", "tip": "这一段值得提醒的一句，没有就空串"}], "tip": "一条全天的实用提醒"}
要求：
- segments 必须和用户给的景点顺序一一对应，数量与景点数相同，不要增删或改名；
- how 要结合给的真实距离和分钟数，别自己编更大的数；
- 语气口语、具体，不要空话套话，不要编造营业时间、票价。"""


@router.post("/route-guide")
async def ai_route_guide(req: RouteGuideRequest) -> dict[str, Any]:
    """地图页「当日路线讲解」：把一天的动线讲成游客能照做的话。"""
    fallback = _fallback_route_guide(req)
    spots = [s for s in (req.spots or []) if (s.name or "").strip()]
    if not DASHSCOPE_API_KEY or not spots:
        return fallback

    lines = [
        f"城市：{req.city or '未提供'}",
        f"第 {req.day} 天{('（' + req.dayTitle + '）') if req.dayTitle else ''}",
        f"当天总里程：{req.totalKm or 0:.1f} 公里，路上共 {req.totalMinutes or 0} 分钟",
    ]
    if req.weather:
        lines.append(f"天气：{req.weather}")
    lines.append("景点顺序（含与上一站的距离）：")
    for idx, spot in enumerate(spots):
        if idx == 0:
            lines.append(f"{idx + 1}. {spot.name}（第一站）")
        else:
            lines.append(
                f"{idx + 1}. {spot.name}（距上一站 {spot.kmFromPrev or 0:.1f} 公里，"
                f"约 {spot.minsFromPrev or 0} 分钟）"
            )
    messages = [
        {"role": "system", "content": ROUTE_GUIDE_SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]
    try:
        content = await _call_qwen(messages, max_tokens=900, json_mode=True, timeout=25.0)
        data = _loads_ai_json(content)
    except Exception:
        logger.exception("路线讲解生成失败，降级为本地模板")
        return fallback

    if not isinstance(data, dict):
        return fallback
    overview = str(data.get("overview") or "").strip() or fallback["overview"]
    raw_segments = data.get("segments") if isinstance(data.get("segments"), list) else []
    segments = []
    for idx, seg in enumerate(raw_segments[: len(spots)]):
        if not isinstance(seg, dict):
            continue
        segments.append(
            {
                "from": str(seg.get("from") or (spots[idx - 1].name if idx else "住处"))[:40],
                "to": str(seg.get("to") or spots[idx].name)[:40],
                "how": str(seg.get("how") or "")[:160],
                "tip": str(seg.get("tip") or "")[:160],
            }
        )
    # 模型少给了段落就用兜底的段落补齐，保证前端每站都有话说
    if len(segments) < len(spots):
        for idx in range(len(segments), len(spots)):
            spot = spots[idx]
            segments.append(
                {
                    "from": spots[idx - 1].name if idx else "住处",
                    "to": spot.name,
                    "how": _route_how(float(spot.kmFromPrev or 0), int(spot.minsFromPrev or 0)),
                    "tip": "",
                }
            )
    return {
        "overview": overview,
        "segments": segments,
        "tip": str(data.get("tip") or fallback["tip"])[:160],
        "aiPowered": True,
    }
