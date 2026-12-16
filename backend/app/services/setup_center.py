"""企业初始化中心（任务书 §12）：22 步向导、真实数据检测、进度保存与启用门禁。

设计原则：
- **不伪造进度**：每一步的「已达成」优先来自真实业务数据（仓库、商品、客户、期初余额…），
  自动检测通过即视为完成；无法从数据判断的步骤（企业资料、币种、税率）必须人工确认；
- **可回退**：人工确认/跳过写在 `setup_step_progress`，可置回 pending；
- **启用门禁**：期初库存、期初应收、期初应付未确认前不允许「正式启用」，
  避免带着未核对的期初账进入日常经营；
- 数据导入不在本模块重造，直接复用 `routers/data_exchange` 的期初导入与校验能力。
"""
from __future__ import annotations

from datetime import datetime
from typing import Callable, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    Account,
    AiModelConfig,
    BillOfMaterials,
    ConsistencyCheck,
    Customer,
    DocumentTemplate,
    OpeningBalance,
    Product,
    ProductionLine,
    ProductionStaffingConfig,
    RoleTemplate,
    SetupStepProgress,
    StockBalance,
    Supplier,
    SystemSetting,
    User,
    UserRoleBinding,
    Warehouse,
)

TENANT_DEFAULT = "default"


def _count(db: Session, model, *conditions) -> int:
    return int(db.scalar(select(func.count()).select_from(model).where(*conditions)) or 0)


def _has_rows(db: Session, model, *conditions) -> bool:
    return _count(db, model, *conditions) > 0


# ---- 自动检测：返回 True 表示「业务数据已经具备」，无需人工确认 ----
CHECKS: Dict[str, Callable[[Session], bool]] = {
    "company": lambda db: _has_rows(db, SystemSetting),
    "departments": lambda db: _has_rows(db, User, User.department != ""),
    "employees": lambda db: _count(db, User) > 1,
    "roles": lambda db: _has_rows(db, RoleTemplate) or _has_rows(db, UserRoleBinding),
    "warehouses": lambda db: _has_rows(db, Warehouse),
    "products": lambda db: _has_rows(db, Product),
    "customers": lambda db: _has_rows(db, Customer),
    "suppliers": lambda db: _has_rows(db, Supplier),
    "opening_stock": lambda db: int(
        db.scalar(select(func.coalesce(func.sum(StockBalance.quantity), 0))) or 0
    )
    > 0,
    "opening_receivable": lambda db: _has_rows(
        db, OpeningBalance, OpeningBalance.partner_type == "customer"
    ),
    "opening_payable": lambda db: _has_rows(
        db, OpeningBalance, OpeningBalance.partner_type == "supplier"
    ),
    "finance_rules": lambda db: _has_rows(db, Account),
    "bom": lambda db: _has_rows(db, BillOfMaterials),
    "production_lines": lambda db: _has_rows(db, ProductionLine),
    "capacity": lambda db: _has_rows(db, ProductionLine, ProductionLine.speed > 0),
    "shifts": lambda db: _has_rows(db, ProductionStaffingConfig),
    "print_templates": lambda db: _has_rows(db, DocumentTemplate),
    "ai_models": lambda db: _has_rows(db, AiModelConfig),
    "data_check": lambda db: _has_rows(db, ConsistencyCheck, ConsistencyCheck.status == "completed"),
}

# 22 步：key / 分组 / 标题 / 处理入口 / 说明 / 是否必须人工确认
STEPS: List[Dict] = [
    {"key": "company", "group": "组织", "title": "企业资料", "route": "system-settings",
     "hint": "确认企业名称、成本核算方式等系统设置", "manual": True},
    {"key": "departments", "group": "组织", "title": "部门设置", "route": "users",
     "hint": "为用户填写部门，数据范围「本部门」依赖该字段"},
    {"key": "employees", "group": "组织", "title": "员工账号", "route": "users",
     "hint": "除管理员外至少建立一个业务账号"},
    {"key": "roles", "group": "组织", "title": "角色权限", "route": "access-control",
     "hint": "使用系统角色模板或自定义角色并绑定用户"},
    {"key": "warehouses", "group": "主数据", "title": "仓库设置", "route": "warehouses",
     "hint": "至少一个默认仓库，库位用于出入库定位"},
    {"key": "products", "group": "主数据", "title": "商品物料导入", "route": "master-data",
     "hint": "支持 Excel 期初导入（数据交换 → 商品）"},
    {"key": "customers", "group": "主数据", "title": "客户导入", "route": "customers",
     "hint": "支持 Excel 期初导入（数据交换 → 客户）"},
    {"key": "suppliers", "group": "主数据", "title": "供应商导入", "route": "suppliers",
     "hint": "支持 Excel 期初导入（数据交换 → 供应商）"},
    {"key": "opening_stock", "group": "期初", "title": "期初库存", "route": "data-exchange",
     "hint": "期初库存必须经人工确认后才可正式启用系统"},
    {"key": "opening_receivable", "group": "期初", "title": "期初应收", "route": "data-exchange",
     "hint": "客户历史欠款一次性带入，后续账龄与对账按此计算"},
    {"key": "opening_payable", "group": "期初", "title": "期初应付", "route": "data-exchange",
     "hint": "供应商历史欠款一次性带入"},
    {"key": "currency", "group": "财务", "title": "币种", "route": "system-settings",
     "hint": "当前版本统一人民币核算；多币种尚未启用，需人工确认", "manual": True},
    {"key": "tax", "group": "财务", "title": "税率", "route": "tax-report",
     "hint": "确认默认税率与价税分离口径", "manual": True},
    {"key": "finance_rules", "group": "财务", "title": "财务规则", "route": "ledger",
     "hint": "会计科目由系统预置，确认凭证规则与结账周期"},
    {"key": "bom", "group": "制造", "title": "BOM", "route": "boms",
     "hint": "有生产业务时至少一张已审核 BOM"},
    {"key": "production_lines", "group": "制造", "title": "生产线", "route": "production-center",
     "hint": "排程与产能计算依赖生产线"},
    {"key": "capacity", "group": "制造", "title": "生产产能", "route": "production-center",
     "hint": "为生产线填写小时产能，AI 排程才有依据"},
    {"key": "shifts", "group": "制造", "title": "班次", "route": "production-center",
     "hint": "人员班次配置用于工时与产能折算"},
    {"key": "print_templates", "group": "输出", "title": "打印模板", "route": "templates",
     "hint": "未配置模板时使用系统默认单据版式"},
    {"key": "ai_models", "group": "AI", "title": "AI 模型", "route": "ai-models",
     "hint": "不配置模型时 AI 能力不可用，业务功能不受影响"},
    {"key": "data_check", "group": "验收", "title": "数据检查", "route": "consistency",
     "hint": "执行一次全量一致性检测，确认无阻塞问题"},
    {"key": "activate", "group": "验收", "title": "正式启用", "route": "",
     "hint": "期初库存/应收/应付确认后启用系统", "manual": True},
]

STEP_KEYS = [step["key"] for step in STEPS]
# 启用门禁：这些步骤未完成时不允许标记「正式启用」
ACTIVATION_REQUIRED = ("opening_stock", "opening_receivable", "opening_payable")


def _progress_rows(db: Session, tenant: str) -> Dict[str, SetupStepProgress]:
    rows = db.scalars(
        select(SetupStepProgress).where(SetupStepProgress.tenant_id == tenant)
    ).all()
    return {row.step_key: row for row in rows}


def status_payload(db: Session, tenant: str = TENANT_DEFAULT) -> Dict:
    """返回 22 步状态：自动检测 + 人工确认合并，并给出完成率与阻塞项。"""
    progress = _progress_rows(db, tenant)
    items: List[Dict] = []
    done = skipped = 0
    for step in STEPS:
        key = step["key"]
        manual_row = progress.get(key)
        manual_status = (manual_row.status if manual_row else "") or ""
        check = CHECKS.get(key)
        auto = bool(check(db)) if check else False
        if manual_status in ("done", "skipped") or auto:
            status = manual_status if manual_status in ("done", "skipped") else "done"
        else:
            status = "pending"
        if status == "done":
            done += 1
        elif status == "skipped":
            skipped += 1
        items.append(
            {
                **step,
                "status": status,
                "auto_detected": auto,
                "manual": bool(step.get("manual")) or manual_row is not None,
                "note": manual_row.note if manual_row else "",
                "updated_by": manual_row.updated_by if manual_row else "",
                "updated_at": manual_row.updated_at if manual_row else None,
            }
        )
    total = len(STEPS)
    finished = done + skipped
    blockers = [
        step["title"]
        for step in STEPS
        if step["key"] in ACTIVATION_REQUIRED
        and (progress.get(step["key"]).status if progress.get(step["key"]) else "") not in ("done", "skipped")
        and not (CHECKS.get(step["key"]) and CHECKS[step["key"]](db))
    ]
    return {
        "tenant": tenant,
        "steps": items,
        "total": total,
        "done": done,
        "skipped": skipped,
        "completion_percent": round(finished * 100 / total, 1) if total else 0.0,
        "activation_blockers": blockers,
        "activated": (progress.get("activate").status if progress.get("activate") else "") == "done",
    }


def mark_step(
    db: Session,
    key: str,
    status: str,
    username: str,
    note: str = "",
    tenant: str = TENANT_DEFAULT,
) -> Dict:
    """人工确认 / 跳过 / 重置某一步；正式启用前校验期初数据是否已确认。"""
    if key not in STEP_KEYS:
        raise HTTPException(status_code=404, detail=f"不存在的初始化步骤：{key}")
    if status not in ("done", "skipped", "pending"):
        raise HTTPException(status_code=400, detail="状态只能是 done / skipped / pending")
    if status == "skipped" and (key in ACTIVATION_REQUIRED or key == "activate"):
        raise HTTPException(
            status_code=400,
            detail="期初库存、期初应收、期初应付和正式启用不能跳过，必须完成或人工确认",
        )
    if key == "activate" and status == "done":
        payload = status_payload(db, tenant)
        if payload["activation_blockers"]:
            raise HTTPException(
                status_code=400,
                detail="期初数据未确认，不能启用系统：" + "、".join(payload["activation_blockers"]),
            )
    row = db.scalar(
        select(SetupStepProgress)
        .where(SetupStepProgress.tenant_id == tenant)
        .where(SetupStepProgress.step_key == key)
    )
    if row is None:
        row = SetupStepProgress(tenant_id=tenant, step_key=key)
        db.add(row)
    row.status = status
    row.note = (note or "")[:200]
    row.updated_by = username
    row.updated_at = datetime.now()
    db.commit()
    return status_payload(db, tenant)
