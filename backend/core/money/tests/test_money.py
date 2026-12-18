from decimal import Decimal

import pytest

from core.money import format_npr, money, vat_on


@pytest.mark.parametrize(
    ("amount", "vat"),
    [(100000, 13000), (99999, 13000), (1, 0), (4, 1), (3, 0), (0, 0), (5, 1)],  # 0.65 -> 1 (half up)
)
def test_vat_is_13_percent_rounded_half_up_to_the_paisa(amount, vat):
    assert vat_on(amount) == vat


def test_vat_rate_is_configurable():
    assert vat_on(10000, Decimal("0.05")) == 500


@pytest.mark.parametrize(
    ("paisa", "text"),
    [
        (0, "Rs. 0.00"),
        (125000, "Rs. 1,250.00"),
        (12345678, "Rs. 123,456.78"),
        (5, "Rs. 0.05"),
        (-150, "-Rs. 1.50"),
    ],
)
def test_format_npr(paisa, text):
    assert format_npr(paisa) == text


def test_money_shape():
    assert money(125000) == {"amount": 125000, "currency": "NPR", "formatted": "Rs. 1,250.00"}
