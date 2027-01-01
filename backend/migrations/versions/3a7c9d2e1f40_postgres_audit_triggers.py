"""PostgreSQL 审计日志追加保护触发器（禁止 UPDATE / DELETE）

Revision ID: 3a7c9d2e1f40
Revises: 2e367ef6b145
Create Date: 2027-01-01
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "3a7c9d2e1f40"
down_revision: Union[str, None] = "2e367ef6b145"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit_logs_append_only_guard() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION '审计日志只允许追加，禁止修改或删除';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_append_only_update ON audit_logs")
    op.execute(
        """
        CREATE TRIGGER trg_audit_logs_append_only_update
        BEFORE UPDATE ON audit_logs FOR EACH ROW
        EXECUTE FUNCTION audit_logs_append_only_guard()
        """
    )
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_append_only_delete ON audit_logs")
    op.execute(
        """
        CREATE TRIGGER trg_audit_logs_append_only_delete
        BEFORE DELETE ON audit_logs FOR EACH ROW
        EXECUTE FUNCTION audit_logs_append_only_guard()
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_append_only_update ON audit_logs")
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_append_only_delete ON audit_logs")
    op.execute("DROP FUNCTION IF EXISTS audit_logs_append_only_guard()")
