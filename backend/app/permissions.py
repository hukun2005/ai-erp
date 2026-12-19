"""角色与权限定义（RBAC）。

权限采用 `资源:动作` 形式，前端菜单、按钮和后端接口共用同一套 key。
`data_scope` 表示数据范围：all=全部数据，own=仅本人负责的数据。
"""
from __future__ import annotations
from typing import Dict, List, Set


ALL_PERMISSIONS = [
    "dashboard:view",
    "product:view",
    "product:manage",
    "inventory:view",
    "inventory:adjust",
    "transfer:view",
    "transfer:manage",
    "transfer:approve",
    "warehouse:manage",
    "customer:view",
    "customer:manage",
    "supplier:view",
    "supplier:manage",
    "sales:view",
    "sales:manage",
    "sales:approve",
    "purchase:view",
    "purchase:manage",
    "purchase:receive",
    "purchase:approve",
    "outbound:approve",
    "return:approve",
    "payable:approve",
    "requisition:approve",
    "stocktake:approve",
    "return:view",
    "return:manage",
    "stocktake:view",
    "stocktake:manage",
    "inbound:view",
    "inbound:manage",
    "outbound:view",
    "outbound:manage",
    "bom:view",
    "bom:manage",
    "production:view",
    "production:manage",
    "production:schedule",
    "production:issue",
    "production:approve",
    "quote:view",
    "quote:manage",
    "requisition:view",
    "requisition:manage",
    "report:view",
    "template:view",
    "template:manage",
    "document:view",
    "document:manage",
    "document:generate",
    "document:recognize",
    "document:print",
    "finance:view",
    "finance:manage",
    "ledger:view",
    "ledger:manage",
    "payable:view",
    "payable:manage",
    "invoice:view",
    "invoice:manage",
    "bank:view",
    "bank:manage",
    "period:manage",
    "backup:manage",
    "ai:assist",
    "ai:insight",
    "ai:replenish",
    "ai:forecast",
    "ai:model:view",
    "ai:model:manage",
    "autonomous:view",
    "autonomous:manage",
    "order:intake",
    "order:confirm",
    "user:manage",
    "audit:view",
    "notify:manage",
    "automation:view",
    "automation:manage",
    "approval:manage",
    "credit:manage",
    # 动态业务视图与打印配置中心
    "view:config:view",
    "view:config:manage",
    "view:print",
    "field:permission:manage",
    "document:view",
    "document:import",
    # 阶段二：数据一致性与审计中心
    "consistency:view",
    "consistency:manage",
    # 阶段三：质量管理体系
    "quality:view",
    "quality:manage",
    "quality:approve",
    # 扩展：开放 API 客户端管理
    "api:manage",
]

# 运行时可编辑的角色模板覆盖：由 services/access_control 在登录/权限变更时刷新。
# 未出现在这里的角色继续使用代码内置定义，保证老库与测试行为不变。
_ROLE_PERMISSION_OVERRIDES: Dict[str, List[str]] = {}
_ROLE_SCOPE_OVERRIDES: Dict[str, str] = {}


def apply_role_override(role: str, permissions: List[str], scope: str) -> None:
    _ROLE_PERMISSION_OVERRIDES[role] = list(permissions)
    _ROLE_SCOPE_OVERRIDES[role] = scope


def clear_role_override(role: str) -> None:
    _ROLE_PERMISSION_OVERRIDES.pop(role, None)
    _ROLE_SCOPE_OVERRIDES.pop(role, None)


def reset_role_overrides() -> None:
    """清空运行时覆盖，回落到代码内置角色；用于数据库重建或模板重新加载。"""
    _ROLE_PERMISSION_OVERRIDES.clear()
    _ROLE_SCOPE_OVERRIDES.clear()


def replace_role_overrides(permissions_by_role: Dict[str, List[str]], scopes: Dict[str, str]) -> None:
    """原子替换角色权限覆盖，避免刷新期间读到空字典或半套模板。"""
    global _ROLE_PERMISSION_OVERRIDES, _ROLE_SCOPE_OVERRIDES
    _ROLE_PERMISSION_OVERRIDES = {
        role: list(permissions or []) for role, permissions in permissions_by_role.items()
    }
    _ROLE_SCOPE_OVERRIDES = dict(scopes)


ROLE_DEFINITIONS: Dict[str, dict] = {
    "admin": {
        "name": "管理员",
        "color": "#6366f1",
        "description": "系统全部模块与用户管理权限",
        "permissions": ["*"],
        "data_scope": "all",
        "insight_types": ["*"],
        "ai_prompts": [
            "给我一些经营建议",
            "哪些商品需要补货？",
            "帮我预测下未来两周的销售",
            "有哪些客户可能流失？",
            "还有多少应付账款没付？",
            "最近的盘点有差异吗？",
        ],
    },
    "sales": {
        "name": "销售员",
        "color": "#0ea5e9",
        "description": "负责客户跟进与销售订单，可查看商品和库存余量",
        "permissions": [
            "dashboard:view",
            "product:view",
            "customer:view",
            "customer:manage",
            "sales:view",
            "sales:manage",
            "return:view",
            "return:manage",
            "quote:view",
            "quote:manage",
            "bom:view",
            "production:view",
            "transfer:view",
            "outbound:view",
            "template:view",
            "document:view",
            "document:generate",
            "document:recognize",
            "document:print",
            "document:import",
            "ai:assist",
            "ai:insight",
            "ai:forecast",
            "autonomous:view",
            "order:intake",
            "order:confirm",
            "view:config:view",
            "view:print",
        ],
        "data_scope": "own",
        "insight_types": ["trend", "best_seller", "customer", "workflow"],
        "ai_prompts": [
            "最近卖得最好的商品是什么？",
            "有哪些客户可能流失？",
            "帮我预测下未来两周的销售",
            "现在还有哪些待确认的订单？",
            "最近有哪些销售退货？",
        ],
    },
    "purchaser": {
        "name": "采购员",
        "color": "#f59e0b",
        "description": "负责供应商与采购订单，AI 主动给出补货建议",
        "permissions": [
            "dashboard:view",
            "product:view",
            "supplier:view",
            "supplier:manage",
            "purchase:view",
            "purchase:manage",
            "return:view",
            "return:manage",
            "requisition:view",
            "requisition:manage",
            "requisition:approve",
            "bom:view",
            "production:view",
            "report:view",
            "consistency:view",
            "quality:view",
            "transfer:view",
            "inbound:view",
            "outbound:view",
            "template:view",
            "document:view",
            "document:generate",
            "document:recognize",
            "document:print",
            "document:import",
            "ai:assist",
            "ai:insight",
            "ai:replenish",
            "ai:forecast",
            "autonomous:view",
            "view:config:view",
            "view:print",
        ],
        "data_scope": "own",
        "insight_types": ["stock", "slow_moving", "trend", "best_seller"],
        "ai_prompts": [
            "哪些商品需要补货？",
            "帮我生成补货方案",
            "哪些商品属于滞销库存？",
            "现在有哪些采购单待入库？",
            "最近有哪些采购退货？",
        ],
    },
    "warehouse": {
        "name": "仓管员",
        "color": "#10b981",
        "description": "负责库存盘点、出入库与采购入库确认",
        "permissions": [
            "dashboard:view",
            "product:view",
            "inventory:view",
            "inventory:adjust",
            "transfer:view",
            "transfer:manage",
            "purchase:view",
            "purchase:receive",
            "return:view",
            "return:manage",
            "stocktake:view",
            "stocktake:manage",
            "bom:view",
            "production:view",
            "production:manage",
            "production:schedule",
            "production:issue",
            "report:view",
            "consistency:view",
            "quality:view",
            "quality:manage",
            "inbound:view",
            "inbound:manage",
            "outbound:view",
            "outbound:manage",
            "template:view",
            "document:view",
            "document:generate",
            "document:recognize",
            "document:print",
            "document:import",
            "ai:assist",
            "ai:insight",
            "autonomous:view",
            "view:config:view",
            "view:print",
        ],
        "data_scope": "all",
        "insight_types": ["stock", "slow_moving", "workflow"],
        "ai_prompts": [
            "哪些商品库存不足？",
            "哪些商品积压卖不动？",
            "哪些采购单还没有入库？",
            "最近的盘点差异有哪些？",
        ],
    },
    "finance": {
        "name": "财务",
        "color": "#8b5cf6",
        "description": "负责营收成本核算、毛利与应收分析",
        "permissions": [
            "dashboard:view",
            "finance:view",
            "finance:manage",
            "product:view",
            "customer:view",
            "supplier:view",
            "sales:view",
            "sales:approve",
            "purchase:view",
            "purchase:approve",
            "outbound:approve",
            "return:approve",
            "payable:approve",
            "requisition:approve",
            "stocktake:approve",
            "transfer:view",
            "transfer:approve",
            "requisition:view",
            "bom:view",
            "production:view",
            "production:approve",
            "report:view",
            "return:view",
            "inbound:view",
            "outbound:view",
            "template:view",
            "document:view",
            "document:generate",
            "document:recognize",
            "document:print",
            "document:import",
            "payable:view",
            "payable:manage",
            "invoice:view",
            "invoice:manage",
            "bank:view",
            "bank:manage",
            "period:manage",
            "ledger:view",
            "consistency:view",
            "consistency:manage",
            "quality:view",
            "ledger:manage",
            "ai:assist",
            "ai:insight",
            "ai:forecast",
            "autonomous:view",
            "view:config:view",
            "view:print",
        ],
        "data_scope": "all",
        "insight_types": ["finance", "trend", "best_seller"],
        "ai_prompts": [
            "这个月的毛利情况怎么样？",
            "哪些客户还有应收未结？",
            "帮我预测下未来两周的销售额",
            "还有多少应付账款没付？",
            "给我一些经营建议",
        ],
    },
    "quality": {
        "name": "质检员",
        "color": "#14b8a6",
        "description": "负责来料、过程、成品与出货检验，登记不合格品处理",
        "permissions": [
            "dashboard:view",
            "product:view",
            "inventory:view",
            "purchase:view",
            "supplier:view",
            "production:view",
            "sales:view",
            "quality:view",
            "quality:manage",
            "report:view",
            "consistency:view",
            "document:view",
            "view:config:view",
        ],
        "data_scope": "all",
        "insight_types": ["stock", "workflow"],
        "ai_prompts": ["今天有哪些待检批次？", "哪些供应商的来料合格率最低？"],
    },
    "quality_manager": {
        "name": "质量主管",
        "color": "#0d9488",
        "description": "质量放行、让步接收、报废与 CAPA 关闭审批",
        "permissions": [
            "dashboard:view",
            "product:view",
            "inventory:view",
            "purchase:view",
            "supplier:view",
            "production:view",
            "sales:view",
            "quality:view",
            "quality:manage",
            "quality:approve",
            "report:view",
            "consistency:view",
            "consistency:manage",
            "document:view",
            "view:config:view",
        ],
        "data_scope": "all",
        "insight_types": ["stock", "workflow", "trend"],
        "ai_prompts": ["本月质量异常的主要原因是什么？", "哪些不合格品还没有处理完？"],
    },
}


def permissions_for(role: str) -> List[str]:
    if role in _ROLE_PERMISSION_OVERRIDES:
        perms = _ROLE_PERMISSION_OVERRIDES[role]
        return ALL_PERMISSIONS.copy() if "*" in perms else list(perms)
    definition = ROLE_DEFINITIONS.get(role)
    if not definition:
        return []
    perms = definition["permissions"]
    return ALL_PERMISSIONS.copy() if "*" in perms else list(perms)


def has_permission(role: str, permission: str) -> bool:
    if role in _ROLE_PERMISSION_OVERRIDES:
        perms = _ROLE_PERMISSION_OVERRIDES[role]
        return "*" in perms or permission in perms
    if role not in ROLE_DEFINITIONS:
        return False
    perms = ROLE_DEFINITIONS[role]["permissions"]
    return "*" in perms or permission in perms


def user_permissions(user) -> List[str]:
    """当前用户最终有效权限；优先使用认证时按数据库计算的快照（多角色+用户级授权）。

    对未经过 ``get_current_user`` 的历史调用（后台服务/测试直接传入数据库 User），
    回落到角色模板覆盖表，保持向后兼容；HTTP 请求路径一律使用快照，不再只认主角色。
    """
    cached = getattr(user, "_effective_permissions", None)
    if cached is not None:
        return list(cached)
    return permissions_for(getattr(user, "role", "") or "")


def user_has_permission(user, permission: str) -> bool:
    """判断用户是否具备最终有效权限（与 ``access_control.has_permission`` 同源）。"""
    if not permission:
        return True
    perms = user_permissions(user)
    return "*" in perms or permission in perms


def user_has_any_permission(user, permissions) -> bool:
    return any(user_has_permission(user, permission) for permission in (permissions or []))


def effective_role_keys(user) -> List[str]:
    """认证时解析出的全部角色 key（主角色 + 多角色绑定）；缺省仅主角色。"""
    keys = getattr(user, "_effective_role_keys", None)
    if keys is not None:
        return list(keys)
    role = getattr(user, "role", "") or ""
    return [role] if role else []


def sensitive_baseline_ok_for_user(user, group: str) -> bool:
    """敏感字段基线按「最终有效权限」判定：用户级 deny/多角色授权同样生效。"""
    required = SENSITIVE_BASELINE.get(group or "", ())
    if not required:
        return True
    perms = user_permissions(user)
    return "*" in perms or any(permission in perms for permission in required)


def can_view_cost(role: str) -> bool:
    """字段级权限：成本价/毛利属敏感字段，仅财务/采购/库存相关角色可见。

    销售角色即便能看商品与订单，也不应看到成本价；采购、仓管、财务、管理、超管可见。
    """
    return any(has_permission(role, p) for p in ("finance:view", "purchase:view", "inventory:view"))


# 敏感字段的系统基线：无论企业怎么配置字段权限，都必须先满足这里的角色权限。
# 这是安全底线，字段权限表只能在基线之上收紧，不能放开。
SENSITIVE_BASELINE: Dict[str, tuple] = {
    "cost": ("finance:view", "purchase:view", "inventory:view"),
    "price": ("sales:view", "purchase:view", "finance:view", "inventory:view"),
    "finance": ("finance:view", "ledger:view", "payable:view"),
    "bank": ("bank:view",),
    "hr": ("user:manage",),
}


def sensitive_baseline_ok(role: str, group: str) -> bool:
    """敏感字段基线校验：未声明分组的按「无限制」处理（字段本身已标记 sensitive）。"""
    required = SENSITIVE_BASELINE.get(group or "", ())
    if not required:
        return True
    return any(has_permission(role, permission) for permission in required)


def can_manage_field_permissions(role: str) -> bool:
    return has_permission(role, "field:permission:manage")


def can_manage_view_config(role: str) -> bool:
    return has_permission(role, "view:config:manage")



def insight_types_for(role: str) -> Set[str]:
    definition = ROLE_DEFINITIONS.get(role, {})
    types = definition.get("insight_types", [])
    if "*" in types:
        return {"*"}
    return set(types)


def data_scope(role: str) -> str:
    """all=可见全部数据；own=仅可见本人负责的数据。

    未知角色一律按 own 处理（失败关闭）：新增角色若忘记声明范围，
    宁可少看到数据，也不能让 `scope_owner` 返回 None 而放开全量查询。
    """
    if role in _ROLE_SCOPE_OVERRIDES:
        return _ROLE_SCOPE_OVERRIDES[role]
    return ROLE_DEFINITIONS.get(role, {}).get("data_scope", "own")


def owns_own_scope(role: str) -> bool:
    return data_scope(role) == "own"


def role_meta(role: str) -> dict:
    definition = ROLE_DEFINITIONS.get(role, {})
    scope = data_scope(role)
    return {
        "role": role,
        "name": definition.get("name", "未知角色"),
        "color": definition.get("color", "#6b7280"),
        "description": definition.get("description", ""),
        "permissions": permissions_for(role),
        "data_scope": scope,
        "data_scope_name": "仅本人数据" if scope == "own" else "全部数据",
        "ai_prompts": definition.get("ai_prompts", []),
    }
