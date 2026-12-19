"""服务器草稿乐观锁辅助。

客户端更新时带 expected_version（来自上一次响应的 row_version）；
未带时保留旧调用方兼容。成功更新后 row_version 自增。
"""
from __future__ import annotations

from fastapi import HTTPException


def ensure_version(obj, expected) -> int:
    """校验客户端看到的版本仍是最新；不匹配返回 409 让前端刷新重试。"""
    current = int(getattr(obj, "row_version", 1) or 1)
    if expected is not None:
        try:
            expected_int = int(expected)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="expected_version 必须为整数")
        if expected_int != current:
            raise HTTPException(
                status_code=409,
                detail=f"草稿已被其他用户更新（服务器版本 {current}，你的版本 {expected_int}），请刷新后重试，本次未覆盖任何数据",
            )
    return current


def bump_version(obj) -> int:
    obj.row_version = int(getattr(obj, "row_version", 1) or 1) + 1
    return obj.row_version
