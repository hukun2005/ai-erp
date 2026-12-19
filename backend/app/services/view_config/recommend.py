"""岗位智能字段推荐：规则优先，AI 只做润色，最终仍是草稿。

- 规则来自真实岗位/角色与模块的真实字段目录，不自动开放敏感字段；
- 推荐结果还要按当前用户字段权限过滤一遍，岗位只决定「默认显示什么」，不提权；
- AI 可用时把规则草稿交给模型挑一遍，模型返回的字段同样要过权限校验；
- 任何情况下都返回可编辑草稿，用户确认后才走既有保存接口。
"""
from __future__ import annotations

from typing import Dict, List

from sqlalchemy.orm import Session

from ...models import User
from ...permissions import user_has_permission
from ..field_registry import catalog, service as field_service

# 岗位关键词 → 推荐字段 key（按业务模块）
POSITION_RULES: Dict[str, Dict[str, List[str]]] = {
    "sales_order": {
        "sales": [
            "order_no", "customer_name", "product_name", "quantity", "order_date",
            "status", "sales_owner",
        ],
        "finance": [
            "order_no", "customer_name", "total_amount", "avg_unit_price",
            "received_amount", "unreceived_amount",
        ],
        "warehouse": [
            "order_no", "product_sku", "product_name", "product_spec", "quantity",
            "unshipped_qty", "status",
        ],
        "production": [
            "order_no", "product_name", "quantity", "shipped_qty", "status",
        ],
        "management": [
            "order_no", "customer_name", "quantity", "total_amount", "status",
            "unreceived_amount", "approver",
        ],
    },
    "purchase_order": {
        "purchase": [
            "order_no", "supplier_name", "product_sku", "product_name", "quantity",
            "received_qty", "status",
        ],
        "finance": [
            "order_no", "supplier_name", "total_amount", "paid_amount",
            "unpaid_amount", "status",
        ],
        "warehouse": [
            "order_no", "supplier_name", "product_sku", "product_name",
            "unreceived_qty", "warehouse_name", "status",
        ],
        "management": [
            "order_no", "supplier_name", "quantity", "total_amount", "status",
            "unpaid_amount", "approver",
        ],
    },
    "inventory": {
        "warehouse": [
            "sku", "name", "spec", "unit", "stock_qty", "reserved_qty",
            "available_qty", "warehouse_name",
        ],
        "finance": ["sku", "name", "stock_qty", "cost_price", "avg_cost", "stock_value"],
        "purchase": ["sku", "name", "stock_qty", "safety_stock", "in_transit_qty"],
        "management": ["sku", "name", "category", "stock_qty", "available_qty", "status"],
    },
    "production_order": {
        "production": [
            "order_no", "product_name", "quantity", "reported_qty", "plan_start",
            "plan_end", "line_name", "status",
        ],
        "warehouse": [
            "order_no", "product_name", "product_sku", "bom_no", "issued_qty",
            "warehouse_name", "status",
        ],
        "finance": ["order_no", "product_name", "quantity", "material_cost", "total_cost", "status"],
        "management": [
            "order_no", "product_name", "quantity", "progress", "plan_end", "status",
        ],
    },
    "bom": {
        "production": [
            "bom_no", "product_name", "version", "item.product_sku", "item.product_name",
            "item.quantity", "item.unit", "status",
        ],
        "warehouse": [
            "bom_no", "item.product_sku", "item.product_name", "item.product_spec",
            "item.quantity", "item.unit",
        ],
        "finance": ["bom_no", "product_name", "material_cost_total", "unit_material_cost"],
        "management": ["bom_no", "product_name", "version", "status", "created_at"],
    },
}

# 岗位文本关键词 → 规则键
POSITION_KEYWORDS = [
    ("财务", "finance"),
    ("会计", "finance"),
    ("出纳", "finance"),
    ("仓", "warehouse"),
    ("库", "warehouse"),
    ("采购", "purchase"),
    ("供应", "purchase"),
    ("生产", "production"),
    ("车间", "production"),
    ("计划", "production"),
    ("销售", "sales"),
    ("业务", "sales"),
    ("经理", "management"),
    ("主管", "management"),
    ("管理", "management"),
    ("老板", "management"),
]

ROLE_TO_RULE = {
    "sales": "sales",
    "finance": "finance",
    "warehouse": "warehouse",
    "purchaser": "purchase",
    "admin": "management",
}


def rule_key_for(user: User, position: str = "") -> str:
    text = f"{position or ''}{user.position or ''}"
    for keyword, key in POSITION_KEYWORDS:
        if keyword in text:
            return key
    return ROLE_TO_RULE.get(user.role, "management")


def recommend(
    db: Session, user: User, module_key: str, position: str = "", use_ai: bool = False
) -> dict:
    module = catalog.module_of(module_key)
    if not module:
        raise ValueError("业务模块未注册")
    if not field_service.module_access(user, module_key):
        raise PermissionError(f"当前角色无此业务模块权限（{module['permission']}）")

    rule_key = rule_key_for(user, position)
    rules = POSITION_RULES.get(module_key, {})
    candidate_keys = rules.get(rule_key) or rules.get("management") or catalog.default_list(module_key)
    available = {field["field_key"]: field for field in field_service.user_fields(db, user, module_key)}
    header: List[str] = []
    items: List[str] = []
    dropped: List[str] = []
    for key in candidate_keys:
        field = available.get(key)
        if not field:
            dropped.append(key)
            continue
        if field["scope"] == "item":
            items.append(key)
        elif field["listable"] or field["detailable"]:
            header.append(key)
        else:
            dropped.append(key)

    if not header:
        header = [
            field["field_key"]
            for field in available.values()
            if field["scope"] == "header" and field["listable"]
        ][:10]

    notes = []
    if dropped:
        notes.append(
            f"已跳过 {len(dropped)} 个当前岗位无权或暂不可用的字段（{', '.join(sorted(set(dropped)))}）"
        )
    notes.append("推荐只决定默认展示字段，不改变任何数据权限；可继续手工调整后再保存")

    role_name = {
        "sales": "销售",
        "finance": "财务",
        "warehouse": "仓库",
        "purchase": "采购",
        "production": "生产",
        "management": "管理",
    }.get(rule_key, rule_key)

    result = {
        "ok": True,
        "source": "rule",
        "module_key": module_key,
        "position_rule": rule_key,
        "position_name": role_name,
        "name": f"{role_name}岗位 · {module['name']}视图",
        "header": header,
        "items": items,
        "notes": notes,
    }

    if use_ai and user_has_permission(user, "ai:assist"):
        from . import ai_assist

        prompt = (
            f"为{role_name}岗位创建{module['name']}视图，优先展示："
            + "、".join(
                available[key]["label"] for key in (header + items) if key in available
            )
        )
        try:
            draft = ai_assist.generate_draft(db, user, {"module_key": module_key, "prompt": prompt})
        except (PermissionError, ValueError):
            draft = {"ok": False}
        if draft.get("ok"):
            data = draft["draft"]
            allowed = available
            ai_header = [key for key in data.get("header") or [] if key in allowed and allowed[key]["scope"] == "header"]
            ai_items = [key for key in data.get("items") or [] if key in allowed and allowed[key]["scope"] == "item"]
            if ai_header or ai_items:
                result.update(
                    {
                        "source": "ai",
                        "name": data.get("name") or result["name"],
                        "header": ai_header or header,
                        "items": ai_items or items,
                    }
                )
                result["notes"] = notes + ["已由 AI 按岗位描述润色，字段仍按当前用户权限过滤"]
        else:
            result["notes"] = notes + ["AI 暂不可用，已返回规则推荐草稿"]
    return result


def position_options() -> List[dict]:
    return [
        {"key": "sales", "name": "销售", "modules": sorted(
            key for key, rules in POSITION_RULES.items() if "sales" in rules
        )},
        {"key": "finance", "name": "财务", "modules": sorted(
            key for key, rules in POSITION_RULES.items() if "finance" in rules
        )},
        {"key": "warehouse", "name": "仓库", "modules": sorted(
            key for key, rules in POSITION_RULES.items() if "warehouse" in rules
        )},
        {"key": "purchase", "name": "采购", "modules": sorted(
            key for key, rules in POSITION_RULES.items() if "purchase" in rules
        )},
        {"key": "production", "name": "生产", "modules": sorted(
            key for key, rules in POSITION_RULES.items() if "production" in rules
        )},
        {"key": "management", "name": "管理", "modules": sorted(
            key for key, rules in POSITION_RULES.items() if "management" in rules
        )},
    ]
