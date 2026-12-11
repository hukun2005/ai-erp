"""三系统功能一致性守护测试。

Windows 7 兼容版与 Windows 10/11 主版本由**同一份后端源码**打包，所以"功能一致"
在结构上由本测试保证：任何一次改动如果删掉了某个业务模块的接口，测试立即失败，
不会出现"只有主版本有、Win7 版没有"的隐性缩水。

同时校验 OpenAPI 能正常生成——这是两个运行环境启动后的第一件事，
schema 生成失败等同于前端整站不可用。
"""
from __future__ import annotations

from app.main import app

# 对应任务书第七章的模块清单，按业务域分组（前缀取自实际路由注册）
REQUIRED_MODULES = {
    # 1. 基础系统
    "基础-登录认证": ["/api/auth"],
    "基础-用户与权限": ["/api/users", "/api/settings"],
    "基础-消息通知": ["/api/inbox", "/api/notifications"],
    # 2. 采购与销售
    "采购-订单": ["/api/purchase-orders", "/api/purchase-requisitions", "/api/purchase-inquiries"],
    "采购-入库": ["/api/inbounds"],
    "销售-报价与订单": ["/api/quotations", "/api/sales-orders"],
    "销售-出库": ["/api/outbounds"],
    "退货": ["/api/returns"],
    "往来单位": ["/api/customers"],
    # 3. 仓储与库存
    "库存-查询与预警": ["/api/inventory", "/api/warehouses", "/api/products"],
    "库存-盘点调拨": ["/api/stocktakes", "/api/transfers", "/api/stock-adjustments"],
    # 4. 财务
    "财务-应收应付": ["/api/finance"],
    "财务-银行与对账": ["/api/bank", "/api/reconciliation"],
    "财务-总账与期间": ["/api/ledger", "/api/period"],
    "财务-报表与税务": ["/api/reports", "/api/tax"],
    # 5. AI
    "AI-智能中心": ["/api/ai"],
    "AI-经营决策": ["/api/decision"],
    "AI-图片识别": ["/api/vision"],
    "AI-自动化": ["/api/automations", "/api/approval-rules"],
    # 6. 数据处理
    "数据-导入导出": ["/api/data-exchange"],
    "数据-备份恢复": ["/api/backups"],
    "数据-打印与模板": ["/api/print", "/api/templates"],
}


def _routes() -> list[str]:
    """以 OpenAPI 暴露的路径为准：它就是前端实际可调用的接口清单。"""
    return list(app.openapi().get("paths", {}).keys())


def test_all_business_modules_registered():
    paths = _routes()
    missing = []
    for module, prefixes in REQUIRED_MODULES.items():
        for prefix in prefixes:
            if not any(path.startswith(prefix) for path in paths):
                missing.append(f"{module} -> {prefix}")
    assert not missing, "以下业务模块接口缺失（会导致 Win7 版与主版本功能不一致）：\n" + "\n".join(missing)


def test_openapi_schema_generates():
    """两个运行环境都用同一份 schema 生成逻辑，这里确保它能正常生成。"""
    schema = app.openapi()
    assert schema.get("openapi")
    assert len(schema.get("paths", {})) > 100, "接口数量异常，可能有大面积模块未注册"
