from __future__ import annotations
from typing import List, Optional, Tuple

import hashlib
import math
import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import (
    BillOfMaterials,
    Product,
    ProductionExpense,
    ProductionIssueRequest,
    ProductionMaterial,
    ProductionOrder,
    ProductionProcess,
    User,
    Warehouse,
)
from ..schemas import (
    MaterialIssue,
    ProcessScan,
    ProductionAction,
    ProductionCreate,
    ProductionExpenseIn,
)
from ..services import document_link as link_service
from ..services import bom_stock as bom_stock_service
from ..services.product_type import ensure_product_type
from ..services import quality as quality_service
from ..services.stock import apply_stock_change, default_warehouse
from ..utils import gen_order_no

router = APIRouter(prefix="/api/production-orders", tags=["生产订单"])

DEFAULT_PROCESSES = ["备料", "加工", "装配", "检验", "包装"]


def serialize_order(order: ProductionOrder) -> dict:
    material_cost = sum(
        (item.issued_qty or 0) * (item.product.cost_price if item.product else 0.0)
        for item in order.materials
    )
    expense_cost = sum(expense.amount for expense in order.expenses)
    total_processes = len(order.processes)
    done_processes = len([p for p in order.processes if p.status == "completed"])
    return {
        "id": order.id,
        "order_no": order.order_no,
        "product_id": order.product_id,
        "product_name": order.product.name if order.product else "",
        "product_sku": order.product.sku if order.product else "",
        "product_type": order.product.product_type if order.product else "",
        "unit": order.product.unit if order.product else "",
        "bom_id": order.bom_id,
        "bom_no": order.bom.bom_no if order.bom else "",
        "bom_version": order.bom_version,
        "bom_snapshot": json.loads(order.bom_snapshot) if order.bom_snapshot else None,
        "quantity": order.quantity,
        "warehouse_id": order.warehouse_id,
        "warehouse_name": order.warehouse.name if order.warehouse else "",
        "status": order.status,
        "plan_start": order.plan_start,
        "plan_end": order.plan_end,
        "source_order_id": order.source_order_id,
        "remark": order.remark,
        "created_by": order.created_by,
        "created_at": order.created_at,
        "released_at": order.released_at,
        "completed_at": order.completed_at,
        "material_cost": round(material_cost, 2),
        "expense_cost": round(expense_cost, 2),
        "total_cost": round(material_cost + expense_cost, 2),
        "process_total": total_processes,
        "process_done": done_processes,
        "progress": round(done_processes / total_processes * 100) if total_processes else 0,
        "materials": [
            {
                "id": item.id,
                "product_id": item.product_id,
                "product_name": item.product.name if item.product else "",
                "product_sku": item.product.sku if item.product else "",
                "product_type": item.product.product_type if item.product else "",
                "unit": item.product.unit if item.product else "",
                "required_qty": item.required_qty,
                "issued_qty": item.issued_qty,
                "remaining_qty": max(round(item.required_qty - item.issued_qty, 4), 0),
                "stock_qty": item.product.stock_qty if item.product else 0,
                "cost_price": item.product.cost_price if item.product else 0.0,
                "warehouse_id": item.warehouse_id,
            }
            for item in order.materials
        ],
        "processes": [
            {
                "id": step.id,
                "seq": step.seq,
                "name": step.name,
                "status": step.status,
                "operator": step.operator,
                "scanned_at": step.scanned_at,
                "remark": step.remark,
            }
            for step in order.processes
        ],
        "expenses": [
            {
                "id": expense.id,
                "category": expense.category,
                "amount": expense.amount,
                "remark": expense.remark,
                "created_by": expense.created_by,
                "created_at": expense.created_at,
            }
            for expense in order.expenses
        ],
    }


def _get(db: Session, order_id: int) -> ProductionOrder:
    order = db.get(ProductionOrder, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="生产订单不存在")
    return order


def _active_bom(db: Session, product_id: int) -> Optional[BillOfMaterials]:
    return db.scalar(
        select(BillOfMaterials)
        .where(BillOfMaterials.product_id == product_id)
        .where(BillOfMaterials.status == "active")
        .order_by(BillOfMaterials.id.desc())
    )


def _refresh_cost(order: ProductionOrder) -> None:
    material_cost = sum(
        (item.issued_qty or 0) * (item.product.cost_price if item.product else 0.0)
        for item in order.materials
    )
    expense_cost = sum(expense.amount for expense in order.expenses)
    order.total_cost = round(material_cost + expense_cost, 2)


@router.get("", summary="生产订单列表")
def list_orders(
    keyword: str = Query(""),
    status: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    stmt = (
        select(ProductionOrder)
        .options(
            selectinload(ProductionOrder.product),
            selectinload(ProductionOrder.bom),
            selectinload(ProductionOrder.warehouse),
            selectinload(ProductionOrder.materials).selectinload(ProductionMaterial.product),
            selectinload(ProductionOrder.processes),
            selectinload(ProductionOrder.expenses),
        )
        .join(Product, Product.id == ProductionOrder.product_id)
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(or_(ProductionOrder.order_no.like(like), Product.name.like(like)))
    if status:
        stmt = stmt.where(ProductionOrder.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(ProductionOrder.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {"total": total, "items": [serialize_order(row) for row in rows]}


@router.get("/{order_id}", summary="生产订单详情")
def get_order(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    return serialize_order(_get(db, order_id))


@router.post("", summary="新建生产订单（草稿）", dependencies=[Depends(require_perm("production:manage"))])
def create_order(
    payload: ProductionCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    product = db.get(Product, payload.product_id)
    if not product:
        raise HTTPException(status_code=400, detail="成品不存在")
    ensure_product_type(product, "finished_good", "生产订单产出")
    if not db.get(Warehouse, payload.warehouse_id):
        raise HTTPException(status_code=400, detail="入库仓库不存在")

    bom = db.get(BillOfMaterials, payload.bom_id) if payload.bom_id else _active_bom(db, payload.product_id)
    if payload.bom_id and not bom:
        raise HTTPException(status_code=400, detail="BOM 不存在")

    order = ProductionOrder(
        order_no=gen_order_no(db, ProductionOrder, "MO"),
        product_id=payload.product_id,
        bom_id=bom.id if bom else None,
        quantity=payload.quantity,
        warehouse_id=payload.warehouse_id,
        status="draft",
        plan_start=payload.plan_start,
        plan_end=payload.plan_end,
        remark=payload.remark,
        created_by=user.username,
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    record(
        username=user.username,
        role=user.role,
        action="新建生产订单",
        resource=f"生产订单 {order.order_no}",
        detail=f"成品 {product.name} × {order.quantity}",
        request=request,
    )
    return serialize_order(order)


@router.post("/{order_id}/status", summary="下达 / 完工入库 / 取消生产")
def change_status(
    order_id: int,
    payload: ProductionAction,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _get(db, order_id)
    action = payload.action

    if action == "release":
        if order.status != "draft":
            raise HTTPException(status_code=400, detail="只有草稿生产订单可以下达")
        bom = db.get(BillOfMaterials, order.bom_id) if order.bom_id else _active_bom(db, order.product_id)
        if not bom:
            raise HTTPException(status_code=400, detail="该成品没有启用的 BOM，请先在 BOM 清单中配置用料")
        ensure_product_type(order.product, "finished_good", "生产产出")
        ensure_product_type(bom.product, "finished_good", "BOM 成品")
        for item in bom.items:
            # 半成品（成品类型但有下级 BOM）也允许作为用料，不再强制必须是原料
            if item.product and item.product.product_type not in ("raw_material", "finished_good"):
                raise HTTPException(status_code=400, detail=f"物料 {item.product_id} 类型不支持生产领料")
        order.bom_id = bom.id
        order.materials.clear()
        for item in bom.items:
            required = math.ceil(item.quantity * order.quantity / (bom.base_qty or 1))
            order.materials.append(
                ProductionMaterial(product_id=item.product_id, required_qty=required, issued_qty=0)
            )
        # 下达即固化 BOM 快照：后续 BOM 改版/新版本不会改写这张工单的用料依据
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
        # 来源销售订单时建立「销售订单 → 生产工单」需求关联（同事务提交）
        link_service.link_production_to_source(db, order, user.username)
        _refresh_cost(order)

    elif action == "complete":
        if order.status not in ("released", "in_progress"):
            raise HTTPException(status_code=400, detail="只有已下达的生产订单可以完工")
        shortages = [
            f"{item.product.name}（需 {item.required_qty:g}，已领 {item.issued_qty:g}）"
            for item in order.materials
            if item.issued_qty < item.required_qty
        ]
        if shortages:
            raise HTTPException(status_code=400, detail="用料尚未领齐：" + "；".join(shortages))
        ensure_product_type(order.product, "finished_good", "生产完工入库")
        # 产品入库：按生产订单数量入成品仓
        apply_stock_change(
            db,
            order.product,
            "in",
            order.quantity,
            warehouse_id=order.warehouse_id,
            reason=f"生产订单 {order.order_no} 完工入库",
            biz_type="生产入库",
            ref_no=order.order_no,
            username=user.username,
        )
        _refresh_cost(order)
        order.status = "completed"
        order.completed_at = datetime.now()
        # 用实际生产成本回写商品单位成本，后续销售毛利按此计算
        if order.quantity > 0 and order.total_cost > 0:
            order.product.cost_price = round(order.total_cost / order.quantity, 2)
        # 完工自动生成 FQC 成品检验任务（幂等）
        quality_service.auto_fqc_for_production(db, order, user)

    elif action == "cancel":
        if order.status == "completed":
            raise HTTPException(status_code=400, detail="已完工的生产订单不能取消")
        if order.status == "cancelled":
            raise HTTPException(status_code=400, detail="生产订单已取消")
        # 已领用料退回原领料仓
        for item in order.materials:
            if item.issued_qty > 0:
                apply_stock_change(
                    db,
                    item.product,
                    "in",
                    int(item.issued_qty),
                    warehouse_id=item.warehouse_id,
                    reason=f"生产订单 {order.order_no} 取消退料",
                    biz_type="生产退料",
                    ref_no=order.order_no,
                    username=user.username,
                )
                item.issued_qty = 0
        order.status = "cancelled"
        order.cancelled_at = datetime.now()

    else:
        raise HTTPException(status_code=400, detail=f"不支持的操作：{action}")

    db.commit()
    db.refresh(order)
    labels = {"release": "下达生产", "complete": "完工入库", "cancel": "取消生产"}
    record(
        username=user.username,
        role=user.role,
        action="生产订单状态变更",
        resource=f"生产订单 {order.order_no}",
        detail=labels.get(action, action),
        request=request,
    )
    return serialize_order(order)


def _issue_payload_hash(payload: MaterialIssue) -> str:
    """领料请求指纹：幂等键相同但明细不同视为冲突，不允许静默复用旧结果。"""
    normalized = json.dumps(
        {
            "warehouse_id": payload.warehouse_id,
            "remark": payload.remark or "",
            "items": sorted(
                [
                    {"product_id": int(entry.product_id), "quantity": float(entry.quantity)}
                    for entry in payload.items
                ],
                key=lambda row: row["product_id"],
            ),
            "full_issue": not payload.items,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _idempotent_issue(
    db: Session, order: ProductionOrder, key: str, payload_hash: str
) -> Optional[ProductionOrder]:
    """命中幂等键时返回既有结果；明细不一致直接 409，避免重复扣料。"""
    existing = db.scalar(
        select(ProductionIssueRequest)
        .where(ProductionIssueRequest.production_id == order.id)
        .where(ProductionIssueRequest.idempotency_key == key)
    )
    if not existing:
        return None
    if existing.payload_hash and existing.payload_hash != payload_hash:
        raise HTTPException(
            status_code=409,
            detail="该幂等键已用于另一笔领料明细，请更换幂等键后重试",
        )
    db.refresh(order)
    return order


def _issue_response(order: ProductionOrder, *, replay: bool, key: str) -> dict:
    data = serialize_order(order)
    data["idempotent_replay"] = replay
    data["idempotency_key"] = key
    return data


@router.post("/{order_id}/issue", summary="生产领料（按 BOM 扣减库存，支持幂等键）")
def issue_materials(
    order_id: int,
    payload: MaterialIssue,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _get(db, order_id)
    idem_key = (payload.idempotency_key or request.headers.get("Idempotency-Key") or "").strip()[
        :120
    ]
    payload_hash = _issue_payload_hash(payload)
    if idem_key:
        replay = _idempotent_issue(db, order, idem_key, payload_hash)
        if replay is not None:
            return _issue_response(replay, replay=True, key=idem_key)

    if order.status not in ("released", "in_progress"):
        raise HTTPException(status_code=400, detail="只有已下达或生产中的订单可以领料")

    warehouse = (
        db.get(Warehouse, payload.warehouse_id) if payload.warehouse_id else default_warehouse(db)
    )
    if not warehouse:
        raise HTTPException(status_code=400, detail="领料仓库不存在")

    targets = {item.product_id: item for item in order.materials}
    requests: List[Tuple[ProductionMaterial, int]] = []
    if payload.items:
        for entry in payload.items:
            material = targets.get(entry.product_id)
            if not material:
                raise HTTPException(status_code=400, detail=f"物料 {entry.product_id} 不在本单用料清单中")
            qty = int(entry.quantity)
            if qty <= 0:
                raise HTTPException(status_code=400, detail="领料数量必须大于 0")
            remaining = material.required_qty - material.issued_qty
            if qty > remaining:
                raise HTTPException(
                    status_code=400,
                    detail=f"{material.product.name} 剩余待领 {remaining:g}，本次领料 {qty} 超出",
                )
            requests.append((material, qty))
    else:
        for material in order.materials:
            remaining = material.required_qty - material.issued_qty
            if remaining > 0:
                requests.append((material, int(remaining)))

    if not requests:
        raise HTTPException(status_code=400, detail="本单用料已全部领齐，无需重复领料")

    for material, qty in requests:
        if material.product.product_type not in ("raw_material", "finished_good"):
            raise HTTPException(
                status_code=400,
                detail=f"物料 {material.product_id} 类型不支持生产领料",
            )
        apply_stock_change(
            db,
            material.product,
            "out",
            qty,
            warehouse_id=warehouse.id,
            reason=f"生产订单 {order.order_no} 领料",
            biz_type="生产领料",
            ref_no=order.order_no,
            username=user.username,
        )
        material.issued_qty = round(material.issued_qty + qty, 4)
        material.warehouse_id = warehouse.id

    if order.status == "released":
        order.status = "in_progress"
    _refresh_cost(order)
    if idem_key:
        db.add(
            ProductionIssueRequest(
                production_id=order.id,
                idempotency_key=idem_key,
                payload_hash=payload_hash,
                warehouse_id=warehouse.id,
                items_json=json.dumps(
                    [{"product_id": material.product_id, "quantity": qty} for material, qty in requests],
                    ensure_ascii=False,
                ),
                created_by=user.username,
            )
        )
    try:
        db.commit()
    except IntegrityError:
        # 并发下另一个请求先写入了同一幂等键：整体回滚，返回先成功的那次结果
        db.rollback()
        if not idem_key:
            raise HTTPException(status_code=409, detail="领料提交冲突，请刷新后重试")
        order = _get(db, order_id)
        existing = db.scalar(
            select(ProductionIssueRequest)
            .where(ProductionIssueRequest.production_id == order.id)
            .where(ProductionIssueRequest.idempotency_key == idem_key)
        )
        if not existing:
            raise HTTPException(status_code=409, detail="领料提交冲突，请刷新后重试")
        return _issue_response(order, replay=True, key=idem_key)
    db.refresh(order)
    record(
        username=user.username,
        role=user.role,
        action="生产领料",
        resource=f"生产订单 {order.order_no}",
        detail=f"仓库 {warehouse.name}，领料 {len(requests)} 行"
        + (f"，幂等键 {idem_key}" if idem_key else ""),
        request=request,
    )
    return _issue_response(order, replay=False, key=idem_key)


@router.get("/{order_id}/issue-preview", summary="生产领料需求与实时库存（批次/库位）")
def issue_preview(
    order_id: int,
    warehouse_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("production:view")),
):
    """按工单 BOM 用料返回需求、已领、待领、可用库存与批次库位；只读，不扣库存。"""
    order = _get(db, order_id)
    warehouse = db.get(Warehouse, warehouse_id) if warehouse_id else None
    if warehouse_id and not warehouse:
        raise HTTPException(status_code=404, detail="仓库不存在")
    product_ids = [material.product_id for material in order.materials]
    snapshot = bom_stock_service.stock_snapshot(db, product_ids, warehouse_id)
    batches = bom_stock_service.batch_rows(db, product_ids, warehouse_id)
    suggested_wh = default_warehouse(db) if product_ids else None

    rows = []
    for material in order.materials:
        product = material.product
        stock = snapshot.get(material.product_id, {})
        available = int(stock.get("available_qty", 0))
        remaining = max(round(float(material.required_qty or 0) - float(material.issued_qty or 0), 4), 0)
        shortage = round(max(remaining - max(available, 0), 0), 4)
        rows.append(
            {
                "material_id": material.id,
                "product_id": material.product_id,
                "product_sku": product.sku if product else "",
                "product_name": product.name if product else "",
                "product_spec": product.spec if product else "",
                "unit": product.unit if product else "",
                "required_qty": round(float(material.required_qty or 0), 4),
                "issued_qty": round(float(material.issued_qty or 0), 4),
                "remaining_qty": remaining,
                "actual_qty": int(stock.get("actual_qty", 0)),
                "available_qty": available,
                "reserved_qty": int(stock.get("reserved_qty", 0)),
                "frozen_qty": int(stock.get("frozen_qty", 0)),
                "shortage_qty": shortage,
                "stock_status": "shortage" if shortage > 0 else ("ok" if available > 0 else "no_stock"),
                "warehouse_id": material.warehouse_id,
                "batches": batches.get(material.product_id, []),
            }
        )

    return {
        "order_id": order.id,
        "order_no": order.order_no,
        "status": order.status,
        "product_name": order.product.name if order.product else "",
        "quantity": order.quantity,
        "warehouse_id": warehouse.id if warehouse else None,
        "warehouse_name": warehouse.name if warehouse else "全部仓库",
        "suggested_warehouse_id": (suggested_wh.id if suggested_wh else None),
        "suggested_warehouse_name": (suggested_wh.name if suggested_wh else ""),
        "materials": rows,
        "summary": {
            "material_count": len(rows),
            "shortage_count": sum(1 for row in rows if row["shortage_qty"] > 0),
            "total_required_qty": round(sum(row["required_qty"] for row in rows), 4),
            "total_remaining_qty": round(sum(row["remaining_qty"] for row in rows), 4),
        },
        "generated_at": datetime.now(),
    }


@router.post("/{order_id}/processes/{process_id}/scan", summary="工序扫码报工")
def scan_process(
    order_id: int,
    process_id: int,
    payload: ProcessScan,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _get(db, order_id)
    step = db.get(ProductionProcess, process_id)
    if not step or step.production_id != order.id:
        raise HTTPException(status_code=404, detail="工序不存在")
    if step.status == "completed":
        raise HTTPException(status_code=400, detail="该工序已完成，无需重复扫码")

    step.status = "completed"
    step.operator = payload.operator or user.username
    step.scanned_at = datetime.now()
    step.remark = payload.remark
    if order.status == "released":
        order.status = "in_progress"
    # 报工自动触发 IPQC；首道工序同时生成首件检验（幂等，重复扫码不重复建单）
    quality_service.auto_ipqc_for_process(db, order, step, user)
    db.commit()
    db.refresh(order)
    record(
        username=user.username,
        role=user.role,
        action="工序扫码",
        resource=f"生产订单 {order.order_no}",
        detail=f"{step.name} · {step.operator}",
        request=request,
    )
    return serialize_order(order)


@router.post("/{order_id}/expenses", summary="登记生产费用")
def add_expense(
    order_id: int,
    payload: ProductionExpenseIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _get(db, order_id)
    if order.status in ("completed", "cancelled"):
        raise HTTPException(status_code=400, detail="已完工或已取消的订单不能登记费用")
    db.add(
        ProductionExpense(
            production_id=order.id,
            category=payload.category,
            amount=payload.amount,
            remark=payload.remark,
            created_by=user.username,
        )
    )
    db.flush()
    db.refresh(order)
    _refresh_cost(order)
    db.commit()
    db.refresh(order)
    return serialize_order(order)


@router.delete("/{order_id}/expenses/{expense_id}", summary="删除生产费用")
def delete_expense(
    order_id: int,
    expense_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _get(db, order_id)
    expense = db.get(ProductionExpense, expense_id)
    if not expense or expense.production_id != order.id:
        raise HTTPException(status_code=404, detail="费用记录不存在")
    if order.status in ("completed", "cancelled"):
        raise HTTPException(status_code=400, detail="已完工或已取消的订单不能修改费用")
    db.delete(expense)
    db.flush()
    db.refresh(order)
    _refresh_cost(order)
    db.commit()
    db.refresh(order)
    return serialize_order(order)


@router.delete("/{order_id}", summary="删除草稿生产订单")
def delete_order(
    order_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("production:manage")),
):
    order = _get(db, order_id)
    if order.status != "draft":
        raise HTTPException(status_code=400, detail="只有草稿生产订单可以删除")
    db.delete(order)
    db.commit()
    return {"ok": True}
