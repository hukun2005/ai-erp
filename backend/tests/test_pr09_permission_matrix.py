"""PR-09 权限矩阵审计：每条 /api 路由必须「声明式权限」或「登记过的复核结论」。

背景：审计发现 39 条端点在声明层看不到权限依赖，只能在函数体里读代码判断，
无法用统一脚本审计。本测试把「统一清单」固化为可执行门禁：

1. 路由依赖树中能解析出 require_perm / require_any_perm 标记（deps 中写入
   `required_perms`），即视为声明式权限，无需登记；
2. 未声明权限的端点必须出现在 ALLOWLIST 中并写明复核理由（设计如此 / 函数内
   动态校验 / 单据级权限映射等）；
3. 白名单不允许过期：已加声明式权限或已删除的端点必须从白名单移除；
4. 新增未声明权限的端点会立刻让 CI 失败，避免再次出现「无法审计」的盲区。
"""
from __future__ import annotations

from fastapi.routing import APIRoute

from app.main import app

# 未声明式权限的端点：逐条复核结论（键为 METHOD + 路径，值为结论与依据）
ALLOWLIST = {
    # ---- 认证入口与登录态：设计如此 ----
    ("POST", "/api/auth/login"): "登录入口，必然公开",
    ("POST", "/api/auth/register"): "注册入口，业务规则在服务内校验",
    ("POST", "/api/auth/register/send-code"): "注册验证码，公开但有频控",
    ("GET", "/api/health"): "健康检查，公开",
    ("GET", "/api/auth/me"): "登录态即可，只返回本人信息",
    ("GET", "/api/auth/menus"): "登录态即可，菜单按权限裁剪后返回",
    ("POST", "/api/auth/logout"): "退出登录：清理上传会话 Cookie，无业务副作用且可重复调用",
    # ---- 公开分享：token + 口令双重校验 ----
    ("GET", "/api/public/s/{token}"): "公开分享页，token/有效期/次数在 services.receivables.resolve_share 校验",
    ("POST", "/api/public/s/{token}"): "公开分享确认，同上 + 短信/口令校验",
    ("POST", "/api/public/s/{token}/action"): "公开分享留痕动作，同上",
    ("POST", "/api/public/s/{token}/send-code"): "公开分享发码，同上 + 频控",
    # ---- 函数内动态权限 ----
    ("POST", "/api/purchase-orders/{order_id}/status"): "状态动作按动作分支在函数内 has_permission 校验（purchase:approve 等）",
    ("POST", "/api/purchase-requisitions/{req_id}/status"): "同上，申请单状态动作按分支校验",
    ("GET", "/api/data-exchange/templates/{dataset}"): "dataset 维度动态权限，函数内 _require(meta['view'])",
    ("POST", "/api/data-exchange/opening-import/{dataset}"): "dataset 维度动态权限，函数内 _require(meta['manage']) + 失败留痕",
    ("POST", "/api/data-exchange/opening-import/{dataset}/preview"): "同上（dry_run 不入库）",
    ("POST", "/api/data-exchange/opening-import/{dataset}/error-report"): "同上，导出校验错误行",
    ("POST", "/api/vision/recognize"): "识别类型对应权限在函数内 has_permission(spec.permission)",
    ("GET", "/api/vision/status"): "登录态即可，返回本人可用识别类型",
    ("POST", "/api/ai/tools/run"): "工具层 execute 内按工具权限校验并写越权审计",
    ("GET", "/api/ai/tools"): "登录态即可，仅返回当前角色可用工具清单",
    ("POST", "/api/ai/actions/{log_id}/decide"): "AI 动作分级审批，函数内按 L1/L2/L3 级别校验",
    ("GET", "/api/ai/actions/levels"): "登录态即可，返回动作分级说明",
    ("GET", "/api/ai/status"): "登录态即可，返回 AI 可用状态",
    # ---- 单据级权限映射（print_jobs.DOC_PERMISSIONS）----
    ("GET", "/api/print/{doc_type}/{doc_id}/pdf"): "单据级权限，print_jobs 按 doc_type 映射 require_doc_perm",
    ("GET", "/api/print/jobs"): "登录态即可，只返回本人可见打印任务（内部按单据权限过滤）",
    ("POST", "/api/print/batch"): "单据级权限，逐单按 doc_type 校验后入队",
    ("GET", "/api/print/calibration/sheet"): "套打校准样张，登录态即可，不含业务数据",
    # ---- 登录态 + 自带范围（待办/搜索/审批只读）----
    ("GET", "/api/inbox"): "登录态即可，只返回本人待办",
    ("GET", "/api/inbox/unread-count"): "登录态即可，只返回本人未读数",
    ("POST", "/api/inbox/{notification_id}/read"): "登录态即可，只能标记本人待办",
    ("POST", "/api/inbox/read-all"): "登录态即可，只能清本人待办",
    ("GET", "/api/search"): "登录态即可，结果按各模块权限与数据范围裁剪",
    ("GET", "/api/approvals/pending"): "登录态即可，只返回本人可审批的单据",
    ("GET", "/api/approvals/{order_type}/{order_id}/logs"): "登录态即可，审批日志随单据可见性",
    ("GET", "/api/approvals/{order_type}/{order_id}/snapshots"): "登录态即可，审批快照随单据可见性",
    ("GET", "/api/data-scope/effective"): "登录态即可，只返回本人有效数据范围",
    # ---- 已知待收紧（登记为技术债，不允许静默存在）----    # ---- 开放 API：API Key + scope 鉴权（不走登录态权限）----
    ("GET", "/api/open/v1/stock"): "开放 API：X-API-Key + stock:read scope + 进程内限流，见 services/open_api",
    ("GET", "/api/open/v1/orders/sales"): "开放 API：X-API-Key + orders:read scope + 只读，见 services/open_api",
    ("GET", "/api/open/v1/orders/purchase"): "开放 API：X-API-Key + orders:read scope + 只读，见 services/open_api",
    ("POST", "/api/open/v1/orders/sales"): "开放 API：X-API-Key + orders:write scope + Idempotency-Key，只建草稿，见 services/open_api",
    ("POST", "/api/open/v1/orders/purchase"): "开放 API：X-API-Key + orders:write scope + Idempotency-Key，只建草稿，见 services/open_api",
}


def _declared_perms(route: APIRoute) -> set:
    found = set()
    stack = list(route.dependant.dependencies)
    while stack:
        dependency = stack.pop()
        marker = getattr(dependency.call, "required_perms", None)
        if marker:
            found.update(marker)
        stack.extend(dependency.dependencies)
    return found


def _iter_routes(routes):
    """兼容 FastAPI 0.115 的扁平路由与较新版本延迟包装的 _IncludedRouter。"""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
            continue
        included = getattr(route, "original_router", None)
        if included is not None:
            yield from _iter_routes(included.routes)
            continue
        nested = getattr(route, "routes", None)
        if nested is not None:
            yield from _iter_routes(nested)


def _api_routes():
    for route in _iter_routes(app.routes):
        if route.path.startswith("/api"):
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                yield method, route.path, route


def test_every_api_route_declares_permission_or_is_reviewed():
    """未声明权限且未登记的端点直接失败，防止新增「看不见权限」的接口。"""
    undeclared = []
    reviewed = set()
    total = 0
    declared = 0
    for method, path, route in _api_routes():
        total += 1
        key = (method, path)
        perms = _declared_perms(route)
        if perms:
            declared += 1
            continue
        if key in ALLOWLIST:
            reviewed.add(key)
            continue
        undeclared.append(f"{method} {path}")
    assert not undeclared, (
        "以下端点既没有声明式权限，也没有登记复核结论：\n"
        + "\n".join(sorted(undeclared))
        + "\n请补 require_perm/require_any_perm，或在测试 ALLOWLIST 中写明结论。"
    )
    # 白名单不得过期（端点已删除或已补声明式权限时必须同步移除）
    stale = sorted(set(ALLOWLIST) - reviewed)
    assert not stale, "白名单存在过期条目，请移除：" + ", ".join(f"{m} {p}" for m, p in stale)
    assert declared >= total - len(ALLOWLIST), "声明式权限统计异常"
    assert len(ALLOWLIST) <= 45, "未声明权限端点数量失控，必须先加固再合并"


def test_allowlist_entries_have_review_reason():
    """白名单每条都必须写明结论，禁止用空理由绕过。"""
    for key, reason in ALLOWLIST.items():
        assert key[0] in {"GET", "POST", "PUT", "PATCH", "DELETE"}, key
        assert key[1].startswith("/api/"), key
        assert isinstance(reason, str) and len(reason) >= 5, key


def test_perm_marker_matches_runtime_permissions():
    """deps 标记必须与真实权限字符串一致，避免标记与实现漂移。"""
    from app.deps import require_any_perm, require_perm

    single = require_perm("product:view")
    assert single.required_perms == ("product:view",)
    assert single.permission_mode == "all"

    either = require_any_perm("inventory:view", "transfer:view")
    assert either.required_perms == ("inventory:view", "transfer:view")
    assert either.permission_mode == "any"
