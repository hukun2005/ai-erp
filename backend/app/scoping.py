"""数据范围隔离工具：按角色 data_scope 过滤查询，并校验记录归属。"""
from __future__ import annotations
from typing import Optional

from fastapi import HTTPException

from .permissions import data_scope


def own_scope(role: str) -> bool:
    return data_scope(role) == "own"


def user_scope(user) -> str:
    """当前用户最终有效粗粒度范围。

    认证依赖会把多角色/角色模板/用户级规则解析结果挂到 ``_effective_data_scope``；
    没有该上下文的直接服务调用回落到角色模板默认值，保持向后兼容。
    """
    attached = getattr(user, "_effective_data_scope", None)
    if attached in ("all", "own"):
        return attached
    return data_scope(getattr(user, "role", "") or "")


def is_own_scope(user) -> bool:
    return user_scope(user) == "own"


def scope_owner(user) -> Optional[str]:
    """返回需要过滤的用户名；None 表示不限制（全部数据）。"""
    return user.username if is_own_scope(user) else None


def apply_owner_scope(stmt, column, user):
    """own 范围时追加 `column == 当前用户名` 过滤条件。"""
    owner = scope_owner(user)
    return stmt if owner is None else stmt.where(column == owner)


def ensure_owner(owner: Optional[str], user, action: str = "访问") -> None:
    """own 范围时校验记录归属，不属于本人则返回 403。"""
    if is_own_scope(user) and (owner or "") != user.username:
        raise HTTPException(status_code=403, detail=f"数据范围限制：只能{action}本人负责的数据")


def ensure_owner_or_public(owner: Optional[str], user, action: str = "操作") -> None:
    """own 范围时允许本人负责或公海（owner 为空）的记录，其余返回 403。"""
    if is_own_scope(user) and owner and owner != user.username:
        raise HTTPException(status_code=403, detail=f"数据范围限制：只能{action}本人负责的数据")
