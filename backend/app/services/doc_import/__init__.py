"""智能文档导入服务包。

文件解析 → AI/规则分类 → 字段映射 → 清洗 → 匹配 → 校验 → ERP 导入，
所有模块共用这一套引擎，避免在每个业务模块里重复实现文件识别。
"""
from __future__ import annotations

from . import (  # noqa: F401
    classifier,
    dispatcher,
    mapping,
    matching,
    normalize,
    parsers,
    registry,
    security,
    tasks,
    validation,
)

__all__ = [
    "classifier",
    "dispatcher",
    "mapping",
    "matching",
    "normalize",
    "parsers",
    "registry",
    "security",
    "tasks",
    "validation",
]
