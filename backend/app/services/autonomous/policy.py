"""L1–L4 自动化等级与企业授权策略。

- L1 只给建议，不执行任何写操作；
- L2 自动处理（识别、匹配、校验、建草稿），不产生正式生效单据；
- L3 授权执行（低风险自动执行），超过金额/范围阈值转审批；
- L4 自主运营（授权范围内持续执行），异常仍进异常中心。

角色等级只决定「能否执行某级动作」，不改变业务权限：执行时依然走原有
`require_perm` / 服务层校验，自动化不能成为越权通道。
"""
from __future__ import annotations
from typing import Dict, Optional

from ...config import settings

LEVEL_ORDER = {"L1": 1, "L2": 2, "L3": 3, "L4": 4}

LEVEL_LABELS = {
    "L1": "AI 辅助（只给建议）",
    "L2": "AI 自动处理（识别/匹配/校验/草稿）",
    "L3": "AI 授权执行（低风险自动执行）",
    "L4": "AI 自主运营（授权范围内持续执行）",
}

ROLE_LEVELS = {
    "admin": "L4",
    "sales": "L2",
    "purchaser": "L3",
    "warehouse": "L3",
    "finance": "L2",
    "staff": "L1",
}

# 每类任务的默认等级与说明；新增任务类型时在这里登记
TASK_POLICIES: Dict[str, dict] = {
    "order.intake.extract": {
        "level": "L2",
        "label": "客户订单识别",
        "description": "解析文件、匹配客户商品、生成待确认订单，不建正式单据",
        "requires_confirmation": True,
    },
    "sales.order.followup": {
        "level": "L3",
        "label": "销售订单跨模块推进",
        "description": "建出库草稿、采购草稿、生产工单，不直接发货不直接付款",
        "requires_confirmation": False,
    },
    "stock.transfer.suggest": {
        "level": "L3",
        "label": "跨仓调拨建议",
        "description": "只生成建议任务，调拨单仍需人工确认",
        "requires_confirmation": True,
    },
    "purchase.supplier.missing": {
        "level": "L2",
        "label": "供应商缺失提醒",
        "description": "转人工维护供应关系，不自动选择供应商下单",
        "requires_confirmation": True,
    },
    "autonomous.plan": {
        "level": "L2",
        "label": "AI 任务规划",
        "description": "模型只产出计划，确定性引擎逐条校验后执行",
        "requires_confirmation": True,
    },
}

# 超过该金额的 L3 动作转审批（元）
def approval_amount() -> float:
    return float(getattr(settings, "AUTONOMOUS_APPROVAL_AMOUNT", 50000) or 50000)


def role_level(role: str) -> str:
    return ROLE_LEVELS.get(role or "", "L1")


def can_execute(level: str, role: str) -> bool:
    return LEVEL_ORDER.get(level, 4) <= LEVEL_ORDER.get(role_level(role), 1)


def needs_approval(level: str, role: str, amount: float = 0.0) -> bool:
    """是否需要人工审批/确认后执行。"""
    if level == "L1":
        return True
    if level in ("L2", "L3") and not can_execute(level, role):
        return True
    if level == "L3" and amount > approval_amount():
        return True
    return False


def policy_for_task(task_type: str) -> dict:
    policy = TASK_POLICIES.get(task_type)
    if policy is None:
        return {
            "level": "L2",
            "label": task_type,
            "description": "未登记策略，按 L2 处理",
            "requires_confirmation": True,
        }
    return {**policy, "level_label": LEVEL_LABELS.get(policy["level"], policy["level"])}


def describe() -> dict:
    return {
        "levels": [{"key": key, "label": LEVEL_LABELS[key]} for key in ("L1", "L2", "L3", "L4")],
        "roles": [{"role": role, "max_level": level, "label": LEVEL_LABELS.get(level, level)} for role, level in ROLE_LEVELS.items()],
        "tasks": [{"task_type": key, **policy_for_task(key)} for key in TASK_POLICIES],
        "approval_amount": approval_amount(),
    }
