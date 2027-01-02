"""金额精度守卫：所有金额语义列在落库前统一按「分」舍入。

背景（任务书 §5.2 / §5.3）：
- 数据库金额列仍是 Float，写入 12.3456 这类超过 2 位小数的值会导致
  「合计 = 明细之和」在分位上对不上，历史数据也容易出现尾差；
- 全量改 Numeric 需要重建表并迁移所有调用方，风险高于收益；
- 因此采用「存储边界统一舍入」方案：凡是名称命中金额语义的 Float 列，
  在 ORM flush 前统一 ROUND_HALF_UP 到 2 位小数，业务计算仍走
  `services.finance_calc`（Decimal 计算 + 分位换算）。

约定：
- 数值列清单由模型元数据推导（`money_columns`），不靠人工维护的白名单，
  新增金额列自动纳入，避免漏网；
- 税率、比率、数量、工时、评分等非金额字段由 `EXCLUDE_TOKENS` 排除；
- 只负责「写」：读取侧的舍入仍由 finance_calc 完成，避免二次舍入漂移。
"""
from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterable, List, Tuple

from sqlalchemy import Float, event, inspect
from sqlalchemy.orm import Session

from .. import models  # noqa: F401  导入以注册全部映射

CENT = Decimal("0.01")

# 金额语义词根：命中任意一个即视为金额列
MONEY_TOKENS = ("amount", "price", "cost", "debit", "credit", "profit", "revenue", "expense", "value")
# 非金额字段词根：税率、比率、数量、工时、评分等，即使包含金额词根也不舍入
EXCLUDE_TOKENS = (
    "rate",
    "ratio",
    "percent",
    "qty",
    "quantity",
    "confidence",
    "score",
    "efficiency",
    "factor",
    "multiplier",
    "hours",
    "minutes",
    "seconds",
    "count",
    "speed",
    "capacity",
    "batch",
    "level",
    "predicted",
    "range",
    "measure",
    "timeout",
    "aql",
    "yield",
    "usage",
)

# 高精度金额例外：AI 计费按 token 单价折算，单次成本常小于 1 分（如 0.00012），
# 按分舍入会直接归零，属于「精度不够」而不是「精度过高」，因此不做分位舍入。
EXEMPT_COLUMNS = {
    ("ai_usage_records", "cost"),
    ("ai_model_configs", "input_price_per_1k"),
    ("ai_model_configs", "output_price_per_1k"),
}

logger = logging.getLogger(__name__)

_columns_cache: List[Tuple[str, str]] | None = None
_mapper_cache: dict = {}


def is_money_name(name: str) -> bool:
    name = (name or "").lower()
    if not any(token in name for token in MONEY_TOKENS):
        return False
    # 排除词必须按「下划线分段」整段匹配：原实现用子串匹配，导致 discount_amount 里的
    # "discount" 命中了排除词 "count"，折扣金额长期漏掉按分舍入（质量提升 10.0 修复）。
    segments = [segment for segment in name.split("_") if segment]
    return not any(segment in EXCLUDE_TOKENS for segment in segments)


def money_columns() -> List[Tuple[str, str]]:
    """返回（表名, 列名）清单：模型元数据里所有金额语义的 Float 列。"""
    global _columns_cache
    if _columns_cache is not None:
        return _columns_cache
    result: List[Tuple[str, str]] = []
    for table in models.Base.metadata.sorted_tables:
        for column in table.columns:
            if not isinstance(column.type, Float) or not is_money_name(column.name):
                continue
            if (table.name, column.name) in EXEMPT_COLUMNS:
                continue
            result.append((table.name, column.name))
    _columns_cache = result
    return result


def quantize_money(value):
    """按「分」做 ROUND_HALF_UP；非法值原样返回，不吞掉程序错误。"""
    if value is None or isinstance(value, bool):
        return value
    try:
        return float(Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return value


def _money_attrs(obj) -> List[str]:
    """对象所属表的金额列（按 mapper 缓存，避免每次 flush 反射）。"""
    mapper = inspect(obj.__class__)
    key = mapper.class_
    cached = _mapper_cache.get(key)
    if cached is None:
        table = mapper.local_table
        cached = [
            column.key
            for column in table.columns
            if isinstance(column.type, Float)
            and is_money_name(column.name)
            and (table.name, column.name) not in EXEMPT_COLUMNS
        ]
        _mapper_cache[key] = cached
    return cached


def round_object_money(obj, attrs: Iterable[str] | None = None) -> int:
    """把对象上的金额属性就地舍入到分，返回实际改动的字段数。"""
    changed = 0
    for attr in attrs if attrs is not None else _money_attrs(obj):
        if not hasattr(obj, attr):
            continue
        current = getattr(obj, attr)
        if current is None:
            continue
        rounded = quantize_money(current)
        if rounded != current:
            setattr(obj, attr, rounded)
            changed += 1
    return changed


@event.listens_for(Session, "before_flush")
def _round_money_before_flush(session: Session, _flush_context, _instances) -> None:
    """统一入口：任何 ORM 写入前把金额列舍入到分。

    只处理 new/dirty 对象；被修改的属性会再次进入 dirty，但值已稳定，
    不会造成无限循环（舍入是幂等的）。
    """
    for obj in list(session.new) + list(session.dirty):
        try:
            round_object_money(obj)
        except Exception:  # pragma: no cover - 防御性：舍入失败不阻断业务写入
            logger.exception("金额舍入失败：%s", type(obj).__name__)
