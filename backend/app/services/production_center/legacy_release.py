"""旧生产接口的下达语义，供兼容阶段共享。

保留旧页面的工序、BOM 快照、来源关联与成本计算，不在路由中继续维护一份
独立实现。新生产协同中心的下达语义仍由 ``orders.release_work_order`` 的
默认分支负责；两者差异在 PR 中显式记录，待调用方迁移后收敛。
"""
from __future__ import annotations

import json
import math
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...models import (
    BillOfMaterials,
    ProductionMaterial,
    ProductionOrder,
    ProductionProcess,
)
from .. import document_link as link_service
from ..product_type import ensure_product_type
from .mrp import active_bom, assert_bom_acyclic

DEFAULT_PROCESSES = ["备料", "加工", "装配", "检验", "包装"]


def refresh_cost(order: ProductionOrder) -> None:
    """旧接口成本口径：已领用数量 × 当前商品成本 + 生产费用。"""
    material_cost = sum(
        (item.issued_qty or 0) * (item.product.cost_price if item.product else 0.0)
        for item in order.materials
    )
    expense_cost = sum(expense.amount for expense in order.expenses)
    order.total_cost = round(material_cost + expense_cost, 2)


def release_work_order_legacy(db: Session, order: ProductionOrder, user) -> ProductionOrder:
    """保持旧 `/api/production-orders` 下达行为；不提交事务，由调用方统一提交。"""
    if order.status != "draft":
        raise HTTPException(status_code=400, detail="只有草稿生产订单可以下达")
    bom = db.get(BillOfMaterials, order.bom_id) if order.bom_id else active_bom(db, order.product_id)
    if not bom:
        raise HTTPException(status_code=400, detail="该成品没有启用的 BOM，请先在 BOM 清单中配置用料")
    assert_bom_acyclic(db, bom.product_id, bom=bom, context="生产下达")
    ensure_product_type(order.product, "finished_good", "生产产出")
    ensure_product_type(bom.product, "finished_good", "BOM 成品")
    for item in bom.items:
        # 半成品（成品类型但有下级 BOM）也允许作为用料。
        if item.product and item.product.product_type not in ("raw_material", "finished_good"):
            raise HTTPException(status_code=400, detail=f"物料 {item.product_id} 类型不支持生产领料")
    order.bom_id = bom.id
    order.materials.clear()
    for item in bom.items:
        required = math.ceil(item.quantity * order.quantity / (bom.base_qty or 1))
        order.materials.append(
            ProductionMaterial(product_id=item.product_id, required_qty=required, issued_qty=0)
        )
    # 下达即固化 BOM 快照：后续 BOM 改版/新版本不会改写这张工单的用料依据。
    order.bom_version = bom.version
    order.bom_snapshot = json.dumps(
        {
            "bom_id": bom.id,
            "bom_no": bom.bom_no,
            "version": bom.version,
            "base_qty": bom.base_qty,
            "audit_status": bom.audit_status,
            "cost_source": bom.cost_source,
            "items": [
                {
                    "product_id": item.product_id,
                    "product_sku": item.product.sku if item.product else "",
                    "product_name": item.product.name if item.product else "",
                    "quantity": item.quantity,
                    "loss_rate": item.loss_rate,
                    "unit": item.unit,
                }
                for item in bom.items
            ],
            "locked_at": datetime.now().isoformat(),
        },
        ensure_ascii=False,
    )
    order.processes.clear()
    for index, name in enumerate(DEFAULT_PROCESSES, start=1):
        order.processes.append(ProductionProcess(seq=index, name=name, status="pending"))
    order.status = "released"
    order.released_at = datetime.now()
    # 来源销售订单时建立「销售订单 → 生产工单」需求关联（同事务提交）。
    link_service.link_production_to_source(db, order, user.username)
    refresh_cost(order)
    return order
