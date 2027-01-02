"""后端导航目录：一级菜单 → 页面（标签）→ 页面内操作权限。

与前端 `router/routes.js` 的 route.name / meta.perm 保持一一对应：
- 登录后由 `/api/auth/menus` 返回当前用户可访问的菜单，前端按此渲染侧边栏；
- 菜单页面、业务中心标签与页面内入口的可见性由 `nav_mapping` 统一自动映射：
  只要用户拥有该页面/中心映射到的任意一项有效业务操作权限（含查看权限）即自动显示，
  管理员不再需要单独配置重复的「业务中心标签权限」；
- 操作权限（新增/编辑/审核/删除/导出/打印等）仍各自独立授权、独立校验。
"""
from __future__ import annotations

from typing import Callable, Dict, List, Set

from . import nav_mapping

# 操作权限中文名：前端标签权限树、账号权限页共用
PERMISSION_LABELS: Dict[str, str] = {
    "dashboard:view": "查看经营看板",
    "product:view": "查看商品",
    "product:manage": "维护商品",
    "inventory:view": "查看库存",
    "inventory:adjust": "库存调整/冻结",
    "transfer:view": "查看调拨",
    "transfer:approve": "审批库存调拨",
    "api:manage": "管理开放接口与系统配置",
    "transfer:manage": "调拨作业",
    "warehouse:manage": "仓库与库位维护",
    "customer:view": "查看客户",
    "customer:manage": "维护客户",
    "supplier:view": "查看供应商",
    "supplier:manage": "维护供应商",
    "sales:view": "查看销售订单",
    "sales:manage": "新建/修改销售订单",
    "sales:approve": "审核销售订单",
    "purchase:view": "查看采购订单",
    "purchase:manage": "新建/修改采购订单",
    "purchase:receive": "采购入库确认",
    "purchase:approve": "审核采购订单",
    "outbound:view": "查看出库单",
    "outbound:manage": "出库作业",
    "outbound:approve": "审核出库",
    "return:view": "查看退货",
    "return:manage": "处理退货",
    "return:approve": "审核退货",
    "requisition:view": "查看采购申请",
    "requisition:manage": "提交采购申请",
    "requisition:approve": "审核采购申请",
    "stocktake:view": "查看盘点",
    "stocktake:manage": "盘点作业",
    "stocktake:approve": "审核盘点",
    "inbound:view": "查看入库单",
    "inbound:manage": "入库作业",
    "bom:view": "查看 BOM",
    "bom:manage": "维护/审核 BOM",
    "production:view": "查看生产",
    "production:manage": "生产执行（领料/报工/完工）",
    "production:schedule": "生产排程",
    "production:issue": "生产领料",
    "production:approve": "生产审批",
    "quote:view": "查看报价",
    "quote:manage": "维护报价",
    "report:view": "查看报表",
    "template:view": "查看单据模板",
    "template:manage": "维护单据模板",
    "document:view": "查看智能单据",
    "document:manage": "维护智能单据",
    "document:generate": "生成单据",
    "document:recognize": "识别单据",
    "document:print": "打印单据",
    "document:import": "导入单据",
    "finance:view": "查看财务分析",
    "finance:manage": "财务处理",
    "ledger:view": "查看总账",
    "ledger:manage": "总账处理",
    "payable:view": "查看应付",
    "payable:manage": "付款处理",
    "payable:approve": "审核付款",
    "invoice:view": "查看发票",
    "invoice:manage": "维护发票",
    "bank:view": "查看银行对账",
    "bank:manage": "银行对账处理",
    "period:manage": "会计期间管理",
    "backup:manage": "数据备份",
    "ai:assist": "AI 经营助手",
    "ai:insight": "AI 智能分析",
    "ai:replenish": "AI 补货建议",
    "ai:forecast": "AI 需求预测",
    "ai:model:view": "查看 AI 模型",
    "ai:model:manage": "配置 AI 模型",
    "autonomous:view": "查看自动工作中心",
    "autonomous:manage": "配置自动工作中心",
    "order:intake": "客户订单接收",
    "order:confirm": "客户订单确认",
    "user:manage": "用户与权限管理",
    "audit:view": "查看审计日志",
    "notify:manage": "通知与系统设置",
    "automation:view": "查看自动化规则",
    "automation:manage": "维护自动化规则",
    "approval:manage": "审批规则管理",
    "credit:manage": "信用管理",
    "view:config:view": "查看显示配置",
    "view:config:manage": "维护显示配置",
    "view:print": "使用打印配置",
    "field:permission:manage": "字段权限管理",
    "consistency:view": "查看数据一致性",
    "consistency:manage": "处理数据一致性",
    "quality:view": "查看质量",
    "quality:manage": "质量检验处理",
    "quality:approve": "质量审批/放行",
    "onboarding:view": "查看企业初始化与数据迁移",
    "onboarding:import": "导入基础资料与 BOM",
    "onboarding:inventory": "导入库存期初",
    "onboarding:history": "迁移历史业务数据",
    "onboarding:finance": "导入与确认财务期初",
    "onboarding:review": "审核企业初始化",
    "onboarding:activate": "正式启用企业",
    "onboarding:rollback": "回滚迁移批次",
}

# 页面内操作权限：查看权限由页面 perm 控制，这里只列独立操作
PAGE_ACTIONS: Dict[str, List[str]] = {
    "sales-orders": ["sales:manage", "sales:approve", "outbound:manage", "document:print"],
    "quotations": ["quote:manage", "document:print"],
    "returns": ["return:manage", "return:approve"],
    "sales-center": ["quote:manage", "sales:manage", "sales:approve", "outbound:manage", "return:manage", "return:approve", "document:print"],
    "purchase-orders": ["purchase:manage", "purchase:receive", "purchase:approve", "document:print"],
    "requisitions": ["requisition:manage", "requisition:approve"],
    "inquiries": ["purchase:manage"],
    "purchase-center": ["requisition:manage", "requisition:approve", "purchase:manage", "purchase:receive", "purchase:approve", "document:print"],
    "suppliers": ["supplier:manage"],
    "customers": ["customer:manage"],
    "partner-center": ["customer:manage", "supplier:manage"],
    "boms": ["bom:manage"],
    "bom-workspace": ["bom:manage"],
    "bom-center": ["bom:manage"],
    "production": ["production:manage", "production:schedule", "production:approve"],
    "production-center": ["production:manage", "production:issue", "production:approve"],
    "quality": ["quality:manage", "quality:approve"],
    "products": ["product:manage"],
    "inventory": ["inventory:adjust"],
    "pro-inventory": ["inventory:adjust"],
    "inventory-center": ["inventory:adjust"],
    "warehouse-center": ["inbound:manage", "outbound:manage", "outbound:approve", "transfer:manage", "inventory:adjust", "stocktake:manage", "stocktake:approve", "warehouse:manage"],
    "inbounds": ["inbound:manage"],
    "outbounds": ["outbound:manage", "outbound:approve"],
    "transfers": ["transfer:manage"],
    "stock-adjustments": ["inventory:adjust"],
    "stocktakes": ["stocktake:manage", "stocktake:approve"],
    "finance": ["finance:manage", "report:view"],
    "receivables": ["finance:manage", "report:view"],
    "payables": ["payable:manage", "payable:approve"],
    "reconciliation": ["finance:manage"],
    "invoices": ["invoice:manage"],
    "three-way-match": ["invoice:manage"],
    "ledger": ["ledger:manage"],
    "tax-report": ["finance:manage"],
    "bank-reconciliation": ["bank:manage"],
    "finance-center": ["finance:manage", "report:view", "payable:manage", "payable:approve", "invoice:manage", "ledger:manage", "bank:manage"],
    "document-trace": ["document:manage"],
    "consistency": ["consistency:manage"],
    "reports": ["report:view", "document:print"],
    "document-center": ["document:manage", "document:generate", "document:print"],
    "document-import": ["document:import", "document:recognize"],
    "templates": ["template:manage", "document:print"],
    "view-config": ["view:config:manage", "field:permission:manage", "view:print"],
    "users": ["user:manage"],
    "system-center": [
        "user:manage",
        "audit:view",
        "notify:manage",
        "automation:manage",
        "finance:manage",
        "approval:manage",
        "credit:manage",
    ],
    "access-control": ["user:manage"],
    "data-scope": ["user:manage"],
    "approval-settings": ["approval:manage", "credit:manage"],
    "audit-logs": ["audit:view"],
    "backup": ["backup:manage"],
    "system-settings": ["notify:manage"],
    "feishu": ["notify:manage"],
    "warehouses": ["warehouse:manage"],
    "data-exchange": ["finance:manage"],
    "enterprise-onboarding": [
        "onboarding:import",
        "onboarding:inventory",
        "onboarding:history",
        "onboarding:finance",
        "onboarding:review",
        "onboarding:activate",
        "onboarding:rollback",
    ],
    "master-data": ["product:manage", "customer:manage", "supplier:manage"],
    "ai-center": ["ai:insight", "ai:model:manage"],
    "ai-models": ["ai:model:manage"],
    "ai-work-center": ["autonomous:manage"],
    "automations": ["automation:manage"],
    "ai-hub": ["ai:insight", "ai:assist", "ai:model:manage", "autonomous:manage", "automation:manage", "document:import", "document:recognize"],
}

# 一级菜单 → 页面；perm/perms_any 与前端路由一致
NAV_GROUPS: List[dict] = [
    {
        "name": "经营工作台",
        "hint": "每天从这里开始",
        "pages": [
            {"name": "dashboard", "title": "经营看板", "perm": "dashboard:view"},
            {"name": "my-workbench", "title": "我的工作台", "perm": ""},
            {"name": "decision-center", "title": "经营驾驶舱", "perm": "finance:view"},
            {"name": "inbox", "title": "消息中心", "perm": ""},
            {
                "name": "approvals",
                "title": "待办审批",
                "perms_any": [
                    "sales:approve",
                    "purchase:approve",
                    "outbound:approve",
                    "return:approve",
                    "payable:approve",
                    "requisition:approve",
                    "stocktake:approve",
                    "transfer:approve",
                ],
            },
            {"name": "reports", "title": "报表中心", "perm": "report:view"},
            {"name": "document-trace", "title": "业务追溯", "perm": "document:view"},
            {"name": "consistency", "title": "数据一致性", "perm": "consistency:view"},
            {"name": "pipeline-board", "title": "链路看板", "perms_any": ["sales:view", "report:view"]},
            {"name": "workflow-overview", "title": "业务流程总览", "perm": "dashboard:view"},
        ],
    },
    {
        "name": "销售管理",
        "hint": "报价、订单、出库与退货",
        "pages": [
            {"name": "sales-center", "title": "销售中心", "perms_any": ["quote:view", "sales:view", "outbound:view", "return:view"]},
        ],
    },
    {
        "name": "客户与供应商",
        "hint": "客户、供应商与联系人",
        "pages": [
            {"name": "partner-center", "title": "客户与供应商中心", "perms_any": ["customer:view", "supplier:view"]},
        ],
    },
    {
        "name": "采购管理",
        "hint": "申请、询价、下单、入库结算",
        "pages": [
            {"name": "purchase-center", "title": "采购中心", "perms_any": ["requisition:view", "purchase:view", "inbound:view"]},
        ],
    },
    {
        "name": "BOM 与工程",
        "hint": "物料清单、版本与成本",
        "pages": [
            {"name": "bom-center", "title": "BOM 中心", "perm": "bom:view"},
        ],
    },
    {
        "name": "生产管理",
        "hint": "生产订单与协同排程",
        "pages": [
            {"name": "production-center", "title": "生产中心", "perm": "production:view"},
        ],
    },
    {
        "name": "质量管理",
        "hint": "来料、过程、成品与不合格品",
        "pages": [{"name": "quality", "title": "质量管理", "perm": "quality:view"}],
    },
    {
        "name": "库存仓储",
        "hint": "商品、库存、仓储作业与盘点",
        "pages": [
            {"name": "products", "title": "商品管理", "perm": "product:view"},
            {"name": "inventory-center", "title": "库存中心", "perm": "inventory:view"},
            {"name": "warehouse-center", "title": "仓储中心", "perms_any": ["inbound:view", "transfer:view", "inventory:view", "stocktake:view", "warehouse:manage"]},
        ],
    },
    {
        "name": "财务管理",
        "hint": "分析、应收、应付、总账",
        "pages": [
            {"name": "finance-center", "title": "财务中心", "perms_any": ["finance:view", "payable:view", "invoice:view", "ledger:view", "bank:view"]},
        ],
    },
    {
        "name": "企业管理",
        "hint": "企业初始化、数据迁移、基础资料与模板",
        "pages": [
            {"name": "enterprise-onboarding", "title": "企业初始化与数据迁移", "perms_any": ["onboarding:view", "onboarding:import", "onboarding:inventory", "onboarding:history", "onboarding:finance", "onboarding:review", "onboarding:activate", "onboarding:rollback"]},
            {"name": "master-data", "title": "基础资料中心", "perm": "product:view"},
            {"name": "document-center", "title": "智能单据中心", "perm": "document:view"},
            {"name": "view-config", "title": "个性化与显示配置", "perm": "view:config:view"},
            {"name": "templates", "title": "单据模板", "perm": "template:view"},
            {"name": "data-exchange", "title": "数据交换", "perm": "finance:view"},
        ],
    },
    {
        "name": "AI 智能中心",
        "hint": "AI 助手、模型与自动化",
        "pages": [
            {"name": "ai-hub", "title": "AI 智能中心", "perms_any": ["ai:insight", "ai:assist", "autonomous:view", "ai:model:view", "dashboard:view", "automation:view", "document:view"]},
        ],
    },
    {
        "name": "系统设置",
        "hint": "用户、权限、审批与备份",
        "pages": [
            {
                "name": "system-center",
                "title": "系统管理中心",
                "perms_any": [
                    "user:manage",
                    "audit:view",
                    "notify:manage",
                    "automation:view",
                    "finance:view",
                    "approval:manage",
                    "credit:manage",
                ],
            },
        ],
    },
]


def _page_allowed(page: dict, has_perm: Callable[[str], bool]) -> bool:
    """菜单页面可见性由统一映射自动计算：拥有任意映射到的有效操作权限即可见。"""
    mapped = nav_mapping.permissions_for_menu(page["name"])
    if mapped:
        return any(has_perm(item) for item in mapped)
    perm = (page.get("perm") or "").strip()
    if perm and has_perm(perm):
        return True
    any_list = page.get("perms_any") or []
    if any(has_perm(item) for item in any_list):
        return True
    return not perm and not any_list


def _page_permission_meta(page: dict) -> dict:
    """返回页面的自动映射元数据：菜单不再依赖单独的标签可见权限。"""
    mapped = sorted(nav_mapping.permissions_for_menu(page["name"]))
    if mapped:
        return {
            "perm": "",
            "perms_any": mapped,
            "center_key": nav_mapping.center_key_for_menu(page["name"]),
            "auto_visible": True,
        }
    return {
        "perm": page.get("perm", ""),
        "perms_any": page.get("perms_any", []),
        "center_key": nav_mapping.center_key_for_menu(page["name"]),
        "auto_visible": True,
    }


def _page_operations(page_name: str) -> List[dict]:
    """页面的全部可选业务操作权限（含查看权限），按统一映射去重。"""
    mapped = nav_mapping.permissions_for_menu(page_name)
    seen: Set[str] = set()
    operations: List[dict] = []
    for entry in nav_mapping.PERMISSION_CENTER_MAP:
        if entry["menu_key"] != page_name or not entry["enabled"]:
            continue
        perm = entry["permission_key"]
        if perm in seen:
            continue
        seen.add(perm)
        operations.append(
            {
                "permission": perm,
                "label": PERMISSION_LABELS.get(perm, perm),
                "operation_type": entry["operation_type"],
                "center_trigger": entry["center_trigger"],
            }
        )
    return operations


def _action_dict(page_name: str) -> List[dict]:
    return [
        {"permission": key, "label": PERMISSION_LABELS.get(key, key)}
        for key in PAGE_ACTIONS.get(page_name, [])
    ]


def menu_for(has_perm: Callable[[str], bool]) -> List[dict]:
    """按有效权限返回可访问菜单：没有授权的标签/页面不下发。"""
    groups: List[dict] = []
    for group in NAV_GROUPS:
        pages = [page for page in group["pages"] if _page_allowed(page, has_perm)]
        if not pages:
            continue
        group_pages = []
        for page in pages:
            meta = _page_permission_meta(page)
            mapped = nav_mapping.permissions_for_menu(page["name"])
            group_pages.append(
                {
                    "name": page["name"],
                    "title": page["title"],
                    **meta,
                    "trigger_permissions": [perm for perm in meta["perms_any"] if has_perm(perm)],
                    "actions": _action_dict(page["name"]),
                }
            )
        groups.append(
            {
                "name": group["name"],
                "hint": group.get("hint", ""),
                "pages": group_pages,
            }
        )
    return groups


def catalog() -> List[dict]:
    """完整导航与操作权限树，供管理员配置角色/账号。

    3.1 起页面节点不再提供独立的「菜单可见/标签权限」开关：页面与其操作权限
    统一由 nav_mapping 自动映射，管理员只需勾选业务操作权限。
    """
    return [
        {
            "name": group["name"],
            "hint": group.get("hint", ""),
            "pages": [
                {
                    "name": page["name"],
                    "title": page["title"],
                    "center_key": nav_mapping.center_key_for_menu(page["name"]),
                    "auto_visible": True,
                    "perm": page.get("perm", ""),
                    "perm_label": PERMISSION_LABELS.get(page.get("perm", ""), page.get("perm", "")),
                    "perms_any": page.get("perms_any", []),
                    "operations": _page_operations(page["name"]),
                    "actions": _action_dict(page["name"]),
                }
                for page in group["pages"]
            ],
        }
        for group in NAV_GROUPS
    ]
