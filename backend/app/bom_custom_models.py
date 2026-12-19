"""BOM 企业自定义字段与表格视图的独立数据表。

这些表只服务 BOM 工作空间：不改动既有 ``bom_items`` 等业务表结构，
旧库升级时由 ``ensure_schema()`` 的 ``Base.metadata.create_all`` 自动补建。
值单独存放在 JSON 文本列中，按字段定义做类型校验与权限过滤。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base
from .models import JSON, now


class BomCustomField(Base):
    """企业为 BOM 子件明细新增的字段定义。"""

    __tablename__ = "bom_custom_fields"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_bom_custom_field_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    code: Mapped[str] = mapped_column(String(64), index=True)
    label: Mapped[str] = mapped_column(String(80), default="")
    field_type: Mapped[str] = mapped_column(String(20), default="text")
    description: Mapped[str] = mapped_column(String(300), default="")
    options: Mapped[list] = mapped_column(JSON, default=list)
    default_value_json: Mapped[str] = mapped_column(Text, default="")
    required: Mapped[bool] = mapped_column(Boolean, default=False)
    editable: Mapped[bool] = mapped_column(Boolean, default=True)
    filterable: Mapped[bool] = mapped_column(Boolean, default=True)
    exportable: Mapped[bool] = mapped_column(Boolean, default=True)
    importable: Mapped[bool] = mapped_column(Boolean, default=True)
    visible_to_staff: Mapped[bool] = mapped_column(Boolean, default=True)
    visible_roles: Mapped[list] = mapped_column(JSON, default=list)
    business_scope: Mapped[str] = mapped_column(String(60), default="bom_items")
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class BomCustomValue(Base):
    """某个 BOM 子件行上的自定义字段值（JSON 文本，避免依赖 JSON1 扩展）。"""

    __tablename__ = "bom_custom_values"
    __table_args__ = (
        UniqueConstraint("tenant_id", "field_id", "bom_item_id", name="uq_bom_custom_value"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    field_id: Mapped[int] = mapped_column(ForeignKey("bom_custom_fields.id"), index=True)
    field_code: Mapped[str] = mapped_column(String(64), index=True)
    bom_id: Mapped[int] = mapped_column(Integer, index=True)
    bom_item_id: Mapped[int] = mapped_column(Integer, index=True)
    value_json: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    # 不声明外键到 bom_items：避免删除 BOM 时级联影响用户数据，读取时按现存子件过滤。


class BomGridView(Base):
    """BOM 表格列视图：个人 / 角色 / 企业公共三种共享范围。"""

    __tablename__ = "bom_grid_views"
    __table_args__ = (
        UniqueConstraint("tenant_id", "scope", "owner_key", "name", name="uq_bom_grid_view_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    scope: Mapped[str] = mapped_column(String(20), default="personal", index=True)
    owner_key: Mapped[str] = mapped_column(String(60), default="", index=True)
    owner_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    role_key: Mapped[str] = mapped_column(String(40), default="", index=True)
    state_json: Mapped[str] = mapped_column(Text, default="{}")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
