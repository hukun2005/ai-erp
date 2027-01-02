from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import get_current_user
from ..models import User
from ..permissions import role_meta
from ..schemas import LoginRequest, RegisterCodeRequest, RegisterRequest, Token, UserOut
from ..security import create_access_token, hash_password, verify_password
from ..services import access_control, phone_verify
from .file_access import clear_upload_cookie, set_upload_cookie

router = APIRouter(prefix="/api/auth", tags=["认证"])

# 登录暴力破解防护：同一来源 IP + 账号在窗口期内连续失败达到上限后临时锁定
_LOGIN_WINDOW_SECONDS = float(os.getenv("LOGIN_LOCK_WINDOW_SECONDS", "300"))
_LOGIN_MAX_FAILURES = int(os.getenv("LOGIN_MAX_FAILURES", "10"))
_login_failures: dict = defaultdict(deque)
_login_lock = threading.Lock()


def _login_key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{host}:{username}"


def _prune_login_entries(entries: deque, now: float) -> None:
    while entries and now - entries[0] > _LOGIN_WINDOW_SECONDS:
        entries.popleft()


def _login_locked(key: str) -> bool:
    now = time.monotonic()
    with _login_lock:
        entries = _login_failures.get(key)
        if not entries:
            return False
        _prune_login_entries(entries, now)
        return len(entries) >= _LOGIN_MAX_FAILURES


def _record_login_failure(key: str) -> None:
    now = time.monotonic()
    with _login_lock:
        entries = _login_failures[key]
        _prune_login_entries(entries, now)
        entries.append(now)


def _clear_login_failures(key: str) -> None:
    with _login_lock:
        _login_failures.pop(key, None)


def reset_login_throttle() -> None:
    """清空登录失败计数（测试隔离与管理员解锁使用）。"""
    with _login_lock:
        _login_failures.clear()


def user_out(db: Session, user: User) -> UserOut:
    """按数据库有效权限返回当前账号：角色模板 + 多角色 + 用户级授权。"""
    meta = role_meta(user.role)
    row = access_control.role_row(db, user.role)
    permissions = access_control.effective_permissions(db, user)
    scope = access_control.effective_data_scope(db, user)
    return UserOut(
        id=user.id,
        username=user.username,
        full_name=user.full_name,
        role=user.role,
        role_name=row.name if row else meta["name"],
        permissions=permissions,
        data_scope=scope,
        data_scope_name="全部数据" if scope == "all" else "仅本人数据",
        ai_prompts=meta["ai_prompts"],
        perm_version=int(user.perm_version or 1),
        department=user.department or "",
        role_keys=access_control.role_keys_for_user(db, user),
        menu=access_control.menu_for_user(db, user),
    )


@router.post("/login", response_model=Token, summary="账号密码登录")
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    key = _login_key(request, payload.username)
    if _login_locked(key):
        record(
            username=payload.username,
            action="登录失败",
            resource="认证",
            detail="登录失败次数过多，已临时锁定",
            result="failed",
            request=request,
            status_code=429,
        )
        raise HTTPException(
            status_code=429,
            detail="登录失败次数过多，请稍后再试",
            headers={"Retry-After": str(int(_LOGIN_WINDOW_SECONDS))},
        )
    user = db.scalar(select(User).where(User.username == payload.username))
    if not user or not verify_password(payload.password, user.hashed_password):
        _record_login_failure(key)
        record(
            username=payload.username,
            action="登录失败",
            resource="认证",
            detail="用户名或密码错误",
            result="failed",
            request=request,
            status_code=401,
        )
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    if not user.is_active:
        record(
            username=user.username,
            role=user.role,
            action="登录失败",
            resource="认证",
            detail="账号待审核或已被禁用",
            result="failed",
            request=request,
            status_code=403,
        )
        raise HTTPException(status_code=403, detail="账号待审核或已被禁用，请联系管理员")
    _clear_login_failures(key)
    record(
        username=user.username,
        role=user.role,
        action="登录成功",
        resource="认证",
        detail=f"{role_meta(user.role)['name']} 登录系统",
        request=request,
    )
    # 登录时加载可编辑角色模板，保证后续请求使用数据库中的最新权限
    access_control.ensure_templates(db)
    access_control.refresh_overrides(db)
    token = create_access_token(user.id, user.username)
    # 同步下发 HttpOnly 文件访问会话 Cookie：浏览器 <img>/打印窗口加载 /uploads 附件时携带，
    # 使附件访问同样经过登录态与目录权限校验（不再依赖公开静态目录）。
    set_upload_cookie(response, token)
    return Token(
        access_token=token,
        user=user_out(db, user),
    )


def _sync_upload_cookie(request: Request, response: Response) -> None:
    """已登录的老会话在下一次认证请求时补发文件访问 Cookie，无需重新登录。"""
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
        if token:
            set_upload_cookie(response, token)


@router.post("/logout", summary="退出登录：清除文件访问会话 Cookie")
def logout(response: Response):
    clear_upload_cookie(response)
    return {"ok": True}


@router.get("/me", response_model=UserOut, summary="获取当前登录用户及有效权限")
def me(
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access_control.ensure_templates(db)
    access_control.refresh_overrides(db)
    _sync_upload_cookie(request, response)
    return user_out(db, user)


@router.get("/menus", summary="当前账号可访问的菜单与操作权限")
def menus(
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """后端按有效权限返回菜单；没有授权的标签与页面不会下发到前端。"""
    access_control.ensure_templates(db)
    expiry = access_control.next_grant_expiry(db, user.id)
    _sync_upload_cookie(request, response)
    return {
        "perm_version": int(user.perm_version or 1),
        "menu": access_control.menu_for_user(db, user),
        "centers": access_control.centers_for_user(db, user),
        "permissions": access_control.effective_permissions(db, user),
        "data_scope": access_control.effective_data_scope(db, user),
        "next_expiry": expiry.isoformat() if expiry else None,
    }


@router.post("/register/send-code", summary="注册-发送手机验证码")
def register_send_code(payload: RegisterCodeRequest, db: Session = Depends(get_db)):
    """公开接口：任何手机号都可以获取验证码，但注册后仍需管理员审核才能登录。"""
    try:
        phone = phone_verify.normalize_phone(payload.phone)
    except phone_verify.PhoneError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if phone_verify.phone_in_use(db, phone):
        raise HTTPException(status_code=400, detail="该手机号已绑定账号，请直接登录或联系管理员")

    ok, message, dev_code = phone_verify.issue(db, phone, phone_verify.SCENE_REGISTER)
    db.commit()
    if not ok:
        raise HTTPException(status_code=400, detail=message)
    return {
        "ok": True,
        "message": message,
        "phone": phone_verify.mask_phone(phone),
        "dev_code": dev_code,
    }


@router.post("/register", summary="手机验证码自助注册（待审核）")
def register(payload: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    try:
        phone = phone_verify.normalize_phone(payload.phone)
        username = phone_verify.normalize_username(payload.username, phone)
    except phone_verify.PhoneError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if phone_verify.phone_in_use(db, phone):
        raise HTTPException(status_code=400, detail="该手机号已绑定账号，请直接登录或联系管理员")
    if db.scalar(select(User).where(User.username == username)):
        raise HTTPException(status_code=400, detail="登录账号已被占用，请换一个")

    ok, error = phone_verify.verify(db, phone, phone_verify.SCENE_REGISTER, payload.code)
    if not ok:
        db.commit()
        raise HTTPException(status_code=400, detail=error)

    user = User(
        username=username,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        role="sales",
        phone=phone,
        is_active=False,  # 自助注册一律待管理员审核
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    record(
        username=username,
        action="注册申请",
        resource=f"用户 {username}",
        detail=f"手机号 {phone_verify.mask_phone(phone)} 自助注册，待管理员审核",
        request=request,
    )
    return {
        "ok": True,
        "username": username,
        "message": "注册成功，请等待管理员审核通过后再登录",
    }
