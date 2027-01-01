from __future__ import annotations
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from . import nav_mapping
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


def _has_perm_with_read_extension(db: Session, user: User, permission: str) -> bool:
    """校验操作权限；对 `*:view` 只读接口，同页面映射的其它业务操作权限可只读访问。

    例如仅有 purchase:receive 的账号可以读取采购订单列表/详情以完成入库确认，
    但审核、编辑、删除、过账等写接口仍只认各自的操作权限，数据范围照常生效。
    """
    if access_control.has_permission(db, user, permission):
        return True
    # 用户级显式收回（deny）优先于只读扩展，避免被同页面其它操作权限绕过
    if access_control.has_explicit_deny(db, user, permission):
        return False
    related = nav_mapping.related_read_permissions(permission)
    return any(access_control.has_permission(db, user, item) for item in related)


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
        if not _has_perm_with_read_extension(db, user, permission):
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
        # 列表首位是查看权限时，用户级显式 deny 优先于其它操作权限的只读扩展
        if permissions and permissions[0].endswith(":view") and access_control.has_explicit_deny(db, user, permissions[0]):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"当前账号已被显式收回查看权限（{permissions[0]}）",
            )
        if not any(_has_perm_with_read_extension(db, user, perm) for perm in permissions):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"当前账号无此操作权限（{' / '.join(permissions)}）",
            )
        return user

    checker.required_perms = tuple(permissions)
    checker.permission_mode = "any"
    return checker
