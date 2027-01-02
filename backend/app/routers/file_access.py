"""统一鉴权文件访问服务（质量提升 10.0 · 文件安全加固）。

背景：历史上 `/uploads` 通过 FastAPI `StaticFiles` 直接公开挂载，任何拿到 URL 的人
（包括未登录用户）都能下载模板、生成单据、导入原件、业务照片等敏感附件。

现在：
1. `/uploads` 不再公开静态挂载，所有访问统一走 `GET /uploads/{file_path:path}`；
2. 必须登录（`Authorization: Bearer` 或登录时下发的 HttpOnly 会话 Cookie），账号被禁用/删除即失效；
3. 按文件所属业务目录校验权限（fail-closed：未登记目录一律拒绝，`*` 管理员仍受目录与存在性校验）；
4. 严格防路径穿越、拒绝空字节与越界解析；
5. 响应统一加安全头：`X-Content-Type-Options: nosniff`、`Cache-Control: private, no-store`、
   `Referrer-Policy: no-referrer`、`Content-Security-Policy: sandbox`；危险类型强制下载为二进制流；
6. 每次访问（成功/无权/未登录/文件不存在/非法路径）都写审计日志，记录访问者、文件、时间与结果。
"""
from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from ..audit import record
from ..config import settings
from ..database import get_db
from ..models import User
from ..security import decode_token
from ..services import access_control

router = APIRouter(tags=["文件访问"])

# 登录时下发的 HttpOnly Cookie，仅用于浏览器原生 <img>/iframe/打印窗口加载 /uploads 资源；
# Path 限定为 /uploads，不会随 /api 请求发送，避免扩大暴露面。
UPLOAD_COOKIE_NAME = "erp_upload_session"
UPLOAD_COOKIE_PATH = "/uploads"

# 目录 → 允许访问所需权限（任一命中即可；空集合 None 表示任意已登录有效账号可读）。
# 未登记目录一律拒绝（fail-closed），防止新增目录意外裸奔。
FOLDER_PERMISSIONS: Dict[str, Optional[Tuple[str, ...]]] = {
    # 模板 Logo 等品牌图片：所有登录用户打印/预览单据都要用，不含业务数据
    "image": None,
    # 单据识别照片（vision.DOC_SPECS：inbound / purchase / sales）
    "inbound": ("inbound:view", "inbound:manage", "warehouse:manage", "purchase:receive"),
    "purchase": (
        "purchase:view",
        "purchase:manage",
        "purchase:approve",
        "purchase:receive",
        "requisition:view",
        "requisition:manage",
    ),
    "sales": (
        "sales:view",
        "sales:manage",
        "sales:approve",
        "quote:view",
        "quote:manage",
        "outbound:view",
        "outbound:manage",
        "return:view",
        "return:manage",
    ),
    # 智能单据中心：原始模板 / Word 模板 / 识别来源文件
    "document_templates": (
        "template:view",
        "template:manage",
        "document:view",
        "document:manage",
        "document:generate",
        "document:print",
    ),
    "word_templates": (
        "template:view",
        "template:manage",
        "document:view",
        "document:manage",
        "document:generate",
        "document:print",
    ),
    "recognitions": (
        "template:view",
        "template:manage",
        "document:view",
        "document:manage",
        "document:generate",
        "document:print",
    ),
    # 单据中心生成的打印件（PDF/Word/Excel）
    "generated": ("document:view", "document:manage", "document:generate", "document:print"),
    # 财务相关附件（当前财务导出走内存响应不落盘；预留目录按财务权限收敛，防止后续误放公开）
    "finance": (
        "finance:view",
        "finance:manage",
        "payable:view",
        "payable:manage",
        "ledger:view",
        "ledger:manage",
        "invoice:view",
        "invoice:manage",
        "bank:view",
        "bank:manage",
        "period:manage",
    ),
    # 打印中心上传的打印模板
    "print_templates": ("template:view", "template:manage", "document:print", "view:print"),
    # 客户订单收件箱原始文件
    "order_intake": ("order:intake",),
    # 智能文档导入原件与解析中间件
    "document_import": ("document:view", "document:import", "document:recognize"),
    # 企业初始化与数据迁移批次原件
    "onboarding": (
        "onboarding:view",
        "onboarding:import",
        "onboarding:inventory",
        "onboarding:history",
        "onboarding:finance",
        "onboarding:review",
        "onboarding:activate",
        "onboarding:rollback",
    ),
}

# 可以内联展示给浏览器渲染的类型（仅位图图片，且强制 nosniff）
SAFE_INLINE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico"}
# 即使被上传到磁盘也绝不允许浏览器当页面/脚本执行的类型：强制二进制下载
DANGEROUS_INLINE_EXT = {
    ".svg", ".svgz", ".html", ".htm", ".xhtml", ".xml", ".js", ".mjs", ".css",
    ".swf", ".jar", ".php", ".jsp", ".asp", ".exe", ".dll", ".bat", ".cmd", ".ps1", ".sh",
}


def set_upload_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=UPLOAD_COOKIE_NAME,
        value=token,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=True,
        samesite="lax",
        secure=settings.UPLOAD_COOKIE_SECURE,
        path=UPLOAD_COOKIE_PATH,
    )


def clear_upload_cookie(response: Response) -> None:
    response.delete_cookie(key=UPLOAD_COOKIE_NAME, path=UPLOAD_COOKIE_PATH)


def _resolve_user(request: Request, db: Session) -> Optional[User]:
    token = ""
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
    if not token:
        token = request.cookies.get(UPLOAD_COOKIE_NAME, "")
    if not token:
        return None
    payload = decode_token(token)
    if not payload:
        return None
    try:
        user = db.get(User, int(payload.get("sub", 0)))
    except (TypeError, ValueError):
        return None
    if not user or not user.is_active:
        return None
    return user


def _safe_relative(raw: str) -> str:
    cleaned = (raw or "").replace("\\", "/").strip()
    if not cleaned or cleaned.startswith("/") or "\x00" in cleaned:
        raise HTTPException(status_code=400, detail="非法文件路径")
    parts = [part for part in cleaned.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise HTTPException(status_code=400, detail="非法文件路径")
    return "/".join(parts)


def _resolve_target(relative: str) -> Path:
    root = settings.UPLOAD_DIR.resolve()
    target = (root / relative).resolve()
    if root not in target.parents:
        raise HTTPException(status_code=400, detail="非法文件路径")
    return target


def _folder_allowed(user: User, perms: List[str], folder: str) -> bool:
    if folder not in FOLDER_PERMISSIONS:
        return False
    required = FOLDER_PERMISSIONS[folder]
    if required is None:
        return True
    if "*" in perms:
        return True
    return any(perm in perms for perm in required)


def _deny(
    request: Request,
    *,
    username: str,
    role: str,
    relative: str,
    status_code: int,
    result: str,
    detail: str,
) -> HTTPException:
    record(
        username=username or "匿名",
        role=role,
        action="文件访问",
        resource=f"GET /uploads/{relative}"[:100],
        detail=detail,
        result=result,
        request=request,
        status_code=status_code,
        module="file",
        action_type="view",
    )
    return HTTPException(status_code=status_code, detail=detail)


@router.get("/uploads/{file_path:path}", summary="鉴权访问上传文件（预览/下载）")
def read_upload_file(
    file_path: str,
    request: Request,
    db: Session = Depends(get_db),
):
    try:
        relative = _safe_relative(file_path)
    except HTTPException as exc:
        raise _deny(
            request,
            username="匿名",
            role="",
            relative=(file_path or "")[:80],
            status_code=exc.status_code,
            result="failed",
            detail="非法文件路径",
        )

    user = _resolve_user(request, db)
    if user is None:
        raise _deny(
            request,
            username="匿名",
            role="",
            relative=relative,
            status_code=401,
            result="failed",
            detail="未登录或登录凭证已失效",
        )

    perms = access_control.effective_permissions(db, user)
    folder = relative.split("/", 1)[0]
    if not _folder_allowed(user, perms, folder):
        raise _deny(
            request,
            username=user.username,
            role=user.role,
            relative=relative,
            status_code=403,
            result="denied",
            detail="无权访问该文件",
        )

    try:
        target = _resolve_target(relative)
    except HTTPException as exc:
        raise _deny(
            request,
            username=user.username,
            role=user.role,
            relative=relative,
            status_code=exc.status_code,
            result="failed",
            detail="非法文件路径",
        )
    if not target.is_file():
        raise _deny(
            request,
            username=user.username,
            role=user.role,
            relative=relative,
            status_code=404,
            result="failed",
            detail="文件不存在或已失效",
        )

    ext = target.suffix.lower()
    inline_safe = ext in SAFE_INLINE_EXT
    if ext in DANGEROUS_INLINE_EXT:
        media_type = "application/octet-stream"
    else:
        media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"

    headers = {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Frame-Options": "SAMEORIGIN" if inline_safe else "DENY",
    }
    record(
        username=user.username,
        role=user.role,
        action="文件访问",
        resource=f"GET /uploads/{relative}"[:100],
        detail=f"读取 {target.name}（{folder}）",
        result="success",
        request=request,
        status_code=200,
        module="file",
        action_type="view",
    )
    return FileResponse(
        str(target),
        media_type=media_type,
        filename=target.name,
        content_disposition_type="inline" if inline_safe else "attachment",
        headers=headers,
    )
