"""计量单位组与换算配置接口。

- 单位组维护（管理员）：一个基本单位 + 多个换算单位；
- 商品单位视图：前端在采购/生产单据里按单位下拉；
- 换算只影响新单据，历史单据使用行内快照，不受后续调整影响。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_perm
from ..models import Product, UnitConversion, UnitGroup, User
from ..services import units as unit_service

router = APIRouter(prefix="/api/units", tags=["计量单位"])


class UnitGroupIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=80)
    base_unit: str = Field(min_length=1, max_length=20)


class UnitGroupUpdate(BaseModel):
    name: Optional[str] = None
    is_active: Optional[bool] = None


class ConversionIn(BaseModel):
    unit_name: str = Field(min_length=1, max_length=20)
    factor: float = Field(gt=0)
    remark: str = ""


class ConversionUpdate(BaseModel):
    unit_name: Optional[str] = None
    factor: Optional[float] = Field(default=None, gt=0)
    remark: Optional[str] = None
    is_active: Optional[bool] = None


@router.get("", summary="单位组与换算列表", dependencies=[Depends(require_perm("product:view"))])
def list_groups(db: Session = Depends(get_db)):
    return {"items": unit_service.unit_options(db)}


@router.post(
    "/groups",
    summary="新建单位组",
    dependencies=[Depends(require_perm("product:manage"))],
)
def create_group(payload: UnitGroupIn, db: Session = Depends(get_db)):
    if db.scalar(select(UnitGroup).where(UnitGroup.code == payload.code.strip())):
        raise HTTPException(status_code=400, detail="单位组编码已存在")
    group = UnitGroup(
        code=payload.code.strip(),
        name=payload.name.strip(),
        base_unit=payload.base_unit.strip(),
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    return {
        "id": group.id,
        "code": group.code,
        "name": group.name,
        "base_unit": group.base_unit,
        "is_active": group.is_active,
    }


@router.put(
    "/groups/{group_id}",
    summary="修改单位组",
    dependencies=[Depends(require_perm("product:manage"))],
)
def update_group(group_id: int, payload: UnitGroupUpdate, db: Session = Depends(get_db)):
    group = db.get(UnitGroup, group_id)
    if not group:
        raise HTTPException(status_code=404, detail="单位组不存在")
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"]:
        group.name = data["name"].strip()
    if "is_active" in data and data["is_active"] is not None:
        group.is_active = bool(data["is_active"])
    db.commit()
    db.refresh(group)
    return {
        "id": group.id,
        "code": group.code,
        "name": group.name,
        "base_unit": group.base_unit,
        "is_active": group.is_active,
    }


@router.post(
    "/groups/{group_id}/conversions",
    summary="新增换算单位",
    dependencies=[Depends(require_perm("product:manage"))],
)
def create_conversion(group_id: int, payload: ConversionIn, db: Session = Depends(get_db)):
    group = db.get(UnitGroup, group_id)
    if not group:
        raise HTTPException(status_code=404, detail="单位组不存在")
    name = payload.unit_name.strip()
    if name == group.base_unit:
        raise HTTPException(status_code=400, detail="基本单位无需配置换算率")
    exists = db.scalar(
        select(UnitConversion)
        .where(UnitConversion.group_id == group_id)
        .where(UnitConversion.unit_name == name)
    )
    if exists:
        raise HTTPException(status_code=400, detail=f"单位「{name}」已配置")
    row = UnitConversion(
        group_id=group_id,
        unit_name=name,
        factor=float(payload.factor),
        remark=(payload.remark or "")[:200],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "group_id": row.group_id,
        "unit_name": row.unit_name,
        "factor": row.factor,
        "remark": row.remark,
    }


@router.put(
    "/conversions/{conversion_id}",
    summary="修改换算单位（只影响新单据）",
    dependencies=[Depends(require_perm("product:manage"))],
)
def update_conversion(
    conversion_id: int, payload: ConversionUpdate, db: Session = Depends(get_db)
):
    row = db.get(UnitConversion, conversion_id)
    if not row:
        raise HTTPException(status_code=404, detail="换算单位不存在")
    data = payload.model_dump(exclude_unset=True)
    if data.get("unit_name"):
        group = db.get(UnitGroup, row.group_id)
        if group and data["unit_name"].strip() == group.base_unit:
            raise HTTPException(status_code=400, detail="基本单位无需配置换算率")
        row.unit_name = data["unit_name"].strip()
    if data.get("factor") is not None:
        row.factor = float(data["factor"])
    if "remark" in data and data["remark"] is not None:
        row.remark = data["remark"][:200]
    if data.get("is_active") is not None:
        row.is_active = bool(data["is_active"])
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "group_id": row.group_id,
        "unit_name": row.unit_name,
        "factor": row.factor,
        "remark": row.remark,
        "is_active": row.is_active,
    }


@router.delete(
    "/conversions/{conversion_id}",
    summary="停用换算单位",
    dependencies=[Depends(require_perm("product:manage"))],
)
def delete_conversion(conversion_id: int, db: Session = Depends(get_db)):
    row = db.get(UnitConversion, conversion_id)
    if not row:
        raise HTTPException(status_code=404, detail="换算单位不存在")
    # 不物理删除：历史单据行快照引用过该单位，保留行便于追溯
    row.is_active = False
    db.commit()
    return {"id": row.id, "is_active": row.is_active}


@router.get(
    "/products/{product_id}/units",
    summary="商品可用单位与换算说明",
    dependencies=[Depends(require_perm("product:view"))],
)
def product_units(product_id: int, db: Session = Depends(get_db)):
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    return unit_service.product_units(db, product)


@router.get(
    "/convert",
    summary="换算试算（不写库）",
    dependencies=[Depends(require_perm("product:view"))],
)
def convert_preview(
    product_id: int,
    quantity: float,
    unit: str = "",
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("product:view")),
):
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    base_qty, factor, transaction_qty, base_unit = unit_service.to_base(
        db, product, quantity, unit
    )
    return {
        "product_id": product.id,
        "transaction_qty": transaction_qty,
        "unit": unit or base_unit,
        "factor": factor,
        "base_qty": base_qty,
        "base_unit": base_unit,
    }
