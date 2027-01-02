"""业务操作权限 → 业务中心 / 菜单 / 页面路由 的统一自动映射（唯一权威配置）。

设计原则（权限与导航自动联动）：
- 管理员只需要授予员工实际需要的业务操作权限（含查看权限）；
- 业务中心、左侧菜单、顶部标签、业务中心内部标签的可见性全部由本映射自动计算；
- 不再需要单独维护「业务中心标签权限」，旧的 view 权限只作为业务操作权限之一参与映射，
  不再作为独立的导航展示开关；
- 一个权限可以显式映射到多个页面（跨中心公共权限），但必须逐条登记，不做前缀猜测；
- 未在 ALL_PERMISSIONS 中登记的权限会被审计为 unknown，未覆盖的权限会被审计为 unmapped。

映射条目字段：
    permission_key  现有业务操作权限标识（必须来自 permissions.ALL_PERMISSIONS）
    center_key      所属业务中心 / 导航单元标识
    route_key       对应页面 / 内部标签路由标识
    menu_key        对应左侧菜单页面名（nav.NAV_GROUPS 中的 page.name）
    operation_type  操作类型（view/manage/approve/receive/...）
    enabled         是否启用该映射
    center_trigger  该权限是否触发所属业务中心 / 菜单显示（跨中心只读引用时为 False）
"""
from __future__ import annotations

from typing import Callable, Dict, Iterable, List, Set

# 业务中心定义：每个中心包含菜单页面与内部标签（tab）及触发标签显示的权限集合。
CENTER_DEFINITIONS: List[dict] = [
    {
        "center_key": "sales",
        "title": "销售中心",
        "menu_key": "sales-center",
        "route_key": "sales-center",
        "group": "销售管理",
        "tabs": [
            {"tab_key": "quotes", "title": "销售报价", "route_key": "quotations", "permissions": ["quote:view", "quote:manage"]},
            {
                "tab_key": "orders",
                "title": "销售订单",
                "route_key": "sales-orders",
                "permissions": ["sales:view", "sales:manage", "sales:approve", "order:intake", "order:confirm"],
            },
            {
                "tab_key": "outbounds",
                "title": "销售出库",
                "route_key": "outbounds",
                "permissions": ["outbound:view", "outbound:manage", "outbound:approve"],
            },
            {"tab_key": "returns", "title": "退货管理", "route_key": "returns", "permissions": ["return:view", "return:manage", "return:approve"]},
        ],
    },
    {
        "center_key": "partner",
        "title": "客户与供应商中心",
        "menu_key": "partner-center",
        "route_key": "partner-center",
        "group": "客户与供应商",
        "tabs": [
            {"tab_key": "customers", "title": "客户管理", "route_key": "customers", "permissions": ["customer:view", "customer:manage"]},
            {"tab_key": "suppliers", "title": "供应商管理", "route_key": "suppliers", "permissions": ["supplier:view", "supplier:manage"]},
        ],
    },
    {
        "center_key": "purchase",
        "title": "采购中心",
        "menu_key": "purchase-center",
        "route_key": "purchase-center",
        "group": "采购管理",
        "tabs": [
            {
                "tab_key": "requisitions",
                "title": "采购申请",
                "route_key": "requisitions",
                "permissions": ["requisition:view", "requisition:manage", "requisition:approve"],
            },
            {
                "tab_key": "inquiries",
                "title": "采购询价",
                "route_key": "purchase-inquiries",
                "permissions": ["purchase:view", "purchase:manage"],
            },
            {
                "tab_key": "orders",
                "title": "采购订单",
                "route_key": "purchase-orders",
                "permissions": ["purchase:view", "purchase:manage", "purchase:receive", "purchase:approve"],
            },
            {
                "tab_key": "settlement",
                "title": "入库结算明细",
                "route_key": "purchase-settlement",
                "permissions": ["inbound:view", "inbound:manage"],
                # 入库权限归属仓储中心，不单独触发采购中心显示
                "center_exclude": ["inbound:view", "inbound:manage"],
            },
        ],
    },
    {
        "center_key": "bom",
        "title": "BOM 中心",
        "menu_key": "bom-center",
        "route_key": "bom-center",
        "group": "BOM 与工程",
        "tabs": [
            {"tab_key": "list", "title": "BOM 清单", "route_key": "boms", "permissions": ["bom:view", "bom:manage"]},
            {"tab_key": "workspace", "title": "BOM 工作台", "route_key": "boms-workspace", "permissions": ["bom:view", "bom:manage"]},
        ],
    },
    {
        "center_key": "production",
        "title": "生产中心",
        "menu_key": "production-center",
        "route_key": "production-center",
        "group": "生产管理",
        "tabs": [
            {
                "tab_key": "orders",
                "title": "生产订单",
                "route_key": "production-orders",
                "permissions": [
                    "production:view",
                    "production:manage",
                    "production:schedule",
                    "production:issue",
                    "production:approve",
                ],
            },
            {
                "tab_key": "collab",
                "title": "生产协同",
                "route_key": "production-collab",
                "permissions": [
                    "production:view",
                    "production:manage",
                    "production:schedule",
                    "production:issue",
                    "production:approve",
                ],
            },
        ],
    },
    {
        "center_key": "quality",
        "title": "质量管理",
        "menu_key": "quality",
        "route_key": "quality",
        "group": "质量管理",
        "tabs": [
            {
                "tab_key": "quality",
                "title": "质量管理",
                "route_key": "quality",
                "permissions": ["quality:view", "quality:manage", "quality:approve"],
            },
        ],
    },
    {
        "center_key": "inventory",
        "title": "库存中心",
        "menu_key": "inventory-center",
        "route_key": "inventory-center",
        "group": "库存仓储",
        "tabs": [
            {"tab_key": "overview", "title": "库存总览", "route_key": "inventory", "permissions": ["inventory:view", "inventory:adjust"]},
            {
                "tab_key": "detail",
                "title": "库存明细",
                "route_key": "inventory-detail",
                "permissions": ["inventory:view", "inventory:adjust"],
            },
            {
                "tab_key": "alert",
                "title": "库存预警",
                "route_key": "inventory-alerts",
                "permissions": ["inventory:view", "inventory:adjust"],
            },
            {
                "tab_key": "trace",
                "title": "批次追溯",
                "route_key": "inventory-trace",
                "permissions": ["inventory:view", "inventory:adjust"],
            },
        ],
    },
    {
        "center_key": "warehouse",
        "title": "仓储中心",
        "menu_key": "warehouse-center",
        "route_key": "warehouse-center",
        "group": "库存仓储",
        "tabs": [
            {"tab_key": "inbounds", "title": "入库单", "route_key": "inbounds", "permissions": ["inbound:view", "inbound:manage"]},
            {
                "tab_key": "transfers",
                "title": "库存调拨",
                "route_key": "stock-transfers",
                "permissions": ["transfer:view", "transfer:manage", "transfer:approve"],
            },
            {
                "tab_key": "adjustments",
                "title": "库存调整",
                "route_key": "stock-adjustments",
                "permissions": ["inventory:view", "inventory:adjust"],
                # 库存权限归属库存中心，不单独触发仓储中心显示
                "center_exclude": ["inventory:view", "inventory:adjust"],
            },
            {
                "tab_key": "stocktakes",
                "title": "库存盘点",
                "route_key": "stocktakes",
                "permissions": ["stocktake:view", "stocktake:manage", "stocktake:approve"],
            },
            {"tab_key": "warehouses", "title": "仓库与库位", "route_key": "warehouses", "permissions": ["warehouse:manage"]},
        ],
    },
    {
        "center_key": "finance",
        "title": "财务中心",
        "menu_key": "finance-center",
        "route_key": "finance-center",
        "group": "财务管理",
        "tabs": [
            {
                "tab_key": "finance",
                "title": "财务分析",
                "route_key": "finance-analysis",
                "permissions": ["finance:view", "finance:manage", "period:manage"],
            },
            {
                "tab_key": "receivables",
                "title": "应收与对账",
                "route_key": "receivables",
                "permissions": ["finance:view", "finance:manage"],
            },
            {
                "tab_key": "payables",
                "title": "应付与付款",
                "route_key": "payables",
                "permissions": ["payable:view", "payable:manage", "payable:approve"],
            },
            {
                "tab_key": "reconciliation",
                "title": "对账总览",
                "route_key": "reconciliation",
                "permissions": ["finance:view", "finance:manage"],
            },
            {"tab_key": "invoices", "title": "发票管理", "route_key": "invoices", "permissions": ["invoice:view", "invoice:manage"]},
            {
                "tab_key": "three-way-match",
                "title": "发票三单匹配",
                "route_key": "three-way-match",
                "permissions": ["invoice:view", "invoice:manage"],
            },
            {"tab_key": "ledger", "title": "总账与报表", "route_key": "ledger", "permissions": ["ledger:view", "ledger:manage"]},
            {"tab_key": "tax-report", "title": "税务报表", "route_key": "tax-report", "permissions": ["finance:view", "finance:manage"]},
            {
                "tab_key": "bank-reconciliation",
                "title": "银行对账",
                "route_key": "bank-reconciliation",
                "permissions": ["bank:view", "bank:manage", "finance:view"],
            },
        ],
    },
    {
        "center_key": "ai",
        "title": "AI 智能中心",
        "menu_key": "ai-hub",
        "route_key": "ai-hub",
        "group": "AI 智能中心",
        "tabs": [
            {
                "tab_key": "insights",
                "title": "AI 经营分析",
                "route_key": "ai-insights",
                "permissions": ["ai:insight", "ai:replenish", "ai:forecast"],
            },
            {"tab_key": "assistant", "title": "AI 助手", "route_key": "ai-assistant", "permissions": ["ai:assist"]},
            {
                "tab_key": "work",
                "title": "AI 自动工作",
                "route_key": "ai-work",
                "permissions": ["autonomous:view", "autonomous:manage"],
            },
            {
                "tab_key": "models",
                "title": "AI 模型中心",
                "route_key": "ai-models",
                "permissions": ["ai:model:view", "ai:model:manage"],
            },
            {
                "tab_key": "risk",
                "title": "风险预警",
                "route_key": "risk-radar",
                "permissions": ["dashboard:view", "ai:insight"],
                # 经营看板权限归属经营工作台，不单独触发 AI 智能中心
                "center_exclude": ["dashboard:view"],
            },
            {
                "tab_key": "automations",
                "title": "自动化规则",
                "route_key": "automation-rules",
                "permissions": ["automation:view", "automation:manage"],
            },
            {
                "tab_key": "document-import",
                "title": "智能文档导入",
                "route_key": "document-import",
                "permissions": ["document:view", "document:import"],
                # 单据权限归属智能单据中心，不单独触发 AI 智能中心
                "center_exclude": ["document:view", "document:import"],
            },
        ],
    },
    {
        "center_key": "system",
        "title": "系统管理中心",
        "menu_key": "system-center",
        "route_key": "system-center",
        "group": "系统设置",
        "tabs": [
            {"tab_key": "users", "title": "用户管理", "route_key": "users", "permissions": ["user:manage"]},
            {"tab_key": "access-control", "title": "角色权限", "route_key": "access-control", "permissions": ["user:manage"]},
            {"tab_key": "data-scope", "title": "数据范围", "route_key": "data-scope", "permissions": ["user:manage"]},
            {"tab_key": "audit-logs", "title": "审计日志", "route_key": "audit-logs", "permissions": ["audit:view"]},
            {
                "tab_key": "system-settings",
                "title": "系统配置",
                "route_key": "system-settings",
                "permissions": ["notify:manage", "api:manage"],
            },
            {
                "tab_key": "automation",
                "title": "自动化管理",
                "route_key": "system-automation",
                "permissions": ["automation:view", "automation:manage"],
            },
            {
                "tab_key": "data-exchange",
                "title": "数据交换",
                "route_key": "data-exchange-tab",
                "permissions": ["finance:view"],
                # 财务查看权限归属财务中心，不单独触发系统管理中心
                "center_exclude": ["finance:view"],
            },
            {
                "tab_key": "approval-settings",
                "title": "审批与信用",
                "route_key": "approval-settings",
                "permissions": ["approval:manage", "credit:manage"],
            },
            {
                "tab_key": "backup",
                "title": "备份与恢复",
                "route_key": "backup",
                "permissions": ["user:manage", "backup:manage"],
            },
            {"tab_key": "setup-center", "title": "初始化向导", "route_key": "setup-center", "permissions": ["user:manage"]},
        ],
    },
]

# 非业务中心的独立页面 / 导航单元：同样纳入统一映射，保证所有菜单都由操作权限自动生成。
STANDALONE_PAGES: List[dict] = [
    {"center_key": "dashboard", "title": "经营看板", "menu_key": "dashboard", "route_key": "dashboard", "group": "经营工作台", "permissions": {"dashboard:view": "view"}},
    {"center_key": "my-workbench", "title": "我的工作台", "menu_key": "my-workbench", "route_key": "my-workbench", "group": "经营工作台", "permissions": {}},
    {"center_key": "decision-center", "title": "经营驾驶舱", "menu_key": "decision-center", "route_key": "decision-center", "group": "经营工作台", "permissions": {"finance:view": "view"}},
    {"center_key": "inbox", "title": "消息中心", "menu_key": "inbox", "route_key": "inbox", "group": "经营工作台", "permissions": {}},
    {
        "center_key": "approvals",
        "title": "待办审批",
        "menu_key": "approvals",
        "route_key": "approvals",
        "group": "经营工作台",
        # 与 approval_flow.DEFAULT_PERMISSIONS 的各单据审批权限保持一致：
        # 拥有任一单据审批权限的角色都能进入待办审批处理自己的待办
        "permissions": {
            "sales:approve": "approve",
            "purchase:approve": "approve",
            "outbound:approve": "approve",
            "return:approve": "approve",
            "payable:approve": "approve",
            "requisition:approve": "approve",
            "stocktake:approve": "approve",
            "transfer:approve": "approve",
        },
    },
    {"center_key": "reports", "title": "报表中心", "menu_key": "reports", "route_key": "reports", "group": "经营工作台", "permissions": {"report:view": "view"}},
    {"center_key": "document-trace", "title": "业务追溯", "menu_key": "document-trace", "route_key": "document-trace", "group": "经营工作台", "permissions": {"document:view": "view"}},
    {"center_key": "consistency", "title": "数据一致性", "menu_key": "consistency", "route_key": "consistency", "group": "经营工作台", "permissions": {"consistency:view": "view", "consistency:manage": "manage"}},
    {"center_key": "pipeline-board", "title": "链路看板", "menu_key": "pipeline-board", "route_key": "pipeline-board", "group": "经营工作台", "permissions": {"sales:view": "view", "report:view": "view"}},
    {"center_key": "workflow-overview", "title": "业务流程总览", "menu_key": "workflow-overview", "route_key": "workflow-overview", "group": "经营工作台", "permissions": {"dashboard:view": "view"}},
    {"center_key": "products", "title": "商品管理", "menu_key": "products", "route_key": "products", "group": "库存仓储", "permissions": {"product:view": "view", "product:manage": "manage"}},
    {"center_key": "master-data", "title": "基础资料中心", "menu_key": "master-data", "route_key": "master-data", "group": "企业管理", "permissions": {"product:view": "view", "product:manage": "manage"}},
    {
        "center_key": "document-center",
        "title": "智能单据中心",
        "menu_key": "document-center",
        "route_key": "document-center",
        "group": "企业管理",
        "permissions": {
            "document:view": "view",
            "document:manage": "manage",
            "document:generate": "generate",
            "document:recognize": "recognize",
            "document:print": "print",
            "document:import": "import",
        },
    },
    {
        "center_key": "view-config",
        "title": "个性化与显示配置",
        "menu_key": "view-config",
        "route_key": "view-config",
        "group": "企业管理",
        "permissions": {
            "view:config:view": "view",
            "view:config:manage": "manage",
            "view:print": "print",
            "field:permission:manage": "manage",
        },
    },
    {"center_key": "templates", "title": "单据模板", "menu_key": "templates", "route_key": "templates", "group": "企业管理", "permissions": {"template:view": "view", "template:manage": "manage"}},
    {"center_key": "data-exchange", "title": "数据交换", "menu_key": "data-exchange", "route_key": "data-exchange", "group": "企业管理", "permissions": {"finance:view": "view"}},
    {
        "center_key": "enterprise-onboarding",
        "title": "企业初始化与数据迁移",
        "menu_key": "enterprise-onboarding",
        "route_key": "enterprise-onboarding",
        "group": "企业管理",
        "permissions": {
            "onboarding:view": "view",
            "onboarding:import": "manage",
            "onboarding:inventory": "manage",
            "onboarding:history": "manage",
            "onboarding:finance": "manage",
            "onboarding:review": "manage",
            "onboarding:activate": "manage",
            "onboarding:rollback": "manage",
        },
    },
]


def _operation_type(permission: str) -> str:
    suffix = permission.rsplit(":", 1)[-1]
    return {
        "view": "view",
        "manage": "manage",
        "approve": "approve",
        "receive": "receive",
        "confirm": "confirm",
        "intake": "intake",
        "adjust": "adjust",
        "issue": "issue",
        "schedule": "schedule",
        "print": "print",
        "import": "import",
        "generate": "generate",
        "recognize": "recognize",
        "backup": "backup",
    }.get(suffix, "operate")


def _build_entries() -> List[dict]:
    entries: List[dict] = []
    seen: Set[tuple] = set()

    def add(permission: str, center_key: str, route_key: str, menu_key: str, center_trigger: bool = True, operation_type: str = "") -> None:
        key = (permission, center_key, route_key, menu_key)
        if key in seen:
            return
        seen.add(key)
        entries.append(
            {
                "permission_key": permission,
                "center_key": center_key,
                "route_key": route_key,
                "menu_key": menu_key,
                "operation_type": operation_type or _operation_type(permission),
                "enabled": True,
                "center_trigger": bool(center_trigger),
            }
        )

    for center in CENTER_DEFINITIONS:
        for tab in center.get("tabs", []):
            excluded = set(tab.get("center_exclude") or [])
            for perm in tab.get("permissions", []):
                add(perm, center["center_key"], tab["route_key"], center["menu_key"], perm not in excluded)
    for page in STANDALONE_PAGES:
        for perm, op_type in (page.get("permissions") or {}).items():
            add(perm, page["center_key"], page["route_key"], page["menu_key"], True, op_type)
    return entries


PERMISSION_CENTER_MAP: List[dict] = _build_entries()

_CENTER_BY_KEY: Dict[str, dict] = {center["center_key"]: center for center in CENTER_DEFINITIONS}
_CENTER_BY_MENU: Dict[str, dict] = {center["menu_key"]: center for center in CENTER_DEFINITIONS}
_STANDALONE_BY_MENU: Dict[str, dict] = {page["menu_key"]: page for page in STANDALONE_PAGES}


def mapping_entries() -> List[dict]:
    return [dict(entry) for entry in PERMISSION_CENTER_MAP]


def permissions_for_menu(menu_key: str) -> Set[str]:
    """菜单 / 业务中心页面的自动显示触发权限（跨中心只读权限不触发其它中心）。"""
    return {
        entry["permission_key"]
        for entry in PERMISSION_CENTER_MAP
        if entry["menu_key"] == menu_key and entry["enabled"] and entry["center_trigger"]
    }


def permissions_for_center(center_key: str) -> Set[str]:
    return {
        entry["permission_key"]
        for entry in PERMISSION_CENTER_MAP
        if entry["center_key"] == center_key and entry["center_trigger"]
    }


def permissions_for_route(route_key: str) -> Set[str]:
    return {entry["permission_key"] for entry in PERMISSION_CENTER_MAP if entry["route_key"] == route_key}


def center_key_for_menu(menu_key: str) -> str:
    if menu_key in _CENTER_BY_MENU:
        return _CENTER_BY_MENU[menu_key]["center_key"]
    if menu_key in _STANDALONE_BY_MENU:
        return _STANDALONE_BY_MENU[menu_key]["center_key"]
    return ""


def related_read_permissions(view_permission: str) -> Set[str]:
    """查看权限被更细的业务操作权限替代时的只读扩展集合。

    仅用于 `*:view` 只读接口：若用户拥有同一页面/路由上映射的其它业务操作权限
    （如 purchase:receive 与 purchase:view 同属 purchase-orders），允许其读取完成该操作
    所必需的只读数据；写入操作仍严格校验各自的业务操作权限，数据范围照常生效。
    """
    if not view_permission.endswith(":view"):
        return set()
    routes = {
        entry["route_key"]
        for entry in PERMISSION_CENTER_MAP
        if entry["permission_key"] == view_permission and entry["enabled"]
    }
    related: Set[str] = set()
    for entry in PERMISSION_CENTER_MAP:
        if entry["enabled"] and entry["route_key"] in routes and entry["permission_key"] != view_permission:
            related.add(entry["permission_key"])
    return related


def centers_catalog() -> List[dict]:
    """管理员配置页展示用的完整导航单元定义（不包含任何账号数据）。"""
    result: List[dict] = []
    for center in CENTER_DEFINITIONS:
        tabs = []
        for tab in center.get("tabs", []):
            excluded = set(tab.get("center_exclude") or [])
            tabs.append(
                {
                    "tab_key": tab["tab_key"],
                    "title": tab["title"],
                    "route_key": tab["route_key"],
                    "permissions": list(tab.get("permissions", [])),
                    "center_permissions": [p for p in tab.get("permissions", []) if p not in excluded],
                }
            )
        all_center_perms: List[str] = []
        for tab in tabs:
            for perm in tab["center_permissions"]:
                if perm not in all_center_perms:
                    all_center_perms.append(perm)
        result.append(
            {
                "center_key": center["center_key"],
                "title": center["title"],
                "menu_key": center["menu_key"],
                "route_key": center["route_key"],
                "group": center["group"],
                "kind": "center",
                "permissions": all_center_perms,
                "tabs": tabs,
            }
        )
    for page in STANDALONE_PAGES:
        result.append(
            {
                "center_key": page["center_key"],
                "title": page["title"],
                "menu_key": page["menu_key"],
                "route_key": page["route_key"],
                "group": page["group"],
                "kind": "page",
                "permissions": list((page.get("permissions") or {}).keys()),
                "tabs": [],
            }
        )
    return result


def _tab_visible(
    tab_perms: List[str],
    has_perm: Callable[[str], bool],
    has_deny: Callable[[str], bool],
) -> bool:
    """内部标签是否可访问：与后端只读接口校验（deps._has_perm_with_read_extension）同口径。

    - 有查看权限直接可访问；
    - 查看权限未授予但未被显式收回时，同页面其它业务操作权限可只读访问（支持部分权限场景）；
    - 查看权限被用户级显式 deny 收回时，即使仍持有同页面其它操作权限也隐藏标签，
      避免展示一个所有读取接口都会 403 的空标签。
    """
    if not tab_perms:
        return True
    view_perms = [perm for perm in tab_perms if perm.endswith(":view")]
    if not view_perms:
        return any(has_perm(perm) for perm in tab_perms)
    if any(has_perm(perm) for perm in view_perms):
        return True
    if all(has_deny(perm) for perm in view_perms):
        return False
    return any(has_perm(perm) for perm in tab_perms if not perm.endswith(":view"))


def center_visibility(
    has_perm: Callable[[str], bool],
    has_deny: Callable[[str], bool] = lambda _perm: False,
) -> List[dict]:
    """按最终有效权限计算每个业务中心 / 导航单元的可见性与触发权限。

    规则：中心存在至少一项有效授权权限（含查看与业务操作）即显示；
    没有任何相关有效权限即隐藏；只有部分权限时只开放获准的标签与功能。
    """
    result: List[dict] = []
    for unit in centers_catalog():
        perms = unit["permissions"]
        if not perms:
            visible = True
            triggers: List[str] = []
            granted: List[str] = []
        else:
            granted = [perm for perm in perms if has_perm(perm)]
            triggers = list(granted)
            visible = bool(granted)
        tabs = []
        for tab in unit["tabs"]:
            tab_perms = tab["permissions"]
            tab_granted = [perm for perm in tab_perms if has_perm(perm)]
            tabs.append(
                {
                    "tab_key": tab["tab_key"],
                    "title": tab["title"],
                    "route_key": tab["route_key"],
                    "visible": _tab_visible(tab_perms, has_perm, has_deny),
                    "granted_permissions": tab_granted,
                    "permissions": list(tab_perms),
                }
            )
        result.append(
            {
                "center_key": unit["center_key"],
                "title": unit["title"],
                "menu_key": unit["menu_key"],
                "route_key": unit["route_key"],
                "group": unit["group"],
                "kind": unit["kind"],
                "visible": visible,
                "trigger_permissions": triggers,
                "granted_operations": granted,
                "granted_count": len(granted),
                "total_count": len(perms),
                "ungranted_operations": [perm for perm in perms if perm not in granted],
                "tabs": tabs,
            }
        )
    return result


def audit_mapping(all_permissions: Iterable[str]) -> dict:
    """映射完整性审计：未映射权限、未知权限与重复条目必须显式暴露。"""
    known = set(all_permissions)
    mapped = {entry["permission_key"] for entry in PERMISSION_CENTER_MAP if entry["enabled"]}
    seen: Dict[tuple, int] = {}
    for entry in PERMISSION_CENTER_MAP:
        key = (entry["permission_key"], entry["menu_key"], entry["route_key"])
        seen[key] = seen.get(key, 0) + 1
    return {
        "total_permissions": len(known),
        "mapped_permissions": len(mapped & known),
        "unmapped_permissions": sorted(known - mapped),
        "unknown_permissions": sorted(mapped - known),
        "entry_count": len(PERMISSION_CENTER_MAP),
        "duplicate_entries": [list(key) for key, count in seen.items() if count > 1],
        "center_count": len(CENTER_DEFINITIONS),
        "page_count": len(STANDALONE_PAGES),
    }
