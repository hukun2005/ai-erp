"""角色模板多实例一致性：其他进程更新后，本进程的角色覆盖要重载。"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from app import permissions
from app.models import RoleTemplate
from app.services import access_control


def test_refresh_overrides_if_changed_reloads_stale_instance(api):
    db = api.session()
    try:
        access_control.ensure_templates(db)
        row = db.scalar(select(RoleTemplate).where(RoleTemplate.role_key == "sales"))
        assert row is not None
        old_permissions = list(row.permissions or [])
        target = "customer:view" if "customer:view" in old_permissions else old_permissions[0]
        old_signature = access_control._OVERRIDE_SIGNATURE
        old_scope = row.data_scope or "own"

        # 模拟另一个实例已经把权限改掉，而本实例仍是旧覆盖和旧版本号。
        row.permissions = [item for item in old_permissions if item != target]
        row.updated_at = datetime.now() + timedelta(seconds=5)
        db.commit()
        permissions.apply_role_override("sales", old_permissions, old_scope)
        access_control._OVERRIDE_SIGNATURE = old_signature

        assert access_control.refresh_overrides_if_changed(db) is True
        assert permissions.has_permission("sales", target) is False
    finally:
        row = db.scalar(select(RoleTemplate).where(RoleTemplate.role_key == "sales"))
        if row is not None:
            row.permissions = old_permissions
            row.updated_at = datetime.now() + timedelta(seconds=10)
            db.commit()
        access_control.refresh_overrides(db)
        db.close()
