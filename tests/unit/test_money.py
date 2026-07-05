from decimal import Decimal

from app.core.domain.money import serialize_amount


def test_serialize_amount_from_decimal() -> None:
    assert serialize_amount(Decimal("100.50")) == "100.50"


def test_serialize_amount_from_string() -> None:
    assert serialize_amount("99.99") == "99.99"
