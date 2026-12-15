"""统一财务计算引擎。

所有金额计算（订单、发票、税额、毛利、应收应付汇总）都必须走这里，
避免前端、报表、AI 报告各自 round 出不同结果。

规则：
1. 内部用 Decimal 计算，避免 0.1 + 0.2 这类浮点误差；
2. 统一保留 2 位小数，ROUND_HALF_UP（四舍五入，符合人民币习惯）；
3. 入库/存储仍为 float（与既有数据库字段一致），只在计算边界转换；
4. 税率单位为百分比（13 表示 13%）。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

CENT = Decimal("0.01")


def to_decimal(value, default: str = "0") -> Decimal:
    """把 int/float/str/Decimal 安全转成 Decimal；非法值按默认值处理。"""
    if isinstance(value, Decimal):
        return value
    if value is None or isinstance(value, bool):
        return Decimal(default)
    try:
        return Decimal(str(value).replace(",", "").strip() or default)
    except (InvalidOperation, ValueError):
        return Decimal(default)


def quantize(value) -> Decimal:
    """统一舍入到分。"""
    return to_decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def money(value) -> float:
    """转成对外返回的 float（已按分舍入）。"""
    return float(quantize(value))


def line_amount(quantity, unit_price) -> float:
    """行金额 = 数量 × 单价，按分舍入。"""
    return money(to_decimal(quantity) * to_decimal(unit_price))


def sum_amounts(values) -> float:
    """金额求和：先用 Decimal 累加再舍入，避免逐笔 float 相加产生分位漂移。"""
    total = Decimal("0")
    for value in values:
        total += to_decimal(value)
    return money(total)


def allocate_amounts(total, caps: list) -> list:
    """按「分」为最小单位分摊金额，返回与 caps 等长的金额列表。

    规则（最大余数法的简化版）：
    - 结果每一笔都精确到分，且合计恰好等于 min(total, Σcaps)，不会出现
      0.005 级别的尾差被静默丢弃；
    - 按 caps 顺序占用额度（核销场景即先进先出），每笔不超过对应额度；
    - 金额与额度都先转成分，彻底避开 float 减法漂移。
    """
    total_cents = max(int((quantize(total) * 100).to_integral_value()), 0)
    caps_cents = [max(int((quantize(cap) * 100).to_integral_value()), 0) for cap in caps]
    result = []
    remaining = total_cents
    for cap_cents in caps_cents:
        take = min(cap_cents, remaining)
        result.append(take / 100)
        remaining -= take
    return result


def split_tax(gross, tax_rate) -> tuple[float, float]:
    """价税分离：返回 (不含税金额, 税额)。

    tax_rate<=0 视为不含税，全额进不含税金额，行为与历史数据保持一致。
    """
    gross_d = to_decimal(gross)
    rate = to_decimal(tax_rate)
    if rate <= 0 or gross_d <= 0:
        return money(gross_d), 0.0
    net = gross_d / (Decimal("1") + rate / Decimal("100"))
    net = quantize(net)
    tax = quantize(gross_d - net)
    return float(net), float(tax)


def order_totals(items: list[dict], tax_rate=0, discount=0) -> dict:
    """订单合计：明细 → 折扣 → 价税分离。

    items 每项需含 quantity、unit_price；tax_rate>0 时合计为价税合计。
    返回 subtotal（不含税）、tax、total（含税/应收应付口径）、discount。
    """
    subtotal = Decimal("0")
    for item in items:
        subtotal += to_decimal(item.get("quantity")) * to_decimal(item.get("unit_price"))
    discount_d = min(quantize(discount), subtotal) if discount else Decimal("0")
    taxable = subtotal - discount_d
    rate = to_decimal(tax_rate)
    if rate > 0:
        net = quantize(taxable / (Decimal("1") + rate / Decimal("100")))
        tax = quantize(taxable - net)
        total = quantize(taxable)
    else:
        net = quantize(taxable)
        tax = Decimal("0")
        total = net
    return {
        "subtotal": float(net),
        "tax": float(tax),
        "total": float(total),
        "discount": float(discount_d),
    }


def cost_of_goods(items: list[dict], cost_map: dict[int, float]) -> float:
    """销货成本 = Σ 数量 × 商品成本（优先移动加权成本，缺失回退成本价）。"""
    total = Decimal("0")
    for item in items:
        product_id = item.get("product_id") or item.get("id")
        cost = to_decimal(cost_map.get(int(product_id), 0)) if product_id else Decimal("0")
        total += to_decimal(item.get("quantity")) * cost
    return money(total)


def gross_profit(revenue, cost) -> float:
    return money(to_decimal(revenue) - to_decimal(cost))


def margin_percent(profit, revenue) -> float:
    """毛利率（%），收入为 0 时返回 0，避免除零。"""
    revenue_d = to_decimal(revenue)
    if revenue_d <= 0:
        return 0.0
    return float((to_decimal(profit) / revenue_d * Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP))


def ratio_percent(part, whole) -> float:
    whole_d = to_decimal(whole)
    if whole_d <= 0:
        return 0.0
    return float((to_decimal(part) / whole_d * Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP))


def growth_percent(current, previous) -> float:
    """环比增长率（%）；上期为 0 时返回 0，避免伪造「无限增长」。"""
    previous_d = to_decimal(previous)
    if previous_d <= 0:
        return 0.0
    return float(
        (
            (to_decimal(current) - previous_d) / previous_d * Decimal("100")
        ).quantize(CENT, rounding=ROUND_HALF_UP)
    )


def clampi(value: float, low: int = 0, high: int = 100) -> int:
    return max(low, min(high, int(round(value))))


def clamp_float(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))
