"""服务器草稿乐观锁辅助。

客户端更新时带 expected_version（来自上一次响应的 row_version）；
未带时保留旧调用方兼容。成功更新后 row_version 自增。
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import update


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


def claim_status(db, obj, allowed_statuses, next_status) -> bool:
    """用一条条件 UPDATE 声明单据状态转换，防止并发请求重复执行副作用。

    ``UPDATE ... WHERE id=? AND status IN (...)`` 会取得该行的写锁。两个并发请求
    只有一个能把状态从旧值改成新值，后到者等待先到事务提交后得到 rowcount=0。
    状态和后续库存、流水、业务记录处于同一事务，任一步失败会整体回滚。

    不提交事务，不自动抛出 HTTPException；调用方按现有接口错误语义返回 400/409。
    """
    # 审批完成等调用方可能刚在 ORM 中把状态改回 draft；先刷新这些待写变更，
    # 条件 UPDATE 才能看到与当前内存对象一致的状态。
    db.flush()
    model = type(obj)
    stmt = (
        update(model)
        .where(model.id == obj.id)
        .where(model.status.in_(tuple(allowed_statuses)))
        .values(status=next_status)
        .execution_options(synchronize_session=False)
    )
    changed = int(db.execute(stmt).rowcount or 0)
    if changed:
        # ORM 身份映射中的旧状态会让后续校验读到过期值；只刷新被条件更新的列。
        db.expire(obj, ["status"])
    return changed == 1
