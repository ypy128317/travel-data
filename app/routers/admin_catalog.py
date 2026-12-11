"""运营后台 · 商品与库存 / 操作日志 / 账号（只补前端已经在调的接口）。

前端 `admin.js` 里「商品与库存」「操作日志」「账号与权限」三个页面早就画好了，
调的是 `/api/admin/catalog/*`、`/operation-logs`、`/accounts`——
但这些接口一直不存在，所以那三个菜单点进去是空的。

本文件只做三件事：
1. 商品：列表 / 详情子项 / 改资料 / 改库存价格
2. 操作日志：写 + 查（每个写操作都必须留痕）
3. 账号：列表（创建/改角色后续再加）

设计原则：
- 写操作一律走 `require_admin_operator`（超管/运营才能写）
- 每次写都给 before/after，出问题能倒查
- 库存改动用一条 UPDATE 覆盖日期区间，避免逐行循环
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..database import db_cursor, fetch_all, fetch_one
from ..dependencies import AdminPrincipal, require_admin, require_admin_operator, require_super_admin
from ..security import password_problem
from ..utils import local_now

router = APIRouter(prefix="/api/admin", tags=["admin-catalog"])

ROLE_LABEL = {
    "super_admin": "超级管理员",
    "operator": "运营",
    "cs": "客服",
}


def _log(
    principal: AdminPrincipal,
    *,
    action_code: str,
    action_label: str,
    target_type: str,
    target_id: Any,
    summary: str,
    before: Any = None,
    after: Any = None,
) -> None:
    """写操作留痕。失败不影响主流程（日志不该把业务搞挂）。"""
    try:
        with db_cursor() as (_, cursor):
            cursor.execute(
                """
                INSERT INTO admin_operation_logs
                    (account_id, username, role_code, action_code, action_label,
                     target_type, target_id, summary, before_payload, after_payload, client_ip, created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())
                """,
                (
                    principal.account_id,
                    principal.username,
                    principal.role_code,
                    action_code,
                    action_label,
                    target_type,
                    str(target_id),
                    summary[:500],
                    json.dumps(before, ensure_ascii=False) if before is not None else None,
                    json.dumps(after, ensure_ascii=False) if after is not None else None,
                    "-",
                ),
            )
    except Exception:  # noqa: BLE001
        pass


# ==================== 商品列表 ====================

@router.get("/catalog/summary", dependencies=[Depends(require_admin)])
def catalog_summary() -> dict[str, Any]:
    def one(sql: str) -> int:
        return int((fetch_one(sql) or {}).get("c") or 0)

    return {
        "ok": True,
        "hotels": one("SELECT COUNT(*) c FROM hotels"),
        "hotelRooms": one("SELECT COUNT(*) c FROM hotel_room_types"),
        "spots": one("SELECT COUNT(*) c FROM scenic_spots"),
        "ticketTypes": one("SELECT COUNT(*) c FROM scenic_ticket_types"),
        # 未来 30 天已有库存/房态的天数，让运营一眼看出"哪些日期还没排"
        "inventoryDays": one(
            "SELECT COUNT(*) c FROM scenic_ticket_daily WHERE business_date >= CURDATE()"
        ),
        "roomNights": one(
            "SELECT COUNT(*) c FROM hotel_room_daily WHERE business_date >= CURDATE()"
        ),
    }


@router.get("/catalog/options", dependencies=[Depends(require_admin)])
def catalog_options() -> dict[str, Any]:
    """新建商品时用的下拉数据：城市与供应商。"""
    areas = fetch_all(
        "SELECT id, area_name AS name FROM areas WHERE status_code = 'active' AND level = 2 ORDER BY id"
    )
    suppliers = fetch_all(
        "SELECT id, supplier_name AS name FROM suppliers WHERE status_code = 'active' ORDER BY id"
    )
    return {"ok": True, "areas": areas, "suppliers": suppliers}


@router.get("/catalog/hotels", dependencies=[Depends(require_admin)])
def list_hotels(
    keyword: str = Query(default=""),
    status: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=12, ge=1, le=100),
) -> dict[str, Any]:
    where = ["1=1"]
    params: list[Any] = []
    if keyword:
        where.append("(h.hotel_name LIKE %s OR h.hotel_code LIKE %s)")
        params += [f"%{keyword}%", f"%{keyword}%"]
    if status:
        where.append("h.status_code = %s")
        params.append(status)
    cond = " AND ".join(where)
    total = int(
        (fetch_one(f"SELECT COUNT(*) c FROM hotels h WHERE {cond}", tuple(params)) or {}).get("c") or 0
    )
    rows = fetch_all(
        f"""
        SELECT h.id, h.hotel_code, h.hotel_name, h.address, h.summary, h.status_code,
               h.hotel_type_code, h.star_rating_code, h.supplier_id,
               (SELECT a.area_name FROM areas a WHERE a.id = h.area_id) AS area_name,
               (SELECT s.supplier_name FROM suppliers s WHERE s.id = h.supplier_id) AS supplier_name,
               (SELECT COUNT(*) FROM hotel_room_types rt WHERE rt.hotel_id = h.id) AS room_types
        FROM hotels h
        WHERE {cond}
        ORDER BY h.id
        LIMIT %s OFFSET %s
        """,
        tuple(params) + (size, (page - 1) * size),
    )
    return {"ok": True, "items": rows, "total": total, "page": page, "size": size}


@router.get("/catalog/spots", dependencies=[Depends(require_admin)])
def list_spots(
    keyword: str = Query(default=""),
    status: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=12, ge=1, le=100),
) -> dict[str, Any]:
    where = ["1=1"]
    params: list[Any] = []
    if keyword:
        where.append("(s.scenic_name LIKE %s OR s.scenic_code LIKE %s)")
        params += [f"%{keyword}%", f"%{keyword}%"]
    if status:
        where.append("s.status_code = %s")
        params.append(status)
    cond = " AND ".join(where)
    total = int(
        (fetch_one(f"SELECT COUNT(*) c FROM scenic_spots s WHERE {cond}", tuple(params)) or {}).get("c") or 0
    )
    rows = fetch_all(
        f"""
        SELECT s.id, s.scenic_code, s.scenic_name, s.address, s.summary, s.status_code,
               s.scenic_type_code, s.rating_code, s.supplier_id, s.latitude, s.longitude,
               (SELECT a.area_name FROM areas a WHERE a.id = s.area_id) AS area_name,
               (SELECT sp.supplier_name FROM suppliers sp WHERE sp.id = s.supplier_id) AS supplier_name,
               (SELECT COUNT(*) FROM scenic_ticket_types t WHERE t.scenic_spot_id = s.id) AS ticket_types
        FROM scenic_spots s
        WHERE {cond}
        ORDER BY s.id
        LIMIT %s OFFSET %s
        """,
        tuple(params) + (size, (page - 1) * size),
    )
    return {"ok": True, "items": rows, "total": total, "page": page, "size": size}


@router.get("/catalog/hotels/{hotel_id}/rooms", dependencies=[Depends(require_admin)])
def list_rooms(hotel_id: int) -> dict[str, Any]:
    rows = fetch_all(
        """
        SELECT t.id, t.room_type_code, t.room_type_name, t.room_type_category_code,
               t.max_guests, t.status_code,
               (SELECT MIN(d.sale_price_amount) FROM hotel_room_daily d
                 WHERE d.room_type_id = t.id AND d.business_date >= CURDATE()) AS min_price,
               (SELECT COUNT(*) FROM hotel_room_daily d
                 WHERE d.room_type_id = t.id AND d.business_date >= CURDATE()) AS days_left,
               NULL AS available_sum
        FROM hotel_room_types t WHERE t.hotel_id = %s ORDER BY t.id
        """,
        (hotel_id,),
    )
    return {"ok": True, "items": rows}


@router.get("/catalog/spots/{spot_id}/tickets", dependencies=[Depends(require_admin)])
def list_tickets(spot_id: int) -> dict[str, Any]:
    rows = fetch_all(
        """
        SELECT t.id, t.ticket_type_code, t.ticket_type_name, t.ticket_category_code, t.status_code,
               (SELECT MIN(d.sale_price_amount) FROM scenic_ticket_daily d
                 WHERE d.ticket_type_id = t.id AND d.business_date >= CURDATE()) AS min_price,
               (SELECT COUNT(*) FROM scenic_ticket_daily d
                 WHERE d.ticket_type_id = t.id AND d.business_date >= CURDATE()) AS days_left,
               (SELECT COALESCE(SUM(d.available_inventory),0) FROM scenic_ticket_daily d
                 WHERE d.ticket_type_id = t.id AND d.business_date >= CURDATE()) AS available_sum
        FROM scenic_ticket_types t WHERE t.scenic_spot_id = %s ORDER BY t.id
        """,
        (spot_id,),
    )
    return {"ok": True, "items": rows}


# ==================== 改商品资料 ====================

class HotelEditBody(BaseModel):
    hotelName: str = ""
    address: str = ""
    summary: str = ""
    statusCode: str = ""
    hotelTypeCode: str = ""
    starRatingCode: str = ""


class SpotEditBody(BaseModel):
    scenicName: str = ""
    address: str = ""
    summary: str = ""
    statusCode: str = ""
    scenicTypeCode: str = ""
    ratingCode: str = ""


@router.put("/catalog/hotels/{hotel_id}")
def update_hotel(
    hotel_id: int,
    body: HotelEditBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
) -> dict[str, Any]:
    before = fetch_one("SELECT * FROM hotels WHERE id = %s", (hotel_id,))
    if before is None:
        return {"ok": False, "message": "酒店不存在"}

    fields, params = [], []
    mapping = {
        "hotel_name": body.hotelName,
        "address": body.address,
        "summary": body.summary,
        "status_code": body.statusCode,
        "hotel_type_code": body.hotelTypeCode,
        "star_rating_code": body.starRatingCode,
    }
    for col, val in mapping.items():
        if val:
            fields.append(f"{col} = %s")
            params.append(val)
    if not fields:
        return {"ok": False, "message": "没有要修改的字段"}

    with db_cursor() as (_, cursor):
        cursor.execute(f"UPDATE hotels SET {', '.join(fields)} WHERE id = %s", tuple(params) + (hotel_id,))
    after = fetch_one("SELECT * FROM hotels WHERE id = %s", (hotel_id,))
    _log(
        principal,
        action_code="product.hotel.update",
        action_label="修改酒店资料",
        target_type="hotel",
        target_id=hotel_id,
        summary=f"修改酒店「{before.get('hotel_name')}」",
        before={k: str(before.get(k)) for k in mapping},
        after={k: str((after or {}).get(k)) for k in mapping},
    )
    return {"ok": True, "message": "已保存"}


@router.put("/catalog/spots/{spot_id}")
def update_spot(
    spot_id: int,
    body: SpotEditBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
) -> dict[str, Any]:
    before = fetch_one("SELECT * FROM scenic_spots WHERE id = %s", (spot_id,))
    if before is None:
        return {"ok": False, "message": "景点不存在"}

    fields, params = [], []
    mapping = {
        "scenic_name": body.scenicName,
        "address": body.address,
        "summary": body.summary,
        "status_code": body.statusCode,
        "scenic_type_code": body.scenicTypeCode,
        "rating_code": body.ratingCode,
    }
    for col, val in mapping.items():
        if val:
            fields.append(f"{col} = %s")
            params.append(val)
    if not fields:
        return {"ok": False, "message": "没有要修改的字段"}

    with db_cursor() as (_, cursor):
        cursor.execute(
            f"UPDATE scenic_spots SET {', '.join(fields)} WHERE id = %s",
            tuple(params) + (spot_id,),
        )
    after = fetch_one("SELECT * FROM scenic_spots WHERE id = %s", (spot_id,))
    _log(
        principal,
        action_code="product.spot.update",
        action_label="修改景点资料",
        target_type="spot",
        target_id=spot_id,
        summary=f"修改景点「{before.get('scenic_name')}」",
        before={k: str(before.get(k)) for k in mapping},
        after={k: str((after or {}).get(k)) for k in mapping},
    )
    return {"ok": True, "message": "已保存"}


# ==================== 新建商品（上架） ====================

# 结算价默认按售价的 68%：平台模式的"佣金"就体现在这个差价上，
# 真实业务里由合同约定，这里给一个可改的默认值。
DEFAULT_SETTLE_RATIO = 0.68
DEFAULT_SALE_PRICE = 399.0
DEFAULT_INVENTORY = 10
SEED_DAYS = 365


def _seed_calendar(
    cursor,
    table: str,
    key: str,
    ids: list[int],
    price: float,
    stock: int,
    days: int = SEED_DAYS,
) -> int:
    """新建商品时顺手把未来 N 天的价格库存排好，避免"建完是空壳"。"""
    from datetime import date as _date

    settle = round(float(price) * DEFAULT_SETTLE_RATIO, 2)
    start = _date.today()
    rows: list[tuple[Any, ...]] = []
    for i in range(days):
        day = start + timedelta(days=i)
        for rid in ids:
            rows.append((rid, day, int(stock), int(stock), 0, 0, "CNY",
                         float(price), settle, "active"))
    if rows:
        cursor.executemany(
            f"INSERT INTO {table} "
            f"({key}, business_date, total_inventory, available_inventory, "
            f"reserved_inventory, sold_inventory, currency_code, "
            f"sale_price_amount, settlement_price_amount, status_code) "
            f"VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            rows,
        )
    return len(rows)


class HotelCreateBody(BaseModel):
    hotelName: str = ""
    address: str = ""
    summary: str = ""
    hotelTypeCode: str = "business"
    starRatingCode: str = "4"
    areaId: int = 0
    supplierId: int = 0
    statusCode: str = "pending"
    salePrice: float = DEFAULT_SALE_PRICE
    totalInventory: int = DEFAULT_INVENTORY


class SpotCreateBody(BaseModel):
    scenicName: str = ""
    address: str = ""
    summary: str = ""
    scenicTypeCode: str = "heritage"
    ratingCode: str = "4A"
    areaId: int = 0
    supplierId: int = 0
    latitude: float | None = None
    longitude: float | None = None
    statusCode: str = "pending"
    salePrice: float = DEFAULT_SALE_PRICE
    totalInventory: int = DEFAULT_INVENTORY


def _next_code(prefix: str, table: str, column: str) -> str:
    """生成一个不重复的商品编码，例如 HOTELNEW0007。"""
    row = fetch_one(f"SELECT COUNT(*) c FROM {table}") or {}
    seq = int(row.get("c") or 0) + 1
    while True:
        code = f"{prefix}{seq:04d}"
        if not fetch_one(f"SELECT 1 x FROM {table} WHERE {column} = %s", (code,)):
            return code
        seq += 1


@router.post("/catalog/hotels")
def create_hotel(
    body: HotelCreateBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
) -> dict[str, Any]:
    name = (body.hotelName or "").strip()
    if not name:
        return {"ok": False, "message": "酒店名称不能为空"}
    if int(body.areaId) <= 0:
        return {"ok": False, "message": "请选择所在城市"}
    if int(body.supplierId) <= 0:
        return {"ok": False, "message": "请选择供应商"}

    code = _next_code("HOTELNEW", "hotels", "hotel_code")
    status = body.statusCode or "pending"
    price = float(body.salePrice or DEFAULT_SALE_PRICE)
    stock = int(body.totalInventory if body.totalInventory is not None else DEFAULT_INVENTORY)
    with db_cursor() as (_, cursor):
        cursor.execute(
            """
            INSERT INTO hotels
                (hotel_code, hotel_name, hotel_type_code, star_rating_code, area_id,
                 supplier_id, address, summary, status_code)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (code, name, body.hotelTypeCode or "business", body.starRatingCode or "4",
             int(body.areaId), int(body.supplierId), body.address, body.summary, status),
        )
        new_id = cursor.lastrowid
        room_ids = []
        for idx, (room_name, category, guests) in enumerate(
            [("大床房", "double", 2), ("双床房", "twin", 2)], start=1
        ):
            cursor.execute(
                """
                INSERT INTO hotel_room_types
                    (hotel_id, room_type_code, room_type_name, room_type_category_code,
                     area_size, max_guests, status_code)
                VALUES (%s,%s,%s,%s,%s,%s,'active')
                """,
                (new_id, f"RT{new_id}_{idx}", room_name, category, 28, guests),
            )
            room_ids.append(int(cursor.lastrowid))
        seeded = _seed_calendar(cursor, "hotel_room_daily", "room_type_id", room_ids, price, stock)
    _log(
        principal,
        action_code="product.hotel.create",
        action_label="新建酒店",
        target_type="hotel",
        target_id=new_id,
        summary=f"新建酒店「{name}」状态={status}，自动生成 {len(room_ids)} 个房型 / {seeded} 条房态",
        after={"code": code, "name": name, "status": status, "rooms": len(room_ids)},
    )
    return {
        "ok": True,
        "message": f"已创建：{code}（含 2 个房型、365 天房态）",
        "id": new_id,
        "code": code,
    }


@router.post("/catalog/spots")
def create_spot(
    body: SpotCreateBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
) -> dict[str, Any]:
    name = (body.scenicName or "").strip()
    if not name:
        return {"ok": False, "message": "景点名称不能为空"}
    if int(body.areaId) <= 0:
        return {"ok": False, "message": "请选择所在城市"}
    if int(body.supplierId) <= 0:
        return {"ok": False, "message": "请选择供应商"}

    code = _next_code("SCNEW", "scenic_spots", "scenic_code")
    status = body.statusCode or "pending"
    price = float(body.salePrice or DEFAULT_SALE_PRICE)
    stock = int(body.totalInventory if body.totalInventory is not None else DEFAULT_INVENTORY)
    with db_cursor() as (_, cursor):
        cursor.execute(
            """
            INSERT INTO scenic_spots
                (scenic_code, scenic_name, scenic_type_code, rating_code, area_id,
                 supplier_id, address, summary, latitude, longitude, status_code)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (code, name, body.scenicTypeCode or "heritage", body.ratingCode or "4A",
             int(body.areaId), int(body.supplierId), body.address, body.summary,
             body.latitude, body.longitude, status),
        )
        new_id = cursor.lastrowid
        ticket_ids = []
        for idx, (ticket_name, category) in enumerate(
            [("成人票", "adult"), ("学生票", "student")], start=1
        ):
            cursor.execute(
                """
                INSERT INTO scenic_ticket_types
                    (scenic_spot_id, ticket_type_code, ticket_type_name,
                     ticket_category_code, status_code)
                VALUES (%s,%s,%s,%s,'active')
                """,
                (new_id, f"TT{new_id}_{idx}", ticket_name, category),
            )
            ticket_ids.append(int(cursor.lastrowid))
        seeded = _seed_calendar(cursor, "scenic_ticket_daily", "ticket_type_id",
                                ticket_ids, price, stock)
    _log(
        principal,
        action_code="product.spot.create",
        action_label="新建景点",
        target_type="spot",
        target_id=new_id,
        summary=f"新建景点「{name}」状态={status}，自动生成 {len(ticket_ids)} 个票种 / {seeded} 条票价",
        after={"code": code, "name": name, "status": status, "tickets": len(ticket_ids)},
    )
    return {
        "ok": True,
        "message": f"已创建：{code}（含 2 个票种、365 天票价库存）",
        "id": new_id,
        "code": code,
    }


class RoomCreateBody(BaseModel):
    roomTypeName: str = ""
    categoryCode: str = "standard"
    maxGuests: int = 2
    areaSize: int = 25


class TicketCreateBody(BaseModel):
    ticketTypeName: str = ""
    categoryCode: str = "adult"


@router.post("/catalog/hotels/{hotel_id}/rooms")
def create_room(
    hotel_id: int,
    body: RoomCreateBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
) -> dict[str, Any]:
    if not fetch_one("SELECT 1 x FROM hotels WHERE id = %s", (hotel_id,)):
        return {"ok": False, "message": "酒店不存在"}
    name = (body.roomTypeName or "").strip()
    if not name:
        return {"ok": False, "message": "房型名称不能为空"}
    code = _next_code(f"RT{hotel_id}", "hotel_room_types", "room_type_code")
    with db_cursor() as (_, cursor):
        cursor.execute(
            """
            INSERT INTO hotel_room_types
                (hotel_id, room_type_code, room_type_name, room_type_category_code,
                 area_size, max_guests, status_code)
            VALUES (%s,%s,%s,%s,%s,%s,'active')
            """,
            (hotel_id, code, name, body.categoryCode or "standard",
             int(body.areaSize or 25), int(body.maxGuests or 2)),
        )
        new_id = cursor.lastrowid
    _log(
        principal,
        action_code="product.room.create",
        action_label="新增房型",
        target_type="hotel_room",
        target_id=new_id,
        summary=f"酒店#{hotel_id} 新增房型「{name}」",
    )
    return {"ok": True, "message": "房型已创建", "id": new_id, "code": code}


@router.post("/catalog/spots/{spot_id}/tickets")
def create_ticket(
    spot_id: int,
    body: TicketCreateBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
) -> dict[str, Any]:
    if not fetch_one("SELECT 1 x FROM scenic_spots WHERE id = %s", (spot_id,)):
        return {"ok": False, "message": "景点不存在"}
    name = (body.ticketTypeName or "").strip()
    if not name:
        return {"ok": False, "message": "票种名称不能为空"}
    code = _next_code(f"TT{spot_id}", "scenic_ticket_types", "ticket_type_code")
    with db_cursor() as (_, cursor):
        cursor.execute(
            """
            INSERT INTO scenic_ticket_types
                (scenic_spot_id, ticket_type_code, ticket_type_name, ticket_category_code, status_code)
            VALUES (%s,%s,%s,%s,'active')
            """,
            (spot_id, code, name, body.categoryCode or "adult"),
        )
        new_id = cursor.lastrowid
    _log(
        principal,
        action_code="product.ticket.create",
        action_label="新增票种",
        target_type="scenic_ticket",
        target_id=new_id,
        summary=f"景点#{spot_id} 新增票种「{name}」",
    )
    return {"ok": True, "message": "票种已创建", "id": new_id, "code": code}


# ==================== 库存与价格 ====================

def _inv_scope(kind: str, target_id: int) -> tuple[str, str, list[int]]:
    """把前端传的 kind 翻译成 (日库存表, 外键列, 作用到的 id 列表)。

    支持四种粒度：
      room/ticket → 单个房型/票种（后台"调价/库存"按钮传的就是子项 id）
      hotel/spot  → 整个酒店/景点下所有房型、票种的汇总
    """
    if kind == "room":
        if not fetch_one("SELECT 1 x FROM hotel_room_types WHERE id = %s", (int(target_id),)):
            return "", "", []
        return "hotel_room_daily", "room_type_id", [int(target_id)]
    if kind == "ticket":
        if not fetch_one("SELECT 1 x FROM scenic_ticket_types WHERE id = %s", (int(target_id),)):
            return "", "", []
        return "scenic_ticket_daily", "ticket_type_id", [int(target_id)]
    if kind == "spot":
        rows = fetch_all(
            "SELECT id FROM scenic_ticket_types WHERE scenic_spot_id = %s", (int(target_id),)
        )
        return "scenic_ticket_daily", "ticket_type_id", [int(r["id"]) for r in rows]
    rows = fetch_all(
        "SELECT id FROM hotel_room_types WHERE hotel_id = %s", (int(target_id),)
    )
    return "hotel_room_daily", "room_type_id", [int(r["id"]) for r in rows]


@router.get("/catalog/inventory", dependencies=[Depends(require_admin)])
def get_inventory(
    kind: str = Query(default="hotel", description="hotel=按酒店汇总房型，spot=按景点汇总票种"),
    targetId: int = Query(default=0, alias="targetId"),
    days: int = Query(default=14, ge=1, le=60),
) -> dict[str, Any]:
    """按天汇总：最低售价、总库存、可售库存。只读。"""
    start = date.today()
    end = start + timedelta(days=days - 1)
    if int(targetId) <= 0:
        return {"ok": True, "items": [], "fromDate": start.isoformat(), "toDate": end.isoformat()}

    table, key, ids = _inv_scope(kind, int(targetId))
    if not ids:
        return {"ok": True, "items": [], "fromDate": start.isoformat(), "toDate": end.isoformat()}
    placeholders = ",".join(["%s"] * len(ids))
    rows = fetch_all(
        f"""
        SELECT business_date AS dt,
               MIN(sale_price_amount) AS sale_price,
               SUM(total_inventory) AS total_inventory,
               SUM(available_inventory) AS available_inventory
        FROM {table}
        WHERE {key} IN ({placeholders}) AND business_date BETWEEN %s AND %s
        GROUP BY business_date ORDER BY business_date
        """,
        tuple(ids) + (start, end),
    )
    items = [
        {
            "date": str(r["dt"]),
            "salePrice": float(r["sale_price"] or 0),
            "totalInventory": int(r["total_inventory"] or 0),
            "availableInventory": int(r["available_inventory"] or 0),
        }
        for r in rows
    ]
    return {"ok": True, "items": items, "fromDate": start.isoformat(), "toDate": end.isoformat()}


class InventoryBody(BaseModel):
    kind: str = Field(default="hotel")
    targetId: int = Field(default=0, alias="targetId")
    fromDate: str = ""
    toDate: str | None = None
    salePrice: float | None = None
    totalInventory: int | None = None
    statusCode: str | None = None

    model_config = {"populate_by_name": True}


@router.put("/catalog/inventory")
def update_inventory(
    body: InventoryBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
) -> dict[str, Any]:
    """按日期区间批量改价 / 改库存 / 改状态。

    只动"总库存"和"售价"：可售库存 = 总库存 - 已占 - 已售，
    用 GREATEST 兜底，避免把已卖出去的库存算成可售。
    """
    if int(body.targetId) <= 0:
        return {"ok": False, "message": "缺少商品 ID"}
    try:
        start = date.fromisoformat((body.fromDate or "").strip()[:10])
    except ValueError:
        return {"ok": False, "message": "开始日期格式应为 YYYY-MM-DD"}
    end = start
    if body.toDate:
        try:
            end = date.fromisoformat(str(body.toDate).strip()[:10])
        except ValueError:
            return {"ok": False, "message": "结束日期格式应为 YYYY-MM-DD"}
    if end < start:
        return {"ok": False, "message": "结束日期不能早于开始日期"}
    if end - start > timedelta(days=90):
        return {"ok": False, "message": "一次最多调整 90 天"}

    table, key, ids = _inv_scope(body.kind, int(body.targetId))
    if not ids:
        return {"ok": False, "message": "这个商品下还没有房型/票种"}

    placeholders = ",".join(["%s"] * len(ids))
    sets, params = [], []
    if body.salePrice is not None:
        if body.salePrice <= 0:
            return {"ok": False, "message": "价格必须大于 0"}
        sets.append("sale_price_amount = %s")
        params.append(float(body.salePrice))
    if body.totalInventory is not None:
        if body.totalInventory < 0:
            return {"ok": False, "message": "库存不能为负"}
        sets.append(
            "total_inventory = %s, "
            "available_inventory = GREATEST(%s - reserved_inventory - sold_inventory, 0)"
        )
        params += [int(body.totalInventory), int(body.totalInventory)]
    if body.statusCode:
        sets.append("status_code = %s")
        params.append(body.statusCode)
    if not sets:
        return {"ok": False, "message": "请至少填写价格、库存或状态中的一项"}

    sql = (
        f"UPDATE {table} SET {', '.join(sets)} "
        f"WHERE {key} IN ({placeholders}) AND business_date BETWEEN %s AND %s"
    )
    with db_cursor() as (_, cursor):
        cursor.execute(sql, tuple(params) + tuple(ids) + (start, end))
        affected = cursor.rowcount

    # 区间里还没有记录的日期：同时给了价格和库存就补建。
    # 后台界面上那句"同时填写价格和总量，才能为空白日期新建库存记录"就是这段。
    created = 0
    if body.salePrice is not None and body.totalInventory is not None:
        existing = fetch_all(
            f"SELECT {key} AS k, business_date AS d FROM {table} "
            f"WHERE {key} IN ({placeholders}) AND business_date BETWEEN %s AND %s",
            tuple(ids) + (start, end),
        )
        have = {(int(r["k"]), str(r["d"])) for r in existing}
        unit = float(body.salePrice)
        settle = round(unit * DEFAULT_SETTLE_RATIO, 2)
        rows: list[tuple[Any, ...]] = []
        cur_day = start
        while cur_day <= end:
            for rid in ids:
                if (rid, cur_day.isoformat()) not in have:
                    rows.append((
                        rid, cur_day, int(body.totalInventory), int(body.totalInventory),
                        0, 0, "CNY", unit, settle, body.statusCode or "active",
                    ))
            cur_day += timedelta(days=1)
        if rows:
            with db_cursor() as (_, cursor):
                cursor.executemany(
                    f"INSERT INTO {table} "
                    f"({key}, business_date, total_inventory, available_inventory, "
                    f"reserved_inventory, sold_inventory, currency_code, "
                    f"sale_price_amount, settlement_price_amount, status_code) "
                    f"VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    rows,
                )
            created = len(rows)

    _log(
        principal,
        action_code="product.inventory.update",
        action_label="调整价格与库存",
        target_type=body.kind,
        target_id=body.targetId,
        summary=(
            f"{body.kind}#{body.targetId} {start}~{end} 改价={body.salePrice} "
            f"库存={body.totalInventory} 状态={body.statusCode or '-'}"
        ),
        after={
            "salePrice": body.salePrice,
            "totalInventory": body.totalInventory,
            "statusCode": body.statusCode,
            "affectedRows": affected,
            "createdRows": created,
        },
    )
    msg = f"已更新 {affected} 条"
    if created:
        msg += f"，新建 {created} 条"
    return {"ok": True, "message": msg, "affected": affected, "created": created}


# ==================== 操作日志 / 账号 ====================

@router.get("/operation-logs")
def list_operation_logs(
    principal: Annotated[AdminPrincipal, Depends(require_super_admin)],
    page: int = Query(default=1, ge=1),
    size: int = Query(default=30, ge=1, le=200),
    action: str = Query(default=""),
) -> dict[str, Any]:
    where, params = ["1=1"], []
    if action:
        where.append("action_code LIKE %s")
        params.append(f"%{action}%")
    cond = " AND ".join(where)
    total = int(
        (fetch_one(f"SELECT COUNT(*) c FROM admin_operation_logs WHERE {cond}", tuple(params)) or {}).get("c") or 0
    )
    rows = fetch_all(
        f"""
        SELECT id, account_id, username, role_code, action_code, action_label,
               target_type, target_id, summary, client_ip, created_at
        FROM admin_operation_logs
        WHERE {cond}
        ORDER BY id DESC
        LIMIT %s OFFSET %s
        """,
        tuple(params) + (size, (page - 1) * size),
    )
    items = [
        {
            "id": r["id"],
            "username": r["username"],
            "roleLabel": ROLE_LABEL.get(r["role_code"], r["role_code"]),
            "actionLabel": r["action_label"],
            "actionCode": r["action_code"],
            "targetType": r["target_type"],
            "targetId": r["target_id"],
            "summary": r["summary"],
            "ip": r.get("client_ip") or "",
            "createdAt": str(r["created_at"]),
        }
        for r in rows
    ]
    return {"ok": True, "items": items, "total": total, "page": page, "size": size}


@router.get("/login-attempts")
def list_login_attempts(
    principal: Annotated[AdminPrincipal, Depends(require_super_admin)],
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
    onlyFailed: int = Query(default=1, description="1=只看失败，0=全部"),
) -> dict[str, Any]:
    """后台登录尝试流水。表里混有 C 端记录，这里只取 admin 身份的部分。"""
    cond = "subject_type = 'admin'"
    params: list[Any] = []
    if onlyFailed:
        cond += " AND success = 0"

    total = int(
        (fetch_one(f"SELECT COUNT(*) c FROM auth_login_audit WHERE {cond}", tuple(params)) or {}).get("c") or 0
    )
    rows = fetch_all(
        f"""
        SELECT identifier, success, reason, client_ip, user_agent, created_at
        FROM auth_login_audit WHERE {cond}
        ORDER BY id DESC LIMIT %s OFFSET %s
        """,
        tuple(params) + (size, (page - 1) * size),
    )
    items = [
        {
            "username": r["identifier"],
            "success": bool(r["success"]),
            "reason": r["reason"] or "",
            "ip": r.get("client_ip") or "—",
            "userAgent": (r.get("user_agent") or "")[:80],
            "createdAt": str(r["created_at"]),
        }
        for r in rows
    ]

    stat = fetch_one(
        """
        SELECT COUNT(*) fails, COUNT(DISTINCT client_ip) ips, COUNT(DISTINCT identifier) accounts
        FROM auth_login_audit
        WHERE subject_type = 'admin' AND success = 0 AND created_at >= %s
        """,
        (local_now() - timedelta(hours=24),),
    ) or {}
    return {
        "ok": True,
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "last24h": {
            "fails": int(stat.get("fails") or 0),
            "ips": int(stat.get("ips") or 0),
            "accounts": int(stat.get("accounts") or 0),
        },
    }


@router.get("/accounts")
def list_accounts(
    principal: Annotated[AdminPrincipal, Depends(require_super_admin)],
) -> dict[str, Any]:
    """字段名按前端模板来（display_name / role_code / status_code），
    写成驼峰会让角色下拉变空、状态全显示"停用"。"""
    rows = fetch_all(
        """
        SELECT id, username, display_name, role_code, status_code, last_login_at
        FROM admin_accounts ORDER BY id
        """
    )
    items = [
        {
            "id": r["id"],
            "username": r["username"],
            "display_name": r["display_name"],
            "role_code": r["role_code"],
            "status_code": r["status_code"],
            "lastLoginAt": str(r["last_login_at"]) if r["last_login_at"] else "",
        }
        for r in rows
    ]
    roles = [{"code": k, "label": v} for k, v in ROLE_LABEL.items()]
    return {"ok": True, "items": items, "roles": roles}


class AccountCreateBody(BaseModel):
    username: str = ""
    password: str = ""
    displayName: str = ""
    roleCode: str = "cs"


class AccountUpdateBody(BaseModel):
    roleCode: str | None = None
    statusCode: str | None = None


def _active_super_admin_count(exclude_id: int) -> int:
    row = fetch_one(
        "SELECT COUNT(*) c FROM admin_accounts "
        "WHERE role_code = 'super_admin' AND status_code = 'active' AND id <> %s",
        (exclude_id,),
    )
    return int((row or {}).get("c") or 0)


@router.post("/accounts")
def create_account(
    body: AccountCreateBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin)],
) -> dict[str, Any]:
    if principal.role_code != "super_admin":
        return {"ok": False, "message": "只有超级管理员能新建账号"}
    username = (body.username or "").strip()
    if len(username) < 3:
        return {"ok": False, "message": "账号至少 3 位"}
    problem = password_problem(body.password)
    if problem:
        return {"ok": False, "message": problem}
    if body.roleCode not in ROLE_LABEL:
        return {"ok": False, "message": "角色不合法"}
    if fetch_one("SELECT 1 x FROM admin_accounts WHERE username = %s", (username,)):
        return {"ok": False, "message": "账号已存在"}

    from ..security import hash_password  # 与后台登录同一套哈希

    with db_cursor() as (_, cursor):
        cursor.execute(
            """
            INSERT INTO admin_accounts
                (username, password_hash, display_name, role_code, status_code,
                 failed_login_attempts, created_at, updated_at)
            VALUES (%s,%s,%s,%s,'active',0,NOW(),NOW())
            """,
            (username, hash_password(body.password), body.displayName or username, body.roleCode),
        )
        new_id = cursor.lastrowid
    _log(
        principal,
        action_code="account.create",
        action_label="新建后台账号",
        target_type="account",
        target_id=new_id,
        summary=f"新建账号「{username}」角色={body.roleCode}",
    )
    return {"ok": True, "message": "账号已创建", "id": new_id}


@router.put("/accounts/{account_id}")
def update_account(
    account_id: int,
    body: AccountUpdateBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin)],
) -> dict[str, Any]:
    if principal.role_code != "super_admin":
        return {"ok": False, "message": "只有超级管理员能修改账号"}
    row = fetch_one("SELECT * FROM admin_accounts WHERE id = %s", (account_id,))
    if row is None:
        return {"ok": False, "message": "账号不存在"}

    # 保护最后一名可用的超级管理员：没有它后台就没人能管了
    losing_super = row["role_code"] == "super_admin" and (
        (body.roleCode and body.roleCode != "super_admin") or body.statusCode == "inactive"
    )
    if losing_super and _active_super_admin_count(account_id) == 0:
        return {"ok": False, "message": "系统至少要保留一个可用的超级管理员"}

    fields, params = [], []
    if body.roleCode:
        if body.roleCode not in ROLE_LABEL:
            return {"ok": False, "message": "角色不合法"}
        fields.append("role_code = %s")
        params.append(body.roleCode)
    if body.statusCode:
        fields.append("status_code = %s")
        params.append(body.statusCode)
    if not fields:
        return {"ok": False, "message": "没有要修改的字段"}

    with db_cursor() as (_, cursor):
        cursor.execute(
            f"UPDATE admin_accounts SET {', '.join(fields)}, updated_at = NOW() WHERE id = %s",
            tuple(params) + (account_id,),
        )
    _log(
        principal,
        action_code="account.update",
        action_label="修改后台账号",
        target_type="account",
        target_id=account_id,
        summary=f"账号「{row['username']}」角色 {row['role_code']}→{body.roleCode or row['role_code']}"
                f" 状态 {row['status_code']}→{body.statusCode or row['status_code']}",
    )
    return {"ok": True, "message": "已保存"}


# ==================== 已有商品一键补齐房型 / 票种 / 库存 ====================

class BootstrapBody(BaseModel):
    salePrice: float = DEFAULT_SALE_PRICE
    totalInventory: int = DEFAULT_INVENTORY


@router.post("/catalog/{kind}/{target_id}/bootstrap")
def bootstrap_product(
    kind: str,
    target_id: int,
    body: BootstrapBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
) -> dict[str, Any]:
    """给空壳商品补齐默认房型/票种和一年房态，解决"建完没房型、游客下不了单"。"""
    price = float(body.salePrice or DEFAULT_SALE_PRICE)
    stock = int(body.totalInventory if body.totalInventory is not None else DEFAULT_INVENTORY)
    if price <= 0:
        return {"ok": False, "message": "售价必须大于 0"}

    if kind == "hotels":
        if not fetch_one("SELECT 1 x FROM hotels WHERE id = %s", (target_id,)):
            return {"ok": False, "message": "酒店不存在"}
        have = int((fetch_one(
            "SELECT COUNT(*) c FROM hotel_room_types WHERE hotel_id = %s", (target_id,)
        ) or {}).get("c") or 0)
        if have:
            return {"ok": False, "message": "该酒店已有房型，无需补齐"}
        with db_cursor() as (_, cursor):
            ids = []
            for idx, (room_name, category, guests) in enumerate(
                [("大床房", "double", 2), ("双床房", "twin", 2)], start=1
            ):
                cursor.execute(
                    """
                    INSERT INTO hotel_room_types
                        (hotel_id, room_type_code, room_type_name, room_type_category_code,
                         area_size, max_guests, status_code)
                    VALUES (%s,%s,%s,%s,%s,%s,'active')
                    """,
                    (target_id, f"RT{target_id}_{idx}", room_name, category, 28, guests),
                )
                ids.append(int(cursor.lastrowid))
            seeded = _seed_calendar(cursor, "hotel_room_daily", "room_type_id",
                                    ids, price, stock)
    elif kind == "spots":
        if not fetch_one("SELECT 1 x FROM scenic_spots WHERE id = %s", (target_id,)):
            return {"ok": False, "message": "景点不存在"}
        have = int((fetch_one(
            "SELECT COUNT(*) c FROM scenic_ticket_types WHERE scenic_spot_id = %s", (target_id,)
        ) or {}).get("c") or 0)
        if have:
            return {"ok": False, "message": "该景点已有票种，无需补齐"}
        with db_cursor() as (_, cursor):
            ids = []
            for idx, (ticket_name, category) in enumerate(
                [("成人票", "adult"), ("学生票", "student")], start=1
            ):
                cursor.execute(
                    """
                    INSERT INTO scenic_ticket_types
                        (scenic_spot_id, ticket_type_code, ticket_type_name,
                         ticket_category_code, status_code)
                    VALUES (%s,%s,%s,%s,'active')
                    """,
                    (target_id, f"TT{target_id}_{idx}", ticket_name, category),
                )
                ids.append(int(cursor.lastrowid))
            seeded = _seed_calendar(cursor, "scenic_ticket_daily", "ticket_type_id",
                                    ids, price, stock)
    else:
        return {"ok": False, "message": "kind 只能是 hotels 或 spots"}

    _log(
        principal,
        action_code="product.bootstrap",
        action_label="一键补齐商品",
        target_type=kind,
        target_id=target_id,
        summary=f"{kind}#{target_id} 补齐 {len(ids)} 个子项 / {seeded} 条库存，售价 {price} 库存 {stock}",
    )
    return {"ok": True, "message": f"已补齐 {len(ids)} 个子项、{seeded} 条库存", "created": seeded}


# ==================== 供应商管理 ====================

SUPPLIER_TYPE_LABEL = {
    "hotel": "酒店", "scenic": "景区", "flight": "机票",
    "train": "火车票", "bus": "汽车票", "transfer": "接送",
}


class SupplierCreateBody(BaseModel):
    name: str = ""
    typeCode: str = "hotel"
    areaId: int = 0
    contactName: str = ""
    contactPhone: str = ""


class SupplierUpdateBody(BaseModel):
    name: str | None = None
    contactName: str | None = None
    contactPhone: str | None = None
    statusCode: str | None = None


@router.get("/suppliers")
def list_suppliers(
    principal: Annotated[AdminPrincipal, Depends(require_admin)],
    keyword: str = Query(default=""),
) -> dict[str, Any]:
    where, params = ["1=1"], []
    if keyword.strip():
        where.append("(s.supplier_name LIKE %s OR s.supplier_code LIKE %s)")
        kw = f"%{keyword.strip()}%"
        params += [kw, kw]
    rows = fetch_all(
        f"""
        SELECT s.id, s.supplier_code, s.supplier_name, s.supplier_type_code,
               s.contact_name, s.contact_phone, s.status_code,
               a.area_name AS city_name,
               (SELECT COUNT(*) FROM hotels h WHERE h.supplier_id = s.id) AS hotel_count,
               (SELECT COUNT(*) FROM scenic_spots sp WHERE sp.supplier_id = s.id) AS spot_count
        FROM suppliers s
        LEFT JOIN areas a ON a.id = s.area_id
        WHERE {' AND '.join(where)}
        ORDER BY s.id DESC
        LIMIT 300
        """,
        tuple(params),
    )
    return {
        "ok": True,
        "items": [
            {
                "id": int(r["id"]),
                "code": r["supplier_code"],
                "name": r["supplier_name"],
                "typeCode": r["supplier_type_code"],
                "typeLabel": SUPPLIER_TYPE_LABEL.get(r["supplier_type_code"], r["supplier_type_code"]),
                "cityName": r["city_name"] or "",
                "contactName": r["contact_name"] or "",
                "contactPhone": r["contact_phone"] or "",
                "statusCode": r["status_code"],
                "hotelCount": int(r["hotel_count"] or 0),
                "spotCount": int(r["spot_count"] or 0),
            }
            for r in rows
        ],
    }


@router.post("/suppliers")
def create_supplier(
    body: SupplierCreateBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
) -> dict[str, Any]:
    name = (body.name or "").strip()
    if not name:
        return {"ok": False, "message": "供应商名称不能为空"}
    if body.typeCode not in SUPPLIER_TYPE_LABEL:
        return {"ok": False, "message": "供应商类型不合法"}
    if int(body.areaId) <= 0:
        return {"ok": False, "message": "请选择所在城市"}
    code = _next_code("SUP", "suppliers", "supplier_code")
    with db_cursor() as (_, cursor):
        cursor.execute(
            """
            INSERT INTO suppliers
                (supplier_code, supplier_name, supplier_type_code, area_id,
                 contact_name, contact_phone, status_code)
            VALUES (%s,%s,%s,%s,%s,%s,'active')
            """,
            (code, name, body.typeCode, int(body.areaId),
             body.contactName or "", body.contactPhone or ""),
        )
        new_id = int(cursor.lastrowid)
    _log(principal, "supplier.create", "新增供应商", "supplier", new_id,
         f"新增供应商「{name}」类型={body.typeCode}")
    return {"ok": True, "message": f"已新增供应商 {code}", "id": new_id, "code": code}


@router.put("/suppliers/{supplier_id}")
def update_supplier(
    supplier_id: int,
    body: SupplierUpdateBody,
    principal: Annotated[AdminPrincipal, Depends(require_admin_operator)],
) -> dict[str, Any]:
    row = fetch_one("SELECT * FROM suppliers WHERE id = %s", (supplier_id,))
    if row is None:
        return {"ok": False, "message": "供应商不存在"}
    fields, params = [], []
    if body.name is not None:
        fields.append("supplier_name = %s")
        params.append(body.name)
    if body.contactName is not None:
        fields.append("contact_name = %s")
        params.append(body.contactName)
    if body.contactPhone is not None:
        fields.append("contact_phone = %s")
        params.append(body.contactPhone)
    if body.statusCode:
        if body.statusCode not in {"active", "inactive"}:
            return {"ok": False, "message": "状态只能是 active / inactive"}
        fields.append("status_code = %s")
        params.append(body.statusCode)
    if not fields:
        return {"ok": False, "message": "没有要修改的字段"}
    with db_cursor() as (_, cursor):
        cursor.execute(
            f"UPDATE suppliers SET {', '.join(fields)}, updated_at = NOW() WHERE id = %s",
            tuple(params) + (supplier_id,),
        )
    _log(principal, "supplier.update", "修改供应商", "supplier", supplier_id,
         f"修改供应商「{row['supplier_name']}」")
    return {"ok": True, "message": "已保存"}
