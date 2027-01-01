"""字段注册表版本号列改为 BIGINT，兼容毫秒时间戳版本号（PostgreSQL）

Revision ID: 5d2f8a1b7c9e
Revises: 3a7c9d2e1f40
Create Date: 2027-01-01
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "5d2f8a1b7c9e"
down_revision: Union[str, None] = "3a7c9d2e1f40"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.alter_column(
        "business_field_registry_versions", "version",
        existing_type=sa.Integer(), type_=sa.BigInteger(), existing_nullable=False,
    )
    op.alter_column(
        "business_field_definitions", "registry_version",
        existing_type=sa.Integer(), type_=sa.BigInteger(), existing_nullable=False,
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.alter_column(
        "business_field_definitions", "registry_version",
        existing_type=sa.BigInteger(), type_=sa.Integer(), existing_nullable=False,
    )
    op.alter_column(
        "business_field_registry_versions", "version",
        existing_type=sa.BigInteger(), type_=sa.Integer(), existing_nullable=False,
    )
