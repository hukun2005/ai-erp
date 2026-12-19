from __future__ import annotations
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .database import get_db
from .models import User
from .security import decode_token
from .services import access_control

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未登录或登录已过期")
    payload = decode_token(credentials.credentials)
    if not payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录凭证无效")
    user = db.get(User, int(payload.get("sub", 0)))
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户不存在或已禁用")
    # 多实例下其他进程改过角色模板时，本进程的历史角色覆盖表需要即时重载。
    access_control.refresh_overrides_if_changed(db)
    # 把最终有效权限/范围挂到当前用户实例，供 require_perm 之外的历史内联判断复用。
    access_control.attach_effective_context(db, user)
    return user


def require_perm(permission: str):
    """生成权限校验依赖：require_perm("product:manage")。

    每次都从数据库解析当前用户的有效权限（角色 + 多角色 + 用户级授权），
    因此管理员撤销权限后，下一次请求立即被拒绝，不依赖重新登录。
    依赖函数上标记 required_perms，供权限矩阵审计脚本/测试直接读取。
    """

    def checker(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        if not access_control.has_permission(db, user, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"当前账号无此操作权限（{permission}）",
            )
        return user

    checker.required_perms = (permission,)
    checker.permission_mode = "all"
    return checker


def require_any_perm(*permissions: str):
    """生成「满足任一权限即可」的校验依赖：require_any_perm("inventory:view", "transfer:view")。"""

    def checker(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        if not any(access_control.has_permission(db, user, perm) for perm in permissions):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"当前账号无此操作权限（{' / '.join(permissions)}）",
            )
        return user

    checker.required_perms = tuple(permissions)
    checker.permission_mode = "any"
    return checker
