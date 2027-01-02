"""文件安全彻底加固回归测试（质量提升 10.0 · P0）。

覆盖：公开静态挂载移除、未登录拒绝、目录权限隔离、IDOR 换路径、禁用/删除账号拒绝、
路径穿越、未知目录 fail-closed、危险类型强制下载、文件不存在、Cookie 会话与退出清理、
访问审计留痕、AI/视觉识别权限校验、历史 /uploads 访问路径兼容。
"""
from __future__ import annotations

import base64

from fastapi import HTTPException
from fastapi.routing import Mount
from sqlalchemy import select

from app import audit
from app.main import app
from app.models import AuditLog, User
from app.routers import file_access
from app.security import create_access_token, hash_password
from app.services.files import save_image_bytes

# 合法的 1x1 PNG（Pillow 可正常解码，用于视觉识别用例）
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
JPG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32
DOCX_BYTES = b"PK\x03\x04fake-docx-content"
PDF_BYTES = b"%PDF-1.4 fake pdf"
HTML_BYTES = b"<html><script>alert(1)</script></html>"
SVG_BYTES = b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'></svg>"


def _write(upload_dir, relative: str, content: bytes):
    target = upload_dir / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return target


def _make_user(api, username: str, role: str, *, active: bool = True, password: str = "123456"):
    db = api.session()
    try:
        user = User(
            username=username,
            hashed_password=hash_password(password),
            full_name=username,
            role=role,
            is_active=active,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        token = create_access_token(user.id, user.username)
        return user.id, token
    finally:
        db.close()


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _no_auth() -> dict:
    return {"Authorization": ""}


def _seed_files(api):
    upload_dir = api.upload_dir
    _write(upload_dir, "image/202612/logo.png", PNG_BYTES)
    _write(upload_dir, "inbound/202612/doc.jpg", JPG_BYTES)
    _write(upload_dir, "sales/202612/order.jpg", JPG_BYTES)
    _write(upload_dir, "purchase/202612/po.jpg", JPG_BYTES)
    _write(upload_dir, "document_templates/202612/tpl.docx", DOCX_BYTES)
    _write(upload_dir, "generated/202612/g.pdf", PDF_BYTES)
    _write(upload_dir, "onboarding/t1/202612/contract.txt", b"contract")
    _write(upload_dir, "order_intake/202612/order.xlsx", b"PK\x03\x04fake-xlsx")
    _write(upload_dir, "finance/202612/voucher.pdf", PDF_BYTES)
    _write(upload_dir, "secret/202612/private.txt", b"top-secret")
    _write(upload_dir, "inbound/202612/evil.html", HTML_BYTES)
    _write(upload_dir, "inbound/202612/evil.svg", SVG_BYTES)
    _write(upload_dir, "inbound/202612/bad.exe", b"MZ-fake")


def test_uploads_is_no_longer_public_static_mount():
    mounts = [route for route in app.routes if isinstance(route, Mount) and route.path == "/uploads"]
    assert mounts == [], "禁止再将 /uploads 挂载为公开静态目录"


def test_unauthenticated_access_denied(api):
    _seed_files(api)
    response = api.client.get("/uploads/inbound/202612/doc.jpg", headers=_no_auth())
    assert response.status_code == 401
    assert "doc.jpg" not in response.text or "未登录" in response.text


def test_authorized_user_can_read_with_security_headers(api):
    _seed_files(api)
    response = api.client.get("/uploads/inbound/202612/doc.jpg")
    assert response.status_code == 200
    assert response.content == JPG_BYTES
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-store"
    assert "sandbox" in response.headers["content-security-policy"]
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["content-type"].startswith("image/jpeg")
    assert response.headers["content-disposition"].startswith("inline")

    logo = api.client.get("/uploads/image/202612/logo.png")
    assert logo.status_code == 200
    assert logo.content == PNG_BYTES


def test_role_without_folder_permission_is_denied(api):
    _seed_files(api)
    _uid, sales_token = _make_user(api, "fs_sales", "sales")
    _qid, quality_token = _make_user(api, "fs_quality", "quality")
    _wid, warehouse_token = _make_user(api, "fs_wh", "warehouse")

    # 质检无入库权限：访问入库单据照片被拒
    assert api.client.get("/uploads/inbound/202612/doc.jpg", headers=_headers(quality_token)).status_code == 403
    # 销售无财务权限：访问财务附件被拒
    assert api.client.get("/uploads/finance/202612/voucher.pdf", headers=_headers(sales_token)).status_code == 403
    # 销售无企业初始化权限
    assert api.client.get("/uploads/onboarding/t1/202612/contract.txt", headers=_headers(sales_token)).status_code == 403
    # 仓管无财务权限、无客户订单收件箱权限
    assert api.client.get("/uploads/finance/202612/voucher.pdf", headers=_headers(warehouse_token)).status_code == 403
    assert (
        api.client.get("/uploads/order_intake/202612/order.xlsx", headers=_headers(warehouse_token)).status_code
        == 403
    )
    # 有权限的角色正常访问
    assert api.client.get("/uploads/inbound/202612/doc.jpg", headers=_headers(warehouse_token)).status_code == 200
    assert api.client.get("/uploads/sales/202612/order.jpg", headers=_headers(sales_token)).status_code == 200


def test_idor_guessing_or_switching_path_is_rejected(api):
    _seed_files(api)
    _uid, sales_token = _make_user(api, "fs_idor", "sales")
    # 有权目录内文件可读
    assert api.client.get("/uploads/sales/202612/order.jpg", headers=_headers(sales_token)).status_code == 200
    # 换成无权目录（采购照片）→ 拒绝
    assert api.client.get("/uploads/purchase/202612/po.jpg", headers=_headers(sales_token)).status_code == 403
    # 换成同目录下不存在的文件（猜 UUID）→ 404，不泄露目录内容
    assert api.client.get("/uploads/sales/202612/unknown.jpg", headers=_headers(sales_token)).status_code == 404
    # 管理员可读登记目录
    for path in (
        "/uploads/inbound/202612/doc.jpg",
        "/uploads/purchase/202612/po.jpg",
        "/uploads/generated/202612/g.pdf",
        "/uploads/finance/202612/voucher.pdf",
        "/uploads/document_templates/202612/tpl.docx",
    ):
        assert api.client.get(path).status_code == 200, path


def test_disabled_or_deleted_user_cannot_read_files(api):
    _seed_files(api)
    user_id, token = _make_user(api, "fs_leaver", "warehouse")
    assert api.client.get("/uploads/inbound/202612/doc.jpg", headers=_headers(token)).status_code == 200

    db = api.session()
    try:
        user = db.get(User, user_id)
        user.is_active = False
        db.commit()
    finally:
        db.close()
    assert api.client.get("/uploads/inbound/202612/doc.jpg", headers=_headers(token)).status_code == 401

    db = api.session()
    try:
        user = db.get(User, user_id)
        user.is_active = True
        db.commit()
        db.delete(user)
        db.commit()
    finally:
        db.close()
    assert api.client.get("/uploads/inbound/202612/doc.jpg", headers=_headers(token)).status_code == 401


def test_path_traversal_and_invalid_paths_rejected(api):
    _seed_files(api)
    _uid, token = _make_user(api, "fs_traverse", "warehouse")
    for raw in (
        "/uploads/image/%2e%2e/%2e%2e/secret/202612/private.txt",
        "/uploads/image/..%2f..%2fsecret%2f202612%2fprivate.txt",
        "/uploads/image/%2e%2e%5c%2e%2e%5csecret%2f202612%2fprivate.txt",
        "/uploads/inbound/202612/doc.jpg%00.png",
    ):
        response = api.client.get(raw, headers=_headers(token))
        assert response.status_code in (400, 404), f"{raw} -> {response.status_code}"
        assert b"top-secret" not in response.content

    for bad in ("", "/etc/passwd", "../x", "image/../../x", "image/./../x", "a\x00b"):
        try:
            file_access._safe_relative(bad)
        except HTTPException as exc:
            assert exc.status_code == 400
        else:  # pragma: no cover - 安全断言
            raise AssertionError(f"非法路径未被拒绝：{bad!r}")


def test_unknown_folder_denied_even_for_admin(api):
    _seed_files(api)
    response = api.client.get("/uploads/secret/202612/private.txt")
    assert response.status_code == 403


def test_dangerous_file_types_forced_as_attachment(api):
    _seed_files(api)
    for path, expect_name in (
        ("/uploads/inbound/202612/evil.html", "evil.html"),
        ("/uploads/inbound/202612/evil.svg", "evil.svg"),
        ("/uploads/inbound/202612/bad.exe", "bad.exe"),
    ):
        response = api.client.get(path)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/octet-stream"), path
        assert response.headers["content-disposition"].startswith("attachment"), path
        assert response.headers["x-content-type-options"] == "nosniff"
        assert expect_name in response.headers["content-disposition"]

    # 普通办公文档也默认下载而不是内联渲染
    docx = api.client.get("/uploads/document_templates/202612/tpl.docx")
    assert docx.status_code == 200
    assert docx.headers["content-disposition"].startswith("attachment")
    pdf = api.client.get("/uploads/generated/202612/g.pdf")
    assert pdf.headers["content-disposition"].startswith("attachment")


def test_missing_or_deleted_file_returns_404(api):
    _seed_files(api)
    target = api.upload_dir / "inbound/202612/doc.jpg"
    target.unlink()
    response = api.client.get("/uploads/inbound/202612/doc.jpg")
    assert response.status_code == 404
    assert "文件不存在" in response.json()["detail"]


def test_no_public_file_delete_endpoint_exposed(api):
    """当前系统不提供文件删除接口，避免绕过业务引用校验直接删附件。"""
    _seed_files(api)
    response = api.client.delete("/uploads/inbound/202612/doc.jpg")
    assert response.status_code in (404, 405)
    assert (api.upload_dir / "inbound/202612/doc.jpg").is_file()


def test_login_sets_upload_cookie_and_logout_clears_it(api):
    _seed_files(api)
    _uid, _ = _make_user(api, "fs_cookie", "warehouse", password="Cookie#123")
    login = api.client.post(
        "/api/auth/login",
        json={"username": "fs_cookie", "password": "Cookie#123"},
        headers=_no_auth(),
    )
    assert login.status_code == 200, login.text
    cookie = login.cookies.get(file_access.UPLOAD_COOKIE_NAME)
    assert cookie, "登录必须下发文件访问会话 Cookie"
    # 浏览器 <img> 不会带 Authorization，仅凭 Cookie 可读有权目录
    image = api.client.get("/uploads/inbound/202612/doc.jpg", headers=_no_auth())
    assert image.status_code == 200
    # 无权目录即使带 Cookie 也拒绝
    assert api.client.get("/uploads/finance/202612/voucher.pdf", headers=_no_auth()).status_code == 403

    logout = api.client.post("/api/auth/logout", headers=_no_auth())
    assert logout.status_code == 200
    assert not logout.cookies.get(file_access.UPLOAD_COOKIE_NAME)
    assert api.client.get("/uploads/inbound/202612/doc.jpg", headers=_no_auth()).status_code == 401


def test_historical_upload_urls_still_work_through_auth_route(api):
    """历史 /uploads/<folder>/<yyyymm>/<uuid> 路径格式保持不变，只是访问需鉴权与目录权限。"""
    url, _name = save_image_bytes(PNG_BYTES, "photo.png", folder="inbound")
    assert url.startswith("/uploads/inbound/")
    _wid, warehouse_token = _make_user(api, "fs_legacy", "warehouse")
    response = api.client.get(url, headers=_headers(warehouse_token))
    assert response.status_code == 200
    assert response.content == PNG_BYTES
    assert api.client.get(url, headers=_no_auth()).status_code == 401


def test_ai_vision_recognition_requires_permission_and_photos_inherit_file_auth(api, vision_stub):
    """AI/视觉识别入口按业务权限校验；识别产出的照片仍受统一文件访问鉴权约束。"""
    _seed_files(api)
    _uid, sales_token = _make_user(api, "fs_ai_sales", "sales")
    denied = api.client.post(
        "/api/vision/recognize",
        data={"doc_type": "inbound"},
        files={"files": ("doc.png", PNG_BYTES, "image/png")},
        headers=_headers(sales_token),
    )
    assert denied.status_code == 403

    vision_stub.queue('{"supplier_name":"测试供应商","items":[]}')
    allowed = api.client.post(
        "/api/vision/recognize",
        data={"doc_type": "inbound"},
        files={"files": ("doc.png", PNG_BYTES, "image/png")},
    )
    assert allowed.status_code == 200, allowed.text
    photo_path = allowed.json()["photo_path"]
    assert photo_path.startswith("/uploads/inbound/")
    # 管理员可读；无入库权限的销售被拒；未登录被拒
    assert api.client.get(photo_path).status_code == 200
    assert api.client.get(photo_path, headers=_headers(sales_token)).status_code == 403
    assert api.client.get(photo_path, headers=_no_auth()).status_code == 401


def test_file_access_is_audited_with_actor_file_and_result(api):
    _seed_files(api)
    _uid, sales_token = _make_user(api, "fs_audit", "sales")
    api.client.get("/uploads/sales/202612/order.jpg", headers=_headers(sales_token))
    api.client.get("/uploads/finance/202612/voucher.pdf", headers=_headers(sales_token))
    api.client.get("/uploads/sales/202612/none.jpg", headers=_headers(sales_token))
    api.client.get("/uploads/image/202612/logo.png", headers=_no_auth())

    db = api.session()
    try:
        rows = db.scalars(
            select(AuditLog).where(AuditLog.action == "文件访问").order_by(AuditLog.id)
        ).all()
        by_resource = {(row.username, row.resource): row for row in rows}
        ok = by_resource.get(("fs_audit", "GET /uploads/sales/202612/order.jpg"))
        denied = by_resource.get(("fs_audit", "GET /uploads/finance/202612/voucher.pdf"))
        missing = by_resource.get(("fs_audit", "GET /uploads/sales/202612/none.jpg"))
        anon = by_resource.get(("匿名", "GET /uploads/image/202612/logo.png"))
        assert ok is not None and ok.result == "success" and ok.status_code == 200
        assert denied is not None and denied.result == "denied" and denied.status_code == 403
        assert missing is not None and missing.result == "failed" and missing.status_code == 404
        assert anon is not None and anon.result == "failed" and anon.status_code == 401
        verification = audit.verify_chain(db)
        assert verification["ok"], verification
    finally:
        db.close()
