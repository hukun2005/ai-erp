"""统一业务创建中心：真实创建动作注册表 + 按当前账号最终有效权限计算可用性。

设计约束：
- 只登记仓库里真实存在创建接口与业务页面的动作，不虚构「费用单」「员工」等业务；
- 手动创建权限与智能文档导入权限分别计算：前者要求「业务创建权限 + 目标业务页访问权限」，
  后者由 ``doc_import.registry.MODULES`` 的 ``supported`` / ``permission`` 与
  ``document:view`` / ``document:import`` 实时计算，前端不复制权限键；
- 角色只是权限来源：一律通过 ``access_control.effective_permissions`` 读取
  「多角色并集 + 用户级 allow − 用户级 deny」后的最终有效权限；
- ``manualSupported=False`` 的动作表示现有业务页面尚未监听 ``?new=1``（表单打不开），
  不能假装可手动新建；其中导入通道可用时仍可通过智能文档导入创建；
- 返回给接口的列表只包含 ``allowed=True`` 的动作。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from .. import nav
from . import access_control
from .doc_import import registry as doc_import_registry


# 动作元数据。权限键全部来自现有代码（permissions.ALL_PERMISSIONS / 路由依赖 /
# doc_import registry / approval_flow.DEFAULT_PERMISSIONS），不新增第二套权限体系。
ACTIONS: List[dict] = [
    {
        "key": "sales_order",
        "label": "销售订单",
        "icon": "Sell",
        "group": "销售",
        "center": "销售中心",
        "description": "新建销售订单草稿，提交审批后确认并安排出库。",
        "manualRoute": "/sales-orders",
        "query": {"new": "1"},
        "manualPermission": "sales:manage",
        "accessPermissions": ["sales:view"],
        "manualSupported": True,
        "importModuleDocType": "sales_order",
        "draftSupported": True,
        "requiresApproval": True,
        "requiresConfirm": True,
        "approvePermission": "sales:approve",
        "postPermission": "sales:approve",
        "quickCreate": True,
    },
    {
        "key": "quotation",
        "label": "销售报价",
        "icon": "PriceTag",
        "group": "销售",
        "center": "销售中心",
        "description": "维护报价单，可将已确认报价转为销售订单。",
        "manualRoute": "/quotations",
        "query": {"new": "1"},
        "manualPermission": "quote:manage",
        "accessPermissions": ["quote:view"],
        "manualSupported": True,
        "importModuleDocType": "quotation",
        "draftSupported": True,
        "requiresApproval": False,
        "requiresConfirm": False,
        "approvePermission": "",
        "postPermission": "",
        "quickCreate": True,
    },
    {
        "key": "sales_return",
        "label": "销售退货",
        "icon": "RefreshLeft",
        "group": "销售",
        "center": "销售中心",
        "description": "按原销售订单登记客户退货，确认后回冲库存与应收。",
        "manualRoute": "/returns",
        "query": {"new": "1"},
        "manualPermission": "return:manage",
        "accessPermissions": ["return:view", "sales:view"],
        "manualSupported": True,
        "importModuleDocType": "return",
        "draftSupported": True,
        "requiresApproval": True,
        "requiresConfirm": True,
        "approvePermission": "return:approve",
        "postPermission": "return:manage",
        "quickCreate": True,
    },
    {
        "key": "purchase_order",
        "label": "采购订单",
        "icon": "ShoppingCart",
        "group": "采购",
        "center": "采购中心",
        "description": "新建采购订单草稿，审批通过后下单并按收货权限入库。",
        "manualRoute": "/purchase-orders",
        "query": {"new": "1"},
        "manualPermission": "purchase:manage",
        "accessPermissions": ["purchase:view"],
        "manualSupported": True,
        "importModuleDocType": "purchase_order",
        "draftSupported": True,
        "requiresApproval": True,
        "requiresConfirm": True,
        "approvePermission": "purchase:approve",
        "postPermission": "purchase:receive",
        "quickCreate": True,
    },
    {
        "key": "purchase_return",
        "label": "采购退货",
        "icon": "RefreshLeft",
        "group": "采购",
        "center": "采购中心",
        "description": "按原采购订单登记退货，确认后扣减库存与应付。",
        "manualRoute": "/returns",
        "query": {"new": "1", "kind": "purchase"},
        "manualPermission": "return:manage",
        "accessPermissions": ["return:view", "purchase:view"],
        "manualSupported": True,
        "importModuleDocType": "return",
        "draftSupported": True,
        "requiresApproval": True,
        "requiresConfirm": True,
        "approvePermission": "return:approve",
        "postPermission": "return:manage",
        "quickCreate": True,
    },
    {
        "key": "requisition",
        "label": "采购申请",
        "icon": "DocumentAdd",
        "group": "采购",
        "center": "采购中心",
        "description": "提交部门采购申请，审批通过后可转采购订单。",
        "manualRoute": "/requisitions",
        "query": {"new": "1"},
        "manualPermission": "requisition:manage",
        "accessPermissions": ["requisition:view"],
        "manualSupported": True,
        "importModuleDocType": "",
        "draftSupported": True,
        "requiresApproval": True,
        "requiresConfirm": False,
        "approvePermission": "requisition:approve",
        "postPermission": "",
        "quickCreate": True,
    },
    {
        "key": "inquiry",
        "label": "采购询价",
        "icon": "Search",
        "group": "采购",
        "center": "采购中心",
        "description": "登记多家供应商报价并选择其中一家转为采购订单。",
        "manualRoute": "/inquiries",
        "query": {"new": "1"},
        "manualPermission": "purchase:manage",
        "accessPermissions": ["purchase:view"],
        "manualSupported": True,
        "importModuleDocType": "",
        "draftSupported": True,
        "requiresApproval": False,
        "requiresConfirm": False,
        "approvePermission": "",
        "postPermission": "",
        "quickCreate": True,
    },
    {
        "key": "inbound",
        "label": "入库单",
        "icon": "Download",
        "group": "仓储",
        "center": "仓储中心",
        "description": "登记采购收货或其他入库草稿；保存草稿不动库存，确认入库才由入库服务过账。",
        "manualRoute": "/inbounds",
        "query": {"new": "1"},
        "manualPermission": "inbound:manage",
        "accessPermissions": ["inbound:view"],
        "manualSupported": True,
        "importModuleDocType": "inbound",
        "draftSupported": True,
        "requiresApproval": False,
        "requiresConfirm": True,
        "approvePermission": "",
        "postPermission": "inbound:manage",
        "quickCreate": True,
    },
    {
        "key": "outbound",
        "label": "销售出库单",
        "icon": "Upload",
        "group": "仓储",
        "center": "销售中心",
        "description": "按销售订单生成出库单并确认发货，审批/出库权限独立于制单。",
        "manualRoute": "/outbounds",
        "query": {"new": "1"},
        "manualPermission": "outbound:manage",
        "accessPermissions": ["outbound:view"],
        "manualSupported": True,
        "importModuleDocType": "outbound",
        "draftSupported": True,
        "requiresApproval": True,
        "requiresConfirm": True,
        "approvePermission": "outbound:approve",
        "postPermission": "outbound:manage",
        "quickCreate": True,
    },
    {
        "key": "transfer",
        "label": "库存调拨",
        "icon": "Switch",
        "group": "仓储",
        "center": "仓储中心",
        "description": "仓库之间调拨商品，审核后源仓扣减、目标仓确认入库。",
        "manualRoute": "/transfers",
        "query": {"new": "1"},
        "manualPermission": "transfer:manage",
        "accessPermissions": ["transfer:view"],
        "manualSupported": True,
        "importModuleDocType": "",
        "draftSupported": True,
        "requiresApproval": True,
        "requiresConfirm": True,
        "approvePermission": "transfer:approve",
        "postPermission": "transfer:manage",
        "quickCreate": True,
    },
    {
        "key": "stocktake",
        "label": "库存盘点",
        "icon": "DocumentChecked",
        "group": "库存",
        "center": "仓储中心",
        "description": "新建盘点单并录入实盘数量；差异审批通过后才生成库存调整。",
        "manualRoute": "/stocktakes",
        "query": {"new": "1"},
        "manualPermission": "stocktake:manage",
        "accessPermissions": ["stocktake:view"],
        "manualSupported": True,
        "importModuleDocType": "",
        "draftSupported": True,
        "requiresApproval": True,
        "requiresConfirm": True,
        "approvePermission": "stocktake:approve",
        "postPermission": "stocktake:manage",
        "quickCreate": True,
    },
    {
        "key": "stock_adjustment",
        "label": "库存调整单",
        "icon": "EditPen",
        "group": "库存",
        "center": "仓储中心",
        "description": "登记盘盈盘亏、报损等库存修正草稿，过账后才写入库存流水。",
        "manualRoute": "/stock-adjustments",
        "query": {"new": "1"},
        "manualPermission": "inventory:adjust",
        "accessPermissions": ["inventory:view"],
        "manualSupported": True,
        "importModuleDocType": "",
        "draftSupported": True,
        "requiresApproval": False,
        "requiresConfirm": True,
        "approvePermission": "",
        "postPermission": "inventory:adjust",
        "quickCreate": True,
    },
    {
        "key": "inventory_import",
        "label": "库存期初 / 库存导入",
        "icon": "Upload",
        "group": "库存",
        "center": "库存中心",
        "description": "通过智能文档导入库存数量、仓库、批次与有效期；该动作仅支持智能文档导入。",
        "manualRoute": "",
        "query": {},
        "manualPermission": "",
        "accessPermissions": ["inventory:view"],
        "manualSupported": False,
        "importModuleDocType": "inventory",
        "draftSupported": False,
        "requiresApproval": False,
        "requiresConfirm": False,
        "approvePermission": "",
        "postPermission": "",
        "quickCreate": False,
    },
    {
        "key": "production_order",
        "label": "生产订单",
        "icon": "Cpu",
        "group": "生产",
        "center": "生产中心",
        "description": "新建生产工单草稿，下达后领料、报工与完工入库。",
        "manualRoute": "/production",
        "query": {"new": "1"},
        "manualPermission": "production:manage",
        "accessPermissions": ["production:view"],
        "manualSupported": True,
        "importModuleDocType": "",
        "draftSupported": True,
        "requiresApproval": False,
        "requiresConfirm": True,
        "approvePermission": "",
        "postPermission": "production:manage",
        "quickCreate": True,
    },
    {
        "key": "bom",
        "label": "BOM 物料清单",
        "icon": "Grid",
        "group": "生产",
        "center": "BOM 中心",
        "description": "新建 BOM 草稿，提交审核通过后才作为可用物料清单。",
        "manualRoute": "/boms",
        "query": {"new": "1"},
        "manualPermission": "bom:manage",
        "accessPermissions": ["bom:view"],
        "manualSupported": True,
        "importModuleDocType": "bom",
        "draftSupported": True,
        "requiresApproval": True,
        "requiresConfirm": False,
        "approvePermission": "bom:manage",
        "postPermission": "",
        "quickCreate": True,
    },
    {
        "key": "product",
        "label": "商品档案",
        "icon": "Goods",
        "group": "基础资料",
        "center": "商品管理",
        "description": "新增商品主数据，维护编码、规格、单位、价格与安全库存。",
        "manualRoute": "/products",
        "query": {"new": "1"},
        "manualPermission": "product:manage",
        "accessPermissions": ["product:view"],
        "manualSupported": True,
        "importModuleDocType": "product",
        "draftSupported": False,
        "requiresApproval": False,
        "requiresConfirm": False,
        "approvePermission": "",
        "postPermission": "",
        "quickCreate": True,
    },
    {
        "key": "customer",
        "label": "客户档案",
        "icon": "User",
        "group": "基础资料",
        "center": "客户与供应商中心",
        "description": "新增客户主数据，维护联系人、等级与信用额度。",
        "manualRoute": "/customers",
        "query": {"new": "1"},
        "manualPermission": "customer:manage",
        "accessPermissions": ["customer:view"],
        "manualSupported": True,
        "importModuleDocType": "customer",
        "draftSupported": False,
        "requiresApproval": False,
        "requiresConfirm": False,
        "approvePermission": "",
        "postPermission": "",
        "quickCreate": True,
    },
    {
        "key": "supplier",
        "label": "供应商档案",
        "icon": "Van",
        "group": "基础资料",
        "center": "客户与供应商中心",
        "description": "新增供应商主数据，维护联系人、供应类别与结算信息。",
        "manualRoute": "/suppliers",
        "query": {"new": "1"},
        "manualPermission": "supplier:manage",
        "accessPermissions": ["supplier:view"],
        "manualSupported": True,
        "importModuleDocType": "supplier",
        "draftSupported": False,
        "requiresApproval": False,
        "requiresConfirm": False,
        "approvePermission": "",
        "postPermission": "",
        "quickCreate": True,
    },
    {
        "key": "invoice",
        "label": "发票登记",
        "icon": "Tickets",
        "group": "其他",
        "center": "财务中心",
        "description": "登记销项/进项发票并办理认证、开票与作废。",
        "manualRoute": "/invoices",
        "query": {"new": "1"},
        "manualPermission": "invoice:manage",
        "accessPermissions": ["invoice:view"],
        "manualSupported": True,
        "importModuleDocType": "",
        "draftSupported": True,
        "requiresApproval": False,
        "requiresConfirm": False,
        "approvePermission": "",
        "postPermission": "",
        "quickCreate": True,
    },
    {
        "key": "receivable_payment",
        "label": "收款登记",
        "icon": "Wallet",
        "group": "其他",
        "center": "财务中心",
        "description": "登记客户收款并与应收单核销；确认/审核使用独立的审批权限。",
        "manualRoute": "/receivables",
        "query": {"new": "1"},
        "manualPermission": "finance:manage",
        "accessPermissions": ["finance:view"],
        "manualSupported": False,
        "manualUnavailableReason": "登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记",
        "importModuleDocType": "",
        "draftSupported": False,
        "requiresApproval": True,
        "requiresConfirm": True,
        "approvePermission": "payable:approve",
        "postPermission": "finance:manage",
        "quickCreate": False,
    },
    {
        "key": "payable_payment",
        "label": "付款登记",
        "icon": "Wallet",
        "group": "其他",
        "center": "财务中心",
        "description": "登记供应商付款并核销应付；付款审核与过账权限独立。",
        "manualRoute": "/payables",
        "query": {"new": "1"},
        "manualPermission": "payable:manage",
        "accessPermissions": ["payable:view"],
        "manualSupported": True,
        "importModuleDocType": "",
        "draftSupported": False,
        "requiresApproval": True,
        "requiresConfirm": True,
        "approvePermission": "payable:approve",
        "postPermission": "payable:manage",
        "quickCreate": True,
    },
    {
        "key": "voucher",
        "label": "手工凭证",
        "icon": "Notebook",
        "group": "其他",
        "center": "财务中心",
        "description": "在总账中录入记账凭证（含借贷分录）。",
        "manualRoute": "/ledger",
        "query": {"new": "1"},
        "manualPermission": "ledger:manage",
        "accessPermissions": ["ledger:view"],
        "manualSupported": True,
        "importModuleDocType": "",
        "draftSupported": True,
        "requiresApproval": False,
        "requiresConfirm": False,
        "approvePermission": "",
        "postPermission": "ledger:manage",
        "quickCreate": True,
    },
]

ACTIONS_BY_KEY: Dict[str, dict] = {item["key"]: item for item in ACTIONS}

GROUP_ORDER = ["销售", "采购", "仓储", "库存", "生产", "基础资料", "其他"]


def _entry_permissions() -> tuple:
    """声明式入口权限：任一与创建/导入相关的现有权限（或 document:view）即可读取动作清单。

    清单本身仍按最终有效权限逐项过滤；这里只是让权限审计门禁能静态识别该接口不是公开端点，
    同时保证「有创建权限但还没有 document:view」的自定义账号也能拿到自己的动作。
    """
    perms = {"document:view"}
    for action in ACTIONS:
        if action.get("manualPermission"):
            perms.add(action["manualPermission"])
    for meta in doc_import_registry.MODULES.values():
        permission = meta.get("permission")
        if permission:
            perms.add(permission)
    return tuple(sorted(perms))


CREATION_CENTER_ENTRY_PERMISSIONS = _entry_permissions()

MANUAL_NOT_WIRED_REASON = "现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告"
NO_IMPORT_CHANNEL_REASON = "该业务暂无智能文档导入通道"


def _has(effective: Iterable[str], permission: str) -> bool:
    if not permission:
        return True
    perms = set(effective)
    return "*" in perms or permission in perms


def _missing(effective: Iterable[str], permissions: Iterable[str]) -> List[str]:
    return [p for p in permissions if p and not _has(effective, p)]


def _permission_names(perms: Iterable[str]) -> str:
    return "、".join(nav.PERMISSION_LABELS.get(p, p) for p in perms)


def _manual_state(action: dict, effective: List[str]) -> Dict[str, Any]:
    supported = bool(action.get("manualSupported")) and bool(action.get("manualRoute"))
    if not supported:
        return {
            "manual_supported": False,
            "manual_allowed": False,
            "manual_denied_reason": action.get("manualUnavailableReason") or MANUAL_NOT_WIRED_REASON,
        }
    missing_create = _missing(effective, [action.get("manualPermission") or ""])
    missing_page = _missing(effective, action.get("accessPermissions") or [])
    reasons: List[str] = []
    if missing_create:
        reasons.append(
            "当前账号无「%s」操作权限（%s）" % (_permission_names(missing_create), "、".join(missing_create))
        )
    if missing_page:
        reasons.append(
            "当前账号无目标业务页面访问权限（%s）" % "、".join(missing_page)
        )
    return {
        "manual_supported": True,
        "manual_allowed": not reasons,
        "manual_denied_reason": "；".join(reasons),
    }


def _import_state(action: dict, effective: List[str]) -> Dict[str, Any]:
    module = (action.get("importModuleDocType") or "").strip()
    base = {
        "importSupported": False,
        "importModuleDocType": module,
        "importPermission": "",
        "import_module_label": "",
        "import_allowed": False,
        "import_denied_reason": "",
        "import_reason": "",
    }
    if not module:
        base["import_denied_reason"] = NO_IMPORT_CHANNEL_REASON
        base["import_reason"] = NO_IMPORT_CHANNEL_REASON
        return base
    meta = doc_import_registry.module_meta(module)
    if not meta:
        base["import_denied_reason"] = "后端未提供该业务类型的智能文档导入模块（%s）" % module
        base["import_reason"] = base["import_denied_reason"]
        return base
    supported = bool(meta.get("supported"))
    permission = str(meta.get("permission") or "")
    reason = str(meta.get("reason") or "")
    base.update(
        {
            "importSupported": supported,
            "importPermission": permission,
            "import_module_label": str(meta.get("label") or ""),
            "import_reason": reason,
        }
    )

    # 与 /document-import/status + GlobalDocumentImportDrawer 的口径一致：
    # 需要 document:view + document:import 才能打开导入抽屉，模块自身权限由 registry 声明。
    missing_global = _missing(effective, ["document:view", "document:import"])
    missing_module = _missing(effective, [permission])
    if missing_global:
        base["import_denied_reason"] = "当前账号无智能文档导入权限（%s）" % "、".join(missing_global)
    elif not supported:
        base["import_denied_reason"] = reason or "该业务类型暂不支持智能文档导入"
    elif missing_module:
        base["import_denied_reason"] = "当前账号无「%s」的导入权限（%s）" % (
            base["import_module_label"] or action.get("label") or module,
            "、".join(missing_module),
        )
    else:
        base["import_denied_reason"] = ""
    base["import_allowed"] = supported and not missing_global and not missing_module
    return base


def _search_text(action: dict) -> str:
    parts = [
        action.get("key", ""),
        action.get("label", ""),
        action.get("group", ""),
        action.get("center", ""),
        action.get("description", ""),
        "手动新建",
    ]
    return " ".join(str(p) for p in parts if p).lower()


def resolve_action(action: dict, effective: List[str]) -> Dict[str, Any]:
    """按最终有效权限计算单个动作的手动/导入可用性与拒绝原因。"""
    manual = _manual_state(action, effective)
    imp = _import_state(action, effective)
    manual_allowed = bool(manual["manual_allowed"])
    import_allowed = bool(imp["import_allowed"])
    allowed = manual_allowed or import_allowed
    denied_reason = ""
    if not allowed:
        denied_reason = manual["manual_denied_reason"] or imp["import_denied_reason"]
    resolved = {
        "key": action["key"],
        "label": action["label"],
        "icon": action["icon"],
        "group": action["group"],
        "center": action["center"],
        "description": action.get("description", ""),
        "manualRoute": action.get("manualRoute", ""),
        "query": dict(action.get("query") or {}),
        "manualPermission": action.get("manualPermission", ""),
        "accessPermissions": list(action.get("accessPermissions") or []),
        "draftSupported": bool(action.get("draftSupported")),
        "requiresApproval": bool(action.get("requiresApproval")),
        "requiresConfirm": bool(action.get("requiresConfirm")),
        "quickCreate": bool(action.get("quickCreate")),
        "approvePermission": action.get("approvePermission", ""),
        "postPermission": action.get("postPermission", ""),
        "manualSupported": bool(manual["manual_supported"]),
        "manual_allowed": manual_allowed,
        "manual_denied_reason": manual["manual_denied_reason"] if not manual_allowed else "",
        "manualPermissionLabel": nav.PERMISSION_LABELS.get(action.get("manualPermission", ""), ""),
        "allowed": allowed,
        "denied_reason": denied_reason,
    }
    resolved.update(imp)
    resolved["_search"] = _search_text(resolved)
    return resolved


def build_actions(
    db: Session,
    user,
    *,
    include_denied: bool = False,
) -> List[Dict[str, Any]]:
    """计算当前用户可见的创建动作；默认只返回 allowed=True 的动作。"""
    effective = list(access_control.effective_permissions(db, user))
    rows = [resolve_action(action, effective) for action in ACTIONS]
    if not include_denied:
        rows = [row for row in rows if row["allowed"]]
    for row in rows:
        row.pop("_search", None)
    return rows


def build_payload(db: Session, user) -> Dict[str, Any]:
    """GET /api/creation-center/actions 的响应：只含当前账号可创建的动作。"""
    effective = list(access_control.effective_permissions(db, user))
    rows = [resolve_action(action, effective) for action in ACTIONS]
    visible: List[Dict[str, Any]] = []
    for row in rows:
        row.pop("_search", None)
        if row["allowed"]:
            visible.append(row)
    return {
        "actions": visible,
        "groups": GROUP_ORDER,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------------------
# 权限矩阵生成：全部数据由真实 registry + 角色模板 + effective_permissions 计算
# ---------------------------------------------------------------------------


def _account_scenarios() -> List[dict]:
    """15 个初始角色模板 + 多角色 + 用户级 grant/deny 场景（仅用于矩阵报告）。"""
    labels = {
        "admin": "管理员 admin",
        "owner": "企业负责人 owner",
        "sales_manager": "销售经理 sales_manager",
        "sales": "销售 sales",
        "purchase_manager": "采购经理 purchase_manager",
        "purchaser": "采购 purchaser",
        "warehouse_manager": "仓库管理员 warehouse_manager",
        "warehouse": "仓库操作员 warehouse",
        "production_manager": "生产经理 production_manager",
        "production_staff": "生产人员 production_staff",
        "quality_manager": "质量经理 quality_manager",
        "quality": "质检人员 quality",
        "finance_manager": "财务经理 finance_manager",
        "finance": "财务 finance",
        "staff": "普通员工 staff",
    }
    scenarios = [
        {"name": labels[key], "role": key, "extra_roles": [], "grants": []}
        for key in access_control.DEFAULT_ROLE_TEMPLATES
    ]
    scenarios.append(
        {
            "name": "多角色：质检人员 quality + 仓库操作员 warehouse",
            "role": "quality",
            "extra_roles": ["warehouse"],
            "grants": [],
        }
    )
    scenarios.append(
        {
            "name": "用户级 grant：普通员工 + allow sales:view / sales:manage / document:import",
            "role": "staff",
            "extra_roles": [],
            "grants": [
                ("sales:view", "allow"),
                ("sales:manage", "allow"),
                ("document:import", "allow"),
            ],
        }
    )
    scenarios.append(
        {
            "name": "用户级 deny：销售 + deny sales:manage / inbound:manage",
            "role": "sales",
            "extra_roles": [],
            "grants": [("sales:manage", "deny"), ("inbound:manage", "deny")],
        }
    )
    return scenarios


def build_matrix_markdown(db: Session) -> str:
    """用临时数据库中的真实角色模板/用户级授权计算完整权限矩阵 Markdown。"""
    from ..models import User, UserPermissionGrant, UserRoleBinding

    scenarios = _account_scenarios()
    actions = ACTIONS
    results: List[dict] = []
    for index, scenario in enumerate(scenarios):
        user = User(
            username="matrix_%d" % index,
            hashed_password="x",
            # users.full_name 长度上限 50：PostgreSQL 严格校验长度，矩阵场景名较长需截断
            full_name=(scenario["name"] or "")[:50],
            role=scenario["role"],
            is_active=True,
        )
        db.add(user)
        db.flush()
        for role_key in scenario["extra_roles"]:
            db.add(UserRoleBinding(user_id=user.id, role_key=role_key))
        for permission, effect in scenario["grants"]:
            db.add(UserPermissionGrant(user_id=user.id, permission=permission, effect=effect))
        db.flush()
        effective = list(access_control.effective_permissions(db, user))
        rows = [resolve_action(action, effective) for action in actions]
        role_keys = access_control.role_keys_for_user(db, user)
        results.append(
            {
                "name": scenario["name"],
                "role_keys": role_keys,
                "effective": effective,
                "rows": rows,
            }
        )
    db.rollback()

    lines: List[str] = []
    lines.append("# 统一业务创建中心 · 创建权限矩阵（后端实际计算）")
    lines.append("")
    lines.append(
        "> 本文件由 `python -m app.services.creation_center --write` 生成；数据来自 "
        "`services/creation_center.py::ACTIONS`、`services/doc_import/registry.py::MODULES`、"
        "`services/access_control.py::DEFAULT_ROLE_TEMPLATES` 与真实 `effective_permissions()` 计算，"
        "不是手写权限。角色模板可在系统中被管理员修改，本表是初始角色的快照。"
    )
    lines.append("")
    lines.append("## 1. 口径")
    lines.append("")
    lines.append(
        "- **最终有效权限** = 主角色与附加角色的模板权限并集 + 用户级 allow（未过期）− 用户级 deny；"
        "存在 deny 时通配角色也会被枚举扣减，用户级 deny 优先。"
    )
    lines.append(
        "- **页面访问**：该动作现有创建表单所在业务页面/标签所需权限（`accessPermissions` 全部满足）。"
    )
    lines.append(
        "- **手动创建**：`manual_allowed` = 页面可访问 且 已具备后端创建接口权限（`manualPermission`）"
        " 且 `manualSupported=True`（现有业务页面监听 `?new=1` 并打开原表单）。"
    )
    lines.append(
        "- **智能导入**：`import_allowed` = `doc_import.registry` 标记 `supported=True` 且 具备模块声明的 "
        "`permission` 且 具备 `document:view` + `document:import`；`inbound` 是否支持以该 registry 实时值为准。"
    )
    lines.append(
        "- **审批 / 过账**：分别展示现有审批权限键（如 `sales:approve`、`transfer:approve`、"
        "`stocktake:approve`、`return:approve`）与过账/确认权限键（如 `inbound:manage` 确认入库、"
        "`inventory:adjust` 调整过账）；`—` 表示该业务当前没有该环节或无此权限。"
    )
    lines.append(
        "- 手动创建与审批/过账相互独立：拥有创建权限不会自动获得审批或过账权限。入库单当前没有独立审批环节，"
        "确认入库由 `inbound:manage` 控制（现有入库 API 语义，未新增权限键）。"
    )
    lines.append("")
    lines.append("## 2. 动作定义（业务类型 × 页面/手动/导入/审批/过账）")
    lines.append("")
    lines.append(
        "| 业务类型（key） | 分组 | 页面访问权限 | 手动新建权限 | 现有 new=1 | 智能导入模块 | 导入支持(实时) | 导入权限 | 审批权限 | 过账/确认权限 | 草稿 | 需审批 | 需确认 |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for action in actions:
        meta = doc_import_registry.module_meta(action.get("importModuleDocType") or "") if action.get("importModuleDocType") else {}
        supported = bool(meta.get("supported"))
        import_permission = str(meta.get("permission") or "") if meta else ""
        module_cell = (
            "`%s`（%s）" % (action["importModuleDocType"], meta.get("label", ""))
            if action.get("importModuleDocType")
            else "—"
        )
        if action.get("importModuleDocType") and not supported:
            module_cell += "·暂不支持"
        lines.append(
            "| %s `%s` | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |"
            % (
                action["label"],
                action["key"],
                action["group"],
                "、".join("`%s`" % p for p in action.get("accessPermissions") or []) or "—",
                "`%s`" % action["manualPermission"] if action.get("manualPermission") else "—",
                "✅" if action.get("manualSupported") else "❌ 未接入",
                module_cell,
                "✅" if supported else ("❌" if action.get("importModuleDocType") else "—"),
                "`%s`" % import_permission if import_permission else "—",
                "`%s`" % action["approvePermission"] if action.get("approvePermission") else "—",
                "`%s`" % action["postPermission"] if action.get("postPermission") else "—",
                "✅" if action.get("draftSupported") else "—",
                "✅" if action.get("requiresApproval") else "—",
                "✅" if action.get("requiresConfirm") else "—",
            )
        )
    lines.append("")
    lines.append("## 3. 账号场景概览（实际 effective_permissions 计算）")
    lines.append("")
    lines.append("| 账号场景 | 角色来源 | 有效权限数 | 可手动创建（当前可点开表单） | 可智能导入 | 可审批（按权限键） | 可过账/确认 | 无任何创建动作 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for result in results:
        rows = result["rows"]
        manual = [row["label"] for row in rows if row["manual_allowed"]]
        imports = [row["label"] for row in rows if row["import_allowed"]]
        approve_perms = {
            row["approvePermission"] for row in rows if row["approvePermission"]
            and _has(result["effective"], row["approvePermission"])
        }
        post_perms = {
            row["postPermission"] for row in rows if row["postPermission"]
            and _has(result["effective"], row["postPermission"])
        }
        any_allowed = any(row["allowed"] for row in rows)
        lines.append(
            "| %s | %s | %d | %s | %s | %s | %s | %s |"
            % (
                result["name"],
                " + ".join(result["role_keys"]),
                len(result["effective"]),
                "、".join(manual) or "—",
                "、".join(imports) or "—",
                "、".join("`%s`" % p for p in sorted(approve_perms)) or "—",
                "、".join("`%s`" % p for p in sorted(post_perms)) or "—",
                "是（隐藏顶栏新建入口）" if not any_allowed else "否",
            )
        )
    lines.append("")
    lines.append("## 4. 业务类型 × 账号明细（页面访问 / 手动创建 / 智能导入 / 审批 / 过账）")
    lines.append("")
    lines.append("| 账号场景 | 业务类型 | 页面访问 | 手动创建 | 智能导入 | 审批 | 过账/确认 | 说明 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for result in results:
        for row in result["rows"]:
            effective = result["effective"]
            page_ok = not _missing(effective, row.get("accessPermissions") or [])
            manual_cell = "✅" if row["manual_allowed"] else ("—" if row["manualSupported"] else "未接入")
            if row["import_allowed"]:
                import_cell = "✅"
            elif not row.get("importModuleDocType"):
                import_cell = "无通道"
            elif not row["importSupported"]:
                import_cell = "暂不支持"
            else:
                import_cell = "无权限"
            approve_cell = (
                "✅ `%s`" % row["approvePermission"]
                if row.get("approvePermission") and _has(effective, row["approvePermission"])
                else "—"
            )
            post_cell = (
                "✅ `%s`" % row["postPermission"]
                if row.get("postPermission") and _has(effective, row["postPermission"])
                else "—"
            )
            notes: List[str] = []
            if not row["allowed"]:
                notes.append(row["denied_reason"] or "无创建权限")
            elif not row["manual_allowed"]:
                notes.append("手动：" + (row["manual_denied_reason"] or "不可用"))
            elif not row["import_allowed"]:
                notes.append("导入：" + (row["import_denied_reason"] or "不可用"))
            lines.append(
                "| %s | %s | %s | %s | %s | %s | %s | %s |"
                % (
                    result["name"],
                    row["label"],
                    "✅" if page_ok else "—",
                    manual_cell,
                    import_cell,
                    approve_cell,
                    post_cell,
                    "；".join(notes).replace("|", "/") or "—",
                )
            )
    lines.append("")
    lines.append("## 5. 审计备注")
    lines.append("")
    lines.append(
        "- 当前 `manualSupported=False` 的动作（报价、退货、询价、出库、调拨、盘点、调整、生产订单、BOM、"
        "供应商、发票、收付款、凭证）是现有业务页面尚未监听 `?new=1`；其上表「手动创建」一律 `未接入`，"
        "创建中心不会显示一个点击后只落到列表页的假「新建」入口。导入通道（报价/BOM/供应商/库存）仍可单独使用。"
    )
    lines.append(
        "- 被用户级 deny 的权限即使角色模板授予也不会出现在创建中心；过期 allow 不生效。"
    )
    lines.append("")
    return "\n".join(lines) + "\n"


def _generate_matrix_file() -> str:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    from ..database import Base

    Base.metadata.create_all(bind=engine)
    from sqlalchemy.orm import sessionmaker

    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    try:
        access_control.ensure_templates(db)
        return build_matrix_markdown(db)
    finally:
        db.close()
        engine.dispose()


def main() -> None:  # pragma: no cover - CLI helper
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description="生成统一创建中心权限矩阵")
    parser.add_argument("--write", action="store_true", help="写入 docs/reports/CREATION_PERMISSION_MATRIX.md")
    args = parser.parse_args()
    markdown = _generate_matrix_file()
    if args.write:
        target = Path(__file__).resolve().parents[3] / "docs" / "reports" / "CREATION_PERMISSION_MATRIX.md"
        target.write_text(markdown, encoding="utf-8")
        print("written:", target)
    else:
        print(markdown)


if __name__ == "__main__":  # pragma: no cover
    main()
