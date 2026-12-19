"""企业质量管理服务：IQC / IPQC / FQC / OQC、NCR、CAPA、供应商质量与批次追溯。

规则：
- 检验单只记录事实，不直接改库存；不合格数量通过 NCR 冻结库存实现隔离；
- 冻结数量计入「不可用库存」，出入库扣减统一走 `stock.deduct_stock` 的可用量校验；
- NCR 处理数量累计不得超过不合格数量，处理方式为让步/报废/退供应商时必须具备
  质量审批权限（quality:approve），并写审计日志；
- 任何数量修正都不允许覆盖历史，只能新增处理记录。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    CapaRecord,
    InboundItem,
    InboundOrder,
    NcrDisposition,
    NonConformanceReport,
    Product,
    PurchaseReturn,
    PurchaseReturnItem,
    QualityInspection,
    QualityInspectionItem,
    QualityStandard,
    StockBalance,
    StockLog,
    Supplier,
)
from ..permissions import user_has_permission
from . import stock as stock_service

KINDS = ("iqc", "ipqc", "fqc", "oqc")
MODES = ("full", "sample", "exempt")
METHODS = (
    "rework",
    "repair",
    "concession",
    "scrap",
    "return_supplier",
    "return_customer",
    "other",
)
METHOD_LABELS = {
    "rework": "返工",
    "repair": "返修",
    "concession": "让步接收",
    "scrap": "报废",
    "return_supplier": "退供应商",
    "return_customer": "退客户",
    "other": "其他授权处理",
}
# 需要质量审批的处理方式：让步接收、报废、退供应商、其他
APPROVAL_METHODS = ("concession", "scrap", "return_supplier", "other")
# 需要真实扣减库存的处理方式
STOCK_OUT_METHODS = ("scrap", "return_supplier")


def _now() -> datetime:
    return datetime.now()


def _inspection_no(db: Session) -> str:
    head = f"QI{_now():%Y%m%d}"
    seq = int(db.scalar(select(func.count()).select_from(QualityInspection)) or 0) + 1
    for _ in range(500):
        candidate = f"{head}{seq:03d}"
        if not db.scalar(
            select(QualityInspection.id).where(QualityInspection.inspection_no == candidate)
        ):
            return candidate
        seq += 1
    raise HTTPException(status_code=500, detail="检验单号生成失败")


def _ncr_no(db: Session) -> str:
    head = f"NCR{_now():%Y%m%d}"
    seq = int(db.scalar(select(func.count()).select_from(NonConformanceReport)) or 0) + 1
    for _ in range(500):
        candidate = f"{head}{seq:03d}"
        if not db.scalar(select(NonConformanceReport.id).where(NonConformanceReport.ncr_no == candidate)):
            return candidate
        seq += 1
    raise HTTPException(status_code=500, detail="NCR 单号生成失败")


def _capa_no(db: Session) -> str:
    head = f"CAPA{_now():%Y%m%d}"
    seq = int(db.scalar(select(func.count()).select_from(CapaRecord)) or 0) + 1
    for _ in range(500):
        candidate = f"{head}{seq:03d}"
        if not db.scalar(select(CapaRecord.id).where(CapaRecord.capa_no == candidate)):
            return candidate
        seq += 1
    raise HTTPException(status_code=500, detail="CAPA 单号生成失败")


def _balance_for(
    db: Session, product_id: int, warehouse_id: Optional[int], batch_no: str
) -> Optional[StockBalance]:
    stmt = select(StockBalance).where(StockBalance.product_id == int(product_id))
    if warehouse_id:
        stmt = stmt.where(StockBalance.warehouse_id == int(warehouse_id))
    if batch_no:
        stmt = stmt.where(StockBalance.batch_no == batch_no)
    stmt = stmt.order_by(StockBalance.frozen_qty.desc(), StockBalance.id)
    return db.scalars(stmt.limit(1)).first()


def _freeze(db: Session, product_id: int, warehouse_id: Optional[int], batch_no: str, qty: float) -> float:
    """冻结库存：冻结数量不能超过实际库存，返回实际冻结成功的数量。"""
    balance = _balance_for(db, product_id, warehouse_id, batch_no)
    if balance is None or qty <= 0:
        return 0.0
    available = int(balance.quantity or 0) - int(balance.frozen_qty or 0)
    freeze_qty = min(float(qty), float(max(available, 0)))
    if freeze_qty <= 0:
        return 0.0
    balance.frozen_qty = int(balance.frozen_qty or 0) + int(round(freeze_qty))
    return float(int(round(freeze_qty)))


def _unfreeze(db: Session, product_id: int, warehouse_id: Optional[int], batch_no: str, qty: float) -> float:
    balance = _balance_for(db, product_id, warehouse_id, batch_no)
    if balance is None or qty <= 0 or int(balance.frozen_qty or 0) <= 0:
        return 0.0
    release_qty = min(float(qty), float(balance.frozen_qty or 0))
    balance.frozen_qty = int(balance.frozen_qty or 0) - int(round(release_qty))
    return float(int(round(release_qty)))


def _balance_at(
    db: Session,
    product_id: int,
    warehouse_id: Optional[int],
    location_id: Optional[int],
    batch_no: str,
) -> Optional[StockBalance]:
    """按仓库 + 库位 + 批次精确定位余额行，待检冻结必须落在实际入库的那一行。"""
    stmt = select(StockBalance).where(StockBalance.product_id == int(product_id))
    if warehouse_id:
        stmt = stmt.where(StockBalance.warehouse_id == int(warehouse_id))
    if location_id:
        stmt = stmt.where(StockBalance.location_id == int(location_id))
    stmt = stmt.where(StockBalance.batch_no == (batch_no or ""))
    return db.scalars(stmt.order_by(StockBalance.id)).first()


def hold_for_inspection(db: Session, inspection: QualityInspection) -> int:
    """IQC 待检冻结：hold 模式下按入库批次冻结待检数量，并记录本单持有数量。

    返回实际冻结数量；off 模式、免检单、非 IQC 或无对应余额行时返回 0，
    保证升级后默认行为与旧版本一致。
    """
    from .settings_service import effective_iqc_hold_mode

    if inspection.kind != "iqc" or inspection.inspection_mode == "exempt":
        inspection.hold_qty = 0
        return 0
    if effective_iqc_hold_mode(db) != "hold":
        inspection.hold_qty = 0
        return 0
    qty = int(round(float(inspection.received_qty or 0)))
    if qty <= 0:
        inspection.hold_qty = 0
        return 0
    balance = _balance_at(
        db, inspection.product_id, inspection.warehouse_id, inspection.location_id, inspection.batch_no
    )
    if balance is None:
        inspection.hold_qty = 0
        return 0
    available = int(balance.quantity or 0) - int(balance.frozen_qty or 0)
    hold_qty = min(qty, max(available, 0))
    if hold_qty <= 0:
        inspection.hold_qty = 0
        return 0
    balance.frozen_qty = int(balance.frozen_qty or 0) + hold_qty
    inspection.hold_qty = hold_qty
    return hold_qty


def release_hold(db: Session, inspection: QualityInspection) -> int:
    """释放本检验单持有的待检冻结，返回实际解冻数量。

    先按仓库 + 库位 + 批次精确定位，找不到再按仓库 + 批次回退，
    防止冻结长期滞留导致库存被永久锁死。
    """
    held = int(inspection.hold_qty or 0)
    inspection.hold_qty = 0
    if held <= 0:
        return 0
    balance = _balance_at(
        db, inspection.product_id, inspection.warehouse_id, inspection.location_id, inspection.batch_no
    ) or _balance_for(db, inspection.product_id, inspection.warehouse_id, inspection.batch_no)
    if balance is None or int(balance.frozen_qty or 0) <= 0:
        return 0
    released = min(held, int(balance.frozen_qty or 0))
    balance.frozen_qty = int(balance.frozen_qty or 0) - released
    # 立即落库：库存扣减走原子 SQL 校验 frozen 列，未 flush 会被旧冻结值挡住
    db.flush()
    return released


def release_inbound_holds(db: Session, inbound) -> int:
    """取消已确认入库前释放该入库单所有 IQC 待检冻结，避免冻结挂在已回滚的库存上。"""
    rows = db.scalars(
        select(QualityInspection)
        .where(QualityInspection.kind == "iqc")
        .where(QualityInspection.source_type == "inbound")
        .where(QualityInspection.source_id == int(inbound.id))
    ).all()
    return sum(release_hold(db, row) for row in rows)


def create_inspection(db: Session, data: dict, user, commit: bool = True) -> QualityInspection:
    kind = (data.get("kind") or "iqc").strip().lower()
    if kind not in KINDS:
        raise HTTPException(status_code=400, detail=f"检验类型只能是 {', '.join(KINDS)}")
    mode = (data.get("inspection_mode") or "sample").strip().lower()
    if mode not in MODES:
        raise HTTPException(status_code=400, detail=f"检验方式只能是 {', '.join(MODES)}")
    product = db.get(Product, int(data.get("product_id") or 0))
    if product is None:
        raise HTTPException(status_code=404, detail="商品不存在")
    received = float(data.get("received_qty") or 0)
    if received <= 0:
        raise HTTPException(status_code=400, detail="到货/待检数量必须大于 0")
    if mode == "exempt":
        if not (data.get("exempt_reason") or "").strip():
            raise HTTPException(status_code=400, detail="免检必须填写免检原因")
        if not user_has_permission(user, "quality:approve"):
            raise HTTPException(status_code=403, detail="免检需要质量审批权限")

    # 检验标准库：未显式指定标准/检验项时，套用该类型 + 物料的最新启用版本
    standard_row = latest_standard(db, kind, product.id)
    standard_text = (data.get("standard") or "").strip()[:200]
    items_payload = list(data.get("items") or [])
    if standard_row is not None:
        if not standard_text:
            standard_text = f"{standard_row.name or standard_row.standard_no} v{standard_row.version}"
        if not items_payload:
            try:
                items_payload = json.loads(standard_row.items or "[]")
            except ValueError:
                items_payload = []

    inspection = QualityInspection(
        inspection_no=_inspection_no(db),
        kind=kind,
        source_type=(data.get("source_type") or "manual").strip(),
        source_id=int(data.get("source_id") or 0),
        source_no=(data.get("source_no") or "").strip()[:40],
        product_id=product.id,
        batch_no=(data.get("batch_no") or "").strip()[:60],
        supplier_id=data.get("supplier_id"),
        customer_id=data.get("customer_id"),
        warehouse_id=data.get("warehouse_id"),
        location_id=data.get("location_id"),
        process_name=(data.get("process_name") or "").strip()[:60],
        equipment_id=data.get("equipment_id"),
        inspection_mode=mode,
        received_qty=received,
        sample_qty=float(data.get("sample_qty") or 0),
        qualified_qty=float(data.get("qualified_qty") or 0),
        unqualified_qty=float(data.get("unqualified_qty") or 0),
        standard=standard_text,
        standard_id=standard_row.id if standard_row is not None else None,
        standard_version=standard_row.version if standard_row is not None else 0,
        aql=float(standard_row.aql or 0) if standard_row is not None else float(data.get("aql") or 0),
        sample_level=(
            standard_row.sample_level if standard_row is not None else (data.get("sample_level") or "")
        )[:20],
        result="pending",
        release_status="pending",
        inspector=(data.get("inspector") or "").strip()[:50],
        exempt_reason=(data.get("exempt_reason") or "").strip()[:300],
        remark=(data.get("remark") or "").strip(),
        created_by=user.username,
    )
    if mode == "exempt":
        inspection.result = "pass"
        inspection.release_status = "waived"
        inspection.qualified_qty = received
        inspection.sample_qty = received
    db.add(inspection)
    db.flush()

    for seq, item in enumerate(items_payload, start=1):
        qualified = float(item.get("qualified_qty") or 0)
        unqualified = float(item.get("unqualified_qty") or 0)
        db.add(
            QualityInspectionItem(
                inspection_id=inspection.id,
                seq=int(item.get("seq") or seq),
                item_name=(item.get("item_name") or "").strip()[:80],
                standard=(item.get("standard") or "").strip()[:200],
                method=(item.get("method") or "").strip()[:60],
                sample_qty=float(item.get("sample_qty") or 0),
                qualified_qty=qualified,
                unqualified_qty=unqualified,
                result="pass" if unqualified <= 0 and qualified > 0 else ("fail" if unqualified > 0 else "pending"),
                defect_type=(item.get("defect_type") or "").strip()[:60],
                remark=(item.get("remark") or "").strip()[:200],
            )
        )
    if commit:
        db.commit()
        db.refresh(inspection)
    else:
        db.flush()
    return inspection


def submit_inspection(db: Session, inspection_id: int, data: dict, user) -> dict:
    """登记检验结果：合格放行，不合格自动生成 NCR 并冻结库存。"""
    inspection = db.get(QualityInspection, inspection_id)
    if inspection is None:
        raise HTTPException(status_code=404, detail="检验单不存在")
    if inspection.result != "pending":
        raise HTTPException(status_code=400, detail="该检验单已登记结果，不能重复提交")
    if inspection.inspection_mode == "exempt":
        raise HTTPException(status_code=400, detail="免检单无需登记检验结果")

    sample = float(data.get("sample_qty") or inspection.sample_qty or inspection.received_qty)
    qualified = float(data.get("qualified_qty") or 0)
    unqualified = float(data.get("unqualified_qty") or 0)
    if sample <= 0:
        raise HTTPException(status_code=400, detail="抽检数量必须大于 0")
    if qualified < 0 or unqualified < 0:
        raise HTTPException(status_code=400, detail="合格/不合格数量不能为负")
    if unqualified <= 0 and qualified > 0:
        unqualified = max(sample - qualified, 0)
    if qualified + unqualified > sample + 1e-6:
        raise HTTPException(status_code=400, detail="合格数量与不合格数量之和不能超过抽检数量")
    if qualified + unqualified <= 0:
        raise HTTPException(status_code=400, detail="请填写合格或不合格数量")
    # 未检部分视为待判：抽检数小于到货数时只针对抽检结果判定
    if sample > inspection.received_qty:
        raise HTTPException(status_code=400, detail="抽检数量不能超过到货数量")

    inspection.sample_qty = sample
    inspection.qualified_qty = qualified
    inspection.unqualified_qty = unqualified
    inspection.standard = (data.get("standard") or inspection.standard or "")[:200]
    inspection.remark = (data.get("remark") or inspection.remark or "").strip()
    inspection.inspector = (data.get("inspector") or user.username)[:50]
    inspection.inspected_at = _now()
    if unqualified <= 1e-6:
        inspection.result = "pass"
        inspection.release_status = "released"
    elif qualified <= 1e-6:
        inspection.result = "fail"
        inspection.release_status = "held"
    else:
        inspection.result = "partial"
        inspection.release_status = "held"

    for item in data.get("items") or []:
        row = QualityInspectionItem(
            inspection_id=inspection.id,
            seq=int(item.get("seq") or 0),
            item_name=(item.get("item_name") or "").strip()[:80],
            standard=(item.get("standard") or "").strip()[:200],
            method=(item.get("method") or "").strip()[:60],
            sample_qty=float(item.get("sample_qty") or 0),
            qualified_qty=float(item.get("qualified_qty") or 0),
            unqualified_qty=float(item.get("unqualified_qty") or 0),
            result=(item.get("result") or "pending")[:10],
            defect_type=(item.get("defect_type") or "").strip()[:60],
            remark=(item.get("remark") or "").strip()[:200],
        )
        db.add(row)

    ncr = None
    # 先释放本单待检冻结，再由 NCR 按不合格数量重新冻结：
    # 合格部分立即回到可用库存，不合格部分继续被隔离，不会出现双重冻结
    release_hold(db, inspection)
    if unqualified > 1e-6:
        ncr = create_ncr(
            db,
            {
                "inspection_id": inspection.id,
                "source_type": inspection.source_type or "inspection",
                "source_id": inspection.source_id or inspection.id,
                "source_no": inspection.source_no or inspection.inspection_no,
                "product_id": inspection.product_id,
                "batch_no": inspection.batch_no,
                "warehouse_id": inspection.warehouse_id,
                "location_id": inspection.location_id,
                "qty": unqualified,
                "reason": data.get("ncr_reason") or f"{inspection.inspection_no} 检验不合格",
            },
            user,
            commit=False,
        )
    db.commit()
    db.refresh(inspection)
    return {
        "inspection": serialize_inspection(inspection),
        "ncr": serialize_ncr(db.get(NonConformanceReport, ncr.id)) if ncr else None,
    }


def create_ncr(db: Session, data: dict, user, commit: bool = True) -> NonConformanceReport:
    product = db.get(Product, int(data.get("product_id") or 0))
    if product is None:
        raise HTTPException(status_code=404, detail="商品不存在")
    qty = float(data.get("qty") or 0)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="不合格数量必须大于 0")
    warehouse_id = data.get("warehouse_id")
    batch_no = (data.get("batch_no") or "").strip()[:60]
    frozen = _freeze(db, product.id, warehouse_id, batch_no, qty)
    ncr = NonConformanceReport(
        ncr_no=_ncr_no(db),
        inspection_id=data.get("inspection_id"),
        source_type=(data.get("source_type") or "manual").strip()[:20],
        source_id=int(data.get("source_id") or 0),
        source_no=(data.get("source_no") or "").strip()[:40],
        product_id=product.id,
        batch_no=batch_no,
        warehouse_id=warehouse_id,
        location_id=data.get("location_id"),
        qty=qty,
        processed_qty=0,
        remaining_qty=qty,
        reason=(data.get("reason") or "").strip(),
        analysis=(data.get("analysis") or "").strip(),
        status="open",
        isolation_status="frozen" if frozen > 0 else "none",
        owner=(data.get("owner") or "").strip()[:50],
        created_by=user.username,
    )
    db.add(ncr)
    db.flush()
    if commit:
        db.commit()
        db.refresh(ncr)
    return ncr


def dispose_ncr(
    db: Session, ncr_id: int, method: str, qty: float, user, remark: str = ""
) -> dict:
    """执行一次不合格品处理：数量不得超过剩余数量，禁止重复处理同一数量。"""
    ncr = db.get(NonConformanceReport, ncr_id)
    if ncr is None:
        raise HTTPException(status_code=404, detail="不合格品报告不存在")
    if ncr.status in ("closed", "void"):
        raise HTTPException(status_code=400, detail="该 NCR 已关闭，不能继续处理")
    method = (method or "").strip().lower()
    if method not in METHODS:
        raise HTTPException(status_code=400, detail=f"不支持的处理方式：{method}")
    qty = float(qty or 0)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="处理数量必须大于 0")
    if qty - float(ncr.remaining_qty or 0) > 1e-6:
        raise HTTPException(
            status_code=400,
            detail=f"处理数量 {qty:g} 超过剩余不合格数量 {float(ncr.remaining_qty):g}",
        )
    if method in APPROVAL_METHODS and not user_has_permission(user, "quality:approve"):
        raise HTTPException(
            status_code=403,
            detail=f"{METHOD_LABELS.get(method, method)}需要质量审批权限（quality:approve）",
        )

    product = db.get(Product, ncr.product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="商品不存在")

    released = _unfreeze(db, ncr.product_id, ncr.warehouse_id, ncr.batch_no, qty)
    if method in STOCK_OUT_METHODS:
        # 报废/退供应商要真实减少库存，扣减走统一库存服务并写流水
        if released < qty - 1e-6:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"该批次可解冻数量 {released:g} 小于处理数量 {qty:g}，"
                    "请先在库存中确认可处理数量，禁止绕过冻结直接扣减"
                ),
            )
        stock_service.apply_stock_change(
            db,
            product,
            "out",
            int(round(qty)),
            warehouse_id=ncr.warehouse_id,
            location_id=ncr.location_id,
            batch_no=ncr.batch_no,
            reason=f"NCR {ncr.ncr_no} {METHOD_LABELS.get(method, method)}",
            biz_type="质量处理出库",
            ref_no=ncr.ncr_no,
            username=user.username,
        )

    disposition = NcrDisposition(
        ncr_id=ncr.id,
        method=method,
        qty=qty,
        status="executed",
        approved_by=user.username if method in APPROVAL_METHODS else "",
        approved_at=_now() if method in APPROVAL_METHODS else None,
        executed_at=_now(),
        remark=(remark or "").strip()[:200],
        created_by=user.username,
    )
    db.add(disposition)
    ncr.processed_qty = round(float(ncr.processed_qty or 0) + qty, 4)
    ncr.remaining_qty = round(max(float(ncr.qty or 0) - float(ncr.processed_qty), 0), 4)
    ncr.decided_by = user.username
    ncr.decided_at = _now()
    if ncr.remaining_qty <= 1e-6:
        ncr.status = "closed"
        ncr.closed_at = _now()
        ncr.isolation_status = "released"
    else:
        ncr.status = "processing"
    db.commit()
    db.refresh(disposition)
    return {
        "disposition": serialize_disposition(disposition),
        "ncr": serialize_ncr(db.get(NonConformanceReport, ncr.id)),
        "released_qty": released,
    }


def void_ncr(db: Session, ncr_id: int, reason: str, user) -> NonConformanceReport:
    """作废 NCR：释放尚未处理的冻结数量，避免错误单据把库存永久锁死。

    作废需要质量审批权限（由路由层校验），必须填写原因并写入分析记录；
    已处理的历史处理记录保持不动，只释放剩余数量，禁止覆盖历史。
    """
    ncr = db.get(NonConformanceReport, ncr_id)
    if ncr is None:
        raise HTTPException(status_code=404, detail="不合格品报告不存在")
    if ncr.status in ("closed", "void"):
        raise HTTPException(status_code=400, detail="该 NCR 已关闭或已作废，不能再次作废")
    reason = (reason or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="作废 NCR 必须填写原因")
    _unfreeze(
        db, ncr.product_id, ncr.warehouse_id, ncr.batch_no, float(ncr.remaining_qty or 0)
    )
    ncr.remaining_qty = 0
    ncr.status = "void"
    ncr.isolation_status = "released"
    ncr.decided_by = user.username
    ncr.decided_at = _now()
    ncr.closed_at = _now()
    ncr.analysis = (f"{ncr.analysis}\n【作废】{reason}" if ncr.analysis else f"【作废】{reason}").strip()
    db.commit()
    db.refresh(ncr)
    return ncr


def create_capa(db: Session, data: dict, user) -> CapaRecord:
    if not (data.get("problem") or "").strip():
        raise HTTPException(status_code=400, detail="问题描述不能为空")
    due_date = data.get("due_date")
    if isinstance(due_date, str) and due_date:
        try:
            due_date = datetime.fromisoformat(due_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="计划完成时间格式不正确")
    capa = CapaRecord(
        capa_no=_capa_no(db),
        source_type=(data.get("source_type") or "manual").strip()[:20],
        source_id=int(data.get("source_id") or 0),
        ncr_id=data.get("ncr_id"),
        problem=(data.get("problem") or "").strip(),
        product_id=data.get("product_id"),
        batch_no=(data.get("batch_no") or "").strip()[:60],
        supplier_id=data.get("supplier_id"),
        containment=(data.get("containment") or "").strip(),
        root_cause=(data.get("root_cause") or "").strip(),
        corrective=(data.get("corrective") or "").strip(),
        preventive=(data.get("preventive") or "").strip(),
        owner_dept=(data.get("owner_dept") or "").strip()[:60],
        owner=(data.get("owner") or "").strip()[:50],
        due_date=due_date,
        status="open",
        created_by=user.username,
    )
    db.add(capa)
    db.commit()
    db.refresh(capa)
    return capa


def update_capa(db: Session, capa_id: int, data: dict, user) -> CapaRecord:
    capa = db.get(CapaRecord, capa_id)
    if capa is None:
        raise HTTPException(status_code=404, detail="CAPA 记录不存在")
    if capa.status == "closed":
        raise HTTPException(status_code=400, detail="CAPA 已关闭，不能修改")
    for field in ("containment", "root_cause", "corrective", "preventive", "verification"):
        if field in data and data[field] is not None:
            setattr(capa, field, str(data[field]).strip())
    for field in ("owner_dept", "owner"):
        if field in data and data[field] is not None:
            setattr(capa, field, str(data[field]).strip()[:60])
    if data.get("due_date"):
        try:
            capa.due_date = datetime.fromisoformat(str(data["due_date"]))
        except ValueError:
            raise HTTPException(status_code=400, detail="计划完成时间格式不正确")
    status = (data.get("status") or "").strip()
    if status:
        if status not in ("open", "analyzing", "implementing", "verifying"):
            raise HTTPException(status_code=400, detail="CAPA 状态只能通过关闭接口进入 closed")
        capa.status = status
    db.commit()
    db.refresh(capa)
    return capa


def close_capa(db: Session, capa_id: int, verification: str, user) -> CapaRecord:
    capa = db.get(CapaRecord, capa_id)
    if capa is None:
        raise HTTPException(status_code=404, detail="CAPA 记录不存在")
    if not user_has_permission(user, "quality:approve"):
        raise HTTPException(status_code=403, detail="关闭 CAPA 需要质量审批权限")
    verification = (verification or "").strip()
    if not verification:
        raise HTTPException(status_code=400, detail="关闭 CAPA 必须填写效果验证")
    if not capa.corrective and not capa.preventive:
        raise HTTPException(status_code=400, detail="未填写纠正/预防措施，不能关闭 CAPA")
    capa.verification = verification
    capa.status = "closed"
    capa.completed_at = capa.completed_at or _now()
    capa.closed_by = user.username
    capa.closed_at = _now()
    db.commit()
    db.refresh(capa)
    return capa


def supplier_quality(db: Session, supplier_id: Optional[int] = None, days: int = 90) -> dict:
    """供应商质量档案：合格率、退货率、NCR 与 CAPA 情况、质量趋势。"""
    cutoff = _now() - timedelta(days=max(1, min(int(days or 90), 365)))
    stmt = (
        select(QualityInspection)
        .where(QualityInspection.kind == "iqc")
        .where(QualityInspection.inspected_at.isnot(None))
        .where(QualityInspection.inspected_at >= cutoff)
    )
    if supplier_id:
        stmt = stmt.where(QualityInspection.supplier_id == int(supplier_id))
    inspections = db.scalars(stmt).all()

    suppliers: Dict[int, dict] = {}
    for row in inspections:
        key = int(row.supplier_id or 0)
        bucket = suppliers.setdefault(
            key,
            {
                "supplier_id": key,
                "batches": 0,
                "received_qty": 0.0,
                "qualified_qty": 0.0,
                "unqualified_qty": 0.0,
                "failed_batches": 0,
                "ncr_count": 0,
                "capa_open": 0,
                "return_qty": 0.0,
                "monthly": {},
            },
        )
        bucket["batches"] += 1
        bucket["received_qty"] += float(row.received_qty or 0)
        bucket["qualified_qty"] += float(row.qualified_qty or 0)
        bucket["unqualified_qty"] += float(row.unqualified_qty or 0)
        if row.result in ("fail", "partial"):
            bucket["failed_batches"] += 1
        month = row.inspected_at.strftime("%Y-%m") if row.inspected_at else ""
        month_row = bucket["monthly"].setdefault(month, {"batches": 0, "qualified": 0.0, "unqualified": 0.0})
        month_row["batches"] += 1
        month_row["qualified"] += float(row.qualified_qty or 0)
        month_row["unqualified"] += float(row.unqualified_qty or 0)

    ncr_rows = db.scalars(
        select(NonConformanceReport).where(NonConformanceReport.inspection_id.isnot(None))
    ).all()
    inspection_supplier = {row.id: int(row.supplier_id or 0) for row in inspections}
    for ncr in ncr_rows:
        key = inspection_supplier.get(int(ncr.inspection_id or 0))
        if key is None:
            continue
        if supplier_id and key != int(supplier_id):
            continue
        bucket = suppliers.setdefault(
            key,
            {
                "supplier_id": key,
                "batches": 0,
                "received_qty": 0.0,
                "qualified_qty": 0.0,
                "unqualified_qty": 0.0,
                "failed_batches": 0,
                "ncr_count": 0,
                "capa_open": 0,
                "return_qty": 0.0,
                "monthly": {},
            },
        )
        bucket["ncr_count"] += 1

    if supplier_id:
        capa_filter = CapaRecord.supplier_id == int(supplier_id)
    else:
        capa_filter = CapaRecord.supplier_id.isnot(None)
    capa_rows = db.scalars(
        select(CapaRecord).where(capa_filter).where(CapaRecord.status != "closed")
    ).all()
    for capa in capa_rows:
        key = int(capa.supplier_id or 0)
        if key in suppliers:
            suppliers[key]["capa_open"] += 1

    # 采购退货率：按供应商统计已确认退货数量 / 到货数量
    return_rows = db.execute(
        select(PurchaseReturn.supplier_id, func.sum(PurchaseReturnItem.quantity))
        .join(PurchaseReturn, PurchaseReturn.id == PurchaseReturnItem.return_id)
        .where(PurchaseReturn.status == "confirmed")
        .group_by(PurchaseReturn.supplier_id)
    ).all()
    return_map = {int(sid or 0): float(qty or 0) for sid, qty in return_rows}
    for key, bucket in suppliers.items():
        bucket["return_qty"] = return_map.get(key, 0.0)
        inspected = bucket["qualified_qty"] + bucket["unqualified_qty"]
        bucket["pass_rate"] = (
            round(bucket["qualified_qty"] / inspected, 4) if inspected > 0 else 0.0
        )
        bucket["batch_pass_rate"] = (
            round((bucket["batches"] - bucket["failed_batches"]) / bucket["batches"], 4)
            if bucket["batches"]
            else 0.0
        )
        bucket["return_rate"] = (
            round(bucket["return_qty"] / bucket["received_qty"], 4)
            if bucket["received_qty"] > 0
            else 0.0
        )
        bucket["monthly"] = [
            {"month": month, **values} for month, values in sorted(bucket["monthly"].items())
        ]

    items = sorted(suppliers.values(), key=lambda row: row["pass_rate"])
    if items:
        for row in items:
            supplier = db.get(Supplier, row["supplier_id"])
            row["supplier_name"] = supplier.name if supplier else ""
    return {
        "days": days,
        "items": items[:100],
        "total_suppliers": len(items),
        "overall_pass_rate": (
            round(
                sum(row["qualified_qty"] for row in items)
                / max(sum(row["qualified_qty"] + row["unqualified_qty"] for row in items), 1e-9),
                4,
            )
            if items
            else 0.0
        ),
    }


def batch_trace(db: Session, batch_no: str, limit: int = 200) -> dict:
    """批次质量追溯：库存流水、检验、NCR、入库来源与相关单据。"""
    batch_no = (batch_no or "").strip()
    if not batch_no:
        raise HTTPException(status_code=400, detail="批次号不能为空")
    limit = max(1, min(int(limit or 200), 500))
    logs = db.scalars(
        select(StockLog)
        .where(StockLog.batch_no == batch_no)
        .order_by(StockLog.id.desc())
        .limit(limit)
    ).all()
    inspections = db.scalars(
        select(QualityInspection)
        .where(QualityInspection.batch_no == batch_no)
        .order_by(QualityInspection.id.desc())
    ).all()
    ncrs = db.scalars(
        select(NonConformanceReport)
        .where(NonConformanceReport.batch_no == batch_no)
        .order_by(NonConformanceReport.id.desc())
    ).all()
    inbound_rows = db.execute(
        select(InboundOrder, InboundItem)
        .join(InboundItem, InboundItem.inbound_id == InboundOrder.id)
        .where(InboundItem.batch_no == batch_no)
        .order_by(InboundOrder.id.desc())
        .limit(limit)
    ).all()
    return {
        "batch_no": batch_no,
        "movements": [
            {
                "id": log.id,
                "product_id": log.product_id,
                "change_type": log.change_type,
                "biz_type": log.biz_type,
                "ref_no": log.ref_no,
                "change_qty": log.change_qty,
                "stock_before": log.stock_before,
                "stock_after": log.stock_after,
                "created_by": log.created_by,
                "created_at": log.created_at,
            }
            for log in logs
        ],
        "inspections": [serialize_inspection(row) for row in inspections],
        "ncrs": [serialize_ncr(row) for row in ncrs],
        "inbounds": [
            {
                "inbound_id": order.id,
                "inbound_no": order.inbound_no,
                "purchase_order_id": order.purchase_order_id,
                "supplier_id": order.supplier_id,
                "status": order.status,
                "quantity": float(item.quantity or 0),
                "unit_price": float(item.unit_price or 0),
                "received_at": order.receipt_date,
            }
            for order, item in inbound_rows
        ],
    }


def auto_iqc_for_inbound(db: Session, inbound, user) -> List[QualityInspection]:
    """采购入库确认后自动生成 IQC 待检任务（不冻结库存，检验不合格才由 NCR 隔离）。"""
    created: List[QualityInspection] = []
    for item in inbound.items:
        exists = db.scalar(
            select(QualityInspection.id)
            .where(QualityInspection.kind == "iqc")
            .where(QualityInspection.source_type == "inbound")
            .where(QualityInspection.source_id == inbound.id)
            .where(QualityInspection.product_id == item.product_id)
            .where(QualityInspection.batch_no == (item.batch_no or ""))
        )
        if exists:
            continue
        inspection = create_inspection(
            db,
            {
                "kind": "iqc",
                "source_type": "inbound",
                "source_id": inbound.id,
                "source_no": inbound.inbound_no,
                "product_id": item.product_id,
                "batch_no": item.batch_no or "",
                "supplier_id": inbound.supplier_id,
                "warehouse_id": inbound.warehouse_id,
                "location_id": inbound.location_id,
                "received_qty": float(item.quantity or 0),
                "sample_qty": float(item.quantity or 0),
                "standard": "采购来料检验",
                "inspector": user.username,
            },
            user,
            commit=False,
        )
        created.append(inspection)
        # hold 模式下把待检数量冻结在该入库批次上，检验放行前不可出库/领料
        hold_for_inspection(db, inspection)
    return created


# ---------------- 检验标准库（版本化） ----------------
def latest_standard(db: Session, kind: str, product_id: int) -> Optional[QualityStandard]:
    """取该检验类型下物料专属标准；没有专属时退回通用标准（product_id=0）。"""
    return db.scalar(
        select(QualityStandard)
        .where(QualityStandard.kind == kind)
        .where(QualityStandard.status == "active")
        .where(QualityStandard.product_id.in_([int(product_id or 0), 0]))
        .order_by(QualityStandard.product_id.desc(), QualityStandard.version.desc())
        .limit(1)
    )


def create_standard(db: Session, data: dict, user) -> QualityStandard:
    kind = (data.get("kind") or "iqc").strip().lower()
    if kind not in KINDS:
        raise HTTPException(status_code=400, detail=f"检验类型只能是 {', '.join(KINDS)}")
    mode = (data.get("inspection_mode") or "sample").strip().lower()
    if mode not in MODES:
        raise HTTPException(status_code=400, detail=f"检验方式只能是 {', '.join(MODES)}")
    product_id = int(data.get("product_id") or 0)
    standard_no = (data.get("standard_no") or "").strip()[:40] or f"QS-{kind.upper()}-{product_id or 'G'}"
    previous = db.scalar(
        select(func.max(QualityStandard.version))
        .where(QualityStandard.standard_no == standard_no)
    )
    version = int(previous or 0) + 1
    # 旧版本归档但不删除，历史检验记录仍能指回当时的版本
    for row in db.scalars(
        select(QualityStandard)
        .where(QualityStandard.standard_no == standard_no)
        .where(QualityStandard.status == "active")
    ).all():
        row.status = "archived"
        row.archived_at = _now()
    items = data.get("items") or []
    standard = QualityStandard(
        standard_no=standard_no,
        name=(data.get("name") or "").strip()[:80],
        kind=kind,
        product_id=product_id,
        category=(data.get("category") or "").strip()[:50],
        version=version,
        status="active",
        inspection_mode=mode,
        aql=float(data.get("aql") or 0),
        sample_level=(data.get("sample_level") or "")[:20],
        items=json.dumps(items, ensure_ascii=False),
        remark=(data.get("remark") or "").strip(),
        created_by=user.username,
    )
    db.add(standard)
    db.commit()
    db.refresh(standard)
    return standard


def archive_standard(db: Session, standard_id: int, user) -> QualityStandard:
    row = db.get(QualityStandard, standard_id)
    if row is None:
        raise HTTPException(status_code=404, detail="检验标准不存在")
    if row.status == "archived":
        return row
    row.status = "archived"
    row.archived_at = _now()
    db.commit()
    db.refresh(row)
    return row


def serialize_standard(row: QualityStandard) -> dict:
    try:
        items = json.loads(row.items or "[]")
    except ValueError:
        items = []
    return {
        "id": row.id,
        "standard_no": row.standard_no,
        "name": row.name,
        "kind": row.kind,
        "product_id": row.product_id,
        "category": row.category,
        "version": row.version,
        "status": row.status,
        "inspection_mode": row.inspection_mode,
        "aql": row.aql,
        "sample_level": row.sample_level,
        "items": items,
        "remark": row.remark,
        "created_by": row.created_by,
        "created_at": row.created_at,
        "archived_at": row.archived_at,
    }


# ---------------- 业务事件自动触发检验（幂等） ----------------
def _auto_inspection(
    db: Session,
    user,
    *,
    kind: str,
    source_type: str,
    source_id: int,
    source_no: str,
    product_id: int,
    received_qty: float,
    batch_no: str = "",
    process_name: str = "",
    **extra,
) -> Optional[QualityInspection]:
    """同一业务事件重复触发不会重复建检验单（来源 + 物料 + 批次 + 工序唯一）。"""
    if received_qty <= 0:
        return None
    stmt = (
        select(QualityInspection.id)
        .where(QualityInspection.kind == kind)
        .where(QualityInspection.source_type == source_type)
        .where(QualityInspection.source_id == int(source_id))
        .where(QualityInspection.product_id == int(product_id))
        .where(QualityInspection.batch_no == (batch_no or ""))
    )
    if process_name:
        stmt = stmt.where(QualityInspection.process_name == process_name)
    if db.scalar(stmt):
        return None
    return create_inspection(
        db,
        {
            "kind": kind,
            "source_type": source_type,
            "source_id": source_id,
            "source_no": source_no,
            "product_id": product_id,
            "batch_no": batch_no or "",
            "process_name": process_name,
            "received_qty": received_qty,
            "sample_qty": received_qty,
            "inspector": getattr(user, "username", ""),
            **extra,
        },
        user,
        commit=False,
    )


def auto_ipqc_for_process(db: Session, order, process, user) -> List[QualityInspection]:
    """工序报工触发 IPQC；首道工序同时生成首件检验任务。"""
    created: List[QualityInspection] = []
    row = _auto_inspection(
        db, user,
        kind="ipqc", source_type="production_order", source_id=order.id,
        source_no=getattr(order, "order_no", ""),
        product_id=order.product_id,
        received_qty=float(getattr(order, "quantity", 0) or 0),
        batch_no=getattr(order, "batch_no", "") or "",
        process_name=getattr(process, "name", "") or "",
        warehouse_id=getattr(order, "warehouse_id", None),
    )
    if row is not None:
        created.append(row)
    if int(getattr(process, "seq", 0) or 0) == 1:
        first = _auto_inspection(
            db, user,
            kind="ipqc", source_type="production_order", source_id=order.id,
            source_no=getattr(order, "order_no", ""),
            product_id=order.product_id,
            received_qty=float(getattr(order, "quantity", 0) or 0),
            batch_no=getattr(order, "batch_no", "") or "",
            process_name="首件检验",
            warehouse_id=getattr(order, "warehouse_id", None),
        )
        if first is not None:
            created.append(first)
    return created


def auto_fqc_for_production(db: Session, order, user) -> Optional[QualityInspection]:
    """生产工单完工触发 FQC 成品检验。"""
    return _auto_inspection(
        db, user,
        kind="fqc", source_type="production_order", source_id=order.id,
        source_no=getattr(order, "order_no", ""),
        product_id=order.product_id,
        received_qty=float(getattr(order, "quantity", 0) or 0),
        batch_no=getattr(order, "batch_no", "") or "",
        process_name="完工检验",
        warehouse_id=getattr(order, "warehouse_id", None),
    )


def auto_oqc_for_outbound(db: Session, outbound, user) -> List[QualityInspection]:
    """销售出库确认前触发 OQC 出货检验（按明细行 + 批次幂等）。"""
    created: List[QualityInspection] = []
    for item in getattr(outbound, "items", None) or []:
        row = _auto_inspection(
            db, user,
            kind="oqc", source_type="outbound", source_id=outbound.id,
            source_no=getattr(outbound, "outbound_no", ""),
            product_id=item.product_id,
            received_qty=float(item.quantity or 0),
            batch_no=getattr(item, "batch_no", "") or "",
            warehouse_id=getattr(outbound, "warehouse_id", None),
            customer_id=getattr(outbound, "customer_id", None),
        )
        if row is not None:
            created.append(row)
    return created


# ---------------- 质量指标（全部来自真实检验/NCR/CAPA 记录） ----------------
def metrics(db: Session, days: int = 90) -> dict:
    start = _now() - timedelta(days=max(int(days or 90), 1))
    kind_rows = db.execute(
        select(
            QualityInspection.kind,
            func.count(QualityInspection.id),
            func.coalesce(func.sum(QualityInspection.received_qty), 0),
            func.coalesce(func.sum(QualityInspection.unqualified_qty), 0),
        )
        .where(QualityInspection.created_at >= start)
        .group_by(QualityInspection.kind)
    ).all()
    by_kind = []
    total_received = 0.0
    total_unqualified = 0.0
    for kind, count, received, unqualified in kind_rows:
        received = float(received or 0)
        unqualified = float(unqualified or 0)
        total_received += received
        total_unqualified += unqualified
        by_kind.append({
            "kind": kind,
            "inspections": int(count or 0),
            "received_qty": round(received, 2),
            "unqualified_qty": round(unqualified, 2),
            "defect_rate": round(unqualified / received * 100, 2) if received else 0.0,
        })

    ncr_rows = db.execute(
        select(NonConformanceReport.status, func.count(NonConformanceReport.id))
        .where(NonConformanceReport.created_at >= start)
        .group_by(NonConformanceReport.status)
    ).all()
    ncr = {status: int(count or 0) for status, count in ncr_rows}

    disposition_rows = db.execute(
        select(NcrDisposition.method, func.coalesce(func.sum(NcrDisposition.qty), 0))
        .where(NcrDisposition.created_at >= start)
        .group_by(NcrDisposition.method)
    ).all()
    dispositions = {method: round(float(qty or 0), 2) for method, qty in disposition_rows}

    capa_total = db.scalar(
        select(func.count(CapaRecord.id)).where(CapaRecord.created_at >= start)
    ) or 0
    capa_closed = db.scalar(
        select(func.count(CapaRecord.id))
        .where(CapaRecord.created_at >= start)
        .where(CapaRecord.status == "closed")
    ) or 0
    capa_on_time = db.scalar(
        select(func.count(CapaRecord.id))
        .where(CapaRecord.created_at >= start)
        .where(CapaRecord.status == "closed")
        .where(CapaRecord.due_date.isnot(None))
        .where(CapaRecord.closed_at <= CapaRecord.due_date)
    ) or 0
    capa_overdue = db.scalar(
        select(func.count(CapaRecord.id))
        .where(CapaRecord.created_at >= start)
        .where(CapaRecord.status != "closed")
        .where(CapaRecord.due_date.isnot(None))
        .where(CapaRecord.due_date < _now())
    ) or 0

    return {
        "days": int(days or 90),
        "inspection_total": sum(item["inspections"] for item in by_kind),
        "received_qty": round(total_received, 2),
        "unqualified_qty": round(total_unqualified, 2),
        "defect_rate": round(total_unqualified / total_received * 100, 2) if total_received else 0.0,
        "by_kind": by_kind,
        "ncr": {
            "total": sum(ncr.values()),
            "open": ncr.get("open", 0) + ncr.get("processing", 0),
            "closed": ncr.get("closed", 0),
            "void": ncr.get("void", 0),
        },
        "dispositions": dispositions,
        "rework_qty": dispositions.get("rework", 0.0) + dispositions.get("repair", 0.0),
        "scrap_qty": dispositions.get("scrap", 0.0),
        "capa": {
            "total": int(capa_total),
            "closed": int(capa_closed),
            "on_time": int(capa_on_time),
            "overdue": int(capa_overdue),
            "on_time_rate": round(capa_on_time / capa_closed * 100, 2) if capa_closed else 0.0,
        },
    }


def serialize_inspection(row: QualityInspection) -> dict:
    return {
        "id": row.id,
        "inspection_no": row.inspection_no,
        "kind": row.kind,
        "source_type": row.source_type,
        "source_id": row.source_id,
        "source_no": row.source_no,
        "product_id": row.product_id,
        "batch_no": row.batch_no,
        "supplier_id": row.supplier_id,
        "customer_id": row.customer_id,
        "warehouse_id": row.warehouse_id,
        "location_id": row.location_id,
        "process_name": row.process_name,
        "inspection_mode": row.inspection_mode,
        "received_qty": float(row.received_qty or 0),
        "sample_qty": float(row.sample_qty or 0),
        "qualified_qty": float(row.qualified_qty or 0),
        "unqualified_qty": float(row.unqualified_qty or 0),
        "standard": row.standard,
        "standard_id": row.standard_id,
        "standard_version": row.standard_version,
        "aql": row.aql,
        "sample_level": row.sample_level,
        "result": row.result,
        "release_status": row.release_status,
        "hold_qty": int(row.hold_qty or 0),
        "inspector": row.inspector,
        "inspected_at": row.inspected_at,
        "exempt_reason": row.exempt_reason,
        "remark": row.remark,
        "created_by": row.created_by,
        "created_at": row.created_at,
        "items": [
            {
                "id": item.id,
                "seq": item.seq,
                "item_name": item.item_name,
                "standard": item.standard,
                "method": item.method,
                "sample_qty": float(item.sample_qty or 0),
                "qualified_qty": float(item.qualified_qty or 0),
                "unqualified_qty": float(item.unqualified_qty or 0),
                "result": item.result,
                "defect_type": item.defect_type,
                "remark": item.remark,
            }
            for item in row.items
        ],
    }


def serialize_ncr(row: Optional[NonConformanceReport]) -> Optional[dict]:
    if row is None:
        return None
    return {
        "id": row.id,
        "ncr_no": row.ncr_no,
        "inspection_id": row.inspection_id,
        "source_type": row.source_type,
        "source_id": row.source_id,
        "source_no": row.source_no,
        "product_id": row.product_id,
        "batch_no": row.batch_no,
        "warehouse_id": row.warehouse_id,
        "location_id": row.location_id,
        "qty": float(row.qty or 0),
        "processed_qty": float(row.processed_qty or 0),
        "remaining_qty": float(row.remaining_qty or 0),
        "reason": row.reason,
        "analysis": row.analysis,
        "status": row.status,
        "isolation_status": row.isolation_status,
        "owner": row.owner,
        "decided_by": row.decided_by,
        "decided_at": row.decided_at,
        "closed_at": row.closed_at,
        "created_by": row.created_by,
        "created_at": row.created_at,
    }


def serialize_disposition(row: NcrDisposition) -> dict:
    return {
        "id": row.id,
        "ncr_id": row.ncr_id,
        "method": row.method,
        "method_label": METHOD_LABELS.get(row.method, row.method),
        "qty": float(row.qty or 0),
        "status": row.status,
        "approved_by": row.approved_by,
        "approved_at": row.approved_at,
        "executed_at": row.executed_at,
        "remark": row.remark,
        "created_by": row.created_by,
    }


def serialize_capa(row: CapaRecord) -> dict:
    return {
        "id": row.id,
        "capa_no": row.capa_no,
        "source_type": row.source_type,
        "source_id": row.source_id,
        "ncr_id": row.ncr_id,
        "problem": row.problem,
        "product_id": row.product_id,
        "batch_no": row.batch_no,
        "supplier_id": row.supplier_id,
        "containment": row.containment,
        "root_cause": row.root_cause,
        "corrective": row.corrective,
        "preventive": row.preventive,
        "owner_dept": row.owner_dept,
        "owner": row.owner,
        "due_date": row.due_date,
        "completed_at": row.completed_at,
        "verification": row.verification,
        "status": row.status,
        "closed_by": row.closed_by,
        "closed_at": row.closed_at,
        "created_by": row.created_by,
        "created_at": row.created_at,
    }
