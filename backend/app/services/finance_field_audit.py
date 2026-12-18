"""财务金额字段审计：区分金额、数量、比率/测量值和语义不明确字段。

数据库当前大量金额字段使用 Float。先做静态分类和迁移评估，不在本模块自动修改字段。
分类只依据模型列元数据，不读取业务数据；迁移前仍需对真实数据做尾差扫描。
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import List

from sqlalchemy import Float

from ..models import Base

MONEY = re.compile(
    r"(amount|price|cost|fee|total|revenue|profit|expense|balance|paid|payable|"
    r"receivable|income|value|tax|discount|limit|debit|credit)",
    re.I,
)
QUANTITY = re.compile(
    r"(qty|quantity|stock|sample|count|batch|required|issued|allocated|consumed|"
    r"damaged|scrapped|returned|reported|good|defect|rework|scrap|received|"
    r"qualified|unqualified|people|output|input|remaining|used|apply|approved|"
    r"overissue|capacity)",
    re.I,
)
RATE_OR_MEASUREMENT = re.compile(
    r"(rate|ratio|margin|confidence|efficiency|accuracy|aql|speed|_minutes$|"
    r"minutes$|_seconds$|seconds$|_hours$|hours$|range_|factor|score|multiplier|"
    r"percent)",
    re.I,
)
AMBIGUOUS = {
    ("prediction_snapshots", "predicted"),
    ("prediction_snapshots", "actual"),
    ("prediction_snapshots", "error"),
    ("decision_records", "actual_effect"),
}
QUANTITY_EXTRA = {("production_policies", "reorder_point")}
# PR #81 的工序报工新增工时列：单位是小时，不是金额；保持为测量值并固定分类。
TIME_MEASUREMENT_EXTRA = {
    ("production_step_reports", "std_hours"),
    ("production_step_reports", "actual_hours"),
}

CATEGORIES = ("money", "quantity", "rate_or_measurement", "ambiguous", "other_float")


@dataclass(frozen=True)
class FloatColumn:
    table: str
    column: str
    category: str

    @property
    def qualified(self) -> str:
        return f"{self.table}.{self.column}"


def classify_float_column(table: str, column: str) -> str:
    """按表/列名分类；显式例外优先于启发式，避免把税率或成本工时误判。"""
    key = (table, column)
    if key in AMBIGUOUS:
        return "ambiguous"
    if key in QUANTITY_EXTRA or QUANTITY.search(column):
        return "quantity"
    if key in TIME_MEASUREMENT_EXTRA:
        return "rate_or_measurement"
    if RATE_OR_MEASUREMENT.search(column):
        return "rate_or_measurement"
    if MONEY.search(column):
        return "money"
    return "other_float"


def scan_float_columns() -> List[FloatColumn]:
    """扫描全部 SQLAlchemy Float 列，返回分类结果。"""
    rows: List[FloatColumn] = []
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            if isinstance(column.type, Float):
                rows.append(
                    FloatColumn(
                        table=table.name,
                        column=column.name,
                        category=classify_float_column(table.name, column.name),
                    )
                )
    return rows


def summarize(rows: List[FloatColumn]) -> dict:
    counts = Counter(row.category for row in rows)
    return {
        "total": len(rows),
        "counts": {category: counts.get(category, 0) for category in CATEGORIES},
    }
