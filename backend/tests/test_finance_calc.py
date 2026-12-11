"""统一财务计算引擎测试：精度、价税分离、毛利与增长率。"""
from __future__ import annotations

import pytest

from app.services import finance_calc as fc


def test_money_uses_half_up_rounding():
    assert fc.money("1.005") == 1.01
    assert fc.money(0.1 + 0.2) == 0.3
    assert fc.money("2.675") == 2.68


def test_line_amount_keeps_cent_precision():
    assert fc.line_amount(3, "19.99") == 59.97
    assert fc.line_amount(7, 0.1) == 0.7


@pytest.mark.parametrize(
    "gross, rate, expected",
    [
        (1130, 13, (1000.0, 130.0)),
        (100, 0, (100.0, 0.0)),
        (0, 13, (0.0, 0.0)),
        ("1,130.00", 13, (1000.0, 130.0)),
    ],
)
def test_split_tax(gross, rate, expected):
    assert fc.split_tax(gross, rate) == expected


def test_order_totals_with_discount_and_tax():
    totals = fc.order_totals(
        [
            {"quantity": 2, "unit_price": 565},
            {"quantity": 1, "unit_price": 0},
        ],
        tax_rate=13,
        discount=130,
    )
    # 含税 1130 − 折扣 130 = 1000，价税分离：不含税 884.96，税 115.04
    assert totals["subtotal"] == 884.96
    assert totals["tax"] == 115.04
    assert totals["total"] == 1000.0
    assert totals["discount"] == 130.0


def test_cost_profit_and_margin():
    cost = fc.cost_of_goods(
        [{"product_id": 1, "quantity": 3}, {"product_id": 2, "quantity": 1}],
        {1: 10.5, 2: 0},
    )
    assert cost == 31.5
    profit = fc.gross_profit(100, cost)
    assert profit == 68.5
    assert fc.margin_percent(profit, 100) == 68.5
    assert fc.margin_percent(profit, 0) == 0.0


def test_growth_handles_zero_and_negative():
    assert fc.growth_percent(120, 100) == 20.0
    assert fc.growth_percent(50, 0) == 0.0
    assert fc.growth_percent(-10, 100) == -110.0
    assert fc.ratio_percent(1, 0) == 0.0
