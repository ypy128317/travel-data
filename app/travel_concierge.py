"""一句话旅行任务的统一编排层。

这一层负责把自然语言转换成可执行旅行任务，并用数据库中的真实库存生成：

- 统一需求：城市、出发地、日期、人数、预算、偏好
- 统一供给：酒店、景点、机票、火车、汽车、接送
- 可执行订单草案：所有商品参数都绑定真实日期和库存对象
- 统一报价：自动应用促销、优惠券和积分，不修改用户数据

模型只负责理解需求和组织行程文案。城市 ID、库存、金额和订单参数全部由
数据库与确定性代码校验，避免模型编造可售商品。
"""

from __future__ import annotations

import json
import logging
import math
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_DOWN
from typing import Any

from .database import fetch_all, fetch_one
from .utils import local_now, parse_date

logger = logging.getLogger(__name__)

# AI 自动报价的积分抵扣上限：避免一次性把积分全额抵扣，导致实付虚低、
# 看起来像"没花钱"。只对 AI 全包办报价生效，不影响用户手动下单。
# 规则：单笔抵扣不超过商品总额的 AI_POINT_MAX_RATIO，且绝对不超过 AI_POINT_MAX_YUAN 元，
# 取两者较小值；积分按 10 分 = 1 元换算。
AI_POINT_MAX_RATIO = Decimal("0.20")
AI_POINT_MAX_YUAN = Decimal("300.00")

TYPE_TO_ORDER = {
    "hotel": "hotel_room",
    "scenic": "scenic_ticket",
    "flight": "flight_cabin",
    "train": "train_seat",
    "bus": "bus_seat",
    "transfer": "transfer_service",
}
ORDER_TO_TYPE = {value: key for key, value in TYPE_TO_ORDER.items()}
TRANSPORT_TYPES = {"flight", "train", "bus"}
REQUIRES_TRAVELER = {"flight_cabin", "train_seat", "bus_seat"}

_CN_NUM = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_WEEKDAY = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
_PREFERENCE_WORDS = (
    "亲子",
    "老人",
    "长辈",
    "美食",
    "海鲜",
    "历史文化",
    "自然风光",
    "拍照",
    "摄影",
    "博物馆",
    "古镇",
    "逛街",
    "购物",
    "温泉",
    "海岛",
    "看海",
    "爬山",
    "慢节奏",
    "轻松",
    "小众",
)


def _cn_to_int(value: str) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    if text == "十":
        return 10
    if "十" in text:
        left, right = text.split("十", 1)
        return (_CN_NUM.get(left, 1) if left else 1) * 10 + (_CN_NUM.get(right, 0) if right else 0)
    if len(text) == 1:
        return _CN_NUM.get(text)
    return None


def _clean_city_name(value: str) -> str:
    name = str(value or "").strip()
    name = re.sub(r"(特别行政区|自治州|自治县|地区|市|省|自治区)$", "", name)
    return name.strip()


def load_city_catalog() -> list[dict[str, Any]]:
    """返回数据库中的城市目录；不依赖前端硬编码。"""
    rows = fetch_all(
        """
        SELECT id, area_name, area_full_name
        FROM areas
        WHERE level=2 AND status_code='active'
        ORDER BY id
        """
    )
    result: list[dict[str, Any]] = []
    for row in rows:
        full_name = str(row.get("area_full_name") or "")
        parts = full_name.split("/")
        display_name = str(row.get("area_name") or "")
        if display_name == "市辖区" and parts:
            display_name = parts[0]
        province = parts[0] if len(parts) > 1 else ""
        result.append(
            {
                "id": int(row["id"]),
                "name": _clean_city_name(display_name),
                "areaName": display_name,
                "province": _clean_city_name(province),
                "fullName": full_name,
            }
        )
    return result


def resolve_city(
    value: str, catalog: list[dict[str, Any]]
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """把用户口语城市名解析为唯一 area_id。

    第二个返回值用于展示同省候选，避免“朝阳”等重名城市被静默选错。
    """
    query = _clean_city_name(value)
    if not query or not catalog:
        return None, []

    exact = [
        city
        for city in catalog
        if query == city["name"]
        or query == _clean_city_name(city["fullName"])
        or query in {city["name"], _clean_city_name(city["fullName"])}
    ]
    if exact:
        return exact[0], exact[:8]

    contained: list[tuple[int, dict[str, Any]]] = []
    for city in catalog:
        keys = {city["name"], _clean_city_name(city["fullName"])}
        if any(key and (key in query or query in key) for key in keys):
            score = max((len(key) for key in keys if key and (key in query or query in key)), default=0)
            contained.append((score, city))
    contained.sort(key=lambda item: (-item[0], item[1]["id"]))
    candidates = [city for _, city in contained]
    if len(candidates) == 1:
        return candidates[0], candidates

    # 只说了省份时返回省内候选，交给下一轮对话补全，而不是默认取省会。
    province_matches = [
        city for city in catalog if city["province"] and city["province"] == query
    ]
    if province_matches:
        return None, province_matches[:8]
    return None, candidates[:8]


# 用户说省份时的默认落点：省会是大多数人第一站，也都有真实商品。
# 只用于"用户明确说了省份、没说城市"的情况，不参与其它解析。
_PREFERRED_CITY_BY_PROVINCE = {
    "云南": "昆明", "四川": "成都", "广西": "桂林", "海南": "三亚", "浙江": "杭州",
    "福建": "厦门", "湖南": "张家界", "湖北": "武汉", "江苏": "南京", "山东": "青岛",
    "广东": "广州", "陕西": "西安", "贵州": "贵阳", "安徽": "合肥", "江西": "南昌",
    "河北": "石家庄", "山西": "太原", "辽宁": "沈阳", "吉林": "长春", "黑龙江": "哈尔滨",
    "甘肃": "兰州", "青海": "西宁", "新疆": "乌鲁木齐", "西藏": "拉萨", "宁夏": "银川",
    "内蒙古": "呼和浩特",
}


# 平台有真实商品/攻略的旅游城市。用来把"省内备选"从行政城市里筛出来——
# 否则用户说云南，推荐的是"曲靖、玉溪"这种没人旅游的城市，反而显得不懂行。
_TOURIST_CITIES = {
    "杭州", "三亚", "成都", "厦门", "张家界", "北京", "上海", "西安", "重庆", "武汉",
    "长沙", "深圳", "广州", "桂林", "丽江", "大理", "青岛", "南京", "苏州", "昆明",
    "天津", "西双版纳", "香格里拉",
}


def detect_cities(    text: str, catalog: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """按出现位置识别文本中的城市，返回去重后的城市列表。"""
    hits: list[tuple[int, dict[str, Any]]] = []
    for city in catalog:
        positions = [text.find(city["name"]), text.find(_clean_city_name(city["fullName"]))]
        valid = [pos for pos in positions if pos >= 0]
        if valid:
            hits.append((min(valid), city))
    hits.sort(key=lambda item: (item[0], item[1]["id"]))
    result: list[dict[str, Any]] = []
    seen: set[int] = set()
    for _, city in hits:
        if city["id"] not in seen:
            seen.add(city["id"])
            result.append(city)
    return result


def parse_date_phrase(text: str, today: date | None = None) -> date | None:
    """解析常见中文出发日期，无法确定时返回 None。"""
    raw = str(text or "")
    base = today or local_now().date()
    iso = re.search(r"(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})日?", raw)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None
    month_day = re.search(r"(?:(\d{1,2})月)?(\d{1,2})(?:日|号)", raw)
    if month_day:
        month = int(month_day.group(1) or base.month)
        day = int(month_day.group(2))
        try:
            candidate = date(base.year, month, day)
        except ValueError:
            return None
        if candidate < base:
            try:
                candidate = date(base.year + 1, month, day)
            except ValueError:
                return None
        return candidate
    if "大后天" in raw:
        return base + timedelta(days=3)
    if "后天" in raw:
        return base + timedelta(days=2)
    if "明天" in raw:
        return base + timedelta(days=1)
    if "今天" in raw:
        return base

    next_week = re.search(r"下周([一二三四五六日天])", raw)
    if next_week:
        next_monday = base + timedelta(days=7 - base.weekday())
        return next_monday + timedelta(days=_WEEKDAY[next_week.group(1)])
    if "下周末" in raw:
        next_monday = base + timedelta(days=7 - base.weekday())
        return next_monday + timedelta(days=5)
    if "周末" in raw:
        days_to_sat = (5 - base.weekday()) % 7
        if days_to_sat == 0 and base.weekday() > 5:
            days_to_sat = 7
        return base + timedelta(days=days_to_sat)
    this_week = re.search(r"(?:本|这)周([一二三四五六日天])", raw)
    if this_week:
        delta = _WEEKDAY[this_week.group(1)] - base.weekday()
        return base + timedelta(days=delta if delta >= 0 else delta + 7)
    return None


def local_extract_task(message: str, catalog: list[dict[str, Any]], today: date | None = None) -> dict[str, Any]:
    """无模型时的确定性抽取，保证一句话入口仍可用。"""
    text = str(message or "")
    base = today or local_now().date()
    cities = detect_cities(text, catalog)
    origin: dict[str, Any] | None = None
    destination: dict[str, Any] | None = None

    origin_match = re.search(r"(?:从|由)([\u4e00-\u9fa5]{2,16}?)(?:出发|走|去|到)", text)
    if origin_match:
        origin, _ = resolve_city(origin_match.group(1), catalog)
    if cities:
        origin_id = origin["id"] if origin else None
        candidates = [city for city in cities if city["id"] != origin_id]
        destination = candidates[-1] if candidates else cities[0]

    days_match = re.search(r"(\d+|[一二两三四五六七八九十]+)\s*(?:天|日)", text)
    days = _cn_to_int(days_match.group(1)) if days_match else None
    if days is not None:
        days = max(1, min(days, 14))

    budget_match = re.search(
        r"(?:预算|花费|总价|控制在|大概|大约)\s*(?:是|为|约)?\s*"
        r"(\d+(?:\.\d+)?)\s*(千|万|k|w)?\s*(?:元|块|rmb)?",
        text,
        re.IGNORECASE,
    )
    if budget_match is None:
        budget_match = re.search(
            r"(\d+(?:\.\d+)?)\s*(千|万|k|w)?\s*(?:元|块|rmb)",
            text,
            re.IGNORECASE,
        )
    budget: float | None = None
    if budget_match:
        budget = float(budget_match.group(1))
        unit = (budget_match.group(2) or "").lower()
        if unit in {"千", "k"}:
            budget *= 1000
        elif unit in {"万", "w"}:
            budget *= 10000
        if budget < 100:
            budget = None

    party_match = re.search(
        r"(\d+|[一二两三四五六七八九十]+)\s*(?:个|名|位)?\s*人", text
    )
    party_size = _cn_to_int(party_match.group(1)) if party_match else None
    if party_size is not None:
        party_size = max(1, min(party_size, 30))

    preferences = [word for word in _PREFERENCE_WORDS if word in text]
    avoid: list[str] = []
    for marker in ("不吃", "不要", "避开"):
        pos = text.find(marker)
        if pos >= 0:
            avoid.append(text[pos : pos + 12])

    return {
        "originCity": origin["name"] if origin else "",
        "destinationCity": destination["name"] if destination else "",
        "originCityId": origin["id"] if origin else None,
        "destinationAreaId": destination["id"] if destination else None,
        "startDate": parse_date_phrase(text, base),
        "days": days,
        "budget": budget,
        "partySize": party_size,
        "preferences": preferences,
        "avoid": avoid,
        "needs": [],
        "rawInput": text,
    }


def _parse_date_value(value: Any) -> date | None:
    if not value:
        return None
    try:
        return parse_date(str(value)[:10], "date")
    except (TypeError, ValueError):
        return None


async def extract_trip_task(
    message: str,
    history: list[dict[str, str]] | None = None,
    travelers: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """优先用模型做语义抽取，失败时使用强确定性规则。"""
    catalog = load_city_catalog()
    today = local_now().date()
    local = local_extract_task(message, catalog, today)
    model_data: dict[str, Any] = {}

    try:
        from .config import DASHSCOPE_API_KEY
        from .routers.ai import _call_qwen

        if DASHSCOPE_API_KEY:
            history_text = "\n".join(
                f"{item.get('role', 'user')}: {item.get('content', '')}"
                for item in (history or [])[-6:]
                if item.get("content")
            )
            traveler_text = "\n".join(
                f"- {item.get('name') or '同行者'}：{item.get('preferences') or ''}"
                for item in (travelers or [])
            )
            prompt = f"""
今天是 {today.isoformat()}。请从用户旅行需求中抽取结构化字段，只输出 JSON：
{{
  "originCity": "出发城市；没说不填",
  "destinationCity": "目的地城市；必须尽量解析到具体城市，不要用省份",
  "startDate": "YYYY-MM-DD；没说不填",
  "days": 1到14的整数；没说填null,
  "budget": 总预算数字；没说填null,
  "partySize": 同行人数整数；没说填null,
  "preferences": ["偏好"],
  "avoid": ["明确避开的项目"],
  "needs": ["老人、儿童、无障碍、慢节奏等隐含约束"]
}}
不要解释，不要输出 Markdown。用户原话：
{message}

最近对话：
{history_text}

已有同行者偏好：
{traveler_text}
""".strip()
            content = await _call_qwen(
                [
                    {
                        "role": "system",
                        "content": "你是旅行需求结构化解析器。只抽取用户明确表达或可直接推断的信息。",
                    },
                    {"role": "user", "content": prompt},
                ],
                max_tokens=700,
                json_mode=True,
            )
            parsed = json.loads(content)
            if isinstance(parsed, dict):
                model_data = parsed
    except Exception as exc:
        logger.info("旅行需求模型解析失败，使用本地规则: %s", exc)

    destination_name = str(model_data.get("destinationCity") or local["destinationCity"])
    origin_name = str(model_data.get("originCity") or local["originCity"])
    destination, destination_candidates = resolve_city(destination_name, catalog)
    origin, _ = resolve_city(origin_name, catalog) if origin_name else (None, [])
    # 只说了省份（"云南 5 天"）：先按省内的主力城市排，再把假设说出来。
    # 原来的行为是直接回"还需要确认具体目的地城市"，把用户挡在门外——
    # 对语音/单轮输入来说，先给一版再让他改，比追问更顺。
    province_note = ""
    if destination is None and destination_candidates:
        province_key = _clean_city_name(destination_name)
        preferred = _PREFERRED_CITY_BY_PROVINCE.get(province_key, "")
        picked = next(
            (c for c in destination_candidates if c["name"] == preferred), None
        ) or destination_candidates[0]
        destination = picked
        # 只在"另一个也值得玩"的时候才给备选；省内没有别的旅游城市就别硬凑，
        # 否则会出现"想换成自贡、攀枝花"这种明显不懂行的推荐。
        others = [
            c["name"]
            for c in destination_candidates
            if c["name"] in _TOURIST_CITIES and c["name"] != picked["name"]
        ]
        province_note = (
            f"你只说了「{province_key}」，我先按{picked['name']}安排"
            + (f"；想换成{'、'.join(others[:2])}可以说一声" if others else "；想换城市直接说城市名")
        )
    if destination is None and local["destinationAreaId"]:
        destination = next(
            (city for city in catalog if city["id"] == local["destinationAreaId"]), None
        )
    if origin is None and local["originCityId"]:
        origin = next((city for city in catalog if city["id"] == local["originCityId"]), None)

    assumptions: list[str] = []
    if province_note:
        assumptions.append(province_note)
    start = _parse_date_value(model_data.get("startDate")) or local["startDate"]
    if start is None:
        days_to_sat = (5 - today.weekday()) % 7
        if days_to_sat < 2:
            days_to_sat += 7
        start = today + timedelta(days=days_to_sat)
        assumptions.append(f"未说明出发日期，暂按 {start.isoformat()} 的周末安排")

    days_value = model_data.get("days")
    days = _cn_to_int(str(days_value)) if isinstance(days_value, (str, int)) else None
    if days is None:
        days = local["days"]
    if days is None:
        days = 3
        assumptions.append("未说明游玩天数，暂按 3 天安排")
    days = max(1, min(int(days), 14))

    budget_value = model_data.get("budget")
    try:
        budget = float(budget_value) if budget_value not in (None, "") else local["budget"]
    except (TypeError, ValueError):
        budget = local["budget"]
    if budget is None:
        budget = 3000.0
        assumptions.append("未说明预算，暂按 3000 元估算")

    party_value = model_data.get("partySize")
    party_size = _cn_to_int(str(party_value)) if party_value not in (None, "") else local["partySize"]
    party_size = max(1, min(int(party_size or len(travelers or []) or 1), 30))
    # "带孩子/带娃/亲子"这类说法等于至少两个人出行，只按 1 人算会把
    # 房型过滤和门票数量全带偏（1 人会放进大床房、门票只算一张）。
    if party_size <= 1 and any(
        kw in (message or "") for kw in ("带孩子", "带娃", "亲子", "儿童", "小孩", "宝宝", "带老人", "带父母")
    ):
        party_size = 2
        assumptions.append("提到同行者但没说人数，暂按 2 人估算")

    model_preferences = model_data.get("preferences")
    preferences = list(local["preferences"])
    if isinstance(model_preferences, list):
        preferences.extend(str(item) for item in model_preferences if item)
    for traveler in travelers or []:
        if traveler.get("preferences"):
            preferences.append(str(traveler["preferences"]))
    preferences = list(dict.fromkeys(preferences))[:8]

    avoid = list(local["avoid"])
    if isinstance(model_data.get("avoid"), list):
        avoid.extend(str(item) for item in model_data["avoid"] if item)
    needs = list(local["needs"])
    if isinstance(model_data.get("needs"), list):
        needs.extend(str(item) for item in model_data["needs"] if item)

    missing: list[str] = []
    if destination is None:
        missing.append("目的地城市")
    end = start + timedelta(days=days - 1)
    hotel_end = start + timedelta(days=max(days - 1, 0))
    return {
        "rawInput": message,
        "originCity": origin["name"] if origin else origin_name,
        "originCityId": origin["id"] if origin else None,
        "destinationCity": destination["name"] if destination else destination_name,
        "destinationAreaId": destination["id"] if destination else None,
        "destinationCandidates": destination_candidates,
        "startDate": start.isoformat(),
        "endDate": end.isoformat(),
        "hotelCheckOutDate": hotel_end.isoformat(),
        "days": days,
        "budget": round(budget, 2),
        "partySize": party_size,
        "preferences": preferences,
        "avoid": avoid,
        "needs": list(dict.fromkeys(needs))[:8],
        "travelers": travelers or [],
        "assumptions": assumptions,
        "missing": missing,
        "aiParsed": bool(model_data),
    }


def _search_hotels(
    area_id: int,
    check_in: str,
    check_out: str,
    party_size: int = 1,
    budget: float | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """按入住区间查可售房型，price 是整段区间总价（priceIsTotal=True）。

    三条硬约束，堵住「2 人被推 4 人套房」「住宿吃掉大半预算」：
    1. max_guests 必须 >= 同行人数（住不下不推）
    2. 房型冗余度小者优先（2 人就先给 2 人房，不先上套房）
    3. 总价按 35% → 50% → 70% → 不限 逐级放宽，保证一定有结果
    """
    if check_in >= check_out:
        return []
    nights = (parse_date(check_out, "checkOutDate") - parse_date(check_in, "checkInDate")).days
    if nights <= 0:
        return []
    people = max(1, int(party_size or 1))

    caps: list[float | None] = [None]
    if budget is not None and float(budget) > 0:
        total_budget = float(budget)
        caps = [total_budget * 0.35, total_budget * 0.50, total_budget * 0.70, None]

    rows: list[dict[str, Any]] = []
    rooms_needed = 1

    def query(min_guests: int, cap: float | None, order_by: str) -> list[dict[str, Any]]:
        params: list[Any] = [check_in, check_out, area_id, min_guests, nights]
        having = "HAVING nightCount=%s AND availableInventory>0"
        if cap is not None:
            having += " AND price <= %s"
            params.append(round(cap, 2))
        params.append(limit)
        return fetch_all(
            f"""
            SELECT
                rt.id AS inventoryId,
                h.id AS hotelId,
                CONCAT(h.hotel_name, '-', rt.room_type_name) AS name,
                h.hotel_name AS hotelName,
                rt.max_guests AS maxGuests,
                h.star_rating_code AS rating,
                h.address,
                h.latitude,
                h.longitude,
                SUM(d.sale_price_amount) AS price,
                MIN(d.available_inventory) AS availableInventory,
                COUNT(DISTINCT d.business_date) AS nightCount
            FROM hotel_room_types rt
            JOIN hotels h ON h.id=rt.hotel_id AND h.status_code='active'
            JOIN hotel_room_daily d ON d.room_type_id=rt.id
              AND d.business_date>=%s AND d.business_date<%s
              AND d.status_code='active' AND d.available_inventory>0
            WHERE h.area_id=%s AND rt.status_code='active' AND rt.max_guests>=%s
            GROUP BY rt.id, h.id, h.hotel_name, rt.room_type_name, rt.max_guests,
                     h.star_rating_code, h.address, h.latitude, h.longitude
            {having}
            ORDER BY {order_by}
            LIMIT %s
            """,
            tuple(params),
        )

    for cap in caps:
        rows = query(people, cap, "price ASC, inventoryId ASC")
        if rows:
            # 同档位再补最贵的几间：只按 price ASC 取 8 条，等于永远只看得到
            # 最便宜的房；预算 10000 时也只能订到 524 的大床房，这是
            # 「预算一万只花两千」的一半原因。
            seen = {int(r["inventoryId"]) for r in rows}
            for row in query(people, cap, "price DESC, inventoryId ASC"):
                if int(row["inventoryId"]) not in seen:
                    rows.append(row)
                    seen.add(int(row["inventoryId"]))
            # 再补一档"预算 70% 以内"的高档房：上一轮只在 cap 内取最贵，
            # 等于把 5 星套房永远挡在供给之外，模型想推也推不了。
            if budget is not None and float(budget) > 0:
                premium_cap = float(budget) * 0.70
                if cap is None or premium_cap > float(cap):
                    for row in query(people, premium_cap, "price DESC, inventoryId ASC"):
                        if int(row["inventoryId"]) not in seen:
                            rows.append(row)
                            seen.add(int(row["inventoryId"]))
            break

    if not rows:
        # 极端兜底：所有房型都住不下（例如 5 人、该城市最大房型只有 4 人）。
        # 之前的实现直接返回空，整趟行程就一间房都没有。
        fallback = query(1, None, "maxGuests DESC, price ASC")
        if fallback:
            seats = max(1, int(fallback[0].get("maxGuests") or 1))
            rooms_needed = max(1, -(-people // seats))
            rows = [fallback[0]]

    return [
        {
            "type": "hotel",
            "refId": int(row["inventoryId"]),
            "inventoryId": int(row["inventoryId"]),
            "name": row["name"] + (f"（需订{rooms_needed}间）" if rooms_needed > 1 else ""),
            "price": float(row["price"]) * rooms_needed,
            "pricePerNight": round(float(row["price"]) * rooms_needed / nights, 2),
            "nightCount": nights,
            "roomsNeeded": rooms_needed,
            "priceIsTotal": True,
            "maxGuests": int(row.get("maxGuests") or 0),
            "rating": row.get("rating"),
            "address": row.get("address"),
            "latitude": float(row["latitude"]) if row.get("latitude") is not None else None,
            "longitude": float(row["longitude"]) if row.get("longitude") is not None else None,
            "checkInDate": check_in,
            "checkOutDate": check_out,
            "availableInventory": int(row["availableInventory"]),
        }
        for row in rows
    ]


_FAR_SCENIC_KM = 60.0
_AREA_CENTER_CACHE: dict[int, tuple[float, float] | None] = {}


def _km_between(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """两点球面距离（公里）。"""
    radius = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(min(1.0, a)))


def _area_center(area_id: int) -> tuple[float, float] | None:
    """用同城景点的中位坐标当「市区中心」。

    areas 表没有经纬度，只能这么取。中位数比平均值稳：
    一个千岛湖（离市区 100 多公里）不会把中心拽偏。
    """
    if area_id in _AREA_CENTER_CACHE:
        return _AREA_CENTER_CACHE[area_id]
    rows = fetch_all(
        """
        SELECT latitude, longitude
        FROM scenic_spots
        WHERE area_id = %s AND status_code = 'active'
          AND latitude IS NOT NULL AND longitude IS NOT NULL
        """,
        (area_id,),
    )
    lats = sorted(float(r["latitude"]) for r in rows)
    lngs = sorted(float(r["longitude"]) for r in rows)
    center = (lats[len(lats) // 2], lngs[len(lngs) // 2]) if lats and lngs else None
    _AREA_CENTER_CACHE[area_id] = center
    return center


_MEAL_RATE_BY_CITY = {
    "北京": 180, "上海": 180, "深圳": 170, "广州": 160, "杭州": 150, "三亚": 150,
    "厦门": 140, "南京": 140, "苏州": 140, "青岛": 140, "成都": 130, "西安": 130,
    "丽江": 130, "重庆": 120, "武汉": 120, "长沙": 120, "昆明": 120, "大理": 120,
    "张家界": 120, "桂林": 110, "云南": 120,
}


def _meal_rate(city: str) -> int:
    text = str(city or "")
    for name, rate in _MEAL_RATE_BY_CITY.items():
        if name in text:
            return rate
    return 120


def _meal_estimate(city: str, people: int, days: int) -> dict[str, Any]:
    """餐饮估算。

    餐饮不是可下单商品，但"预算一万只花三千"会让用户以为算错了，
    所以单独给一个人均口径的数，明确标注不计入可预订合计。
    """
    rate = _meal_rate(city)
    persons = max(1, int(people or 1))
    day_count = max(1, int(days or 1))
    total = rate * persons * day_count
    return {
        "perPersonPerDay": rate,
        "people": persons,
        "days": day_count,
        "total": total,
        "note": f"按人均每日 ¥{rate} 估算（{persons} 人 × {day_count} 天），仅供参考，不可下单",
    }


def _search_scenics(
    area_id: int,
    travel_date: str,
    min_inventory: int = 1,
    limit: int = 8,
    center: tuple[float, float] | None = None,
    mentioned: str = "",
) -> list[dict[str, Any]]:
    rows = fetch_all(
        """
        SELECT
            s.id AS scenicSpotId, s.scenic_name, t.id AS inventoryId,
            CONCAT(s.scenic_name, '-', t.ticket_type_name) AS name,
            d.sale_price_amount AS price, d.available_inventory AS availableInventory,
            s.rating_code, s.address, s.latitude, s.longitude,
            DATE_FORMAT(s.open_time, '%%H:%%i') AS openTime,
            DATE_FORMAT(s.close_time, '%%H:%%i') AS closeTime
        FROM scenic_spots s
        JOIN scenic_ticket_types t ON t.scenic_spot_id=s.id AND t.status_code='active'
        JOIN scenic_ticket_daily d ON d.ticket_type_id=t.id
          AND d.business_date=%s AND d.status_code='active' AND d.available_inventory>=%s
        WHERE s.area_id=%s AND s.status_code='active'
        ORDER BY FIELD(s.rating_code, '5A', '4A', '3A'), d.sale_price_amount ASC, s.id ASC
        LIMIT %s
        """,
        (travel_date, max(1, int(min_inventory)), area_id, limit),
    )
    if center is None:
        center = _area_center(area_id)
    mentioned_text = str(mentioned or "")
    result: list[dict[str, Any]] = []
    for row in rows:
        lat = float(row["latitude"]) if row.get("latitude") is not None else None
        lng = float(row["longitude"]) if row.get("longitude") is not None else None
        distance = (
            _km_between(center[0], center[1], lat, lng)
            if (center and lat is not None and lng is not None)
            else None
        )
        if distance is not None and distance > _FAR_SCENIC_KM:
            # 千岛湖这种远郊：默认不进市区多日行程，否则会出现
            # 「D1 西湖漫步 + 千岛湖（单程 2 小时）」这种根本走不完的安排。
            # 用户点名要去时（关键词命中）才保留。
            scenic_name = str(row.get("scenic_name") or "")
            # 用户点名要去（"想去千岛湖"）时保留：拿景点名前 2~4 字去原话里找，
            # 比按标点切词可靠——切出来的 token 往往带着"想去""安排"这类动词。
            explicit = bool(mentioned_text) and any(
                scenic_name[:k] in mentioned_text
                for k in (4, 3, 2)
                if len(scenic_name) >= k
            )
            if not explicit:
                continue
        result.append(
            {
                "type": "scenic",
                "refId": int(row["inventoryId"]),
                "inventoryId": int(row["inventoryId"]),
                "scenicSpotId": int(row["scenicSpotId"]),
                "name": row["name"],
                "price": float(row["price"]),
                "travelDate": travel_date,
                "rating": row.get("rating_code"),
                "address": row.get("address"),
                "latitude": lat,
                "longitude": lng,
                "distanceKm": round(distance, 1) if distance is not None else None,
                "openTime": f"{row.get('openTime') or ''}-{row.get('closeTime') or ''}".strip("-"),
                "availableInventory": int(row["availableInventory"]),
            }
        )
    return result


def _search_transfers(
    area_id: int, travel_date: str, party_size: int = 1, limit: int = 6
) -> list[dict[str, Any]]:
    rows = fetch_all(
        """
        SELECT
            s.id AS inventoryId, s.service_name AS name, s.service_type_code,
            s.vehicle_type_code, s.passenger_capacity,
            MIN(r.price_amount) AS price, c.available_inventory AS availableInventory
        FROM transfer_services s
        JOIN transfer_capacity_calendar c
          ON c.transfer_service_id=s.id AND c.business_date=%s
          AND c.status_code='active' AND c.available_inventory>0
        JOIN transfer_service_area_rules r
          ON r.transfer_service_id=s.id AND r.status_code='active'
        WHERE s.area_id=%s AND s.status_code='active' AND s.passenger_capacity>=%s
        GROUP BY s.id, s.service_name, s.service_type_code, s.vehicle_type_code,
                 s.passenger_capacity, c.available_inventory
        HAVING price>0
        ORDER BY price ASC, s.id ASC
        LIMIT %s
        """,
        (travel_date, area_id, max(1, int(party_size)), limit),
    )
    return [
        {
            "type": "transfer",
            "refId": int(row["inventoryId"]),
            "inventoryId": int(row["inventoryId"]),
            "name": row["name"],
            "price": float(row["price"]),
            "travelDate": travel_date,
            "serviceTypeCode": row.get("service_type_code"),
            "vehicleTypeCode": row.get("vehicle_type_code"),
            "passengerCapacity": int(row.get("passenger_capacity") or 1),
            "availableInventory": int(row["availableInventory"]),
        }
        for row in rows
    ]


def _search_transport_mode(
    mode: str,
    departure_area_id: int,
    arrival_area_id: int,
    travel_date: str,
    min_inventory: int = 1,
    limit: int = 6,
) -> list[dict[str, Any]]:
    config = {
        "flight": {
            "inventory": "flight_cabin_inventory",
            "departures": "flight_departures",
            "inventory_fk": "flight_departure_id",
            "routes": "flight_routes",
            "route_fk": "flight_route_id",
            "name_col": "flight_no",
            "class_col": "cabin_class_code",
        },
        "train": {
            "inventory": "train_seat_inventory",
            "departures": "train_departures",
            "inventory_fk": "train_departure_id",
            "routes": "train_routes",
            "route_fk": "train_route_id",
            "name_col": "train_no",
            "class_col": "seat_class_code",
        },
        "bus": {
            "inventory": "bus_seat_inventory",
            "departures": "bus_departures",
            "inventory_fk": "bus_departure_id",
            "routes": "bus_routes",
            "route_fk": "bus_route_id",
            "name_col": "route_name",
            "class_col": "seat_class_code",
        },
    }[mode]
    rows = fetch_all(
        f"""
        SELECT
            d.id AS departureId, r.{config['name_col']} AS serviceNo,
            i.id AS inventoryId, i.{config['class_col']} AS classCode,
            i.sale_price_amount AS price, i.available_inventory AS availableInventory,
            d.departure_time, d.arrival_time, r.duration_minutes
        FROM {config['routes']} r
        JOIN {config['departures']} d
          ON d.{config['route_fk']}=r.id AND d.status_code='scheduled'
        JOIN {config['inventory']} i
          ON i.{config['inventory_fk']}=d.id
          AND i.status_code='active' AND i.available_inventory>=%s
        WHERE r.departure_area_id=%s AND r.arrival_area_id=%s
          AND r.status_code='active' AND DATE(d.departure_time)=%s
        ORDER BY i.sale_price_amount ASC, d.departure_time ASC, i.id ASC
        LIMIT %s
        """,
        (
            max(1, int(min_inventory)),
            departure_area_id,
            arrival_area_id,
            travel_date,
            limit,
        ),
    )
    return [
        {
            "type": mode,
            "refId": int(row["departureId"]),
            "inventoryId": int(row["inventoryId"]),
            "name": f"{row['serviceNo']}-{row.get('classCode') or ''}".strip("-"),
            "serviceNo": row["serviceNo"],
            "classCode": row.get("classCode"),
            "price": float(row["price"]),
            "travelDate": travel_date,
            "departureTime": row["departure_time"].strftime("%Y-%m-%d %H:%M:%S"),
            "arrivalTime": row["arrival_time"].strftime("%Y-%m-%d %H:%M:%S"),
            "durationMinutes": int(row.get("duration_minutes") or 0),
            "availableInventory": int(row["availableInventory"]),
        }
        for row in rows
    ]


def search_trip_supply(task: dict[str, Any]) -> dict[str, Any]:
    """一次查齐六类供给，所有结果均绑定日期和可下单库存 ID。"""
    destination_id = task.get("destinationAreaId")
    if not destination_id:
        return {"hotels": [], "scenics": [], "transfers": [], "transport": [], "errors": []}
    start = str(task["startDate"])
    end = str(task["endDate"])
    hotel_end = str(task["hotelCheckOutDate"])
    errors: list[str] = []

    def safe(label: str, fn):
        try:
            return fn()
        except Exception as exc:
            logger.warning("供给查询失败 %s: %s", label, exc)
            errors.append(f"{label}: {type(exc).__name__}")
            return []

    hotels = safe(
        "酒店",
        lambda: _search_hotels(
            int(destination_id),
            start,
            hotel_end,
            int(task.get("partySize") or 1),
            task.get("budget"),
            8,
        ),
    )
    scenics: list[dict[str, Any]] = []
    try:
        scenic_center = _area_center(int(destination_id))
    except Exception:
        scenic_center = None
    # 用户原话里点到的景点（如「千岛湖」）要能突破远郊过滤
    raw_input = str(task.get("rawInput") or "")
    current = parse_date(start, "startDate")
    end_day = parse_date(end, "endDate")
    while current <= end_day:
        day_text = current.isoformat()
        scenics.extend(
            safe(
                f"景点 {day_text}",
                lambda d=day_text: _search_scenics(
                    int(destination_id),
                    d,
                    int(task.get("partySize") or 1),
                    center=scenic_center,
                    mentioned=raw_input,
                ),
            )
        )
        current += timedelta(days=1)

    transfers = safe(
        "接送",
        lambda: _search_transfers(
            int(destination_id), start, int(task.get("partySize") or 1)
        ),
    )
    if end != start:
        transfers.extend(
            safe(
                "送返接送",
                lambda: _search_transfers(
                    int(destination_id), end, int(task.get("partySize") or 1)
                ),
            )
        )

    transport: list[dict[str, Any]] = []
    origin_id = task.get("originCityId")
    if origin_id and int(origin_id) != int(destination_id):
        for mode in ("flight", "train", "bus"):
            transport.extend(
                safe(
                    f"{mode} 去程",
                    lambda m=mode: _search_transport_mode(
                        m,
                        int(origin_id),
                        int(destination_id),
                        start,
                        int(task.get("partySize") or 1),
                    ),
                )
            )
            transport.extend(
                safe(
                    f"{mode} 返程",
                    lambda m=mode: _search_transport_mode(
                        m,
                        int(destination_id),
                        int(origin_id),
                        end,
                        int(task.get("partySize") or 1),
                    ),
                )
            )
        if not any(item["type"] == "flight" and item["travelDate"] == start for item in transport):
            try:
                from .routers.products import search_connecting_flights

                connecting = search_connecting_flights(
                    departure_area_id=int(origin_id),
                    arrival_area_id=int(destination_id),
                    departure_date=start,
                    max_wait_hours=24.0,
                    limit=3,
                ).get("list", [])
                for combo in connecting:
                    legs = combo.get("legs") or []
                    if len(legs) != 2:
                        continue
                    transport.append(
                        {
                            "type": "flight",
                            "refId": int(legs[0]["departureId"]),
                            "inventoryId": int(legs[0]["minPriceInventoryId"]),
                            "name": f"{legs[0]['flightNo']} + {legs[1]['flightNo']}",
                            "price": float(combo["totalPrice"]),
                            "travelDate": start,
                            "departureTime": legs[0]["departureTime"],
                            "arrivalTime": legs[-1]["arrivalTime"],
                            "connecting": True,
                            "legs": [
                                {
                                    "refId": int(leg["departureId"]),
                                    "inventoryId": int(leg["minPriceInventoryId"]),
                                    "name": f"{leg['flightNo']}-{leg['departureTime'][11:16]}",
                                    "departureTime": leg["departureTime"],
                                    "arrivalTime": leg["arrivalTime"],
                                    "price": float(leg["price"]),
                                }
                                for leg in legs
                            ],
                        }
                    )
            except Exception as exc:
                logger.info("联程航班查询失败: %s", exc)
                errors.append(f"联程航班: {type(exc).__name__}")

    deduped: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any, str]] = set()
    for item in transport:
        key = (item.get("type"), item.get("inventoryId"), str(item.get("travelDate")))
        if key not in seen:
            seen.add(key)
            deduped.append(item)
    deduped.sort(key=lambda item: (item["travelDate"], item["price"], item["type"]))
    return {
        "hotels": hotels,
        "scenics": scenics,
        "transfers": transfers,
        "transport": deduped,
        "errors": errors,
    }


def _compact_supply(supply: dict[str, Any]) -> dict[str, Any]:
    keys = ("type", "refId", "inventoryId", "scenicSpotId", "name", "price",
            "pricePerNight", "nightCount", "priceIsTotal", "maxGuests", "roomsNeeded",
            "travelDate",
            "checkInDate", "checkOutDate", "departureTime", "arrivalTime", "durationMinutes",
            "openTime", "legs", "connecting")
    return {
        group: [
            {key: item[key] for key in keys if key in item}
            for item in (supply.get(group) or [])
        ][:24]
        for group in ("hotels", "scenics", "transfers", "transport")
    }


def _local_itinerary(task: dict[str, Any], supply: dict[str, Any]) -> dict[str, Any]:
    start = parse_date(task["startDate"], "startDate")
    days_plan: list[dict[str, Any]] = []
    used_spots: set[Any] = set()
    all_scenics = supply.get("scenics") or []
    transports = sorted(
        [item for item in (supply.get("transport") or []) if not item.get("connecting")],
        key=lambda item: (item.get("price", 0), item.get("durationMinutes", 10**6)),
    )
    outbound = next((item for item in transports if item["travelDate"] == task["startDate"]), None)
    inbound = next((item for item in transports if item["travelDate"] == task["endDate"]), None)

    for index in range(int(task["days"])):
        day_date = (start + timedelta(days=index)).isoformat()
        recs: list[dict[str, Any]] = []
        if index == 0 and outbound:
            recs.append(outbound)
        candidates = [
            item for item in all_scenics
            if item.get("travelDate") == day_date and item.get("scenicSpotId") not in used_spots
        ]
        if candidates:
            selected = candidates[0]
            used_spots.add(selected.get("scenicSpotId"))
            recs.append(selected)
            afternoon = f"重点游览 {selected['name'].split('-')[0]}，按真实可售票种安排。"
        else:
            afternoon = "城市漫步与自由活动，保留机动时间。"
        if index == int(task["days"]) - 1 and inbound:
            recs.append(inbound)
        days_plan.append(
            {
                "day": index + 1,
                "date": day_date,
                "title": f"第{index + 1}天 · {task['destinationCity']}",
                "morning": "酒店早餐后出发，按无现金化路线开始当天安排。",
                "afternoon": afternoon,
                "evening": "品尝当地风味，返回酒店休息。",
                "recommendations": recs,
            }
        )

    hotels = (supply.get("hotels") or [])[:1]
    selected = [rec for day in days_plan for rec in day.get("recommendations", [])]
    selected.extend(hotels)
    return {
        "summary": f"{task['destinationCity']}{task['days']}日可执行行程，已按真实库存和日期生成。",
        "days_plan": days_plan,
        "hotels": hotels,
        "estimated_cost": round(sum(float(item.get("price") or 0) for item in selected), 2),
        "tips": "方案中的商品均可直接转为订单参数；支付前仍会按实时库存重新校验。",
        "inferred_needs": [
            {"need": need, "from": task["rawInput"], "reason": "来自用户原话", "adjusted": "已纳入行程约束"}
            for need in task.get("needs") or []
        ],
        "references": [],
        "ai_powered": False,
    }


def _normalize_ai_plan(
    data: dict[str, Any],
    task: dict[str, Any],
    supply: dict[str, Any],
    fallback: dict[str, Any],
) -> dict[str, Any]:
    candidates: dict[tuple[str, int], dict[str, Any]] = {}
    for group in ("hotels", "scenics", "transfers", "transport"):
        for item in supply.get(group) or []:
            if item.get("inventoryId") is not None:
                candidates[(str(item["type"]), int(item["inventoryId"]))] = item
            if item.get("refId") is not None and group != "transport":
                candidates[(str(item["type"]), int(item["refId"]))] = item

    plan = data if isinstance(data, dict) else {}
    days_plan = plan.get("days_plan")
    if not isinstance(days_plan, list) or len(days_plan) != int(task["days"]):
        return fallback
    start = parse_date(task["startDate"], "startDate")
    normalized_days: list[dict[str, Any]] = []
    for index, day in enumerate(days_plan):
        if not isinstance(day, dict):
            return fallback
        normalized_recs: list[dict[str, Any]] = []
        seen: set[tuple[str, int, str]] = set()
        for rec in day.get("recommendations") or []:
            if not isinstance(rec, dict):
                continue
            rec_type = str(rec.get("type") or "")
            inventory_id = rec.get("inventoryId") or rec.get("refId")
            try:
                key = (rec_type, int(inventory_id))
            except (TypeError, ValueError):
                continue
            canonical = candidates.get(key)
            if canonical is None:
                continue
            item = dict(canonical)
            item["visitMinutes"] = rec.get("visitMinutes")
            unique = (item["type"], int(item["inventoryId"]), str(item.get("travelDate") or item.get("departureTime") or ""))
            if unique not in seen:
                seen.add(unique)
                normalized_recs.append(item)
        day_date = (start + timedelta(days=index)).isoformat()
        for rec in normalized_recs:
            if rec["type"] in {"scenic", "transfer"} and not rec.get("travelDate"):
                rec["travelDate"] = day_date
        normalized_days.append(
            {
                "day": index + 1,
                "date": day_date,
                "title": str(day.get("title") or f"第{index + 1}天")[:80],
                "morning": str(day.get("morning") or "自由活动")[:600],
                "afternoon": str(day.get("afternoon") or "城市漫步")[:600],
                "evening": str(day.get("evening") or "自由活动")[:600],
                "recommendations": normalized_recs,
            }
        )

    hotel_candidates: list[dict[str, Any]] = []
    for rec in plan.get("hotels") or []:
        if not isinstance(rec, dict):
            continue
        inventory_id = rec.get("inventoryId") or rec.get("refId")
        try:
            canonical = (
                candidates.get(("hotel", int(inventory_id)))
                if inventory_id is not None
                else None
            )
        except (TypeError, ValueError):
            canonical = None
        if canonical and canonical not in hotel_candidates:
            hotel_candidates.append(canonical)
    if not hotel_candidates:
        hotel_candidates = (supply.get("hotels") or [])[:1]

    selected = [rec for day in normalized_days for rec in day["recommendations"]]
    selected.extend(hotel_candidates)
    result = dict(plan)
    result.update(
        {
            "days_plan": normalized_days,
            "hotels": hotel_candidates,
            "estimated_cost": round(
                sum(float(item.get("price") or 0) for item in selected), 2
            ),
            "inferred_needs": plan.get("inferred_needs") or fallback.get("inferred_needs") or [],
            "references": plan.get("references") or [],
            "ai_powered": True,
        }
    )
    return result


async def generate_itinerary(
    task: dict[str, Any], supply: dict[str, Any]
) -> dict[str, Any]:
    fallback = _local_itinerary(task, supply)
    try:
        from .config import DASHSCOPE_API_KEY
        from .routers import ai as ai_router

        if not DASHSCOPE_API_KEY:
            return fallback
        weather = await ai_router._fetch_weather(task["destinationCity"], int(task["days"]))
        kb_text, kb_sources = ai_router._kb_context(
            task["destinationCity"],
            f"{task['destinationCity']} {task['days']}日 {' '.join(task.get('preferences') or [])} 行程",
            top_k=5,
        )
        prompt = f"""
目的地：{task['destinationCity']}，出发地：{task.get('originCity') or '未说明'}，
日期：{task['startDate']} 至 {task['endDate']}，共 {task['days']} 天，{task['partySize']} 人。
预算：{task['budget']} 元。偏好：{'、'.join(task.get('preferences') or []) or '无'}。
避开：{'、'.join(task.get('avoid') or []) or '无'}。
用户原话：{task['rawInput']}

真实可售供给：
{json.dumps(_compact_supply(supply), ensure_ascii=False)}

攻略参考：
{kb_text or '无'}

严格输出 JSON：
{{
  "summary": "60字内",
  "days_plan": [{{
    "day": 1,
    "title": "当天主题",
    "morning": "上午安排",
    "afternoon": "下午安排",
    "evening": "晚上安排",
    "recommendations": [{{
      "type": "hotel/scenic/flight/train/bus/transfer",
      "refId": 真实供给中的 refId,
      "inventoryId": 真实供给中的 inventoryId,
      "name": "真实供给名称"
    }}]
  }}],
  "hotels": [{{"type":"hotel","refId":1,"inventoryId":1,"name":"酒店房型"}}],
  "tips": "出行提示",
  "inferred_needs": [{{"need":"","from":"","reason":"","adjusted":""}}],
  "references": ["攻略文件名"]
}}

规则：
1. days_plan 必须恰好 {task['days']} 天，day 从 1 连续编号。
2. 每天推荐必须是真实供给中存在的 type + inventoryId 组合，禁止编造。
3. 去程放在第 1 天，返程放在最后一天；没有返程供给时不要虚构。
4. 酒店只选一家，考虑 {task['days'] - 1} 晚的真实库存价格；必须按预算档次选房型，预算 1500 元以上禁止选最低价房型。
5. 每天 1-2 个主要景点，不要重复同一 scenicSpotId；门票档次要和预算匹配。
6. 用户没说明的偏好不要猜；必须根据天气和攻略优化。
7. 预算执行：所选商品总额（酒店全晚价 + 各门票单价 × 人数 + 交通）目标为预算的 60%-90%（约 {int((task.get('budget') or 0) * 0.6)}-{int((task.get('budget') or 0) * 0.9)} 元）。禁止只挑最低价商品导致预算执行不足；同时商品总额不得超过预算 {int(task.get('budget') or 0)} 元。餐饮、购物等平台外消费不计入。
8. 只输出纯 JSON。
""".strip()
        content = await ai_router._call_qwen(
            [
                {
                    "role": "system",
                    "content": "你是旅行执行规划师。你只能选择给定真实供给，并组织可落地行程。",
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=1800 + int(task["days"]) * 350,
            json_mode=True,
        )
        parsed = json.loads(content)
        plan = _normalize_ai_plan(parsed, task, supply, fallback)
        plan["city"] = task["destinationCity"]
        plan["days"] = task["days"]
        plan["budget"] = task["budget"]
        plan["startDate"] = task["startDate"]
        plan["endDate"] = task["endDate"]
        plan["weather"] = weather
        plan["kb_sources"] = kb_sources
        if not plan.get("references"):
            plan["references"] = [item["source"] for item in kb_sources]
        return plan
    except Exception as exc:
        logger.warning("执行型行程生成失败，使用真实供给本地编排: %s", exc)
        fallback["notice"] = f"AI 文案生成暂不可用，已使用真实库存本地编排（{type(exc).__name__}）"
        fallback["city"] = task["destinationCity"]
        fallback["days"] = task["days"]
        fallback["budget"] = task["budget"]
        fallback["startDate"] = task["startDate"]
        fallback["endDate"] = task["endDate"]
        return fallback


def _traveler_ids(user_id: int | None, quantity: int) -> list[int]:
    if not user_id:
        return []
    rows = fetch_all(
        """
        SELECT id FROM travelers
        WHERE user_id=%s AND status_code='active'
        ORDER BY id LIMIT %s
        """,
        (user_id, quantity),
    )
    return [int(row["id"]) for row in rows]


_PACKAGE_TICKET_WORDS = ("家庭", "双人", "亲子", "情侣", "三人", "多人", "联票", "套票", "团体")


def _ticket_quantity(name: Any, people: int) -> int:
    """家庭票/亲子票/联票一张就覆盖同行人，按人数乘会多买票。"""
    text = str(name or "")
    if any(word in text for word in _PACKAGE_TICKET_WORDS):
        return 1
    return max(1, int(people))


def _fit_budget(task: dict[str, Any], plan: dict[str, Any], supply: dict[str, Any]) -> dict[str, Any]:
    """把行程选品总价拉到预算的合理区间 [60%, 95%]，硬上限不超预算。

    只从真实供给里替换/追加，绝不编造商品。改的是 plan 的推荐，
    后续 build_order_drafts 会基于调整后的推荐重新生成订单草案。
    """
    budget = float(task.get("budget") or 0)
    if budget <= 0:
        return plan
    people = max(1, int(task.get("partySize") or 1))
    # 餐饮单独估算：它不是可下单商品，但要占掉预算的一部分，
    # 否则「预算一万」会按 100% 去凑可订商品，最后房费门票堆到吃紧。
    meals = _meal_estimate(
        task.get("destinationCity") or plan.get("city") or "",
        people,
        int(task.get("days") or len(plan.get("days_plan") or []) or 1),
    )
    plan["meals_budget"] = meals
    meal_total = float(meals.get("total") or 0)
    low = max(0.0, budget * 0.60 - meal_total)
    high = max(0.0, budget * 0.95 - meal_total)

    price_map: dict[int, float] = {}
    for group in ("hotels", "scenics", "transfers", "transport"):
        for item in (supply.get(group) or []):
            inv = item.get("inventoryId") or item.get("refId")
            if inv is not None:
                price_map[int(inv)] = float(item.get("price") or 0)

    def money(rec: dict[str, Any]) -> float:
        inv = rec.get("inventoryId") or rec.get("refId")
        if rec.get("price") is not None:
            price = float(rec.get("price") or 0)
        elif inv is not None:
            price = price_map.get(int(inv), 0.0)
        else:
            price = 0.0
        typ = rec.get("type")
        if typ == "scenic":
            return price * _ticket_quantity(rec.get("name"), people)
        if typ in ("flight", "train", "bus"):
            return price * people
        return price

    def all_recs() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for day in (plan.get("days_plan") or []):
            out.extend(r for r in (day.get("recommendations") or []) if isinstance(r, dict))
        return out

    def total() -> float:
        seen: set[tuple[Any, Any]] = set()
        amount = 0.0
        for rec in all_recs():
            inv = rec.get("inventoryId") or rec.get("refId")
            key = (rec.get("type"), inv)
            if inv is None or key in seen:
                continue
            seen.add(key)
            amount += money(rec)
        # 住宿经常只写在 plan["hotels"]、没放进任何一天：
        # 只遍历 days_plan 会把整块房费漏掉（5 人两间房 3760 被算成 0，
        # 于是显示「预算一万只花了 1920」）。
        for hotel in (plan.get("hotels") or []):
            if not isinstance(hotel, dict):
                continue
            inv = hotel.get("inventoryId") or hotel.get("refId")
            key = ("hotel", inv)
            if inv is None or key in seen:
                continue
            seen.add(key)
            amount += money(hotel)
        return amount

    before = total()
    notes: list[str] = []

    recs = all_recs()
    cur_hotel = next((r for r in recs if r.get("type") == "hotel"), None)
    # 模型常把住宿只写进 plan["hotels"] 而没写进某一天的推荐里，
    # 只认 days_plan 会导致住宿永远升不起来，总价卡在预算的 15% 左右。
    if cur_hotel is None and (plan.get("hotels") or []):
        cur_hotel = dict(plan["hotels"][0])
    hotels = sorted(
        (h for h in (supply.get("hotels") or [])),
        key=lambda h: float(h.get("price") or 0),
    )

    # 硬保证一间房：模型经常只在文案里写「抵达后前往酒店办理入住」，
    # 却不把住宿当成商品放进任何一天；原来的兜底只在 plan["hotels"] 已有
    # 内容时才生效，于是整趟行程一间房都没有，钱也没花在住宿上。
    if cur_hotel is None and hotels:
        cap = budget * 0.40
        fitted = [h for h in hotels if float(h.get("price") or 0) <= cap]
        cur_hotel = dict(fitted[-1] if fitted else hotels[0])
        plan["hotels"] = [dict(cur_hotel)]
        if plan.get("days_plan"):
            first_day = plan["days_plan"][0]
            first_day.setdefault("recommendations", []).insert(0, dict(cur_hotel))
        before = total()
        notes.append(
            f"补齐住宿 {cur_hotel.get('name')}"
            f"（¥{float(cur_hotel.get('price') or 0):.0f}/全段住宿，"
            f"占预算{float(cur_hotel.get('price') or 0) / budget * 100:.0f}%）"
        )

    if before < low:
        if cur_hotel and hotels:
            other = before - money(cur_hotel)
            # 住宿上限：默认 55%。40% 太紧，预算一万也永远订不到 5 星
            # （杭州江畔亲子套房 5080 正好被 40% 卡掉）。
            # 真正的兜底是 high - other：房费再高也不能把门票/餐饮的钱吃光。
            room_cap = min(high - other, budget * 0.55)
            cur_price = float(cur_hotel.get("price") or 0)
            affordable = [
                h for h in hotels
                if cur_price < float(h.get("price") or 0) <= room_cap
            ]
            if affordable:
                best = affordable[-1]
                placed = False
                for day in (plan.get("days_plan") or []):
                    for i, rec in enumerate(day.get("recommendations") or []):
                        if rec.get("type") == "hotel":
                            day["recommendations"][i] = dict(best)
                            placed = True
                if not placed and (plan.get("days_plan") or []):
                    plan["days_plan"][0].setdefault("recommendations", []).insert(0, dict(best))
                plan["hotels"] = [dict(best)]
                notes.append(
                    f"酒店升级至 {best.get('name')}"
                    f"（¥{float(best.get('price') or 0):.0f}/全晚，住宿占预算"
                    f"{float(best.get('price') or 0) / budget * 100:.0f}%）"
                )

        if total() < low and (plan.get("days_plan") or []):
            def spot_key(item: dict[str, Any]) -> str:
                return str(item.get("name") or "").rsplit("-", 1)[0]

            used = {
                int(r["scenicSpotId"]) for r in all_recs()
                if r.get("type") == "scenic" and r.get("scenicSpotId")
            }
            # 模型给的推荐常常只有名字、没有 scenicSpotId，只按 id 去重会把
            # 「千岛湖」在三天里各补一遍，还会同时补成人票和学生票。
            used_names = {spot_key(r) for r in all_recs() if r.get("type") == "scenic"}
            pool = sorted(
                (s for s in (supply.get("scenics") or [])
                 if int(s.get("scenicSpotId") or 0) not in used
                 and spot_key(s) not in used_names),
                key=lambda s: float(s.get("price") or 0),
                reverse=True,
            )
            days = plan["days_plan"]
            added_per_day: dict[int, int] = {}
            for scenic in pool:
                if total() >= low:
                    break
                if total() + money(scenic) > high:
                    continue
                key = spot_key(scenic)
                if key in used_names:
                    continue
                # 每天最多再补 2 个景点，避免一屏全是门票
                idx = min(range(len(days)), key=lambda i: (added_per_day.get(i, 0), i))
                if added_per_day.get(idx, 0) >= 2:
                    continue
                day = days[idx]
                rec = dict(scenic)
                rec["travelDate"] = day.get("date") or task["startDate"]
                day.setdefault("recommendations", []).append(rec)
                used_names.add(key)
                if scenic.get("scenicSpotId"):
                    used.add(int(scenic["scenicSpotId"]))
                added_per_day[idx] = added_per_day.get(idx, 0) + 1
                notes.append(f"补景点 {scenic.get('name')}（¥{float(scenic.get('price') or 0):.0f}）")

    elif before > high:
        # 超预算：先把住宿压回 40% 以内，再砍接送（可选服务），
        # 最后从最贵景点砍，每天至少留 1 个景点。
        if cur_hotel and hotels and float(cur_hotel.get("price") or 0) > budget * 0.40:
            cheaper = [h for h in hotels if float(h.get("price") or 0) <= budget * 0.40]
            if cheaper:
                best = cheaper[-1]
                placed = False
                for day in (plan.get("days_plan") or []):
                    for i, rec in enumerate(day.get("recommendations") or []):
                        if rec.get("type") == "hotel":
                            day["recommendations"][i] = dict(best)
                            placed = True
                if not placed and (plan.get("days_plan") or []):
                    plan["days_plan"][0].setdefault("recommendations", []).insert(0, dict(best))
                plan["hotels"] = [dict(best)]
                cur_hotel = dict(best)
                notes.append(
                    f"住宿降档至 {best.get('name')}"
                    f"（¥{float(best.get('price') or 0):.0f}，超预算）"
                )

        transfers = [r for r in all_recs() if r.get("type") == "transfer"]
        if transfers and total() > high:
            for day in (plan.get("days_plan") or []):
                day["recommendations"] = [
                    r for r in (day.get("recommendations") or [])
                    if not (isinstance(r, dict) and r.get("type") == "transfer")
                ]
            notes.append(f"已移除接送服务，节省 ¥{sum(money(r) for r in transfers):.0f}")

        guard = 0
        while total() > high and guard < 24:
            guard += 1
            target = None
            for day in (plan.get("days_plan") or []):
                scenics = [
                    (i, r) for i, r in enumerate(day.get("recommendations") or [])
                    if isinstance(r, dict) and r.get("type") == "scenic"
                ]
                if len(scenics) <= 1:
                    continue
                top = max(scenics, key=lambda pair: money(pair[1]))
                if target is None or money(top[1]) > money(target[1]):
                    target = (day, top[0], top[1])
            if target is None:
                break
            day, idx, rec = target
            day["recommendations"].pop(idx)
            notes.append(f"预算超限，移除 {rec.get('name')}（¥{money(rec):.0f}）")

    final = total()
    if meal_total > 0:
        notes.append(
            f"餐饮按人均每日 ¥{meals['perPersonPerDay']} 估算共 ¥{meal_total:.0f}"
            f"（{meals['people']} 人 × {meals['days']} 天，不计入可预订合计）"
        )
    if final < low:
        # 花不到预算往往是供给上限，不是算法少算，必须说清楚
        left = budget - final - meal_total
        notes.insert(
            0,
            f"该城市可订商品已排满（住宿+门票+接送合计 ¥{final:.0f}）"
            f"，加餐饮估算 ¥{meal_total:.0f} 共 ¥{final + meal_total:.0f}"
            f"，预算 ¥{budget:.0f}，剩余 ¥{left:.0f} 建议留给市内交通和购物",
        )
    # budget_fit.after 与 plan.estimated_cost 必须是同一个数，
    # 否则前端会出现「预计 1490 / 实际 1572」的自相矛盾。
    plan["estimated_cost"] = round(final, 2)
    plan["budget_fit"] = {
        "before": round(before, 2),
        "after": round(final, 2),
        "budget": budget,
        "targetLow": round(low, 2),
        "targetHigh": round(high, 2),
        "meals": meals,
        "estimatedTotal": round(final + meal_total, 2),
        "adjusted": bool(notes),
        "notes": notes[:12],
    }
    return plan


def build_order_drafts(
    task: dict[str, Any], plan: dict[str, Any], user_id: int | None = None
) -> list[dict[str, Any]]:
    """把行程选择转换为可直接提交给订单接口的分组草案。"""
    candidates: list[dict[str, Any]] = []
    for day in plan.get("days_plan") or []:
        for rec in day.get("recommendations") or []:
            if isinstance(rec, dict):
                item = dict(rec)
                item.setdefault("travelDate", day.get("date") or task["startDate"])
                candidates.append(item)
    candidates.extend(item for item in plan.get("hotels") or [] if isinstance(item, dict))

    grouped: dict[str, list[dict[str, Any]]] = {}
    seen: set[tuple[str, int, str]] = set()
    for rec in candidates:
        order_type = TYPE_TO_ORDER.get(str(rec.get("type") or ""))
        inventory_id = rec.get("inventoryId") or rec.get("refId")
        if not order_type or inventory_id is None:
            continue
        day = str(rec.get("travelDate") or task["startDate"])
        if order_type in {"flight_cabin", "train_seat", "bus_seat"} and rec.get("legs"):
            for leg in rec["legs"]:
                leg_inventory = leg.get("inventoryId")
                if leg_inventory is None:
                    continue
                leg_key = (order_type, int(leg_inventory), day)
                if leg_key in seen:
                    continue
                seen.add(leg_key)
                quantity = int(task["partySize"])
                grouped.setdefault(order_type, []).append(
                    {
                        "productTypeCode": order_type,
                        "productId": int(leg_inventory),
                        "productName": str(leg.get("name") or rec.get("name") or order_type)[:200],
                        "quantity": quantity,
                        "travelTime": leg.get("departureTime") or f"{day} 09:00:00",
                        "travelerIds": _traveler_ids(user_id, quantity),
                    }
                )
            continue
        product_id = int(inventory_id)
        unique = (order_type, product_id, day)
        if unique in seen:
            continue
        seen.add(unique)
        product_name = str(rec.get("name") or order_type)[:200]
        if order_type == "hotel_room":
            # 5 个人住 4 人房要订 2 间：报价里 roomsNeeded 已经是 2，
            # 下单还写 1 就会少订一间，实付跟报价对不上。
            rooms = max(1, int(rec.get("roomsNeeded") or 1))
            item = {
                "productTypeCode": order_type,
                "productId": product_id,
                "productName": product_name,
                "quantity": rooms,
                "checkInDate": rec.get("checkInDate") or task["startDate"],
                "checkOutDate": rec.get("checkOutDate") or task["hotelCheckOutDate"],
            }
        elif order_type in {"flight_cabin", "train_seat", "bus_seat"}:
            travel_time = rec.get("departureTime") or f"{day} 09:00:00"
            quantity = int(task["partySize"])
            item = {
                "productTypeCode": order_type,
                "productId": product_id,
                "productName": product_name,
                "quantity": quantity,
                "travelTime": travel_time,
                "travelerIds": _traveler_ids(user_id, quantity),
            }
        elif order_type == "scenic_ticket":
            item = {
                "productTypeCode": order_type,
                "productId": product_id,
                "productName": product_name,
                "quantity": _ticket_quantity(product_name, int(task["partySize"])),
                "travelTime": f"{day} 09:00:00",
            }
        else:
            item = {
                "productTypeCode": order_type,
                "productId": product_id,
                "productName": product_name,
                "quantity": 1,
                "travelTime": f"{day} 09:00:00",
            }
        grouped.setdefault(order_type, []).append(item)

    drafts: list[dict[str, Any]] = []
    titles = {
        "hotel_room": "住宿",
        "scenic_ticket": "景点门票",
        "flight_cabin": "机票",
        "train_seat": "火车票",
        "bus_seat": "汽车票",
        "transfer_service": "接送",
    }
    for order_type, items in grouped.items():
        drafts.append(
            {
                "draftId": order_type,
                "title": titles[order_type],
                "orderTypeCode": order_type,
                "sourceChannelCode": "web",
                "currencyCode": "CNY",
                "items": items,
                "userCouponIds": [],
                "usePoints": False,
            }
        )
    return drafts


def _quote_draft(
    draft: dict[str, Any],
    user_id: int,
    coupons: list[dict[str, Any]],
    points_balance: int,
    allow_points: bool,
) -> dict[str, Any]:
    from .routers import orders as order_rules

    now = local_now()
    units: list[dict[str, Any]] = []
    errors: list[str] = []
    for item in draft.get("items") or []:
        product_type = item["productTypeCode"]
        travel_time = None
        if product_type != "hotel_room":
            travel_time = datetime.fromisoformat(str(item["travelTime"]).replace("Z", ""))
        try:
            snapshot = order_rules._fetch_product_snapshot(
                product_type,
                int(item["productId"]),
                travel_time=travel_time,
                check_in_date=item.get("checkInDate"),
                check_out_date=item.get("checkOutDate"),
            )
        except Exception as exc:
            errors.append(f"{item.get('productName') or item['productId']}: {type(exc).__name__}")
            continue
        sale = order_rules._decimal(snapshot["sale_price_amount"])
        for _ in range(int(item.get("quantity") or 1)):
            units.append(
                {
                    "productTypeCode": product_type,
                    "productId": int(item["productId"]),
                    "saleAmount": sale,
                    "travelTime": snapshot.get("travel_time") or travel_time,
                }
            )

    if not units:
        return {
            "available": False,
            "errors": errors or ["订单草案当前无可售库存"],
            "payableAmount": 0.0,
        }

    goods_amount = sum((unit["saleAmount"] for unit in units), Decimal("0.00"))
    promotion_discount = Decimal("0.00")
    promotion_details: list[dict[str, Any]] = []
    for unit in units:
        best: tuple[Decimal, dict[str, Any] | None] = (Decimal("0.00"), None)
        for rule in order_rules._promotion_rows(
            unit["productTypeCode"], unit["productId"], now
        ):
            if not order_rules._match_promotion(
                rule, unit["saleAmount"], 1, unit["travelTime"]
            ):
                continue
            amount = order_rules._promotion_discount_amount(rule, unit["saleAmount"])
            if amount > best[0]:
                best = (amount, rule)
        if best[1] is not None:
            promotion_discount += best[0]
            promotion_details.append(
                {
                    "promotionId": best[1]["promotion_id"],
                    "discountAmount": float(best[0]),
                }
            )

    remaining = max(Decimal("0.00"), goods_amount - promotion_discount)
    available_coupons = [
        coupon
        for coupon in coupons
        if coupon["applicable_product_type"] == draft["orderTypeCode"]
        and coupon["status_code"] == "available"
        and coupon["valid_from"] <= now <= coupon["valid_until"]
        and remaining >= order_rules._decimal(coupon["min_spend_amount"])
    ]
    best_coupon = None
    best_coupon_amount = Decimal("0.00")
    for coupon in available_coupons:
        amount = order_rules._coupon_discount_amount(coupon, remaining)
        if amount > best_coupon_amount:
            best_coupon = coupon
            best_coupon_amount = amount
    if best_coupon:
        remaining -= best_coupon_amount

    points_used = 0
    point_discount = Decimal("0.00")
    if allow_points and points_balance > 0 and remaining > 0:
        points_used, point_discount = order_rules._point_discount(points_balance, remaining)
        # AI 自动报价限幅：积分抵扣不超过商品总额的 AI_POINT_MAX_RATIO，
        # 且单笔绝对不超过 AI_POINT_MAX_YUAN 元，取三者（含应付余额）最小值。
        # 手动下单走 orders.py 原规则，不受此限制。
        cap = min(
            goods_amount * AI_POINT_MAX_RATIO,
            AI_POINT_MAX_YUAN,
            remaining,
        ).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        if point_discount > cap:
            point_discount = cap
            points_used = int(
                (point_discount * order_rules.POINTS_PER_CURRENCY).to_integral_value(
                    rounding=ROUND_DOWN
                )
            )
        remaining -= point_discount

    draft["userCouponIds"] = [int(best_coupon["couponId"])] if best_coupon else []
    draft["usePoints"] = points_used > 0
    quote = {
        "available": True,
        "goodsAmount": float(goods_amount),
        "promotionDiscount": float(promotion_discount),
        "couponDiscount": float(best_coupon_amount),
        "pointDiscount": float(point_discount),
        "pointsUsed": points_used,
        "payableAmount": float(remaining),
        "coupon": (
            {"couponId": int(best_coupon["couponId"]), "name": best_coupon["template_name"]}
            if best_coupon
            else None
        ),
        "promotions": promotion_details,
        "errors": errors,
    }
    return quote


def quote_trip_orders(
    drafts: list[dict[str, Any]], user_id: int | None
) -> dict[str, Any]:
    """用下单同源规则计算统一报价，不写库、不占库存。"""
    if not user_id:
        return {
            "available": False,
            "reason": "登录后自动选择优惠券、积分和出行人",
            "orderCount": len(drafts),
        }
    member = fetch_one(
        "SELECT points_balance FROM member_accounts WHERE user_id=%s", (user_id,)
    )
    if member is None:
        return {
            "available": False,
            "reason": "当前用户会员账户不存在",
            "orderCount": len(drafts),
        }
    now = local_now()
    coupons = fetch_all(
        """
        SELECT
            uc.id AS couponId, uc.template_id, uc.status_code,
            uc.min_spend_amount, uc.discount_amount, uc.max_discount_amount,
            uc.valid_from, uc.valid_until, ct.template_name,
            ct.coupon_type_code, ct.applicable_product_type
        FROM user_coupons uc
        JOIN coupon_templates ct ON ct.id=uc.template_id
        WHERE uc.user_id=%s AND uc.status_code='available'
          AND uc.valid_from<=%s AND uc.valid_until>=%s
        ORDER BY uc.id ASC
        """,
        (user_id, now, now),
    )
    points_balance = int(member.get("points_balance") or 0)
    allow_points = True
    order_quotes: list[dict[str, Any]] = []
    for draft in drafts:
        quote = _quote_draft(draft, user_id, coupons, points_balance, allow_points)
        if quote.get("pointsUsed"):
            points_balance -= int(quote["pointsUsed"])
            allow_points = False
        order_quotes.append(quote)

    total_goods = sum(float(q.get("goodsAmount") or 0) for q in order_quotes)
    total_payable = sum(float(q.get("payableAmount") or 0) for q in order_quotes)
    return {
        "available": all(q.get("available") for q in order_quotes) and bool(drafts),
        "orderCount": len(drafts),
        "goodsAmount": round(total_goods, 2),
        "discountAmount": round(total_goods - total_payable, 2),
        "payableAmount": round(total_payable, 2),
        "pointsUsed": sum(int(q.get("pointsUsed") or 0) for q in order_quotes),
        "couponCount": sum(1 for draft in drafts if draft.get("userCouponIds")),
        "orders": order_quotes,
    }


async def plan_trip_task(
    message: str,
    history: list[dict[str, str]] | None,
    travelers: list[dict[str, str]] | None,
    user_id: int | None,
) -> dict[str, Any]:
    task = await extract_trip_task(message, history, travelers)
    if task["destinationAreaId"] is None:
        return {
            "ok": False,
            "task": task,
            "missing": task["missing"],
            "message": "还需要确认具体目的地城市",
            "candidates": task.get("destinationCandidates") or [],
        }
    supply = search_trip_supply(task)
    plan = await generate_itinerary(task, supply)
    plan = _fit_budget(task, plan, supply)
    # 可预订合计 + 餐饮估算，才是"这一趟大概花多少"
    meal_total = float(((plan.get("meals_budget") or {}).get("total")) or 0)
    plan["estimated_total"] = round(float(plan.get("estimated_cost") or 0) + meal_total, 2)
    plan["city"] = task["destinationCity"]
    plan["days"] = task["days"]
    plan["budget"] = task["budget"]
    plan["startDate"] = task["startDate"]
    plan["endDate"] = task["endDate"]
    plan["originCity"] = task.get("originCity") or ""
    plan["destinationCity"] = task["destinationCity"]
    plan["peopleCount"] = task["partySize"]
    plan["hotelCheckOutDate"] = task["hotelCheckOutDate"]
    plan["preferences"] = task.get("preferences") or []
    if travelers:
        plan["is_group_plan"] = True
        plan["travelers"] = travelers
        plan["consensus"] = "行程优先保留共同兴趣，并用分时段安排兼顾不同偏好"
        plan["compromises"] = [
            {
                "name": item.get("name") or f"同行者{index + 1}",
                "kept": f"已优先纳入「{item.get('preferences') or '休闲观光'}」",
                "gaveUp": "部分冲突项目改为备选或自由活动",
                "gained": "保留共同出游时间，同时减少赶路和反复决策",
            }
            for index, item in enumerate(travelers)
        ]
        plan["balance_note"] = "旅行日期、预算、商品和优惠由系统统一计算，同行者只需确认一次"
    drafts = build_order_drafts(task, plan, user_id)
    quote = quote_trip_orders(drafts, user_id)
    plan["order_drafts"] = drafts
    plan["quote"] = quote
    plan["assumptions"] = task.get("assumptions") or []
    plan["human_actions"] = (
        ["确认订单草案和总价", "完成支付"]
        if user_id
        else ["登录以自动匹配出行人和优惠", "确认订单草案和总价", "完成支付"]
    )
    plan["supply_summary"] = {
        "hotelCount": len(supply.get("hotels") or []),
        "scenicCount": len(supply.get("scenics") or []),
        "transportCount": len(supply.get("transport") or []),
        "transferCount": len(supply.get("transfers") or []),
        "errors": supply.get("errors") or [],
    }
    return {
        "ok": True,
        "task": task,
        "plan": plan,
        "orderDrafts": drafts,
        "quote": quote,
        "budgetFit": plan.get("budget_fit"),
        "humanActions": plan["human_actions"],
    }
