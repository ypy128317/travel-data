"""运营后台 · 商品与库存管理。

C 端展示的酒店、房型、景点、票种，以及每日价格和库存，全部来自这里。
此前这套数据只有读取接口，价格库存靠脚本灌库；本模块补上运营侧的写入能力，
让"上新、调价、调库存、上下架"不再需要直接改数据库。

权限：读取对所有后台角色开放，写入仅超级管理员与运营（catalog_writer）。
每一次写入都会落一条 audit 日志，记录改前/改后值。
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel

from ..audit_log import client_ip, record_admin_action
from ..database import db_cursor, fetch_all, fetch_one
from ..dependencies import AdminPrincipal, require_admin, require_catalog_writer
from ..errors import bad_request, conflict, not_found
from ..utils import local_now

router = APIRouter(prefix="/api/admin/catalog", tags=["admin-catalog"])

MAX_INVENTORY_DAYS = 92
DEFAULT_CURRENCY = "CNY"
DEFAULT_SUPPLIER_ID = 1

STATUS_LABEL = {"active": "在售", "inactive": "下架", "soldout": "售罄"}


# ---------------------------------------------------------------- 通用工具
def _text(value: Any, max_len: int = 255) -> str:
    return str(value if value is not None else "").strip()[:max_len]


def _bool(v: Any) -> bool:
    return v is True or str(v).lower() in {"1", "true", "yes"}


def _page_args(page: int, size: int) -> tuple[int, int]:
    page = max(1, int(page or 1))
    size = min(200, max(1, int(size or 20)))
    return size, (page - 1) * size


def _like(kw: str) -> str:
    return "%" + kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _updated_fields(payload: BaseModel, mapping: dict[str, str]) -> dict[str, Any]:
    """只取请求中显式传入的字段，做列名映射。"""
    data = payload.model_dump(exclude_unset=True)
    out: dict[str, Any] = {}
    for api_name, column in mapping.items():
        if api_name in data and data[api_name] is not None:
            out[column] = data[api_name]
    return out


def _update_row(
    table: str,
    row_id: int,
    changes: dict[str, Any],
    principal: AdminPrincipal,
    request: Request,
    action_label: str,
    target_type: str,
    snapshot_sql: str,
    summary_builder,
) -> dict[str, Any]:
    """通用 UPDATE：取快照 → 更新 → 记审计。"""
    before = fetch_one(snapshot_sql, (row_id,))
    if before is None:
        raise not_found("记录不存在")
    if not changes:
        raise bad_request("没有需要修改的字段")
    changes["updated_at"] = local_now()
    cols = ", ".join(f"{c} = %s" for c in changes)
    params = list(changes.values()) + [row_id]
    with db_cursor() as (_, cursor):
        cursor.execute(f"UPDATE {table} SET {cols} WHERE id = %s", params)
    after = fetch_one(snapshot_sql, (row_id,))
    record_admin_action(
        principal,
        action_code=f"{target_type}.update",
        action_label=action_label,
        target_type=target_type,
        target_id=row_id,
        summary=summary_builder(before, after or {}),
        before=before,
        after=after,
        client_ip=client_ip(request),
    )
    return {"ok": True, "item": after}


def _status_filter(status: str) -> tuple[str, str]:
    status = _text(status, 20)
    return status, status


# ---------------------------------------------------------------- 概览
@router.get("/summary", dependencies=[Depends(require_admin)])
def catalog_summary() -> dict[str, Any]:
    def cnt(sql: str) -> int:
        row = fetch_one(sql)
        return int(row["n"]) if row else 0

    return {
        "ok": True,
        "hotels": cnt("SELECT COUNT(*) AS n FROM hotels WHERE status_code='active'"),
        "hotelRooms": cnt("SELECT COUNT(*) AS n FROM hotel_room_types WHERE status_code='active'"),
        "spots": cnt("SELECT COUNT(*) AS n FROM scenic_spots WHERE status_code='active'"),
        "ticketTypes": cnt("SELECT COUNT(*) AS n FROM scenic_ticket_types WHERE status_code='active'"),
        "inventoryDays": cnt(
            "SELECT COUNT(*) AS n FROM scenic_ticket_daily WHERE business_date >= CURDATE()"
        ),
        "roomNights": cnt(
            "SELECT COUNT(*) AS n FROM hotel_room_daily WHERE business_date >= CURDATE()"
        ),
    }


# ---------------------------------------------------------------- 区域
@router.get("/areas", dependencies=[Depends(require_admin)])
def list_areas(
    keyword: str = Query("", description="城市名关键词"),
    limit: int = Query(400, ge=1, le=800),
) -> dict[str, Any]:
    kw = _text(keyword, 40)
    rows = fetch_all(
        """SELECT id, area_name, area_full_name, level FROM areas
           WHERE level <= 2 AND (%s = '' OR area_name LIKE %s)
           ORDER BY level, id LIMIT %s""",
        (kw, _like(kw) if kw else "", limit),
    )
    return {"ok": True, "items": rows}


# ---------------------------------------------------------------- 酒店
HOTEL_COLS = {
    "hotelCode": "hotel_code",
    "hotelName": "hotel_name",
    "hotelTypeCode": "hotel_type_code",
    "starRatingCode": "star_rating_code",
    "areaId": "area_id",
    "address": "address",
    "summary": "summary",
    "contactPhone": "contact_phone",
    "checkInTime": "check_in_time",
    "checkOutTime": "check_out_time",
    "supplierId": "supplier_id",
    "statusCode": "status_code",
}
HOTEL_SNAPSHOT = """SELECT id, hotel_code, hotel_name, hotel_type_code, star_rating_code,
       area_id, address, summary, contact_phone, check_in_time, check_out_time,
       supplier_id, status_code FROM hotels WHERE id = %s"""


class HotelBody(BaseModel):
    hotelCode: str | None = None
    hotelName: str | None = None
    hotelTypeCode: str | None = None
    starRatingCode: str | None = None
    areaId: int | None = None
    address: str | None = None
    summary: str | None = None
    contactPhone: str | None = None
    checkInTime: str | None = None
    checkOutTime: str | None = None
    supplierId: int | None = None
    statusCode: str | None = None


@router.get("/hotels", dependencies=[Depends(require_admin)])
def list_hotels(
    keyword: str = Query(""),
    status: str = Query(""),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    cityId: int = Query(0),
) -> dict[str, Any]:
    kw = _text(keyword, 60)
    st, _ = _status_filter(status)
    limit, offset = _page_args(page, size)
    where = "WHERE (%s = '' OR h.hotel_name LIKE %s OR h.hotel_code LIKE %s OR h.address LIKE %s)"
    params: list[Any] = [kw, _like(kw) if kw else "", _like(kw) if kw else "", _like(kw) if kw else ""]
    if st:
        where += " AND h.status_code = %s"
        params.append(st)
    if cityId:
        where += " AND (h.area_id = %s OR a.parent_id = %s)"
        params.extend([cityId, cityId])
    total_row = fetch_one(
        f"""SELECT COUNT(*) AS n FROM hotels h LEFT JOIN areas a ON a.id = h.area_id {where}""",
        params,
    )
    rows = fetch_all(
        f"""SELECT h.id, h.hotel_code, h.hotel_name, h.hotel_type_code, h.star_rating_code,
                   h.area_id, a.area_name, a.area_full_name, h.address, h.summary,
                   h.contact_phone, h.supplier_id, h.status_code,
                   (SELECT COUNT(*) FROM hotel_room_types r WHERE r.hotel_id = h.id) AS room_types
            FROM hotels h LEFT JOIN areas a ON a.id = h.area_id
            {where} ORDER BY h.id DESC LIMIT %s OFFSET %s""",
        params + [limit, offset],
    )
    return {
        "ok": True,
        "items": rows,
        "total": int(total_row["n"]) if total_row else 0,
        "page": page,
        "size": limit,
    }


@router.get("/hotels/{hotel_id}", dependencies=[Depends(require_admin)])
def get_hotel(hotel_id: int) -> dict[str, Any]:
    row = fetch_one(HOTEL_SNAPSHOT, (hotel_id,))
    if row is None:
        raise not_found("酒店不存在")
    return {"ok": True, "item": row}


@router.post("/hotels", dependencies=[Depends(require_catalog_writer)])
def create_hotel(
    body: HotelBody,
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_catalog_writer)],
) -> dict[str, Any]:
    name = _text(body.hotelName, 200)
    if not name:
        raise bad_request("请填写酒店名称")
    if not body.areaId:
        raise bad_request("请选择所在城市/区域")
    code = _text(body.hotelCode, 30) or f"HOTELUI{int(local_now().timestamp())}"
    if fetch_one("SELECT id FROM hotels WHERE hotel_code = %s", (code,)):
        raise conflict("酒店编码已存在，请换一个")
    now = local_now()
    with db_cursor() as (_, cursor):
        cursor.execute(
            """INSERT INTO hotels
               (hotel_code, hotel_name, hotel_type_code, star_rating_code, area_id,
                address, summary, contact_phone, check_in_time, check_out_time,
                supplier_id, status_code, created_at, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                code,
                name,
                _text(body.hotelTypeCode, 30) or "business",
                _text(body.starRatingCode, 10) or "4",
                int(body.areaId),
                _text(body.address, 255),
                _text(body.summary, 2000),
                _text(body.contactPhone, 30),
                body.checkInTime or None,
                body.checkOutTime or None,
                int(body.supplierId or DEFAULT_SUPPLIER_ID),
                _text(body.statusCode, 20) or "active",
                now,
                now,
            ),
        )
        new_id = cursor.lastrowid
    after = fetch_one(HOTEL_SNAPSHOT, (new_id,))
    record_admin_action(
        principal,
        action_code="hotel.create",
        action_label="新增酒店",
        target_type="hotel",
        target_id=new_id,
        summary=f"新增酒店「{name}」",
        before=None,
        after=after,
        client_ip=client_ip(request),
    )
    return {"ok": True, "item": after}


@router.put("/hotels/{hotel_id}", dependencies=[Depends(require_catalog_writer)])
def update_hotel(
    body: HotelBody,
    hotel_id: int,
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_catalog_writer)],
) -> dict[str, Any]:
    changes = _updated_fields(body, HOTEL_COLS)
    for k in ("hotel_code", "hotel_name", "hotel_type_code", "star_rating_code", "status_code"):
        if k in changes:
            changes[k] = _text(changes[k], 200 if k == "hotel_name" else 30)

    def summary(before: dict[str, Any], after: dict[str, Any]) -> str:
        parts = []
        if after.get("hotel_name") != before.get("hotel_name"):
            parts.append(f"名称 {before.get('hotel_name')} → {after.get('hotel_name')}")
        if after.get("status_code") != before.get("status_code"):
            parts.append(f"状态 {before.get('status_code')} → {after.get('status_code')}")
        return "修改酒店：" + ("；".join(parts) if parts else "资料更新")

    return _update_row(
        "hotels", hotel_id, changes, principal, request, "修改酒店", "hotel", HOTEL_SNAPSHOT, summary
    )


# ---------------------------------------------------------------- 房型
ROOM_COLS = {
    "roomTypeCode": "room_type_code",
    "roomTypeName": "room_type_name",
    "roomTypeCategoryCode": "room_type_category_code",
    "areaSize": "area_size",
    "maxGuests": "max_guests",
    "statusCode": "status_code",
}
ROOM_SNAPSHOT = """SELECT id, hotel_id, room_type_code, room_type_name, room_type_category_code,
       area_size, max_guests, status_code FROM hotel_room_types WHERE id = %s"""


class RoomBody(BaseModel):
    roomTypeCode: str | None = None
    roomTypeName: str | None = None
    roomTypeCategoryCode: str | None = None
    areaSize: int | None = None
    maxGuests: int | None = None
    statusCode: str | None = None


@router.get("/hotels/{hotel_id}/rooms", dependencies=[Depends(require_admin)])
def list_rooms(hotel_id: int) -> dict[str, Any]:
    rows = fetch_all(
        """SELECT r.id, r.hotel_id, r.room_type_code, r.room_type_name, r.room_type_category_code,
                  r.area_size, r.max_guests, r.status_code,
                  (SELECT MIN(sale_price_amount) FROM hotel_room_daily d
                    WHERE d.room_type_id = r.id AND d.business_date >= CURDATE()) AS min_price,
                  (SELECT COUNT(*) FROM hotel_room_daily d
                    WHERE d.room_type_id = r.id AND d.business_date >= CURDATE()) AS days_left
           FROM hotel_room_types r WHERE r.hotel_id = %s ORDER BY r.id""",
        (hotel_id,),
    )
    return {"ok": True, "items": rows}


@router.post("/hotels/{hotel_id}/rooms", dependencies=[Depends(require_catalog_writer)])
def create_room(
    body: RoomBody,
    hotel_id: int,
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_catalog_writer)],
) -> dict[str, Any]:
    if fetch_one("SELECT id FROM hotels WHERE id = %s", (hotel_id,)) is None:
        raise not_found("酒店不存在")
    name = _text(body.roomTypeName, 120)
    if not name:
        raise bad_request("请填写房型名称")
    code = _text(body.roomTypeCode, 30) or f"ROOMUI{int(local_now().timestamp())}"
    if fetch_one("SELECT id FROM hotel_room_types WHERE room_type_code = %s", (code,)):
        raise conflict("房型编码已存在")
    now = local_now()
    with db_cursor() as (_, cursor):
        cursor.execute(
            """INSERT INTO hotel_room_types
               (hotel_id, room_type_code, room_type_name, room_type_category_code,
                area_size, max_guests, status_code, created_at, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                hotel_id,
                code,
                name,
                _text(body.roomTypeCategoryCode, 30) or "double",
                int(body.areaSize or 0),
                int(body.maxGuests or 2),
                _text(body.statusCode, 20) or "active",
                now,
                now,
            ),
        )
        new_id = cursor.lastrowid
    after = fetch_one(ROOM_SNAPSHOT, (new_id,))
    record_admin_action(
        principal, "room.create", "新增房型", "room", new_id,
        f"酒店 #{hotel_id} 新增房型「{name}」", None, after, client_ip(request),
    )
    return {"ok": True, "item": after}


@router.put("/rooms/{room_id}", dependencies=[Depends(require_catalog_writer)])
def update_room(
    body: RoomBody,
    room_id: int,
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_catalog_writer)],
) -> dict[str, Any]:
    changes = _updated_fields(body, ROOM_COLS)

    def summary(before: dict[str, Any], after: dict[str, Any]) -> str:
        if after.get("status_code") != before.get("status_code"):
            return f"房型「{before.get('room_type_name')}」状态 {before.get('status_code')} → {after.get('status_code')}"
        return f"修改房型「{before.get('room_type_name')}」"

    return _update_row(
        "hotel_room_types", room_id, changes, principal, request, "修改房型", "room", ROOM_SNAPSHOT, summary
    )


# ---------------------------------------------------------------- 景点
SPOT_COLS = {
    "scenicCode": "scenic_code",
    "scenicName": "scenic_name",
    "scenicTypeCode": "scenic_type_code",
    "ratingCode": "rating_code",
    "areaId": "area_id",
    "address": "address",
    "summary": "summary",
    "coverImageUrl": "cover_image_url",
    "openTime": "open_time",
    "closeTime": "close_time",
    "supplierId": "supplier_id",
    "statusCode": "status_code",
}
SPOT_SNAPSHOT = """SELECT id, scenic_code, scenic_name, scenic_type_code, rating_code, area_id,
       address, summary, cover_image_url, open_time, close_time, supplier_id, status_code
       FROM scenic_spots WHERE id = %s"""


class SpotBody(BaseModel):
    scenicCode: str | None = None
    scenicName: str | None = None
    scenicTypeCode: str | None = None
    ratingCode: str | None = None
    areaId: int | None = None
    address: str | None = None
    summary: str | None = None
    coverImageUrl: str | None = None
    openTime: str | None = None
    closeTime: str | None = None
    supplierId: int | None = None
    statusCode: str | None = None


@router.get("/spots", dependencies=[Depends(require_admin)])
def list_spots(
    keyword: str = Query(""),
    status: str = Query(""),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    cityId: int = Query(0),
) -> dict[str, Any]:
    kw = _text(keyword, 60)
    st, _ = _status_filter(status)
    limit, offset = _page_args(page, size)
    where = "WHERE (%s = '' OR s.scenic_name LIKE %s OR s.scenic_code LIKE %s)"
    params: list[Any] = [kw, _like(kw) if kw else "", _like(kw) if kw else ""]
    if st:
        where += " AND s.status_code = %s"
        params.append(st)
    if cityId:
        where += " AND (s.area_id = %s OR a.parent_id = %s)"
        params.extend([cityId, cityId])
    total_row = fetch_one(
        f"SELECT COUNT(*) AS n FROM scenic_spots s LEFT JOIN areas a ON a.id = s.area_id {where}", params
    )
    rows = fetch_all(
        f"""SELECT s.id, s.scenic_code, s.scenic_name, s.scenic_type_code, s.rating_code,
                   s.area_id, a.area_name, s.address, s.summary, s.cover_image_url,
                   s.supplier_id, s.status_code,
                   (SELECT COUNT(*) FROM scenic_ticket_types t WHERE t.scenic_spot_id = s.id) AS ticket_types
            FROM scenic_spots s LEFT JOIN areas a ON a.id = s.area_id
            {where} ORDER BY s.id DESC LIMIT %s OFFSET %s""",
        params + [limit, offset],
    )
    return {"ok": True, "items": rows, "total": int(total_row["n"]) if total_row else 0, "page": page, "size": limit}


@router.get("/spots/{spot_id}", dependencies=[Depends(require_admin)])
def get_spot(spot_id: int) -> dict[str, Any]:
    row = fetch_one(SPOT_SNAPSHOT, (spot_id,))
    if row is None:
        raise not_found("景点不存在")
    return {"ok": True, "item": row}


@router.post("/spots", dependencies=[Depends(require_catalog_writer)])
def create_spot(
    body: SpotBody,
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_catalog_writer)],
) -> dict[str, Any]:
    name = _text(body.scenicName, 200)
    if not name:
        raise bad_request("请填写景点名称")
    if not body.areaId:
        raise bad_request("请选择所在城市/区域")
    code = _text(body.scenicCode, 30) or f"SCENICUI{int(local_now().timestamp())}"
    if fetch_one("SELECT id FROM scenic_spots WHERE scenic_code = %s", (code,)):
        raise conflict("景点编码已存在")
    now = local_now()
    with db_cursor() as (_, cursor):
        cursor.execute(
            """INSERT INTO scenic_spots
               (scenic_code, scenic_name, scenic_type_code, rating_code, area_id, address,
                summary, cover_image_url, open_time, close_time, supplier_id, status_code,
                created_at, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                code,
                name,
                _text(body.scenicTypeCode, 30) or "heritage",
                _text(body.ratingCode, 10) or "4A",
                int(body.areaId),
                _text(body.address, 255),
                _text(body.summary, 2000),
                _text(body.coverImageUrl, 255),
                body.openTime or None,
                body.closeTime or None,
                int(body.supplierId or DEFAULT_SUPPLIER_ID),
                _text(body.statusCode, 20) or "active",
                now,
                now,
            ),
        )
        new_id = cursor.lastrowid
    after = fetch_one(SPOT_SNAPSHOT, (new_id,))
    record_admin_action(
        principal, "spot.create", "新增景点", "spot", new_id,
        f"新增景点「{name}」", None, after, client_ip(request),
    )
    return {"ok": True, "item": after}


@router.put("/spots/{spot_id}", dependencies=[Depends(require_catalog_writer)])
def update_spot(
    body: SpotBody,
    spot_id: int,
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_catalog_writer)],
) -> dict[str, Any]:
    changes = _updated_fields(body, SPOT_COLS)

    def summary(before: dict[str, Any], after: dict[str, Any]) -> str:
        parts = []
        if after.get("scenic_name") != before.get("scenic_name"):
            parts.append(f"名称 {before.get('scenic_name')} → {after.get('scenic_name')}")
        if after.get("status_code") != before.get("status_code"):
            parts.append(f"状态 {before.get('status_code')} → {after.get('status_code')}")
        return "修改景点：" + ("；".join(parts) if parts else "资料更新")

    return _update_row(
        "scenic_spots", spot_id, changes, principal, request, "修改景点", "spot", SPOT_SNAPSHOT, summary
    )


# ---------------------------------------------------------------- 票种
TICKET_COLS = {
    "ticketTypeCode": "ticket_type_code",
    "ticketTypeName": "ticket_type_name",
    "ticketCategoryCode": "ticket_category_code",
    "statusCode": "status_code",
}
TICKET_SNAPSHOT = """SELECT id, scenic_spot_id, ticket_type_code, ticket_type_name,
       ticket_category_code, status_code FROM scenic_ticket_types WHERE id = %s"""


class TicketBody(BaseModel):
    ticketTypeCode: str | None = None
    ticketTypeName: str | None = None
    ticketCategoryCode: str | None = None
    statusCode: str | None = None


@router.get("/spots/{spot_id}/tickets", dependencies=[Depends(require_admin)])
def list_tickets(spot_id: int) -> dict[str, Any]:
    rows = fetch_all(
        """SELECT t.id, t.scenic_spot_id, t.ticket_type_code, t.ticket_type_name,
                  t.ticket_category_code, t.status_code,
                  (SELECT MIN(sale_price_amount) FROM scenic_ticket_daily d
                    WHERE d.ticket_type_id = t.id AND d.business_date >= CURDATE()) AS min_price,
                  (SELECT SUM(available_inventory) FROM scenic_ticket_daily d
                    WHERE d.ticket_type_id = t.id AND d.business_date >= CURDATE()) AS available_sum,
                  (SELECT COUNT(*) FROM scenic_ticket_daily d
                    WHERE d.ticket_type_id = t.id AND d.business_date >= CURDATE()) AS days_left
           FROM scenic_ticket_types t WHERE t.scenic_spot_id = %s ORDER BY t.id""",
        (spot_id,),
    )
    return {"ok": True, "items": rows}


@router.post("/spots/{spot_id}/tickets", dependencies=[Depends(require_catalog_writer)])
def create_ticket(
    body: TicketBody,
    spot_id: int,
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_catalog_writer)],
) -> dict[str, Any]:
    if fetch_one("SELECT id FROM scenic_spots WHERE id = %s", (spot_id,)) is None:
        raise not_found("景点不存在")
    name = _text(body.ticketTypeName, 120)
    if not name:
        raise bad_request("请填写票种名称")
    code = _text(body.ticketTypeCode, 30) or f"TICKETUI{int(local_now().timestamp())}"
    if fetch_one("SELECT id FROM scenic_ticket_types WHERE ticket_type_code = %s", (code,)):
        raise conflict("票种编码已存在")
    now = local_now()
    with db_cursor() as (_, cursor):
        cursor.execute(
            """INSERT INTO scenic_ticket_types
               (scenic_spot_id, ticket_type_code, ticket_type_name, ticket_category_code,
                status_code, created_at, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (
                spot_id,
                code,
                name,
                _text(body.ticketCategoryCode, 30) or "adult",
                _text(body.statusCode, 20) or "active",
                now,
                now,
            ),
        )
        new_id = cursor.lastrowid
    after = fetch_one(TICKET_SNAPSHOT, (new_id,))
    record_admin_action(
        principal, "ticket.create", "新增票种", "ticket", new_id,
        f"景点 #{spot_id} 新增票种「{name}」", None, after, client_ip(request),
    )
    return {"ok": True, "item": after}


@router.put("/tickets/{ticket_id}", dependencies=[Depends(require_catalog_writer)])
def update_ticket(
    body: TicketBody,
    ticket_id: int,
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_catalog_writer)],
) -> dict[str, Any]:
    changes = _updated_fields(body, TICKET_COLS)

    def summary(before: dict[str, Any], after: dict[str, Any]) -> str:
        if after.get("status_code") != before.get("status_code"):
            return f"票种「{before.get('ticket_type_name')}」状态 {before.get('status_code')} → {after.get('status_code')}"
        return f"修改票种「{before.get('ticket_type_name')}」"

    return _update_row(
        "scenic_ticket_types", ticket_id, changes, principal, request,
        "修改票种", "ticket", TICKET_SNAPSHOT, summary,
    )


# ---------------------------------------------------------------- 价格与库存
class InventoryBody(BaseModel):
    kind: str
    targetId: int
    fromDate: str | None = None
    toDate: str | None = None
    days: int | None = None
    salePrice: float | None = None
    totalInventory: int | None = None
    statusCode: str | None = None


def _inventory_table(kind: str) -> tuple[str, str, str, str]:
    """返回 (日表, 外键列, 主表, 主表名称列)。"""
    if kind == "ticket":
        return "scenic_ticket_daily", "ticket_type_id", "scenic_ticket_types", "ticket_type_name"
    if kind == "room":
        return "hotel_room_daily", "room_type_id", "hotel_room_types", "room_type_name"
    raise bad_request("kind 只能是 ticket 或 room")


def _date_range(body: InventoryBody) -> tuple[date, date]:
    today = local_now().date()
    if body.fromDate:
        try:
            start = date.fromisoformat(body.fromDate)
        except ValueError:
            raise bad_request("开始日期格式应为 YYYY-MM-DD")
    else:
        start = today
    if body.toDate:
        try:
            end = date.fromisoformat(body.toDate)
        except ValueError:
            raise bad_request("结束日期格式应为 YYYY-MM-DD")
    else:
        end = start + timedelta(days=max(1, int(body.days or 1)) - 1)
    if end < start:
        raise bad_request("结束日期不能早于开始日期")
    if (end - start).days + 1 > MAX_INVENTORY_DAYS:
        raise bad_request(f"单次最多调整 {MAX_INVENTORY_DAYS} 天，请分段操作")
    return start, end


@router.get("/inventory", dependencies=[Depends(require_admin)])
def get_inventory(
    kind: str = Query("ticket"),
    targetId: int = Query(0),
    days: int = Query(21, ge=1, le=MAX_INVENTORY_DAYS),
) -> dict[str, Any]:
    table, fk, master, name_col = _inventory_table(kind)
    if not targetId:
        raise bad_request("请指定要查看的票种或房型")
    master_row = fetch_one(f"SELECT id, {name_col} AS name FROM {master} WHERE id = %s", (targetId,))
    if master_row is None:
        raise not_found("票种或房型不存在")
    start = local_now().date()
    end = start + timedelta(days=days - 1)
    rows = fetch_all(
        f"""SELECT business_date, total_inventory, available_inventory, reserved_inventory,
                   sold_inventory, sale_price_amount, settlement_price_amount, status_code
            FROM {table} WHERE {fk} = %s AND business_date BETWEEN %s AND %s
            ORDER BY business_date""",
        (targetId, start, end),
    )
    return {
        "ok": True,
        "kind": kind,
        "target": master_row,
        "fromDate": start.isoformat(),
        "toDate": end.isoformat(),
        "items": rows,
    }


@router.put("/inventory", dependencies=[Depends(require_catalog_writer)])
def set_inventory(
    body: InventoryBody,
    request: Request,
    principal: Annotated[AdminPrincipal, Depends(require_catalog_writer)],
) -> dict[str, Any]:
    table, fk, master, name_col = _inventory_table(body.kind)
    if not body.targetId:
        raise bad_request("请指定要调整的票种或房型")
    master_row = fetch_one(f"SELECT id, {name_col} AS name FROM {master} WHERE id = %s", (body.targetId,))
    if master_row is None:
        raise not_found("票种或房型不存在")
    if body.salePrice is None and body.totalInventory is None and body.statusCode is None:
        raise bad_request("请至少填写价格、库存或状态中的一项")
    if body.salePrice is not None and body.salePrice < 0:
        raise bad_request("价格不能为负数")
    if body.totalInventory is not None and body.totalInventory < 0:
        raise bad_request("库存不能为负数")

    start, end = _date_range(body)
    now = local_now()
    updated = inserted = skipped = 0

    with db_cursor() as (_, cursor):
        cursor.execute(
            f"SELECT business_date FROM {table} WHERE {fk} = %s AND business_date BETWEEN %s AND %s",
            (body.targetId, start, end),
        )
        existing = {row["business_date"] for row in cursor.fetchall()}

        day = start
        while day <= end:
            if day in existing:
                sets, params = [], []
                if body.salePrice is not None:
                    sets.append("sale_price_amount = %s")
                    params.append(round(float(body.salePrice), 2))
                if body.totalInventory is not None:
                    sets.append("total_inventory = %s")
                    params.append(int(body.totalInventory))
                    sets.append(
                        "available_inventory = GREATEST(0, %s - reserved_inventory - sold_inventory)"
                    )
                    params.append(int(body.totalInventory))
                if body.statusCode:
                    sets.append("status_code = %s")
                    params.append(_text(body.statusCode, 20))
                sets.append("updated_at = %s")
                params.extend([now, body.targetId, day])
                cursor.execute(
                    f"UPDATE {table} SET {', '.join(sets)} WHERE {fk} = %s AND business_date = %s",
                    params,
                )
                updated += 1
            elif body.salePrice is not None and body.totalInventory is not None:
                total = int(body.totalInventory)
                price = round(float(body.salePrice), 2)
                cursor.execute(
                    f"""INSERT INTO {table}
                        ({fk}, business_date, total_inventory, available_inventory,
                         reserved_inventory, sold_inventory, currency_code,
                         sale_price_amount, settlement_price_amount, status_code,
                         created_at, updated_at)
                        VALUES (%s,%s,%s,%s,0,0,%s,%s,%s,%s,%s,%s)""",
                    (
                        body.targetId, day, total, total, DEFAULT_CURRENCY,
                        price, price, _text(body.statusCode, 20) or "active", now, now,
                    ),
                )
                inserted += 1
            else:
                skipped += 1
            day += timedelta(days=1)

    summary_parts = []
    if body.salePrice is not None:
        summary_parts.append(f"价格 {body.salePrice:.2f}")
    if body.totalInventory is not None:
        summary_parts.append(f"总量 {body.totalInventory}")
    if body.statusCode:
        summary_parts.append(f"状态 {body.statusCode}")
    record_admin_action(
        principal,
        action_code=f"inventory.{body.kind}.set",
        action_label="调整价格库存",
        target_type=f"{body.kind}_inventory",
        target_id=body.targetId,
        summary=(
            f"{master_row['name']} {start.isoformat()}~{end.isoformat()}："
            + "，".join(summary_parts)
            + f"（更新 {updated} 天，新增 {inserted} 天"
            + (f"，跳过 {skipped} 天无记录" if skipped else "")
            + "）"
        ),
        before={"updated": updated, "inserted": inserted},
        after={
            "salePrice": body.salePrice,
            "totalInventory": body.totalInventory,
            "statusCode": body.statusCode,
            "range": [start.isoformat(), end.isoformat()],
        },
        client_ip=client_ip(request),
    )
    return {
        "ok": True,
        "updated": updated,
        "inserted": inserted,
        "skipped": skipped,
        "fromDate": start.isoformat(),
        "toDate": end.isoformat(),
        "message": (
            f"已更新 {updated} 天"
            + (f"，新增 {inserted} 天" if inserted else "")
            + (f"，{skipped} 天无库存记录已跳过（需同时填写价格和库存才能新建）" if skipped else "")
        ),
    }
