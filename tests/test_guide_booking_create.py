from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal

from app.routers import guides


class FakeCursor:
    def __init__(self):
        self.lastrowid = 0
        self.statements: list[tuple[str, tuple | None]] = []

    def execute(self, sql: str, params=None):
        self.statements.append((sql, params))
        placeholder_count = sql.count("%s")
        if params is not None:
            assert placeholder_count == len(params), (
                f"placeholder mismatch: {placeholder_count} != {len(params)}\n{sql}"
            )
        elif placeholder_count:
            raise AssertionError(f"missing params for SQL:\n{sql}")
        if "INSERT INTO guide_bookings" in sql:
            self.lastrowid = 101
        elif "INSERT INTO orders" in sql:
            self.lastrowid = 202
        elif "INSERT INTO order_items" in sql:
            self.lastrowid = 303
        return 1

    def fetchall(self):
        return []

    def fetchone(self):
        return None


def test_create_guide_booking_generates_payable_order(monkeypatch):
    fake_cursor = FakeCursor()

    @contextmanager
    def fake_db_cursor():
        yield object(), fake_cursor

    guide_row = {
        "id": 7,
        "guide_name": "测试导游",
        "area_id": 100,
        "city_name": "杭州",
        "price_per_day": Decimal("500.00"),
    }
    booking_row = {
        "id": 101,
        "booking_no": "GB202612010001",
        "user_id": 9,
        "guide_id": 7,
        "guide_name": "测试导游",
        "level_code": "gold",
        "avatar_url": None,
        "area_id": 100,
        "city_name": "杭州",
        "service_date": date(2026, 12, 10),
        "days": 2,
        "people_count": 2,
        "total_amount": Decimal("1000.00"),
        "status_code": "pending_payment",
        "contact_name": "游客",
        "contact_phone": "13812345678",
        "remark": "亲子游",
        "plan_summary": None,
        "guide_reply": None,
        "allocation_mode": "direct",
        "order_id": 202,
        "order_no": "TR202612010001",
        "order_status_code": "pending_payment",
        "payment_status_code": None,
        "payable_amount": Decimal("1000.00"),
        "platform_fee": Decimal("150.00"),
        "guide_income": Decimal("850.00"),
        "settlement_status": "unsettled",
        "accept_deadline": None,
        "accepted_at": None,
        "service_started_at": None,
        "service_finished_at": None,
        "created_at": datetime(2026, 12, 1, 10, 0, 0),
    }

    def fake_fetch_one(sql, params=None):
        if "FROM guides" in sql:
            return guide_row
        if "FROM guide_bookings b" in sql:
            return booking_row
        raise AssertionError(f"unexpected query:\n{sql}")

    monkeypatch.setattr(guides, "db_cursor", fake_db_cursor)
    monkeypatch.setattr(guides, "fetch_one", fake_fetch_one)

    result = guides.create_booking(
        guides.BookingCreateRequest(
            guideId=7,
            allocationMode="direct",
            serviceDate="2026-12-10",
            days=2,
            peopleCount=2,
            contactName="游客",
            contactPhone="13812345678",
            remark="亲子游",
        ),
        current_user_id=9,
    )

    assert result["bookingId"] == 101
    assert result["orderId"] == 202
    assert result["statusCode"] == "pending_payment"
    assert result["payableAmount"] == 1000.0
    assert result["guideIncome"] == 850.0
    assert any("INSERT INTO guide_availability_locks" in sql for sql, _ in fake_cursor.statements)
