"""单位组与换算引擎。

规则（全系统统一）：
- 库存余额、库存流水、BOM 用量、生产领料一律使用商品的**基本单位**；
- 采购、销售、生产单据可以按各自单位录入，换算比例写在单据行快照里；
- 历史单据不受后续换算率调整影响，因为快照存的是当时的 factor；
- 未配置单位组的商品只能使用基本单位，禁止跨单位静默换算。
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Product, UnitConversion, UnitGroup

PRECISION = 4


def round_qty(value: float) -> float:
    return round(float(value or 0), PRECISION)


def group_units(db: Session, group_id: int) -> Dict[str, float]:
    """单位组内所有单位 → 基本单位换算比例（含基本单位自身 1）。"""
    group = db.get(UnitGroup, group_id)
    if not group:
        raise HTTPException(status_code=404, detail="单位组不存在")
    units = {group.base_unit: 1.0}
    rows = db.scalars(
        select(UnitConversion)
        .where(UnitConversion.group_id == group_id)
        .where(UnitConversion.is_active.is_(True))
    ).all()
    for row in rows:
        if float(row.factor or 0) > 0:
            units[row.unit_name] = float(row.factor)
    return units


def factor_to_base(db: Session, product: Product, unit: str = "") -> Tuple[float, str]:
    """返回 (换算比例, 基本单位)。unit 为空按基本单位处理。"""
    name = (unit or "").strip()
    base = (product.unit or "").strip() or "件"
    if not product.unit_group_id:
        if name and name != base:
            raise HTTPException(
                status_code=400,
                detail=f"商品「{product.name}」未配置单位组，只能使用基本单位 {base}",
            )
        return 1.0, base
    group = db.get(UnitGroup, product.unit_group_id)
    if not group:
        raise HTTPException(status_code=400, detail=f"商品「{product.name}」的单位组不存在")
    base = group.base_unit
    if not name or name == base:
        return 1.0, base
    units = group_units(db, group.id)
    if name not in units:
        raise HTTPException(
            status_code=400,
            detail=f"单位「{name}」不在商品「{product.name}」的单位组「{group.name}」中",
        )
    return units[name], base


def to_base(
    db: Session, product: Product, quantity: float, unit: str = ""
) -> Tuple[int, float, float, str]:
    """交易数量换算为基本单位数量。

    返回 (基本单位数量, 换算比例, 交易数量, 基本单位)。
    现有库存表以整数计量，换算后必须为整数，否则拒绝而不是悄悄四舍五入。
    """
    if quantity is None or float(quantity) <= 0:
        raise HTTPException(status_code=400, detail="数量必须大于 0")
    factor, base_unit = factor_to_base(db, product, unit)
    transaction_qty = round_qty(quantity)
    raw = transaction_qty * factor
    base_qty = round_qty(raw)
    if abs(base_qty - round(base_qty)) > 1e-6:
        raise HTTPException(
            status_code=400,
            detail=(
                f"按 1 {unit or base_unit} = {factor:g} {base_unit} 换算后为 {base_qty} {base_unit}，"
                f"库存以基本单位整数计量，请调整数量或换算率"
            ),
        )
    return int(round(base_qty)), factor, transaction_qty, base_unit


def product_units(db: Session, product: Product) -> dict:
    """商品的可用单位清单：用于前端单位下拉与换算说明。"""
    base = (product.unit or "").strip() or "件"
    payload = {
        "product_id": product.id,
        "base_unit": base,
        "unit_group_id": product.unit_group_id,
        "unit_group_name": "",
        "purchase_unit": product.purchase_unit or base,
        "sale_unit": product.sale_unit or base,
        "production_unit": product.production_unit or base,
        "units": [{"unit_name": base, "factor": 1.0, "is_base": True}],
    }
    if not product.unit_group_id:
        return payload
    group = db.get(UnitGroup, product.unit_group_id)
    if not group:
        return payload
    payload["unit_group_name"] = group.name
    payload["base_unit"] = group.base_unit
    conversions = db.scalars(
        select(UnitConversion)
        .where(UnitConversion.group_id == group.id)
        .where(UnitConversion.is_active.is_(True))
        .order_by(UnitConversion.factor)
    ).all()
    payload["units"] = [{"unit_name": group.base_unit, "factor": 1.0, "is_base": True}] + [
        {
            "unit_name": row.unit_name,
            "factor": float(row.factor or 1),
            "is_base": False,
            "remark": row.remark,
        }
        for row in conversions
    ]
    return payload


def apply_product_units(db: Session, product: Product, data: dict) -> None:
    """校验并写入商品单位字段（新建/更新共用）。"""
    group_id = data.get("unit_group_id")
    if group_id:
        group = db.get(UnitGroup, int(group_id))
        if not group:
            raise HTTPException(status_code=400, detail="单位组不存在")
        data["unit"] = group.base_unit
        units = group_units(db, group.id)
        for field, label in (
            ("purchase_unit", "采购单位"),
            ("sale_unit", "销售单位"),
            ("production_unit", "生产单位"),
        ):
            value = (data.get(field) or "").strip()
            if value and value not in units:
                raise HTTPException(
                    status_code=400,
                    detail=f"{label}「{value}」不在单位组「{group.name}」中",
                )
            if not value:
                data[field] = group.base_unit
    else:
        base = (data.get("unit") or "件").strip() or "件"
        data["unit"] = base
        for field in ("purchase_unit", "sale_unit", "production_unit"):
            value = (data.get(field) or "").strip()
            if value and value != base:
                raise HTTPException(
                    status_code=400,
                    detail=f"未配置单位组时，{field} 只能为空或与基本单位 {base} 一致",
                )
            data[field] = base


def unit_options(db: Session) -> List[dict]:
    """全部启用单位组及换算行，供基础资料页下拉使用。"""
    groups = db.scalars(
        select(UnitGroup).where(UnitGroup.is_active.is_(True)).order_by(UnitGroup.code)
    ).all()
    result: List[dict] = []
    for group in groups:
        conversions = db.scalars(
            select(UnitConversion)
            .where(UnitConversion.group_id == group.id)
            .where(UnitConversion.is_active.is_(True))
            .order_by(UnitConversion.factor)
        ).all()
        result.append(
            {
                "id": group.id,
                "code": group.code,
                "name": group.name,
                "base_unit": group.base_unit,
                "conversions": [
                    {
                        "id": row.id,
                        "unit_name": row.unit_name,
                        "factor": float(row.factor or 1),
                        "remark": row.remark,
                    }
                    for row in conversions
                ],
            }
        )
    return result
