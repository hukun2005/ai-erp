"""企业初始化与数据迁移引擎：状态机、批次、预览、导入、恢复、回滚、核对与计划。"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...config import settings
from ...models import (
    Account,
    BillOfMaterials,
    BomItem,
    BomItemSubstitute,
    Customer,
    EnterpriseOnboarding,
    InboundOrder,
    MigrationArchiveRecord,
    MigrationBatch,
    MigrationBatchRow,
    OnboardingStatusLog,
    OpeningAccountBalance,
    OpeningBalance,
    OutboundOrder,
    Product,
    ProductionMaterial,
    ProductionOrder,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesOrder,
    SalesOrderItem,
    StockBalance,
    StockLog,
    StockReservation,
    StorageLocation,
    Supplier,
    User,
    Voucher,
    Warehouse,
)
from .. import gl as gl_service
from .. import stock as stock_service
from ..doc_import.security import DocumentRejected, detect_type, safe_filename, sha256_hex
from . import importers, mapping, parser, templates

ONBOARDING_STATUSES = ("NOT_STARTED", "IN_PROGRESS", "WAITING_REVIEW", "READY", "ACTIVE", "FAILED", "ROLLBACK_PENDING")
STAGE_DEFINITIONS = [
    {"key": "profile", "label": "企业基础设置", "required": True},
    {"key": "master_data", "label": "基础资料与 BOM", "required": False},
    {"key": "inventory_opening", "label": "库存期初", "required": False},
    {"key": "history", "label": "历史业务数据", "required": False},
    {"key": "finance_opening", "label": "财务期初", "required": False},
    {"key": "review_activate", "label": "核对与正式启用", "required": True},
]
SKIPPABLE_STEPS = {"master_data", "inventory_opening", "history", "finance_opening"}
IMPORT_STAGE = {
    "customer": "master_data", "supplier": "master_data", "product": "master_data", "material": "master_data",
    "warehouse": "master_data", "location": "master_data", "bom": "master_data",
    "opening_stock": "inventory_opening",
    "sales_order": "history", "sales_order_item": "history", "purchase_order": "history", "purchase_order_item": "history",
    "production_order": "history", "production_issue": "history",
    "opening_receivable": "finance_opening", "opening_payable": "finance_opening", "account_opening": "finance_opening",
    "opening_advance_receipt": "finance_opening", "opening_advance_payment": "finance_opening",
}


def _tenant(user: User) -> str:
    return (getattr(user, "tenant_id", None) or "default").strip() or "default"


def _json_load(text: str, default):
    if not text:
        return default
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return default


def _json_dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _onboarding_for(db: Session, tenant_id: str) -> EnterpriseOnboarding:
    row = db.scalar(select(EnterpriseOnboarding).where(EnterpriseOnboarding.tenant_id == tenant_id))
    if not row:
        row = EnterpriseOnboarding(tenant_id=tenant_id, status="NOT_STARTED")
        db.add(row)
        db.flush()
    return row


def _log_status(db: Session, tenant_id: str, from_status: str, to_status: str, operator: str, reason: str = "") -> None:
    db.add(OnboardingStatusLog(tenant_id=tenant_id, from_status=from_status, to_status=to_status, operator=operator, reason=reason))


def _set_status(db: Session, onboarding: EnterpriseOnboarding, to_status: str, operator: str, reason: str = "") -> None:
    if onboarding.status == to_status:
        return
    if to_status not in ONBOARDING_STATUSES:
        raise HTTPException(status_code=400, detail=f"未知初始化状态：{to_status}")
    previous = onboarding.status
    onboarding.status = to_status
    onboarding.updated_by = operator
    onboarding.updated_at = datetime.now()
    if to_status == "IN_PROGRESS" and not onboarding.started_at:
        onboarding.started_at = datetime.now()
        onboarding.started_by = operator
    _log_status(db, onboarding.tenant_id, previous, to_status, operator, reason)


def _safe_tenant(tenant_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", tenant_id or "default")[:40] or "default"


def _store_upload(tenant_id: str, batch_no: str, filename: str, file_type: str, content: bytes) -> str:
    folder = Path(settings.UPLOAD_DIR) / "onboarding" / _safe_tenant(tenant_id) / batch_no
    folder.mkdir(parents=True, exist_ok=True)
    safe = safe_filename(filename)
    suffix = Path(safe).suffix.lower() or f".{file_type}"
    target = folder / (uuid.uuid4().hex + suffix)
    resolved = target.resolve()
    if folder.resolve() not in resolved.parents:
        raise HTTPException(status_code=400, detail="文件名不合法")
    target.write_bytes(content)
    return target.relative_to(Path(settings.UPLOAD_DIR)).as_posix()


def absolute_upload_path(relative: str) -> Path:
    root = Path(settings.UPLOAD_DIR).resolve()
    target = (root / relative).resolve()
    if root not in target.parents and target != root:
        raise HTTPException(status_code=400, detail="文件路径不合法")
    return target


# ---------------- 初始化状态 ----------------
def start_onboarding(db: Session, user: User) -> EnterpriseOnboarding:
    tenant = _tenant(user)
    onboarding = _onboarding_for(db, tenant)
    if onboarding.status in ("IN_PROGRESS", "WAITING_REVIEW", "READY", "ACTIVE"):
        return onboarding
    _set_status(db, onboarding, "IN_PROGRESS", user.username, "开始企业初始化")
    db.commit()
    db.refresh(onboarding)
    return onboarding


def update_profile(db: Session, user: User, payload: dict) -> EnterpriseOnboarding:
    tenant = _tenant(user)
    onboarding = _onboarding_for(db, tenant)
    if onboarding.status == "ACTIVE":
        raise HTTPException(status_code=400, detail="企业已正式启用，修改企业基础信息请前往系统设置")
    allowed = ("company_name", "company_short_name", "credit_code", "address", "contact", "contact_phone", "currency", "timezone", "tax_rate", "fiscal_year_start")
    for key in allowed:
        if key in payload and payload[key] is not None:
            value = payload[key]
            if key == "tax_rate":
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    raise HTTPException(status_code=400, detail="税率必须为数字")
                if value < 0 or value > 100:
                    raise HTTPException(status_code=400, detail="税率必须在 0-100 之间")
            setattr(onboarding, key, str(value).strip() if key != "tax_rate" else value)
    onboarding.updated_by = user.username
    onboarding.updated_at = datetime.now()
    if onboarding.status == "NOT_STARTED":
        _set_status(db, onboarding, "IN_PROGRESS", user.username, "保存企业基础信息")
    db.commit()
    db.refresh(onboarding)
    return onboarding


def set_skipped_step(db: Session, user: User, step_key: str, skipped: bool) -> EnterpriseOnboarding:
    if step_key not in SKIPPABLE_STEPS:
        raise HTTPException(status_code=400, detail="该步骤为关键初始化前置条件，不允许跳过")
    tenant = _tenant(user)
    onboarding = _onboarding_for(db, tenant)
    if onboarding.status == "ACTIVE":
        raise HTTPException(status_code=400, detail="企业已正式启用，不能修改初始化步骤")
    skipped_list = set(_json_load(onboarding.skipped_steps_json, []))
    if skipped:
        skipped_list.add(step_key)
    else:
        skipped_list.discard(step_key)
    onboarding.skipped_steps_json = _json_dump(sorted(skipped_list))
    onboarding.updated_by = user.username
    onboarding.updated_at = datetime.now()
    if onboarding.status == "NOT_STARTED":
        _set_status(db, onboarding, "IN_PROGRESS", user.username, "更新初始化步骤")
    db.commit()
    db.refresh(onboarding)
    return onboarding


def transition_status(db: Session, user: User, to_status: str, reason: str = "") -> EnterpriseOnboarding:
    tenant = _tenant(user)
    onboarding = _onboarding_for(db, tenant)
    allowed = {
        "NOT_STARTED": {"IN_PROGRESS", "FAILED"},
        "IN_PROGRESS": {"WAITING_REVIEW", "READY", "FAILED", "ROLLBACK_PENDING"},
        "WAITING_REVIEW": {"READY", "IN_PROGRESS", "FAILED"},
        "READY": {"ACTIVE", "IN_PROGRESS", "FAILED"},
        "ACTIVE": set(),
        "FAILED": {"IN_PROGRESS", "ROLLBACK_PENDING"},
        "ROLLBACK_PENDING": {"IN_PROGRESS", "READY", "FAILED"},
    }
    if to_status not in allowed.get(onboarding.status, set()):
        raise HTTPException(status_code=400, detail=f"不允许从 {onboarding.status} 流转到 {to_status}")
    if to_status in ("WAITING_REVIEW", "READY", "ACTIVE"):
        summary = onboarding_status_payload(db, user)
        blockers = [item for item in summary["checklist"] if item["status"] == "error"]
        if blockers:
            raise HTTPException(status_code=400, detail="存在阻断项，无法流转：" + "；".join(f"{b['label']}：{b['message']}" for b in blockers[:4]))
    _set_status(db, onboarding, to_status, user.username, reason or "管理员状态流转")
    db.commit()
    db.refresh(onboarding)
    return onboarding


def submit_review(db: Session, user: User) -> EnterpriseOnboarding:
    return transition_status(db, user, "WAITING_REVIEW", "提交管理员审核")


def activate_onboarding(db: Session, user: User, reason: str = "") -> EnterpriseOnboarding:
    tenant = _tenant(user)
    onboarding = _onboarding_for(db, tenant)
    if onboarding.status == "ACTIVE":
        return onboarding
    summary = onboarding_status_payload(db, user)
    blockers = [item for item in summary["checklist"] if item["status"] == "error"]
    if blockers:
        raise HTTPException(status_code=400, detail="尚未满足正式启用条件：" + "；".join(f"{b['label']}：{b['message']}" for b in blockers[:4]))
    if onboarding.status not in ("WAITING_REVIEW", "READY", "IN_PROGRESS"):
        raise HTTPException(status_code=400, detail=f"当前状态 {onboarding.status} 不允许正式启用")
    onboarding.activated_by = user.username
    onboarding.activated_at = datetime.now()
    _set_status(db, onboarding, "ACTIVE", user.username, reason or "企业初始化核对通过并正式启用")
    db.commit()
    db.refresh(onboarding)
    return onboarding


def _counts(db: Session, tenant_id: str) -> dict:
    batch_rows = db.query(MigrationBatch).filter(MigrationBatch.tenant_id == tenant_id)
    return {
        "customers": db.query(Customer).count(),
        "suppliers": db.query(Supplier).count(),
        "products": db.query(Product).count(),
        "warehouses": db.query(Warehouse).count(),
        "locations": db.query(StorageLocation).count(),
        "boms": db.query(BillOfMaterials).count(),
        "stock_logs": db.query(StockLog).count(),
        "sales_orders": db.query(SalesOrder).count(),
        "purchase_orders": db.query(PurchaseOrder).count(),
        "production_orders": db.query(ProductionOrder).count(),
        "archive_records": db.query(MigrationArchiveRecord).filter(MigrationArchiveRecord.tenant_id == tenant_id).count(),
        "opening_balances": db.query(OpeningBalance).count(),
        "opening_accounts": db.query(OpeningAccountBalance).filter(OpeningAccountBalance.tenant_id == tenant_id).count(),
        "batches": batch_rows.count(),
        "batches_completed": batch_rows.filter(MigrationBatch.status == "COMPLETED").count(),
        "batches_partial": batch_rows.filter(MigrationBatch.status == "PARTIAL").count(),
        "batches_failed": batch_rows.filter(MigrationBatch.status == "FAILED").count(),
        "batches_duplicate": batch_rows.filter(MigrationBatch.status == "DUPLICATE").count(),
        "batches_rollback_pending": batch_rows.filter(MigrationBatch.status == "ROLLBACK_PENDING").count(),
    }


def onboarding_status_payload(db: Session, user: User) -> dict:
    tenant = _tenant(user)
    onboarding = _onboarding_for(db, tenant)
    counts = _counts(db, tenant)
    skipped = set(_json_load(onboarding.skipped_steps_json, []))
    batches = db.query(MigrationBatch).filter(MigrationBatch.tenant_id == tenant).order_by(MigrationBatch.created_at.desc()).all()

    # 阶段完成度统计（真实查询结果，非前端模拟）
    stage_batches: Dict[str, List[MigrationBatch]] = {}
    for batch in batches:
        stage = IMPORT_STAGE.get(batch.import_type, "")
        if stage:
            stage_batches.setdefault(stage, []).append(batch)
    master_types = ("customer", "supplier", "product", "material", "warehouse", "location", "bom")
    master_batches = [b for b in batches if b.import_type in master_types and b.status in ("COMPLETED", "PARTIAL")]
    inventory_batches = [b for b in batches if b.import_type == "opening_stock" and b.status in ("COMPLETED", "PARTIAL")]
    history_batches = [b for b in batches if IMPORT_STAGE.get(b.import_type) == "history" and b.status in ("COMPLETED", "PARTIAL")]
    finance_batches = [b for b in batches if IMPORT_STAGE.get(b.import_type) == "finance_opening" and b.status in ("COMPLETED", "PARTIAL")]
    draft_accounts = db.query(OpeningAccountBalance).filter(OpeningAccountBalance.tenant_id == tenant, OpeningAccountBalance.status == "draft").all()
    confirmed_accounts = db.query(OpeningAccountBalance).filter(OpeningAccountBalance.tenant_id == tenant, OpeningAccountBalance.status == "confirmed").all()
    account_debit = sum(float(row.debit or 0) for row in draft_accounts)
    account_credit = sum(float(row.credit or 0) for row in draft_accounts)
    account_balanced = abs(round(account_debit - account_credit, 2)) <= 0.005
    failed_batches = [b for b in batches if b.status in ("FAILED", "ROLLBACK_PENDING")]
    partial_batches = [b for b in batches if b.status == "PARTIAL"]
    duplicate_batches = [b for b in batches if b.status == "DUPLICATE"]
    profile_done = bool(onboarding.company_name.strip())
    has_master = counts["customers"] + counts["suppliers"] + counts["products"] + counts["warehouses"] > 0
    has_stock_opening = counts["stock_logs"] > 0
    has_history = counts["archive_records"] > 0 or counts["sales_orders"] + counts["purchase_orders"] + counts["production_orders"] > 0
    has_finance = counts["opening_balances"] > 0 or counts["opening_accounts"] > 0

    checklist: List[dict] = []

    def add_item(key: str, label: str, status: str, message: str, stage: str, required: bool = False, action: str = ""):
        checklist.append({"key": key, "label": label, "status": status, "message": message, "stage": stage, "required": required, "action": action})

    if profile_done:
        add_item("profile", "企业基础信息", "done", f"企业名称：{onboarding.company_name}", "profile", True)
    elif "profile" in skipped:
        add_item("profile", "企业基础信息", "error", "企业基础信息不可跳过，请填写企业名称", "profile", True, "profile")
    else:
        add_item("profile", "企业基础信息", "pending", "尚未填写企业名称", "profile", True, "profile")

    if has_master or "master_data" in skipped:
        status = "skipped" if ("master_data" in skipped and not has_master) else "done"
        add_item("master_data", "基础资料（客户/供应商/商品/仓库）", status, f"客户 {counts['customers']} / 供应商 {counts['suppliers']} / 商品 {counts['products']} / 仓库 {counts['warehouses']}", "master_data", False, "master_data")
    else:
        add_item("master_data", "基础资料（客户/供应商/商品/仓库）", "pending", "尚未导入基础资料，可先下载模板导入", "master_data", False, "master_data")

    if counts["boms"] > 0:
        add_item("bom", "BOM 清单", "done", f"已导入 {counts['boms']} 个 BOM（草稿需审核后生效）", "master_data", False, "master_data")
    elif "master_data" in skipped:
        add_item("bom", "BOM 清单", "skipped", "已跳过基础资料阶段", "master_data", False)
    else:
        add_item("bom", "BOM 清单", "warning", "尚未导入 BOM；有生产业务时需先导入并审核", "master_data", False, "master_data")

    if counts["warehouses"] > 0:
        add_item("warehouse", "仓库与库位", "done", f"仓库 {counts['warehouses']} 个，库位 {counts['locations']} 个", "master_data", True)
    else:
        add_item("warehouse", "仓库与库位", "error", "尚未初始化仓库，无法进行正式库存过账，请先导入仓库资料", "master_data", True, "master_data")

    if has_stock_opening:
        add_item("opening_stock", "库存期初", "done", f"库存流水 {counts['stock_logs']} 条，期初库存已通过库存服务入账", "inventory_opening", False, "inventory_opening")
    elif "inventory_opening" in skipped:
        add_item("opening_stock", "库存期初", "skipped", "已跳过库存期初", "inventory_opening", False)
    else:
        add_item("opening_stock", "库存期初", "pending", "尚未导入库存期初", "inventory_opening", False, "inventory_opening")

    if has_history or "history" in skipped:
        status = "skipped" if ("history" in skipped and not has_history) else "done"
        add_item("history", "历史业务数据", status, f"历史档案 {counts['archive_records']} 条，销售/采购/生产单 {counts['sales_orders'] + counts['purchase_orders'] + counts['production_orders']} 张", "history", False, "history")
    else:
        add_item("history", "历史业务数据", "pending", "尚未导入历史销售/采购/生产数据", "history", False, "history")

    if draft_accounts:
        if account_balanced:
            add_item("finance_opening", "财务期初", "warning", f"存在 {len(draft_accounts)} 条待财务确认的科目期初（借贷平衡 {account_debit:.2f}），请财务确认后生成期初凭证", "finance_opening", False, "finance_opening")
        else:
            add_item("finance_opening", "财务期初", "error", f"科目期初借贷不平衡：借方 {account_debit:.2f}，贷方 {account_credit:.2f}，请调整后再确认", "finance_opening", False, "finance_opening")
    elif confirmed_accounts or counts["opening_balances"] > 0 or finance_batches:
        add_item("finance_opening", "财务期初", "done", f"已确认科目期初 {len(confirmed_accounts)} 条，应收应付期初 {counts['opening_balances']} 条", "finance_opening", False, "finance_opening")
    elif "finance_opening" in skipped:
        add_item("finance_opening", "财务期初", "skipped", "已跳过财务期初", "finance_opening", False)
    else:
        add_item("finance_opening", "财务期初", "pending", "尚未导入财务期初", "finance_opening", False, "finance_opening")

    if failed_batches:
        add_item("failed_batches", "失败/待处理批次", "error", f"存在 {len(failed_batches)} 个失败或待回滚批次，请处理后再启用", "review_activate", True, "batches")
    else:
        add_item("failed_batches", "失败/待处理批次", "done", "无失败或待回滚批次", "review_activate", True, "batches")

    if partial_batches:
        add_item("partial_batches", "部分成功批次", "warning", f"存在 {len(partial_batches)} 个部分成功批次，请查看失败行并重试或回滚", "review_activate", False, "batches")
    if duplicate_batches:
        add_item("duplicates", "重复文件识别", "warning", f"已识别 {len(duplicate_batches)} 个重复文件批次（未重复导入）", "review_activate", False, "batches")

    errors = [item for item in checklist if item["status"] == "error"]
    warnings = [item for item in checklist if item["status"] == "warning"]
    pending = [item for item in checklist if item["status"] == "pending"]
    can_activate = not errors and onboarding.status != "ACTIVE"
    # 进度：已处理清单项 / 全部（skipped 视作完成）
    done_count = len([item for item in checklist if item["status"] in ("done", "skipped")])
    progress = round(done_count / max(len(checklist), 1) * 100)

    # 真实数据质量评分：按可解释扣分项计算
    deductions = []
    if failed_batches:
        deductions.append({"reason": f"失败/待回滚批次 {len(failed_batches)} 个", "points": len(failed_batches) * 15})
    if partial_batches:
        deductions.append({"reason": f"部分成功批次 {len(partial_batches)} 个", "points": len(partial_batches) * 5})
    if duplicate_batches:
        deductions.append({"reason": f"重复文件批次 {len(duplicate_batches)} 个", "points": len(duplicate_batches) * 2})
    if draft_accounts and not account_balanced:
        deductions.append({"reason": "科目期初借贷不平衡", "points": 20})
    if draft_accounts and account_balanced:
        deductions.append({"reason": "科目期初待财务确认", "points": 5})
    low_conf = 0
    for batch in batches:
        details = _json_load(batch.mapping_json, {}).get("details", []) if isinstance(_json_load(batch.mapping_json, {}), dict) else []
        low_conf += len([d for d in details if float(d.get("confidence", 1)) < 0.85])
    if low_conf:
        deductions.append({"reason": f"低置信度字段映射 {low_conf} 项待人工确认", "points": min(low_conf * 2, 20)})
    score = max(0, min(100, 100 - sum(item["points"] for item in deductions)))
    quality = {"score": score, "deductions": deductions, "basis": "按失败批次、部分批次、重复批次、财务平衡/确认状态与低置信度映射实时计算"}

    stages = []
    stage_status_map = {
        "profile": "done" if profile_done else "pending",
        "master_data": "skipped" if ("master_data" in skipped and not has_master) else ("done" if has_master else "pending"),
        "inventory_opening": "skipped" if ("inventory_opening" in skipped and not has_stock_opening) else ("done" if has_stock_opening else "pending"),
        "history": "skipped" if ("history" in skipped and not has_history) else ("done" if has_history else "pending"),
        "finance_opening": "skipped" if ("finance_opening" in skipped and not has_finance) else ("done" if (confirmed_accounts or counts["opening_balances"] > 0) else ("warning" if draft_accounts else "pending")),
        "review_activate": "done" if onboarding.status == "ACTIVE" else ("ready" if can_activate else "blocked"),
    }
    for stage in STAGE_DEFINITIONS:
        stages.append({**stage, "status": stage_status_map.get(stage["key"], "pending")})

    next_actions = []
    if not profile_done:
        next_actions.append({"label": "填写企业基础信息", "step": "profile"})
    if counts["warehouses"] == 0:
        next_actions.append({"label": "下载并导入仓库/库位模板", "step": "master_data"})
    if failed_batches:
        next_actions.append({"label": "处理失败或待回滚批次", "step": "batches"})
    if draft_accounts:
        next_actions.append({"label": "财务确认期初余额", "step": "finance_opening"})
    if not next_actions and onboarding.status != "ACTIVE":
        next_actions.append({"label": "核对初始化清单并正式启用", "step": "review_activate"})

    latest_batches = [serialize_batch(b, include_rows=False) for b in batches[:20]]
    onboarding_data = serialize_onboarding(onboarding)
    onboarding_data["progress"] = progress
    onboarding_data["can_activate"] = can_activate
    onboarding_data["is_fresh"] = (
        onboarding.status in ("NOT_STARTED", "IN_PROGRESS")
        and counts["customers"] == 0 and counts["suppliers"] == 0 and counts["products"] == 0
        and counts["sales_orders"] == 0 and counts["purchase_orders"] == 0 and counts["production_orders"] == 0
    )
    return {
        "onboarding": onboarding_data,
        "status": onboarding.status,
        "progress": progress,
        "counts": counts,
        "stages": stages,
        "checklist": checklist,
        "errors": errors,
        "warnings": warnings,
        "pending": pending,
        "next_actions": next_actions,
        "quality": quality,
        "skipped_steps": sorted(skipped),
        "batches": latest_batches,
        "tenant_id": tenant,
        "tenant_note": "当前为单企业部署模式：业务主数据未按 tenant_id 分表；初始化/迁移批次/文件/状态按 tenant_id 隔离。多租户全业务隔离需独立架构改造，详见审计报告。",
        "status_logs": serialize_logs(db, tenant),
    }


def build_onboarding_report(db: Session, user: User) -> dict:
    """生成企业初始化与数据迁移报告（基于真实数据库与批次记录）。"""
    payload = onboarding_status_payload(db, user)
    tenant = payload["tenant_id"]
    batches = db.query(MigrationBatch).filter(MigrationBatch.tenant_id == tenant).order_by(MigrationBatch.created_at.asc()).all()
    batch_items = []
    for batch in batches:
        summary = _batch_summary(batch)
        batch_items.append({
            "batch_no": batch.batch_no,
            "filename": batch.filename,
            "import_type": batch.import_type,
            "data_mode": batch.data_mode,
            "status": batch.status,
            "total_rows": batch.total_rows,
            "success_count": batch.success_count,
            "failed_count": batch.failed_count,
            "skipped_count": batch.skipped_count,
            "operator": batch.operator,
            "created_at": batch.created_at,
            "finished_at": batch.finished_at,
            "error_message": batch.error_message,
            "warnings": summary.get("warnings", []) if isinstance(summary, dict) else [],
            "duplicate_of": batch.duplicate_of,
            "rolled_back_by": batch.rolled_back_by,
            "rollback_reason": batch.rollback_reason,
        })
    return {
        "report_title": "AI-ERP 企业初始化与数据迁移报告",
        "generated_at": datetime.now().isoformat(),
        "generated_by": user.username,
        "tenant_id": tenant,
        "tenant_note": payload["tenant_note"],
        "company": {
            "company_name": payload["onboarding"]["company_name"],
            "company_short_name": payload["onboarding"]["company_short_name"],
            "credit_code": payload["onboarding"]["credit_code"],
            "contact": payload["onboarding"]["contact"],
            "contact_phone": payload["onboarding"]["contact_phone"],
        },
        "status": payload["status"],
        "progress": payload["progress"],
        "quality": payload["quality"],
        "counts": payload["counts"],
        "checklist": payload["checklist"],
        "errors": payload["errors"],
        "warnings": payload["warnings"],
        "pending": payload["pending"],
        "skipped_steps": payload["skipped_steps"],
        "stages": payload["stages"],
        "batches": batch_items,
        "status_logs": payload["status_logs"],
        "next_actions": payload["next_actions"],
        "activated_by": payload["onboarding"].get("activated_by"),
        "activated_at": payload["onboarding"].get("activated_at"),
    }


def serialize_onboarding(row: EnterpriseOnboarding) -> dict:
    return {
        "id": row.id,
        "tenant_id": row.tenant_id,
        "status": row.status,
        "company_name": row.company_name,
        "company_short_name": row.company_short_name,
        "credit_code": row.credit_code,
        "address": row.address,
        "contact": row.contact,
        "contact_phone": row.contact_phone,
        "currency": row.currency,
        "timezone": row.timezone,
        "tax_rate": row.tax_rate,
        "fiscal_year_start": row.fiscal_year_start,
        "skipped_steps": _json_load(row.skipped_steps_json, []),
        "last_reason": row.last_reason,
        "started_by": row.started_by,
        "started_at": row.started_at,
        "activated_by": row.activated_by,
        "activated_at": row.activated_at,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at,
    }


def serialize_logs(db: Session, tenant_id: str) -> List[dict]:
    rows = db.query(OnboardingStatusLog).filter(OnboardingStatusLog.tenant_id == tenant_id).order_by(OnboardingStatusLog.created_at.desc()).limit(50).all()
    return [
        {"id": r.id, "from_status": r.from_status, "to_status": r.to_status, "operator": r.operator, "reason": r.reason, "created_at": r.created_at}
        for r in rows
    ]


# ---------------- 批次上传 / 识别 / 预览 ----------------
def _next_batch_no() -> str:
    return "MB" + datetime.now().strftime("%Y%m%d%H%M%S") + uuid.uuid4().hex[:4].upper()


def _batch_summary(batch: MigrationBatch) -> dict:
    return _json_load(batch.summary_json, {})


def _batch_options(batch: MigrationBatch) -> dict:
    return _json_load(batch.options_json, {})


def _batch_mapping(batch: MigrationBatch) -> dict:
    return _json_load(batch.mapping_json, {})


def serialize_batch(batch: MigrationBatch, include_rows: bool = False, db: Optional[Session] = None) -> dict:
    summary = _batch_summary(batch)
    data = {
        "id": batch.id,
        "tenant_id": batch.tenant_id,
        "batch_no": batch.batch_no,
        "group_no": batch.group_no,
        "operator": batch.operator,
        "filename": batch.filename,
        "file_sha256": batch.file_sha256,
        "file_size": batch.file_size,
        "file_type": batch.file_type,
        "import_type": batch.import_type,
        "import_label": templates.TEMPLATES.get(batch.import_type, {}).get("label", ""),
        "data_mode": batch.data_mode,
        "status": batch.status,
        "total_rows": batch.total_rows,
        "processed_rows": batch.processed_rows,
        "success_count": batch.success_count,
        "failed_count": batch.failed_count,
        "skipped_count": batch.skipped_count,
        "sheet_name": batch.sheet_name,
        "headers": _json_load(batch.headers_json, []),
        "mapping": _batch_mapping(batch),
        "options": _batch_options(batch),
        "summary": summary,
        "error_message": batch.error_message,
        "duplicate_of": batch.duplicate_of,
        "created_at": batch.created_at,
        "started_at": batch.started_at,
        "finished_at": batch.finished_at,
        "rolled_back_by": batch.rolled_back_by,
        "rolled_back_at": batch.rolled_back_at,
        "rollback_reason": batch.rollback_reason,
    }
    if include_rows:
        rows = db_rows_for_batch(batch, db)
        data["rows"] = [
            {
                "row_no": row.row_no,
                "status": row.status,
                "message": row.message,
                "entity_type": row.entity_type,
                "entity_id": row.entity_id,
                "data": _json_load(row.data_json, {}),
            }
            for row in rows
        ]
    return data


def db_rows_for_batch(batch: MigrationBatch, db: Optional[Session] = None) -> List[MigrationBatchRow]:
    if db is not None:
        return db.query(MigrationBatchRow).filter(MigrationBatchRow.batch_id == batch.id).order_by(MigrationBatchRow.row_no).all()
    from ...database import SessionLocal

    own = SessionLocal()
    try:
        return own.query(MigrationBatchRow).filter(MigrationBatchRow.batch_id == batch.id).order_by(MigrationBatchRow.row_no).all()
    finally:
        own.close()


def get_batch(db: Session, tenant_id: str, batch_id: int) -> MigrationBatch:
    batch = db.scalar(select(MigrationBatch).where(MigrationBatch.id == batch_id, MigrationBatch.tenant_id == tenant_id))
    if not batch:
        raise HTTPException(status_code=404, detail="迁移批次不存在或无权访问")
    return batch


def _map_rows(batch: MigrationBatch, rows: List[Tuple[int, dict]]) -> Tuple[List[Tuple[int, dict]], List[Tuple[int, str]]]:
    mapping_dict = _batch_mapping(batch).get("mapping", {}) if isinstance(_batch_mapping(batch), dict) else {}
    mapped: List[Tuple[int, dict]] = []
    errors: List[Tuple[int, str]] = []
    for row_no, raw in rows:
        values = {}
        for target, source in mapping_dict.items():
            values[target] = raw.get(source, "") if source else ""
        mapped.append((row_no, values))
    return mapped, errors


def _missing_required(batch: MigrationBatch) -> List[str]:
    mapping_dict = _batch_mapping(batch).get("mapping", {}) if isinstance(_batch_mapping(batch), dict) else {}
    return [key for key in templates.required_fields(batch.import_type) if not mapping_dict.get(key)]


def _preview_validation(db: Session, batch: MigrationBatch, user: User, path: Path, limit: int = 50) -> dict:
    """对前 N 行做真实业务校验（保存点内执行后回滚，不落库）。"""
    rows = []
    for index, item in enumerate(parser.iter_data_rows(path, batch.file_type, batch.sheet_name or None)):
        if index >= limit:
            break
        rows.append(item)
    if not rows:
        return {"rows": [], "summary": {"previewed": 0}}
    if not batch.import_type:
        return {"rows": [], "summary": {"previewed": len(rows), "note": "尚未识别导入类型"}}
    missing = _missing_required(batch)
    if missing:
        labels = templates.field_map(batch.import_type)
        return {"rows": [{"row_no": r[0], "status": "failed", "message": "缺少必填字段映射：" + "、".join(labels[k]["label"] for k in missing), "data": {}} for r in rows[:20]], "summary": {"previewed": len(rows), "missing_required": missing}}
    mapped, _ = _map_rows(batch, rows)
    if batch.import_type in ("account_opening",) and not db.query(Account).count():
        gl_service.seed_accounts(db)
    ctx = importers.ImportContext(db=db, batch=batch, user=user, tenant_id=batch.tenant_id, options=_batch_options(batch))
    nested = db.begin_nested()
    try:
        results = importers.run_import(ctx, batch.import_type, mapped)
        nested.rollback()
    except Exception as exc:  # noqa: BLE001
        nested.rollback()
        results = [{"row_no": row_no, "status": "failed", "message": str(exc), "entity_type": "", "entity_id": None, "data": {}} for row_no, _ in mapped]
    preview_rows = [
        {"row_no": r["row_no"], "status": r["status"], "message": r["message"], "data": r.get("data") or {}}
        for r in results[:20]
    ]
    summary = {
        "previewed": len(results),
        "preview_success": len([r for r in results if r["status"] == "success"]),
        "preview_skipped": len([r for r in results if r["status"] == "skipped"]),
        "preview_failed": len([r for r in results if r["status"] == "failed"]),
    }
    return {"rows": preview_rows, "summary": summary}


def analyze_batch(db: Session, batch: MigrationBatch, user: User, import_type: Optional[str] = None, data_mode: Optional[str] = None, mapping_override: Optional[dict] = None, sheet_name: Optional[str] = None) -> dict:
    if batch.status == "DUPLICATE" and not import_type:
        return serialize_batch(batch)
    path = absolute_upload_path(batch.stored_path)
    if data_mode:
        batch.data_mode = data_mode
    if import_type:
        if not templates.get_template(import_type):
            raise HTTPException(status_code=400, detail=f"未知导入类型：{import_type}")
        batch.import_type = import_type
    try:
        info = parser.inspect_file(path, batch.file_type, sheet_name or batch.sheet_name or None, preview_limit=20)
    except (parser.MigrationParseError, DocumentRejected) as exc:
        batch.status = "FAILED"
        batch.error_message = str(exc)
        db.commit()
        return serialize_batch(batch, include_rows=True, db=db)
    batch.sheet_name = info["sheet_name"]
    batch.headers_json = _json_dump(info["headers"])
    warnings: List[str] = []
    inferred = None
    if not batch.import_type:
        inferred = mapping.infer_import_type(info["headers"], batch.filename, batch.sheet_name)
        batch.import_type = inferred["import_type"]
        if not batch.import_type:
            batch.status = "UPLOADED"
            warnings.append("未能自动识别业务实体，请人工选择导入类型")
    if not batch.import_type:
        summary = {"warnings": warnings, "inferred": inferred, "preview": info["preview"]}
        batch.summary_json = _json_dump(summary)
        batch.status = "UPLOADED"
        db.commit()
        return serialize_batch(batch, include_rows=True, db=db)
    meta = templates.get_template(batch.import_type)
    allowed_modes = ("archive", "connect") if meta["modes"] == ["both"] else tuple(meta["modes"])
    if batch.data_mode not in allowed_modes:
        if len(allowed_modes) == 1:
            batch.data_mode = allowed_modes[0]
        else:
            raise HTTPException(status_code=400, detail=f"模板「{meta['label']}」不支持数据模式 {batch.data_mode}")
    if mapping_override is not None:
        field_map = templates.field_map(batch.import_type)
        headers = set(info["headers"])
        clean = {}
        for target, source in mapping_override.items():
            if target not in field_map:
                raise HTTPException(status_code=400, detail=f"映射目标字段不在模板白名单：{target}")
            if source and source not in headers:
                raise HTTPException(status_code=400, detail=f"映射源列不存在：{source}")
            if source:
                clean[target] = source
        details = []
        for target, source in clean.items():
            field = field_map[target]
            score = 1.0 if any(mapping.normalize_header(source) == mapping.normalize_header(x) for x in [target, field["label"]] + field.get("aliases", [])) else 0.8
            details.append({"target": target, "target_label": field["label"], "source": source, "confidence": score, "source_kind": "manual", "needs_review": score < 0.85})
        map_result = {"mapping": clean, "details": details, "unmapped_headers": [h for h in info["headers"] if h not in clean.values()], "warnings": [], "missing_required": [k for k in templates.required_fields(batch.import_type) if k not in clean]}
    else:
        map_result = mapping.auto_map(batch.import_type, info["headers"])
    warnings.extend(map_result["warnings"])
    if inferred and inferred.get("import_type"):
        warnings.append(f"AI 自动识别为「{meta['label']}」（置信度 {inferred['confidence']}），请人工确认字段映射")
    batch.mapping_json = _json_dump(map_result)
    try:
        total_rows = sum(1 for _ in parser.iter_data_rows(path, batch.file_type, batch.sheet_name or None))
    except Exception:  # noqa: BLE001
        total_rows = len(info["preview"])
    batch.total_rows = total_rows
    batch.error_message = ""
    validation = _preview_validation(db, batch, user, path, limit=50)
    summary = {
        "warnings": warnings,
        "inferred": inferred,
        "preview": info["preview"],
        "preview_validation": validation["rows"],
        "preview_summary": validation["summary"],
        "sheets": info["sheets"],
        "header_row_no": info["header_row_no"],
        "auto_mapping": map_result,
        "dependencies": meta["dependencies"],
        "modes": meta["modes"],
    }
    batch.summary_json = _json_dump(summary)
    batch.status = "PREVIEWED"
    db.commit()
    db.refresh(batch)
    return serialize_batch(batch, include_rows=False)


def _quick_infer_type(filename: str, content: bytes, file_type: str, sheet_name: str = "") -> str:
    """落盘前快速解析表头推断导入类型，仅用于重复识别与权限预检。"""
    import os
    import tempfile
    suffix = "." + file_type
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(content)
            tmp_path = tmp.name
        info = parser.inspect_file(Path(tmp_path), file_type, sheet_name or None, preview_limit=1)
        inferred = mapping.infer_import_type(info.get("headers") or [], filename, info.get("sheet_name") or sheet_name)
        return inferred.get("import_type") or ""
    except Exception:  # noqa: BLE001 解析失败留给 analyze_batch 给出明确错误
        return ""
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def create_batch_from_upload(
    db: Session,
    user: User,
    filename: str,
    content: bytes,
    *,
    import_type: str = "",
    data_mode: str = "archive",
    sheet_name: str = "",
    group_no: str = "",
    request_key: str = "",
    allow_duplicate: bool = False,
) -> Tuple[MigrationBatch, bool]:
    """上传并落盘；返回 (batch, is_duplicate)。文件安全复用 doc_import.security。"""
    tenant = _tenant(user)
    try:
        file_type = detect_type(filename, content)
    except DocumentRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if file_type not in ("xlsx", "csv"):
        raise HTTPException(status_code=400, detail="企业数据迁移仅支持 .xlsx 与 .csv 文件，旧版 .xls/.doc 请另存为 .xlsx")
    sha = sha256_hex(content)
    safe_name = safe_filename(filename)
    if request_key:
        existing = db.scalar(select(MigrationBatch).where(MigrationBatch.tenant_id == tenant, MigrationBatch.request_key == request_key))
        if existing:
            return existing, existing.status == "DUPLICATE"
    if import_type and not templates.get_template(import_type):
        raise HTTPException(status_code=400, detail=f"未知导入类型：{import_type}")
    if data_mode not in ("archive", "connect"):
        raise HTTPException(status_code=400, detail="数据模式仅支持 archive（历史档案）或 connect（业务衔接）")
    # 未显式指定类型时，先基于表头推断业务实体，确保相同文件能按类型+模式识别重复
    if not import_type:
        inferred_type = _quick_infer_type(filename, content, file_type, sheet_name)
        if inferred_type:
            import_type = inferred_type
    duplicate_of = None
    prior = db.scalar(
        select(MigrationBatch)
        .where(
            MigrationBatch.tenant_id == tenant,
            MigrationBatch.file_sha256 == sha,
            MigrationBatch.status.notin_(("CANCELLED", "DUPLICATE", "ROLLED_BACK")),
        )
        .order_by(MigrationBatch.id.desc())
    )
    is_duplicate = bool(prior and prior.import_type == import_type and prior.data_mode == data_mode and not allow_duplicate and import_type)
    if prior:
        duplicate_of = prior.id
    batch_no = _next_batch_no()
    stored_path = ""
    if not is_duplicate:
        stored_path = _store_upload(tenant, batch_no, filename, file_type, content)
    batch = MigrationBatch(
        tenant_id=tenant,
        batch_no=batch_no,
        group_no=group_no or "",
        operator=user.username,
        role=getattr(user, "role", "") or "",
        filename=safe_name,
        stored_path=stored_path,
        file_sha256=sha,
        file_size=len(content),
        file_type=file_type,
        import_type=import_type,
        data_mode=data_mode,
        status="DUPLICATE" if is_duplicate else "UPLOADED",
        sheet_name=sheet_name,
        request_key=request_key or "",
        duplicate_of=duplicate_of,
    )
    if is_duplicate:
        batch.summary_json = _json_dump({"warnings": [f"相同文件已于批次 {prior.batch_no} 上传且导入类型/模式一致，已识别为重复文件，禁止重复导入；如确需再次导入请选择强制导入或修改映射"]})
        batch.dedup_lock_key = f"{tenant}:{sha}:{import_type}:{data_mode}"
    db.add(batch)
    try:
        db.commit()
    except Exception:  # noqa: BLE001 并发重复上传同一请求/文件时回退查询已有批次
        db.rollback()
        if request_key:
            existing = db.scalar(select(MigrationBatch).where(MigrationBatch.tenant_id == tenant, MigrationBatch.request_key == request_key))
            if existing:
                return existing, existing.status == "DUPLICATE"
        if duplicate_of:
            existing = db.get(MigrationBatch, duplicate_of)
            if existing:
                return existing, True
        raise
    db.refresh(batch)
    if is_duplicate:
        return batch, True
    batch = analyze_batch(db, batch, user, import_type=import_type or None, data_mode=data_mode, sheet_name=sheet_name or None)
    return db.get(MigrationBatch, batch["id"]), False


def upload_batch_and_analyze(db: Session, user: User, filename: str, content: bytes, **kwargs) -> dict:
    batch, is_duplicate = create_batch_from_upload(db, user, filename, content, **kwargs)
    data = serialize_batch(batch, include_rows=False)
    data["is_duplicate"] = is_duplicate
    return data


def update_batch_mapping(db: Session, user: User, batch_id: int, payload: dict) -> dict:
    tenant = _tenant(user)
    batch = get_batch(db, tenant, batch_id)
    if batch.status in ("COMPLETED", "IMPORTING", "ROLLED_BACK", "CANCELLED"):
        raise HTTPException(status_code=400, detail=f"批次状态 {batch.status} 不允许修改映射")
    if batch.status == "DUPLICATE":
        raise HTTPException(status_code=400, detail="重复文件批次禁止修改映射，请使用原批次")
    mapping_override = payload.get("mapping") if isinstance(payload, dict) else None
    result = analyze_batch(
        db,
        batch,
        user,
        import_type=payload.get("import_type") or None,
        data_mode=payload.get("data_mode") or None,
        mapping_override=mapping_override if isinstance(mapping_override, dict) else None,
        sheet_name=payload.get("sheet_name") or None,
    )
    # 保存为租户映射方案（同类型同名版本递增）
    profile_name = (payload.get("profile_name") or "").strip()
    if profile_name and batch.import_type:
        from ...models import MigrationMappingProfile

        existing = db.scalar(select(MigrationMappingProfile).where(MigrationMappingProfile.tenant_id == tenant, MigrationMappingProfile.import_type == batch.import_type, MigrationMappingProfile.name == profile_name))
        mapping_value = _batch_mapping(batch).get("mapping", {})
        if existing:
            existing.mapping_json = _json_dump(mapping_value)
            existing.version = int(existing.version or 1) + 1
            existing.updated_at = datetime.now()
        else:
            db.add(MigrationMappingProfile(tenant_id=tenant, import_type=batch.import_type, name=profile_name, version=1, mapping_json=_json_dump(mapping_value), created_by=user.username))
        db.commit()
    return result


def preview_batch_detail(db: Session, user: User, batch_id: int, limit: int = 50) -> dict:
    batch = get_batch(db, _tenant(user), batch_id)
    data = serialize_batch(batch)
    path = absolute_upload_path(batch.stored_path) if batch.stored_path else None
    if path and path.exists() and batch.import_type:
        validation = _preview_validation(db, batch, user, path, limit=limit)
        data["preview_rows"] = validation["rows"]
        data["preview_summary"] = validation["summary"]
    else:
        data["preview_rows"] = []
        data["preview_summary"] = {}
    return data


# ---------------- 导入执行 ----------------
def _result_row(batch: MigrationBatch, result: dict) -> MigrationBatchRow:
    return MigrationBatchRow(
        tenant_id=batch.tenant_id,
        batch_id=batch.id,
        row_no=result["row_no"],
        status=result["status"],
        message=result.get("message", ""),
        entity_type=result.get("entity_type", ""),
        entity_id=result.get("entity_id"),
        data_json=_json_dump(result.get("data") or {}),
    )


def _process_rows(db: Session, batch: MigrationBatch, user: User, stop_after_rows: Optional[int] = None) -> MigrationBatch:
    if batch.status in ("COMPLETED", "ROLLED_BACK", "CANCELLED", "DUPLICATE"):
        return batch
    if batch.status == "UPLOADED" or not batch.import_type:
        raise HTTPException(status_code=400, detail="请先完成文件识别与字段映射预览")
    missing = _missing_required(batch)
    if missing:
        labels = templates.field_map(batch.import_type)
        raise HTTPException(status_code=400, detail="缺少必填字段映射：" + "、".join(labels[k]["label"] for k in missing))
    path = absolute_upload_path(batch.stored_path)
    if not path.exists():
        raise HTTPException(status_code=400, detail="原始迁移文件不存在或已被清理")
    if batch.import_type == "account_opening" and not db.query(Account).count():
        gl_service.seed_accounts(db)
    existing_rows = {row.row_no: row for row in db.query(MigrationBatchRow).filter(MigrationBatchRow.batch_id == batch.id).all()}
    rows = list(parser.iter_data_rows(path, batch.file_type, batch.sheet_name or None))
    mapped, _ = _map_rows(batch, rows)
    batch.status = "IMPORTING"
    if not batch.started_at:
        batch.started_at = datetime.now()
    batch.total_rows = len(rows)
    batch.error_message = ""
    db.commit()

    ctx = importers.ImportContext(db=db, batch=batch, user=user, tenant_id=batch.tenant_id, options=_batch_options(batch))
    is_grouped = batch.import_type in importers.GROUP_IMPORTERS
    processed_now = 0
    interrupted = False

    def persist(results: List[dict], commit: bool = True):
        nonlocal processed_now
        for result in results:
            row_no = result["row_no"]
            was_failed = False
            if row_no in existing_rows:
                row = existing_rows[row_no]
                if row.status in ("success", "skipped"):
                    continue
                was_failed = row.status == "failed"
                row.status = result["status"]
                row.message = result.get("message", "")
                row.entity_type = result.get("entity_type", "")
                row.entity_id = result.get("entity_id")
                row.data_json = _json_dump(result.get("data") or {})
            else:
                row = _result_row(batch, result)
                db.add(row)
                existing_rows[row_no] = row
            if was_failed:
                batch.failed_count = max(batch.failed_count - 1, 0)
            else:
                batch.processed_rows += 1
            if result["status"] == "success":
                batch.success_count += 1
            elif result["status"] == "skipped":
                batch.skipped_count += 1
            else:
                batch.failed_count += 1
            processed_now += 1
        if commit:
            db.commit()

    try:
        if is_grouped:
            # 分组导入必须整组校验；中断演练时按组前 N 行处理，剩余行保持未处理
            if stop_after_rows is not None and stop_after_rows < len(mapped):
                # 仅支持按整组截断：找到不超过 stop_after_rows 的完整组边界
                group_keys = []
                for row_no, values in mapped:
                    if batch.import_type in ("sales_order", "purchase_order", "production_order"):
                        key = str(values.get("order_no") or "")
                    elif batch.import_type == "bom":
                        key = str(values.get("bom_no") or f"{values.get('parent_sku')}::{values.get('version') or 'V1'}")
                    else:
                        key = str(row_no)
                    group_keys.append(key)
                cutoff = 0
                seen_groups = set()
                last_complete = 0
                for idx, key in enumerate(group_keys):
                    if key not in seen_groups:
                        seen_groups.add(key)
                    # 简化：分组类型演练仅按前 N 行且要求整组完整，否则退回全部处理
                    cutoff = idx + 1
                # 为避免拆散分组，分组导入暂不支持中途截断，按全部执行
                pass
            results = importers.run_import(ctx, batch.import_type, mapped)
            persist(results)
        else:
            pending_mapped = [(row_no, values) for row_no, values in mapped if row_no not in existing_rows or existing_rows[row_no].status not in ("success", "skipped")]
            chunk_size = 200
            for start in range(0, len(pending_mapped), chunk_size):
                if stop_after_rows is not None and processed_now >= stop_after_rows:
                    interrupted = True
                    break
                chunk = pending_mapped[start:start + chunk_size]
                if stop_after_rows is not None:
                    remaining_allow = max(stop_after_rows - processed_now, 0)
                    if len(chunk) > remaining_allow:
                        chunk = chunk[:remaining_allow]
                results = importers.run_import(ctx, batch.import_type, chunk)
                persist(results)
                if stop_after_rows is not None and processed_now >= stop_after_rows:
                    interrupted = True
                    break
        if interrupted:
            batch.status = "PAUSED"
            batch.finished_at = None
        else:
            if batch.failed_count == 0:
                batch.status = "COMPLETED"
            elif batch.success_count + batch.skipped_count > 0:
                batch.status = "PARTIAL"
            else:
                batch.status = "FAILED"
            batch.finished_at = datetime.now()
        summary = _batch_summary(batch)
        summary["created_entities"] = ctx.created[:200]
        summary["last_run_at"] = datetime.now().isoformat()
        summary["interrupted"] = interrupted
        batch.summary_json = _json_dump(summary)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        batch = get_batch(db, batch.tenant_id, batch.id)
        batch.status = "FAILED"
        batch.error_message = str(exc)[:2000]
        batch.finished_at = datetime.now()
        db.commit()
    db.refresh(batch)
    return batch


def import_batch(db: Session, user: User, batch_id: int, *, stop_after_rows: Optional[int] = None) -> MigrationBatch:
    batch = get_batch(db, _tenant(user), batch_id)
    if batch.status in ("DUPLICATE", "CANCELLED", "ROLLED_BACK"):
        raise HTTPException(status_code=400, detail=f"批次状态 {batch.status} 禁止导入")
    if batch.status == "COMPLETED":
        return batch
    if batch.status == "IMPORTING":
        raise HTTPException(status_code=409, detail="批次正在导入中，请勿重复提交")
    if stop_after_rows is not None and stop_after_rows <= 0:
        raise HTTPException(status_code=400, detail="中断演练行数必须大于 0")
    return _process_rows(db, batch, user, stop_after_rows=stop_after_rows)


def resume_batch(db: Session, user: User, batch_id: int) -> MigrationBatch:
    batch = get_batch(db, _tenant(user), batch_id)
    if batch.status not in ("PAUSED", "PARTIAL", "FAILED"):
        raise HTTPException(status_code=400, detail=f"批次状态 {batch.status} 无需恢复")
    if batch.status == "FAILED" and batch.failed_count == 0 and batch.processed_rows == 0:
        batch.status = "PREVIEWED"
        db.commit()
    return _process_rows(db, batch, user, stop_after_rows=None)


def background_import(batch_id: int, user_id: int, stop_after_rows: Optional[int] = None) -> None:
    from ...database import SessionLocal

    db = SessionLocal()
    try:
        batch = db.get(MigrationBatch, batch_id)
        user = db.get(User, user_id)
        if not batch or not user:
            return
        _process_rows(db, batch, user, stop_after_rows=stop_after_rows)
    except Exception as exc:  # noqa: BLE001 后台任务异常必须落库，不能抛回 HTTP 响应
        db.rollback()
        batch = db.get(MigrationBatch, batch_id)
        if batch:
            batch.status = "FAILED"
            batch.error_message = str(exc)[:2000]
            batch.finished_at = datetime.now()
            db.commit()
    finally:
        db.close()


def cancel_batch(db: Session, user: User, batch_id: int, reason: str = "") -> MigrationBatch:
    batch = get_batch(db, _tenant(user), batch_id)
    if batch.status in ("COMPLETED", "PARTIAL"):
        raise HTTPException(status_code=400, detail="已导入批次请使用回滚，不允许直接取消")
    if batch.status in ("IMPORTING",):
        raise HTTPException(status_code=409, detail="批次导入中，请等待完成后再操作")
    if batch.status in ("CANCELLED", "ROLLED_BACK", "DUPLICATE"):
        return batch
    batch.status = "CANCELLED"
    batch.error_message = reason or batch.error_message
    batch.finished_at = datetime.now()
    db.commit()
    db.refresh(batch)
    return batch


def confirm_opening_accounts(db: Session, user: User, period: str, reason: str = "") -> dict:
    tenant = _tenant(user)
    if not re.fullmatch(r"\d{4}-\d{2}", period or ""):
        raise HTTPException(status_code=400, detail="期间格式应为 YYYY-MM")
    rows = db.query(OpeningAccountBalance).filter(
        OpeningAccountBalance.tenant_id == tenant,
        OpeningAccountBalance.period == period,
        OpeningAccountBalance.status == "draft",
    ).order_by(OpeningAccountBalance.id).all()
    if not rows:
        confirmed = db.query(OpeningAccountBalance).filter(OpeningAccountBalance.tenant_id == tenant, OpeningAccountBalance.period == period, OpeningAccountBalance.status == "confirmed").all()
        if confirmed:
            return {"confirmed": False, "already_confirmed": True, "count": len(confirmed), "voucher_id": confirmed[0].voucher_id}
        raise HTTPException(status_code=400, detail="该期间没有待确认的期初余额")
    total_debit = round(sum(float(r.debit or 0) for r in rows), 2)
    total_credit = round(sum(float(r.credit or 0) for r in rows), 2)
    if abs(total_debit - total_credit) > 0.005:
        raise HTTPException(status_code=400, detail=f"借贷不平衡：借方 {total_debit}，贷方 {total_credit}，禁止生成期初凭证")
    if not db.query(Account).count():
        gl_service.seed_accounts(db)
    voucher_date = datetime.strptime(period + "-01", "%Y-%m-%d")
    try:
        voucher = gl_service.post_opening_voucher(db, period, voucher_date, [
            {"account_code": r.account_code, "debit": r.debit, "credit": r.credit, "aux_name": r.aux_name}
            for r in rows
        ], f"OPENING-{tenant}-{period}", user.username)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    now = datetime.now()
    for row in rows:
        row.status = "confirmed"
        row.voucher_id = voucher.id
        row.confirmed_by = user.username
        row.confirmed_at = now
    db.commit()
    return {"confirmed": True, "count": len(rows), "voucher_id": voucher.id, "voucher_no": voucher.voucher_no, "period": period, "total_debit": total_debit, "total_credit": total_credit, "reason": reason}


# ---------------- 回滚 ----------------
def _rollback_error(message: str) -> ValueError:
    return ValueError(message)


def rollback_batch(db: Session, user: User, batch_id: int, reason: str = "") -> MigrationBatch:
    batch = get_batch(db, _tenant(user), batch_id)
    if batch.status in ("ROLLED_BACK", "CANCELLED"):
        return batch
    if batch.status == "DUPLICATE":
        batch.status = "CANCELLED"
        batch.rolled_back_by = user.username
        batch.rolled_back_at = datetime.now()
        batch.rollback_reason = reason or "重复文件批次取消"
        db.commit()
        return batch
    if batch.status == "IMPORTING":
        raise HTTPException(status_code=409, detail="批次正在导入中，请等待完成后再回滚")
    if not reason.strip():
        raise HTTPException(status_code=400, detail="回滚必须填写原因")
    rows = db.query(MigrationBatchRow).filter(MigrationBatchRow.batch_id == batch.id, MigrationBatchRow.status == "success").order_by(MigrationBatchRow.id.desc()).all()
    tenant = batch.tenant_id
    onboarding = _onboarding_for(db, tenant)
    nested = db.begin_nested()
    try:
        # 1. 科目期初：已确认的生成冲销凭证；草稿删除
        opening_accounts = db.query(OpeningAccountBalance).filter(OpeningAccountBalance.tenant_id == tenant, OpeningAccountBalance.batch_id == batch.id).all()
        voucher_ids = {row.voucher_id for row in opening_accounts if row.voucher_id}
        for voucher_id in voucher_ids:
            from ...models import Voucher

            voucher = db.get(Voucher, voucher_id)
            if not voucher:
                continue
            if voucher.status != "voided":
                try:
                    gl_service.reverse_opening_voucher(db, voucher, f"ROLLBACK-{batch.batch_no}", user.username)
                except ValueError as exc:
                    raise _rollback_error(f"财务期初凭证无法冲销：{exc}") from exc
        for voucher_id in voucher_ids:
            db.query(OpeningAccountBalance).filter(OpeningAccountBalance.voucher_id == voucher_id).update({OpeningAccountBalance.status: "rolled_back"}, synchronize_session=False)
        for row in opening_accounts:
            if row.status == "confirmed":
                row.status = "rolled_back"
            elif row.status != "rolled_back":
                db.delete(row)
        db.flush()

        # 2. 本批创建的历史订单/生产订单（明细追加类型不删除既有订单）
        handled_orders = set()
        for row in rows:
            etype, eid = row.entity_type, row.entity_id
            if not eid:
                continue
            if etype == "sales_order" and ("sales", eid) not in handled_orders:
                order = db.get(SalesOrder, eid)
                if order:
                    refs = db.query(OutboundOrder).filter(OutboundOrder.sales_order_id == order.id).count()
                    if refs:
                        raise _rollback_error(f"销售订单 {order.order_no} 已被出库单引用，禁止直接删除")
                    db.query(SalesOrderItem).filter(SalesOrderItem.order_id == order.id).delete(synchronize_session=False)
                    db.delete(order)
                handled_orders.add(("sales", eid))
            elif etype == "purchase_order" and ("purchase", eid) not in handled_orders:
                order = db.get(PurchaseOrder, eid)
                if order:
                    refs = db.query(InboundOrder).filter(InboundOrder.purchase_order_id == order.id).count()
                    if refs:
                        raise _rollback_error(f"采购订单 {order.order_no} 已被入库单引用，禁止直接删除")
                    db.query(PurchaseOrderItem).filter(PurchaseOrderItem.order_id == order.id).delete(synchronize_session=False)
                    db.delete(order)
                handled_orders.add(("purchase", eid))
            elif etype == "production_order" and ("production", eid) not in handled_orders:
                order = db.get(ProductionOrder, eid)
                if order:
                    db.query(ProductionMaterial).filter(ProductionMaterial.production_id == order.id).delete(synchronize_session=False)
                    db.delete(order)
                handled_orders.add(("production", eid))

        # 3. 期初库存：先释放预留/冻结，再走库存服务反向出库
        for row in rows:
            if row.entity_type not in ("opening_stock", "stock") or not row.entity_id:
                continue
            data = _json_load(row.data_json, {})
            product = db.get(Product, row.entity_id)
            if not product:
                continue
            quantity = int(data.get("quantity") or 0)
            frozen = int(data.get("frozen_qty") or 0)
            reserved = int(data.get("reserved_qty") or 0)
            reservation_id = data.get("reservation_id")
            if reservation_id:
                reservation = db.get(StockReservation, reservation_id)
                if reservation and reservation.status == "active":
                    reservation.status = "released"
            balance = db.scalar(select(StockBalance).where(
                StockBalance.product_id == product.id,
                StockBalance.warehouse_id == data.get("warehouse_id"),
                StockBalance.location_id == data.get("location_id"),
                StockBalance.batch_no == (data.get("batch_no") or ""),
            ))
            if balance and frozen:
                balance.frozen_qty = max(int(balance.frozen_qty or 0) - frozen, 0)
                db.flush()
            if quantity > 0:
                try:
                    stock_service.apply_stock_change(
                        db, product, "out", quantity,
                        warehouse_id=data.get("warehouse_id"),
                        location_id=data.get("location_id"),
                        batch_no=data.get("batch_no") or "",
                        reason=f"回滚期初库存导入批次 {batch.batch_no}",
                        biz_type="期初库存回滚",
                        ref_no=batch.batch_no,
                        username=user.username,
                    )
                except HTTPException as exc:
                    raise _rollback_error(f"期初库存回滚失败：{exc.detail}") from exc
        db.flush()

        # 4. BOM
        for row in rows:
            if row.entity_type == "bom" and row.entity_id:
                bom = db.get(BillOfMaterials, row.entity_id)
                if not bom:
                    continue
                refs = db.query(ProductionOrder).filter(ProductionOrder.bom_id == bom.id).count()
                if refs:
                    raise _rollback_error(f"BOM {bom.bom_no} 已被生产订单引用，禁止直接删除")
                item_ids = [i.id for i in db.query(BomItem).filter(BomItem.bom_id == bom.id).all()]
                if item_ids:
                    db.query(BomItemSubstitute).filter(BomItemSubstitute.bom_item_id.in_(item_ids)).delete(synchronize_session=False)
                db.query(BomItem).filter(BomItem.bom_id == bom.id).delete(synchronize_session=False)
                db.delete(bom)

        # 5. 应收应付期初
        for row in rows:
            if row.entity_type in ("opening_receivable", "opening_payable") and row.entity_id:
                data = _json_load(row.data_json, {})
                opening = db.get(OpeningBalance, row.entity_id)
                if not opening:
                    continue
                previous = data.get("previous")
                if previous:
                    opening.amount = float(previous.get("amount") or 0)
                    if previous.get("balance_date"):
                        opening.balance_date = datetime.fromisoformat(previous["balance_date"])
                    opening.remark = previous.get("remark") or ""
                else:
                    db.delete(opening)

        # 6. 明细追加回滚（删除追加的 item 并回退总额）
        for row in rows:
            data = _json_load(row.data_json, {})
            if row.entity_type == "sales_order_item" and data.get("item_id"):
                item = db.get(SalesOrderItem, data["item_id"])
                if item:
                    order = db.get(SalesOrder, item.order_id)
                    if order:
                        order.total_amount = round(max(float(order.total_amount or 0) - float(item.amount or 0), 0), 2)
                    db.delete(item)
            if row.entity_type == "purchase_order_item" and data.get("item_id"):
                item = db.get(PurchaseOrderItem, data["item_id"])
                if item:
                    order = db.get(PurchaseOrder, item.order_id)
                    if order:
                        order.total_amount = round(max(float(order.total_amount or 0) - float(item.amount or 0), 0), 2)
                    db.delete(item)
        db.flush()

        # 7. 主数据：按依赖逆序检查引用后删除
        for row in rows:
            if row.entity_type == "location" and row.entity_id:
                location = db.get(StorageLocation, row.entity_id)
                if location:
                    refs = db.query(StockBalance).filter(StockBalance.location_id == location.id, StockBalance.quantity > 0).count()
                    if refs:
                        raise _rollback_error(f"库位 {location.code} 仍有库存，禁止删除")
                    db.delete(location)
        for row in rows:
            if row.entity_type == "warehouse" and row.entity_id:
                warehouse = db.get(Warehouse, row.entity_id)
                if warehouse:
                    if db.query(StockBalance).filter(StockBalance.warehouse_id == warehouse.id, StockBalance.quantity > 0).count():
                        raise _rollback_error(f"仓库 {warehouse.code} 仍有库存，禁止删除")
                    if db.query(ProductionOrder).filter(ProductionOrder.warehouse_id == warehouse.id).count():
                        raise _rollback_error(f"仓库 {warehouse.code} 已被生产订单引用，禁止删除")
                    db.query(StorageLocation).filter(StorageLocation.warehouse_id == warehouse.id).delete(synchronize_session=False)
                    db.delete(warehouse)
        for row in rows:
            if row.entity_type == "product" and row.entity_id:
                product = db.get(Product, row.entity_id)
                if product:
                    refs = (
                        db.query(SalesOrderItem).filter(SalesOrderItem.product_id == product.id).count()
                        + db.query(PurchaseOrderItem).filter(PurchaseOrderItem.product_id == product.id).count()
                        + db.query(BomItem).filter(BomItem.product_id == product.id).count()
                        + db.query(BomItemSubstitute).filter(BomItemSubstitute.product_id == product.id).count()
                        + db.query(ProductionOrder).filter(ProductionOrder.product_id == product.id).count()
                        + db.query(ProductionMaterial).filter(ProductionMaterial.product_id == product.id).count()
                        + db.query(StockBalance).filter(StockBalance.product_id == product.id, StockBalance.quantity > 0).count()
                        + db.query(StockLog).filter(StockLog.product_id == product.id).count()
                    )
                    if refs:
                        raise _rollback_error(f"商品 {product.sku} 已被其他业务引用，禁止删除")
                    db.delete(product)
        for row in rows:
            if row.entity_type == "customer" and row.entity_id:
                customer = db.get(Customer, row.entity_id)
                if customer:
                    refs = db.query(SalesOrder).filter(SalesOrder.customer_id == customer.id).count()
                    openings = db.query(OpeningBalance).filter(OpeningBalance.partner_type == "customer", OpeningBalance.partner_id == customer.id).all()
                    if refs:
                        raise _rollback_error(f"客户 {customer.name} 已被销售订单引用，禁止删除")
                    for opening in openings:
                        db.delete(opening)
                    db.delete(customer)
        for row in rows:
            if row.entity_type == "supplier" and row.entity_id:
                supplier = db.get(Supplier, row.entity_id)
                if supplier:
                    refs = db.query(PurchaseOrder).filter(PurchaseOrder.supplier_id == supplier.id).count()
                    openings = db.query(OpeningBalance).filter(OpeningBalance.partner_type == "supplier", OpeningBalance.partner_id == supplier.id).all()
                    if refs:
                        raise _rollback_error(f"供应商 {supplier.name} 已被采购订单引用，禁止删除")
                    for opening in openings:
                        db.delete(opening)
                    db.delete(supplier)
        db.query(MigrationArchiveRecord).filter(MigrationArchiveRecord.batch_id == batch.id).delete(synchronize_session=False)
        db.flush()
        nested.commit()
    except ValueError as exc:
        nested.rollback()
        batch = get_batch(db, tenant, batch_id)
        batch.status = "ROLLBACK_PENDING"
        batch.rollback_reason = str(exc)[:300]
        batch.rolled_back_by = user.username
        batch.rolled_back_at = datetime.now()
        if onboarding.status != "ACTIVE":
            _set_status(db, onboarding, "ROLLBACK_PENDING", user.username, f"批次 {batch.batch_no} 回滚受阻：{exc}")
        db.commit()
        raise HTTPException(status_code=409, detail=f"回滚受阻，已标记 ROLLBACK_PENDING：{exc}") from exc
    except Exception as exc:  # noqa: BLE001
        nested.rollback()
        batch = get_batch(db, tenant, batch_id)
        batch.status = "ROLLBACK_PENDING"
        batch.rollback_reason = str(exc)[:300]
        db.commit()
        raise HTTPException(status_code=409, detail=f"回滚异常，已标记 ROLLBACK_PENDING：{exc}") from exc

    batch.status = "ROLLED_BACK"
    batch.rolled_back_by = user.username
    batch.rolled_back_at = datetime.now()
    batch.rollback_reason = reason
    for row in rows:
        row.status = "rolled_back"
    if onboarding.status == "ROLLBACK_PENDING":
        _set_status(db, onboarding, "IN_PROGRESS", user.username, f"批次 {batch.batch_no} 回滚完成")
    db.commit()
    db.refresh(batch)
    return batch


# ---------------- AI 迁移计划 ----------------
def build_migration_plan(db: Session, user: User) -> dict:
    tenant = _tenant(user)
    batches = db.query(MigrationBatch).filter(MigrationBatch.tenant_id == tenant).order_by(MigrationBatch.created_at.asc()).all()
    latest_by_type: Dict[str, MigrationBatch] = {}
    for batch in batches:
        if batch.import_type and batch.status not in ("DUPLICATE", "CANCELLED", "ROLLED_BACK"):
            latest_by_type[batch.import_type] = batch
    counts = _counts(db, tenant)
    files = [serialize_batch(b) for b in batches]
    present_types = set(latest_by_type.keys())
    # 依赖缺失判断：结合模板依赖与数据库实际主数据
    missing: List[dict] = []
    for import_type in present_types:
        meta = templates.get_template(import_type)
        if not meta:
            continue
        for dep in meta["dependencies"]:
            satisfied = False
            if dep == "customer":
                satisfied = counts["customers"] > 0 or "customer" in present_types
            elif dep == "supplier":
                satisfied = counts["suppliers"] > 0 or "supplier" in present_types
            elif dep in ("product", "material"):
                satisfied = counts["products"] > 0 or "product" in present_types or "material" in present_types
            elif dep == "warehouse":
                satisfied = counts["warehouses"] > 0 or "warehouse" in present_types
            elif dep == "location":
                satisfied = counts["locations"] > 0 or "location" in present_types
            elif dep == "bom":
                satisfied = counts["boms"] > 0 or "bom" in present_types
            elif dep == "sales_order":
                satisfied = counts["sales_orders"] > 0 or "sales_order" in present_types
            elif dep == "purchase_order":
                satisfied = counts["purchase_orders"] > 0 or "purchase_order" in present_types
            elif dep == "production_order":
                satisfied = counts["production_orders"] > 0 or "production_order" in present_types
            if not satisfied:
                missing.append({"for_type": import_type, "missing": dep, "message": f"导入「{meta['label']}」前需要先导入 {dep}"})
    # 多文件关联：检查同批次组/全部已上传文件的关联关系
    relations = []
    def batch_values(batch: MigrationBatch) -> set:
        path = absolute_upload_path(batch.stored_path) if batch.stored_path else None
        if not path or not path.exists():
            return set()
        values = set()
        try:
            for _row_no, raw in parser.iter_data_rows(path, batch.file_type, batch.sheet_name or None):
                mapping_dict = _batch_mapping(batch).get("mapping", {})
                for target in ("name", "customer_name", "supplier_name", "sku", "parent_sku", "order_no", "warehouse_code"):
                    source = mapping_dict.get(target)
                    if source and raw.get(source):
                        values.add((target, str(raw.get(source)).strip()))
            return values
        except Exception:  # noqa: BLE001
            return set()
    # 仅对最近的客户/供应商/商品与订单文件做轻量关联检查
    def sample_values(batch: MigrationBatch, target: str, limit: int = 500) -> set:
        path = absolute_upload_path(batch.stored_path) if batch.stored_path else None
        if not path or not path.exists():
            return set()
        mapping_dict = _batch_mapping(batch).get("mapping", {})
        source = mapping_dict.get(target)
        if not source:
            return set()
        result = set()
        try:
            for idx, (_row_no, raw) in enumerate(parser.iter_data_rows(path, batch.file_type, batch.sheet_name or None)):
                if idx >= limit:
                    break
                if raw.get(source):
                    result.add(str(raw.get(source)).strip())
        except Exception:  # noqa: BLE001
            pass
        return result
    customer_batches = [b for b in batches if b.import_type == "customer"]
    product_batches = [b for b in batches if b.import_type in ("product", "material")]
    supplier_batches = [b for b in batches if b.import_type == "supplier"]
    known_customers = set()
    for cb in customer_batches:
        known_customers |= sample_values(cb, "name")
    known_customers |= {str(row[0]).strip() for row in db.query(Customer.name).all() if row[0]}
    known_products = set()
    for pb in product_batches:
        known_products |= sample_values(pb, "sku")
    known_products |= {str(row[0]).strip() for row in db.query(Product.sku).all() if row[0]}
    known_suppliers = set()
    for sb in supplier_batches:
        known_suppliers |= sample_values(sb, "name")
    known_suppliers |= {str(row[0]).strip() for row in db.query(Supplier.name).all() if row[0]}
    for import_type in ("sales_order", "sales_order_item"):
        batch = latest_by_type.get(import_type)
        if batch and known_customers:
            names = sample_values(batch, "customer_name")
            if names:
                missing_names = sorted(names - known_customers)[:5]
                matched = len(names & known_customers)
                relations.append({"from": import_type, "to": "customer", "field": "customer_name", "matched": matched, "missing": missing_names, "message": f"销售订单客户名称可关联客户资料（匹配 {matched} 个）" if not missing_names else f"有 {len(missing_names)} 个客户在客户资料中未找到"})
        if batch and known_products:
            skus = sample_values(batch, "sku")
            if skus:
                missing_skus = sorted(skus - known_products)[:5]
                matched = len(skus & known_products)
                relations.append({"from": import_type, "to": "product", "field": "sku", "matched": matched, "missing": missing_skus, "message": f"订单明细商品编码可关联商品资料（匹配 {matched} 个）" if not missing_skus else f"有 {len(missing_skus)} 个商品编码未找到"})
    for import_type in ("purchase_order", "purchase_order_item"):
        batch = latest_by_type.get(import_type)
        if batch and known_suppliers:
            names = sample_values(batch, "supplier_name")
            if names:
                missing_names = sorted(names - known_suppliers)[:5]
                matched = len(names & known_suppliers)
                relations.append({"from": import_type, "to": "supplier", "field": "supplier_name", "matched": matched, "missing": missing_names, "message": f"采购订单供应商可关联供应商资料（匹配 {matched} 个）" if not missing_names else f"有 {len(missing_names)} 个供应商未找到"})
    order = [t for t in templates.TEMPLATE_ORDER if t in present_types]
    duplicates = [
        {"batch_no": b.batch_no, "filename": b.filename, "duplicate_of": b.duplicate_of}
        for b in batches if b.status == "DUPLICATE"
    ]
    anomalies = []
    for batch in batches:
        if batch.status in ("FAILED", "PARTIAL"):
            anomalies.append({"batch_no": batch.batch_no, "filename": batch.filename, "status": batch.status, "message": batch.error_message or f"失败 {batch.failed_count} 行"})
        map_data = _batch_mapping(batch)
        for detail in map_data.get("details", []) if isinstance(map_data, dict) else []:
            if float(detail.get("confidence", 1)) < 0.85:
                anomalies.append({"batch_no": batch.batch_no, "filename": batch.filename, "status": "low_confidence", "message": f"字段「{detail.get('source')}」→「{detail.get('target_label')}」置信度 {detail.get('confidence')}，需人工确认"})
    risk_level = "high" if missing or [a for a in anomalies if a["status"] in ("FAILED", "PARTIAL")] else ("medium" if anomalies or duplicates else "low")
    steps = []
    if missing:
        steps.append("先补齐缺失的基础资料文件，或进入字段映射/关联修复步骤")
    if any(b.status in ("PREVIEWED", "UPLOADED") for b in batches):
        steps.append("确认字段映射并完成导入预览")
    if order:
        steps.append("按依赖顺序导入：" + " → ".join(templates.TEMPLATES[t]["label"] for t in order))
    if any(b.status in ("FAILED", "PARTIAL") for b in batches):
        steps.append("处理失败行并重试，或对失败批次执行回滚")
    steps.append("核对初始化清单并完成正式启用")
    return {
        "tenant_id": tenant,
        "files": files,
        "recommended_order": [{"import_type": t, "label": templates.TEMPLATES[t]["label"], "stage": templates.TEMPLATES[t]["stage"]} for t in order],
        "missing": missing,
        "duplicates": duplicates,
        "relations": relations,
        "anomalies": anomalies,
        "risks": {"level": risk_level, "message": {"high": "存在缺失依赖或失败批次，禁止直接启用", "medium": "存在低置信度映射或重复文件，请人工确认", "low": "未发现明显迁移风险"}[risk_level]},
        "recommended_steps": steps,
        "ai_note": "字段映射由本地规则别名优先 + 模型兜底生成；AI 只做识别、映射建议、异常分析与计划，不自动确认库存/财务或覆盖正式数据。",
    }


def template_catalog() -> dict:
    return {"templates": templates.list_templates(), "order": templates.TEMPLATE_ORDER}
