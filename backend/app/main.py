from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .audit import AuditMiddleware
from .database import SessionLocal, backup_before_upgrade, ensure_schema
from .scheduler import scheduler
from .seed import seed
from .services import backup as backup_service
from .services import gl as gl_service
# 导入即注册 Session.before_flush：金额语义列写入前统一按分舍入（PR-15）
from .services import money_guard  # noqa: F401
from .services.field_registry import service as field_registry_service
from .routers import (
    access,
    adjustments,
    ai,
    ai_models,
    approval_rules,
    approvals,
    audit,
    auth,
    automations,
    autonomous,
    backup,
    bank,
    bom,
    consistency,
    creation_center,
    credit,
    credit_admin,
    dashboard,
    data_exchange,
    onboarding,
    data_scope,
    decision,
    document_center,
    document_links,
    document_import,
    dynamic_view,
    field_registry,
    file_access,
    finance,
    finance_precision,
    inbox,
    inbounds,    inquiries,
    inventory,
    invoices,
    ledger,
    mes,
    notifications,
    open_api,
    order_intake,
    outbounds,
    partners,
    payables,
    period,
    pipeline,
    print_center,
    pro_data,
    business_tags,
    print_jobs,
    production,
    production_center,
    quality,
    products,
    public_statements,
    purchase,
    quotes,
    receivables,
    reconciliation,
    reports,
    requisitions,
    returns,
    risk,
    sales,
    search,
    settings as settings_router,
    setup_center,
    stocktakes,
    tax,
    template_bridge,
    templates,
    transfers,
    units,
    uploads,
    users,
    view_config,
    vision,
    warehouses,
    wms,
    workflow,
)
from .routers import spreadsheet_io


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 版本升级后的首次启动先备份旧库，再执行结构补齐；备份失败不阻断启动（只告警），
    # 以免因磁盘临时不可写导致整个系统起不来。
    try:
        backup = backup_before_upgrade(settings.VERSION)
        if backup:
            logging.getLogger("erp.startup").info("升级前已备份数据库：%s", backup)
    except Exception:  # noqa: BLE001
        logging.getLogger("erp.startup").exception("升级前数据库备份失败，继续启动")
    ensure_schema()
    db = SessionLocal()
    try:
        seed(db)
        # 启动时一次性清理历史遗留的孤儿授权行；请求热路径不再执行写清理
        from .services import access_control as access_control_service

        access_control_service.cleanup_orphan_grants(db)
        db.commit()
        gl_service.seed_accounts(db)
        # 字段注册表为空时按代码目录初始化一次；有记录则保留管理员改动
        field_registry_service.ensure_registry(db)
        # 系统标准标签按代码目录同步：只补新增/更新规则，不动企业自定义标签
        from .services import tags as tag_service
        from .services.field_registry import service as field_registry

        tag_service.sync_system_tags(db, field_registry.TENANT_DEFAULT)
    finally:
        db.close()
    # 后台巡检与自动化规则求值；没有它，没人动库存时系统永远不预警
    scheduler.start()
    try:
        yield
    finally:
        await scheduler.stop()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.VERSION,
    description="AI 辅助的企业资源管理系统（ERP）后端服务",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(AuditMiddleware)


@app.middleware("http")
async def maintenance_write_guard(request: Request, call_next):
    """灾备恢复期间阻止新的业务写入，避免并发请求修改正在恢复的数据库。"""
    path = request.url.path
    if (
        backup_service.is_maintenance()
        and request.method not in ("GET", "HEAD", "OPTIONS")
        and not path.startswith("/api/backups")
    ):
        return JSONResponse(
            status_code=503,
            content={"detail": "系统正在执行数据恢复，暂时禁止业务写入，请稍后重试"},
        )
    return await call_next(request)


settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
# 敏感附件禁止公开静态挂载：/uploads 统一走 file_access 鉴权路由（登录 + 目录权限 + 访问审计）
app.include_router(file_access.router)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(access.router)
app.include_router(data_scope.router)
app.include_router(spreadsheet_io.router)
app.include_router(products.router)
app.include_router(units.router)
app.include_router(vision.router)
app.include_router(partners.router)
app.include_router(credit.router)
app.include_router(inventory.router)
app.include_router(wms.router)
app.include_router(warehouses.router)
app.include_router(consistency.router)
app.include_router(creation_center.router)
app.include_router(open_api.router)
app.include_router(transfers.router)
app.include_router(sales.router)
app.include_router(purchase.router)
app.include_router(bom.router)
app.include_router(production.router)
app.include_router(production_center.router)
app.include_router(mes.router)
app.include_router(quality.router)
app.include_router(quotes.router)
app.include_router(requisitions.router)
app.include_router(inquiries.router)
app.include_router(adjustments.router)
app.include_router(reports.router)
app.include_router(approvals.router)
app.include_router(approval_rules.router)
app.include_router(credit_admin.router)
app.include_router(returns.router)
app.include_router(stocktakes.router)
app.include_router(inbounds.router)
app.include_router(outbounds.router)
app.include_router(print_jobs.router)
app.include_router(templates.router)
app.include_router(document_center.router)
app.include_router(document_links.router)
app.include_router(uploads.router)
app.include_router(receivables.router)
app.include_router(finance_precision.router)
app.include_router(payables.router)
app.include_router(reconciliation.router)
app.include_router(invoices.router)
app.include_router(public_statements.router)
app.include_router(dashboard.router)
app.include_router(workflow.router)
app.include_router(decision.router)
app.include_router(data_exchange.router)
app.include_router(document_import.router)
app.include_router(finance.router)
app.include_router(ledger.router)
app.include_router(period.router)
app.include_router(pipeline.router)
app.include_router(tax.router)
app.include_router(bank.router)
app.include_router(ai.router)
app.include_router(ai_models.router)
app.include_router(audit.router)
app.include_router(notifications.router)
app.include_router(order_intake.router)
app.include_router(inbox.router)
app.include_router(automations.router)
app.include_router(autonomous.router)
app.include_router(risk.router)
app.include_router(search.router)
app.include_router(field_registry.router)
app.include_router(view_config.router)
app.include_router(dynamic_view.router)
app.include_router(pro_data.router)
app.include_router(print_center.router)
app.include_router(business_tags.router)
app.include_router(template_bridge.router)
app.include_router(settings_router.router)
app.include_router(setup_center.router)
app.include_router(onboarding.router)
app.include_router(backup.router)
from .routers import bom_custom

app.include_router(bom_custom.router)


@app.get("/api/health", tags=["系统"])
def health():
    return {
        "status": "ok",
        "app": settings.APP_NAME,
        "version": settings.VERSION,
        "llm_enabled": settings.llm_enabled,
        "credit_policy": settings.CREDIT_POLICY,
        "scheduler": scheduler.jobs if settings.SCHEDULER_ENABLED else [],
    }


# ---- 桌面版静态资源托管 ----
# 打包后前端 dist 随安装包一起分发，由后端同源提供；前端用的是 hash 路由，
# 所以只需要把 index.html 兜底返回，不必做路由重写。
_frontend_dir = settings.FRONTEND_DIR
if _frontend_dir.is_dir():
    _assets_dir = _frontend_dir / "assets"
    if _assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=_assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_frontend(full_path: str):
        if full_path.startswith(("api/", "uploads/", "docs", "redoc")):
            raise HTTPException(status_code=404, detail="Not Found")
        if full_path:
            candidate = (_frontend_dir / full_path).resolve()
            if candidate.is_file() and _frontend_dir.resolve() in candidate.parents:
                return FileResponse(candidate)
        return FileResponse(_frontend_dir / "index.html", headers={"Cache-Control": "no-cache"})
