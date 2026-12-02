from datetime import date
from decimal import Decimal

import pytest

from app.guide_dispatch_service import commission_split, mask_contact, service_dates


def test_service_dates_expand_each_service_day():
    assert service_dates(date(2026, 12, 10), 3) == [
        date(2026, 12, 10),
        date(2026, 12, 11),
        date(2026, 12, 12),
    ]


def test_commission_split_keeps_two_decimal_places():
    platform_fee, guide_income = commission_split(Decimal("1000"), Decimal("0.15"))

    assert platform_fee == Decimal("150.00")
    assert guide_income == Decimal("850.00")
    assert platform_fee + guide_income == Decimal("1000.00")


def test_commission_split_rejects_invalid_rate():
    with pytest.raises(ValueError):
        commission_split(Decimal("1000"), Decimal("1.00"))


@pytest.mark.parametrize(
    ("phone", "expected"),
    [
        ("13812345678", "138****5678"),
        ("1234567", "123****4567"),
        ("123", "1***3"),
        ("", ""),
    ],
)
def test_mask_contact_before_acceptance(phone, expected):
    assert mask_contact(phone) == expected
