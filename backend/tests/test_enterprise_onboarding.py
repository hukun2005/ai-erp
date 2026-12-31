"""企业初始化与数据迁移中心后端集成测试。"""
from __future__ import annotations

import io
import time
from datetime import datetime

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from app import database
from app.models import (
    BillOfMaterials,
    BomItem,
    Customer,
    EnterpriseOnboarding,
    MigrationArchiveRecord,
    MigrationBatch,
    MigrationBatchRow,
    OpeningAccountBalance,
    OpeningBalance,
    Product,
    ProductionMaterial,
    ProductionOrder,
    PurchaseOrder,
    SalesOrder,
    StockBalance,
    StockLog,
    StockReservation,
    Supplier,
    UnitConversion,
    UnitGroup,
    User,
    Voucher,
)
from app.security import create_access_token


def xlsx_bytes(headers, rows):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def csv_bytes(headers, rows):
    lines = [",".join(headers)] + [",".join("" if v is None else str(v) for v in row) for row in rows]
    return ("\n".join(lines) + "\n").encode("utf-8-sig")


def upload(api, filename, content, import_type="", data_mode="archive", **extra):
    data = {"import_type": import_type, "data_mode": data_mode}
    data.update({k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in extra.items()})
    return api.client.post(
        "/api/onboarding/migration/upload",
        files=[("files", (filename, content, "application/octet-stream"))],
        data=data,
    )


def do_import(api, batch_id, **payload):
    body = {"background": False}
    body.update(payload)
    return api.client.post(f"/api/onboarding/migration/batches/{batch_id}/import", json=body)


def batch_detail(api, batch_id, **params):
    return api.client.get(f"/api/onboarding/migration/batches/{batch_id}", params=params)


def test_onboarding_status_machine_permissions_and_logs(api):
    res = api.client.get("/api/onboarding/status")
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "NOT_STARTED"
    assert data["onboarding"]["tenant_id"] == "default"
    assert "单企业部署" in data["tenant_note"]
    assert any(item["key"] == "warehouse" and item["status"] == "done" for item in data["checklist"])

    # 非管理员无 onboarding:view 权限
    sales_headers = {"Authorization": f"Bearer {api.sales_token}"}
    assert api.client.get("/api/onboarding/status", headers=sales_headers).status_code == 403

    # 关键前置条件不可跳过
    assert api.client.post("/api/onboarding/steps/profile", json={"skipped": True}).status_code == 400

    assert api.client.post("/api/onboarding/start").status_code == 200
    res = api.client.post("/api/onboarding/profile", json={
        "company_name": "杭州新程科技有限公司",
        "company_short_name": "新程科技",
        "credit_code": "91330100TEST00001X",
        "contact": "王经理",
        "contact_phone": "13800001111",
    })
    assert res.status_code == 200, res.text
    assert res.json()["onboarding"]["company_name"] == "杭州新程科技有限公司"

    res = api.client.post("/api/onboarding/submit-review")
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "WAITING_REVIEW"

    res = api.client.post("/api/onboarding/activate", json={"reason": "初始化核对完成"})
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "ACTIVE"
    assert data["onboarding"]["activated_by"] == "admin"
    assert data["onboarding"]["activated_at"]
    # 重复启用幂等
    assert api.client.post("/api/onboarding/activate", json={}).json()["status"] == "ACTIVE"

    logs = data["status_logs"]
    transitions = [(log["from_status"], log["to_status"]) for log in logs]
    assert ("NOT_STARTED", "IN_PROGRESS") in transitions
    assert ("IN_PROGRESS", "WAITING_REVIEW") in transitions
    assert ("WAITING_REVIEW", "ACTIVE") in transitions
    assert all(log["operator"] == "admin" for log in logs)
    # 启用后禁止修改基础信息
    assert api.client.post("/api/onboarding/profile", json={"company_name": "改名"}).status_code == 400
    # 初始化报告基于真实数据生成
    report = api.client.get("/api/onboarding/report")
    assert report.status_code == 200
    report_data = report.json()
    assert report_data["company"]["company_name"] == "杭州新程科技有限公司"
    assert report_data["status"] == "ACTIVE" and report_data["generated_by"] == "admin"
    assert isinstance(report_data["batches"], list) and report_data["checklist"]


def test_templates_download_and_ai_mapping_duplicate_protection(api):
    res = api.client.get("/api/onboarding/templates")
    assert res.status_code == 200
    catalog = res.json()
    types = {t["import_type"] for t in catalog["templates"]}
    assert {"customer", "supplier", "product", "material", "bom", "warehouse", "opening_stock",
            "sales_order", "purchase_order", "production_order", "opening_receivable",
            "opening_payable", "account_opening"}.issubset(types)
    customer_tpl = next(t for t in catalog["templates"] if t["import_type"] == "customer")
    assert customer_tpl["version"] == "1.0"
    assert customer_tpl["fields"][0]["key"] == "name" and customer_tpl["fields"][0]["required"] is True

    download = api.client.get("/api/onboarding/templates/customer/download")
    assert download.status_code == 200
    assert download.content[:2] == b"PK"
    wb = load_workbook(io.BytesIO(download.content))
    assert "填写说明" in wb.sheetnames
    ws = wb[wb.sheetnames[0]]
    assert [c.value for c in ws[1]][:3] == ["客户名称", "统一社会信用代码", "联系人"]

    content = xlsx_bytes(
        ["客户名称", "联系人", "联系电话", "期初应收", "期初应收日期"],
        [
            ["新程客户有限公司", "张三", "13800000001", 1200, "2026-01-01"],
            ["新程客户有限公司", "张三", "13800000001", 1200, "2026-01-01"],
        ],
    )
    res = upload(api, "客户.xlsx", content)
    assert res.status_code == 200, res.text
    batch = res.json()["batches"][0]
    assert batch["import_type"] == "customer"
    assert batch["status"] == "PREVIEWED"
    assert batch["mapping"]["mapping"]["name"] == "客户名称"
    assert batch["mapping"]["mapping"]["opening_receivable"] == "期初应收"
    assert batch["summary"]["preview_summary"]["preview_success"] == 1
    assert batch["summary"]["preview_summary"]["preview_skipped"] == 1

    imported = do_import(api, batch["id"]).json()
    assert imported["status"] == "COMPLETED"
    assert imported["success_count"] == 1 and imported["skipped_count"] == 1
    with api.session() as db:
        customer = db.scalar(select(Customer).where(Customer.name == "新程客户有限公司"))
        assert customer is not None
        opening = db.scalar(select(OpeningBalance).where(OpeningBalance.partner_type == "customer", OpeningBalance.partner_id == customer.id))
        assert opening is not None and opening.amount == 1200

    # 相同文件重复上传：识别为 DUPLICATE，禁止重复导入
    res2 = upload(api, "客户-再次.xlsx", content)
    dup = res2.json()["batches"][0]
    assert dup["status"] == "DUPLICATE"
    assert dup["duplicate_of"] == batch["id"]
    assert dup["is_duplicate"] is True
    assert do_import(api, dup["id"]).status_code == 400

    # 强制导入允许创建批次，但业务唯一键仍跳过已存在客户
    res3 = upload(api, "客户-强制.xlsx", content, allow_duplicate=True)
    forced = res3.json()["batches"][0]
    assert forced["status"] == "PREVIEWED"
    forced_result = do_import(api, forced["id"]).json()
    assert forced_result["status"] == "COMPLETED"
    assert forced_result["skipped_count"] == 2 and forced_result["success_count"] == 0


def test_manual_mapping_permissions_and_tenant_isolation(api):
    content = csv_bytes(["列A", "列B"], [["手工映射客户", "13700000000"]])
    res = upload(api, "未知资料.csv", content)
    assert res.status_code == 200, res.text
    batch = res.json()["batches"][0]
    assert batch["status"] == "UPLOADED" and batch["import_type"] == ""

    mapped = api.client.post(f"/api/onboarding/migration/batches/{batch['id']}/mapping", json={
        "import_type": "customer",
        "mapping": {"name": "列A", "phone": "列B"},
        "profile_name": "客户手工映射",
    })
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["status"] == "PREVIEWED"
    assert mapped.json()["mapping"]["mapping"] == {"name": "列A", "phone": "列B"}
    preview = api.client.get(f"/api/onboarding/migration/batches/{batch['id']}/preview")
    assert preview.status_code == 200
    assert preview.json()["preview_summary"]["preview_success"] == 1
    assert do_import(api, batch["id"]).json()["status"] == "COMPLETED"
    profiles = api.client.get("/api/onboarding/mapping-profiles").json()["items"]
    assert any(p["name"] == "客户手工映射" and p["import_type"] == "customer" for p in profiles)

    # 财务角色只能处理财务期初，不能上传历史业务或查看无权限类型
    with api.session() as db:
        finance = User(username="fin_onboard", hashed_password="x", full_name="财务", role="finance", is_active=True, tenant_id="default")
        other = User(username="tenant2_admin", hashed_password="x", full_name="租户2", role="admin", is_active=True, tenant_id="tenant-b")
        db.add_all([finance, other])
        db.commit()
        finance_token = create_access_token(finance.id, finance.username)
        other_token = create_access_token(other.id, other.username)
    fin_headers = {"Authorization": f"Bearer {finance_token}"}
    fin_status = api.client.get("/api/onboarding/status", headers=fin_headers)
    assert fin_status.status_code == 200
    assert fin_status.json()["tenant_id"] == "default"
    # 财务可下载模板，但不能导入历史销售
    assert api.client.get("/api/onboarding/templates/customer/download", headers=fin_headers).status_code == 200
    history_content = csv_bytes(
        ["销售单号", "客户名称", "订单日期", "状态", "商品编码", "数量", "单价"],
        [["SO-DENY-1", "杭州远航机电有限公司", "2025-01-01", "已完成", "SKU-1001", 1, 150]],
    )
    deny = api.client.post(
        "/api/onboarding/migration/upload",
        headers=fin_headers,
        files=[("files", ("销售订单.csv", history_content, "text/csv"))],
        data={"import_type": "sales_order", "data_mode": "archive"},
    )
    assert deny.status_code == 403

    # 跨租户：租户 B 的批次对默认租户不可见，也不能访问/导入
    other_headers = {"Authorization": f"Bearer {other_token}"}
    tenant_b_customer = csv_bytes(["客户名称"], [["租户B客户"]])
    created = api.client.post(
        "/api/onboarding/migration/upload",
        headers=other_headers,
        files=[("files", ("租户B客户.csv", tenant_b_customer, "text/csv"))],
        data={"import_type": "customer", "data_mode": "archive"},
    )
    assert created.status_code == 200, created.text
    other_batch_id = created.json()["batches"][0]["id"]
    assert api.client.get(f"/api/onboarding/migration/batches/{other_batch_id}").status_code == 404
    assert api.client.post(f"/api/onboarding/migration/batches/{other_batch_id}/import", json={"background": False}).status_code == 404
    assert api.client.get(f"/api/onboarding/migration/batches/{other_batch_id}", headers=other_headers).status_code == 200
    other_status = api.client.get("/api/onboarding/status", headers=other_headers).json()
    assert other_status["tenant_id"] == "tenant-b"
    assert other_status["counts"]["batches"] == 1
    assert api.client.post("/api/onboarding/start", headers=other_headers).status_code == 200
    with api.session() as db:
        row = db.scalar(select(EnterpriseOnboarding).where(EnterpriseOnboarding.tenant_id == "tenant-b"))
        assert row is not None and row.status == "IN_PROGRESS"
        # 租户 B 的初始化状态与默认租户互相独立
        default_row = db.scalar(select(EnterpriseOnboarding).where(EnterpriseOnboarding.tenant_id == "default"))
        assert default_row is None or default_row.status == "NOT_STARTED"


def test_bom_multilevel_cycle_and_missing_reference(api):
    product_csv = csv_bytes(
        ["商品编码", "商品名称", "物料类型", "计量单位"],
        [["SKU-3001", "半成品机芯", "半成品", "件"]],
    )
    res = upload(api, "商品.csv", product_csv, import_type="product")
    assert do_import(api, res.json()["batches"][0]["id"]).json()["status"] == "COMPLETED"

    bom_csv = csv_bytes(
        ["BOM编号", "父物料编码", "版本", "子物料编码", "用量", "单位", "损耗率"],
        [
            ["BOM-TOP", "SKU-1001", "V1", "SKU-3001", 1, "件", 1],
            ["BOM-MID", "SKU-3001", "V1", "RM-2001", 2, "个", 2],
        ],
    )
    res = upload(api, "BOM.csv", bom_csv, import_type="bom")
    batch = res.json()["batches"][0]
    assert batch["status"] == "PREVIEWED"
    assert batch["summary"]["preview_summary"]["preview_success"] == 2
    result = do_import(api, batch["id"]).json()
    assert result["status"] == "COMPLETED" and result["success_count"] == 2
    with api.session() as db:
        assert db.query(BillOfMaterials).count() == 2
        assert all(b.status == "draft" and b.audit_status == "draft" for b in db.query(BillOfMaterials).all())

    # 循环引用：RM-2001 -> SKU-1001 会与已有 BOM 形成环
    cycle_csv = csv_bytes(
        ["BOM编号", "父物料编码", "子物料编码", "用量"],
        [["BOM-CYCLE", "RM-2001", "SKU-1001", 1]],
    )
    cycle_batch = upload(api, "BOM循环.csv", cycle_csv, import_type="bom").json()["batches"][0]
    cycle_result = do_import(api, cycle_batch["id"]).json()
    assert cycle_result["status"] == "FAILED"
    rows = api.client.get(f"/api/onboarding/migration/batches/{cycle_batch['id']}/rows").json()["items"]
    assert rows and "循环引用" in rows[0]["message"]

    # 缺失子物料引用
    missing_csv = csv_bytes(
        ["BOM编号", "父物料编码", "子物料编码", "用量"],
        [["BOM-MISS", "SKU-1001", "NOT-EXIST", 1]],
    )
    missing_batch = upload(api, "BOM缺料.csv", missing_csv, import_type="bom").json()["batches"][0]
    missing_result = do_import(api, missing_batch["id"]).json()
    assert missing_result["status"] == "FAILED"
    rows = api.client.get(f"/api/onboarding/migration/batches/{missing_batch['id']}/rows").json()["items"]
    assert rows and "不存在" in rows[0]["message"]


def test_opening_stock_business_service_duplicate_and_rollback(api):
    content = csv_bytes(
        ["仓库编码", "库位编码", "商品编码", "批次号", "库存数量", "可用数量", "冻结数量", "预留数量", "库存成本", "库存金额"],
        [["MAIN", "A-01", "RM-2001", "B-OPEN-1", 10, 7, 2, 1, 5, 50]],
    )
    res = upload(api, "库存期初.csv", content, import_type="opening_stock")
    batch = res.json()["batches"][0]
    assert batch["status"] == "PREVIEWED"
    assert batch["summary"]["preview_summary"]["preview_success"] == 1
    result = do_import(api, batch["id"]).json()
    assert result["status"] == "COMPLETED", result
    assert result["success_count"] == 1

    with api.session() as db:
        material = db.scalar(select(Product).where(Product.sku == "RM-2001"))
        balance = db.scalar(select(StockBalance).where(StockBalance.product_id == material.id, StockBalance.batch_no == "B-OPEN-1"))
        assert balance.quantity == 10 and balance.frozen_qty == 2 and balance.unit_cost == 5
        log = db.scalar(select(StockLog).where(StockLog.product_id == material.id, StockLog.biz_type == "期初库存"))
        assert log.change_qty == 10 and log.stock_after == 10 and log.ref_no == batch["batch_no"]
        reservation = db.scalar(select(StockReservation).where(StockReservation.product_id == material.id, StockReservation.order_type == "opening"))
        assert reservation.quantity == 1 and reservation.status == "active"
        assert material.stock_qty == 10

    # 不同文件相同业务数据：已存在库存，禁止重复增加
    content2 = csv_bytes(
        ["仓库编码", "库位编码", "商品编码", "批次号", "库存数量", "冻结数量", "预留数量", "库存成本"],
        [["MAIN", "A-01", "RM-2001", "B-OPEN-1", 10, 0, 0, 5]],
    )
    batch2 = upload(api, "库存期初-重复业务.csv", content2, import_type="opening_stock").json()["batches"][0]
    result2 = do_import(api, batch2["id"]).json()
    assert result2["status"] == "FAILED"
    rows2 = api.client.get(f"/api/onboarding/migration/batches/{batch2['id']}/rows").json()["items"]
    assert "禁止重复导入" in rows2[0]["message"]
    with api.session() as db:
        material = db.scalar(select(Product).where(Product.sku == "RM-2001"))
        assert material.stock_qty == 10

    # 负数/缺少成本/可用数量不一致/批次管理缺批次
    bad = csv_bytes(
        ["仓库编码", "库位编码", "商品编码", "库存数量", "可用数量", "库存成本"],
        [
            ["MAIN", "A-01", "RM-2001", -1, "", 5],
            ["MAIN", "A-01", "RM-2001", 2, "", ""],
            ["MAIN", "A-01", "RM-2001", 2, 1, 5],
        ],
    )
    bad_batch = upload(api, "库存期初-异常.csv", bad, import_type="opening_stock").json()["batches"][0]
    bad_result = do_import(api, bad_batch["id"]).json()
    assert bad_result["status"] == "FAILED"
    bad_rows = api.client.get(f"/api/onboarding/migration/batches/{bad_batch['id']}/rows").json()["items"]
    assert len(bad_rows) == 3 and all(r["status"] == "failed" for r in bad_rows)
    assert "负数" in bad_rows[0]["message"]
    assert "不会编造历史成本" in bad_rows[1]["message"]
    assert "不一致" in bad_rows[2]["message"]

    # 回滚：走反向库存流水，释放预留与冻结
    rollback = api.client.post(f"/api/onboarding/migration/batches/{batch['id']}/rollback", json={"reason": "期初数据录错"})
    assert rollback.status_code == 200, rollback.text
    assert rollback.json()["status"] == "ROLLED_BACK"
    with api.session() as db:
        material = db.scalar(select(Product).where(Product.sku == "RM-2001"))
        balance = db.scalar(select(StockBalance).where(StockBalance.product_id == material.id, StockBalance.batch_no == "B-OPEN-1"))
        assert balance.quantity == 0 and balance.frozen_qty == 0
        assert material.stock_qty == 0
        reservation = db.scalar(select(StockReservation).where(StockReservation.product_id == material.id, StockReservation.order_type == "opening"))
        assert reservation.status == "released"
        out_log = db.scalar(select(StockLog).where(StockLog.product_id == material.id, StockLog.biz_type == "期初库存回滚"))
        assert out_log.change_qty == -10


def test_history_archive_connect_modes_and_production(api):
    with api.session() as db:
        before_logs = db.query(StockLog).count()
        before_vouchers = db.query(Voucher).count()

    archive_csv = csv_bytes(
        ["销售单号", "客户名称", "订单日期", "状态", "商品编码", "数量", "单价", "已出库数量", "已退货数量", "剩余数量"],
        [["SO-H-001", "杭州远航机电有限公司", "2025-12-01", "已完成", "SKU-1001", 10, 150, 10, 0, 0]],
    )
    batch = upload(api, "销售订单-档案.csv", archive_csv, import_type="sales_order", data_mode="archive").json()["batches"][0]
    result = do_import(api, batch["id"]).json()
    assert result["status"] == "COMPLETED", result
    with api.session() as db:
        order = db.scalar(select(SalesOrder).where(SalesOrder.order_no == "SO-H-001"))
        assert order is not None and order.status == "completed"
        assert order.remark.startswith("[迁移历史档案]")
        assert db.query(StockLog).count() == before_logs
        assert db.query(Voucher).count() == before_vouchers
        assert db.scalar(select(MigrationArchiveRecord).where(MigrationArchiveRecord.doc_no == "SO-H-001", MigrationArchiveRecord.batch_id == batch["id"])) is not None

    # 业务衔接模式拒绝已完成订单
    connect_done = csv_bytes(
        ["销售单号", "客户名称", "状态", "商品编码", "数量", "单价", "已出库数量", "剩余数量"],
        [["SO-C-DONE", "杭州远航机电有限公司", "已完成", "SKU-1001", 5, 150, 5, 0]],
    )
    batch_cd = upload(api, "销售订单-衔接完成.csv", connect_done, import_type="sales_order", data_mode="connect").json()["batches"][0]
    result_cd = do_import(api, batch_cd["id"]).json()
    assert result_cd["status"] == "FAILED"
    rows_cd = api.client.get(f"/api/onboarding/migration/batches/{batch_cd['id']}/rows").json()["items"]
    assert "仅支持未完成" in rows_cd[0]["message"]

    # 业务衔接模式：未完成订单按剩余数量生成正式未完成单据，不扣库存
    connect_csv = csv_bytes(
        ["销售单号", "客户名称", "状态", "商品编码", "数量", "单价", "已出库数量", "已退货数量", "剩余数量"],
        [["SO-C-001", "杭州远航机电有限公司", "已确认", "SKU-1001", 10, 150, 2, 0, 8]],
    )
    batch_c = upload(api, "销售订单-衔接.csv", connect_csv, import_type="sales_order", data_mode="connect").json()["batches"][0]
    result_c = do_import(api, batch_c["id"]).json()
    assert result_c["status"] == "COMPLETED", result_c
    with api.session() as db:
        order = db.scalar(select(SalesOrder).where(SalesOrder.order_no == "SO-C-001"))
        assert order is not None and order.status == "confirmed"
        assert order.items[0].quantity == 8
        assert db.query(StockLog).count() == before_logs
        assert db.query(Voucher).count() == before_vouchers

    # 采购历史档案
    purchase_csv = csv_bytes(
        ["采购单号", "供应商名称", "状态", "商品编码", "数量", "单价", "已收货数量", "剩余数量"],
        [["PO-H-001", "上海精工机械有限公司", "已入库", "RM-2001", 5, 38.5, 5, 0]],
    )
    batch_p = upload(api, "采购订单-档案.csv", purchase_csv, import_type="purchase_order", data_mode="archive").json()["batches"][0]
    assert do_import(api, batch_p["id"]).json()["status"] == "COMPLETED"
    with api.session() as db:
        po = db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == "PO-H-001"))
        assert po is not None and po.status == "received"
        assert db.query(StockLog).count() == before_logs

    # 生产历史档案（工单+物料+领料记录）
    prod_csv = csv_bytes(
        ["生产单号", "工单号", "成品编码", "生产数量", "仓库编码", "状态", "物料编码", "需求数量", "已领数量", "已退数量", "完工数量"],
        [["MO-H-001", "WO-H-001", "SKU-1001", 10, "MAIN", "已完工", "RM-2001", 20, 20, 0, 10]],
    )
    batch_mo = upload(api, "生产订单-档案.csv", prod_csv, import_type="production_order", data_mode="archive").json()["batches"][0]
    assert do_import(api, batch_mo["id"]).json()["status"] == "COMPLETED"
    with api.session() as db:
        mo = db.scalar(select(ProductionOrder).where(ProductionOrder.order_no == "MO-H-001"))
        assert mo is not None and mo.status == "completed"
        assert db.query(ProductionMaterial).filter(ProductionMaterial.production_id == mo.id).count() == 1
        assert db.query(StockLog).count() == before_logs
    issue_csv = csv_bytes(
        ["生产单号", "记录类型", "物料编码", "数量", "发生日期"],
        [["MO-H-001", "领料", "RM-2001", 20, "2025-11-02"]],
    )
    batch_issue = upload(api, "生产领料-档案.csv", issue_csv, import_type="production_issue", data_mode="archive").json()["batches"][0]
    assert do_import(api, batch_issue["id"]).json()["status"] == "COMPLETED"
    with api.session() as db:
        assert db.query(StockLog).count() == before_logs
        assert db.scalar(select(MigrationArchiveRecord).where(MigrationArchiveRecord.batch_id == batch_issue["id"], MigrationArchiveRecord.entity_type == "production_issue")) is not None


def test_finance_opening_draft_balance_confirm_and_rollback(api):
    period = "2026-01"
    account_csv = csv_bytes(
        ["科目编码", "科目名称", "期间", "借方期初", "贷方期初"],
        [["1002", "银行存款", period, 1000, 0], ["2001", "短期借款", period, 0, 1000]],
    )
    batch_acc = upload(api, "科目期初.csv", account_csv, import_type="account_opening").json()["batches"][0]
    result_acc = do_import(api, batch_acc["id"]).json()
    assert result_acc["status"] == "COMPLETED", result_acc
    with api.session() as db:
        assert db.query(OpeningAccountBalance).filter(OpeningAccountBalance.period == period).count() == 2
        assert db.query(Voucher).filter(Voucher.source_type == "opening").count() == 0

    advance_csv = csv_bytes(
        ["客户名称", "金额", "期间"],
        [["杭州远航机电有限公司", 500, period]],
    )
    batch_ar = upload(api, "预收款.csv", advance_csv, import_type="opening_advance_receipt").json()["batches"][0]
    assert do_import(api, batch_ar["id"]).json()["status"] == "COMPLETED"
    advance_pay_csv = csv_bytes(
        ["供应商名称", "金额", "期间"],
        [["上海精工机械有限公司", 500, period]],
    )
    batch_ap = upload(api, "预付款.csv", advance_pay_csv, import_type="opening_advance_payment").json()["batches"][0]
    assert do_import(api, batch_ap["id"]).json()["status"] == "COMPLETED"
    accounts = api.client.get("/api/onboarding/migration/opening-accounts", params={"period": period})
    assert accounts.status_code == 200
    accounts_data = accounts.json()
    assert len(accounts_data["items"]) == 4
    assert accounts_data["periods"][0]["balanced"] is True
    assert accounts_data["periods"][0]["debit"] == 1500 and accounts_data["periods"][0]["credit"] == 1500

    # 财务角色确认并生成期初凭证
    with api.session() as db:
        finance = User(username="fin_confirm", hashed_password="x", full_name="财务", role="finance", is_active=True, tenant_id="default")
        db.add(finance)
        db.commit()
        fin_token = create_access_token(finance.id, finance.username)
    fin_headers = {"Authorization": f"Bearer {fin_token}"}
    confirm = api.client.post("/api/onboarding/migration/opening-accounts/confirm", headers=fin_headers, json={"period": period, "reason": "期初核对"})
    assert confirm.status_code == 200, confirm.text
    body = confirm.json()
    assert body["confirmed"] is True and body["count"] == 4
    assert body["total_debit"] == 1500 and body["total_credit"] == 1500
    with api.session() as db:
        voucher = db.get(Voucher, body["voucher_id"])
        assert voucher.status == "posted" and voucher.source_type == "opening" and voucher.total_debit == 1500
        assert db.query(OpeningAccountBalance).filter(OpeningAccountBalance.period == period, OpeningAccountBalance.status == "confirmed").count() == 4
    again = api.client.post("/api/onboarding/migration/opening-accounts/confirm", headers=fin_headers, json={"period": period})
    assert again.status_code == 200 and again.json()["already_confirmed"] is True

    # 回滚科目期初批次：生成冲销凭证并标记原凭证作废
    rollback = api.client.post(f"/api/onboarding/migration/batches/{batch_acc['id']}/rollback", json={"reason": "期初金额修正"})
    assert rollback.status_code == 200, rollback.text
    with api.session() as db:
        original = db.get(Voucher, body["voucher_id"])
        assert original.status == "voided"
        reversal = db.scalar(select(Voucher).where(Voucher.source_type == "opening_reversal", Voucher.source_no == f"ROLLBACK-{batch_acc['batch_no']}"))
        assert reversal is not None and reversal.total_debit == 1500
        assert db.query(OpeningAccountBalance).filter(OpeningAccountBalance.period == period, OpeningAccountBalance.status == "rolled_back").count() == 4

    # 借贷不平衡：整批拒绝且不落草稿
    bad_csv = csv_bytes(
        ["科目编码", "期间", "借方期初", "贷方期初"],
        [["1002", "2026-02", 100, 0], ["2001", "2026-02", 0, 90]],
    )
    bad_batch = upload(api, "科目期初-不平衡.csv", bad_csv, import_type="account_opening").json()["batches"][0]
    bad_result = do_import(api, bad_batch["id"]).json()
    assert bad_result["status"] == "FAILED"
    bad_rows = api.client.get(f"/api/onboarding/migration/batches/{bad_batch['id']}/rows").json()["items"]
    assert "借贷不平衡" in bad_rows[0]["message"]
    with api.session() as db:
        assert db.query(OpeningAccountBalance).filter(OpeningAccountBalance.period == "2026-02").count() == 0

    # 不存在的科目不允许编造
    invalid_csv = csv_bytes(
        ["科目编码", "期间", "借方期初", "贷方期初"],
        [["9999", "2026-03", 100, 0]],
    )
    invalid_batch = upload(api, "科目期初-非法科目.csv", invalid_csv, import_type="account_opening").json()["batches"][0]
    invalid_result = do_import(api, invalid_batch["id"]).json()
    assert invalid_result["status"] == "FAILED"
    rows = api.client.get(f"/api/onboarding/migration/batches/{invalid_batch['id']}/rows").json()["items"]
    assert "不会编造科目" in rows[0]["message"]


def test_large_batch_chunked_resume_and_background(api, monkeypatch):
    rows = [[f"LARGE-{i:05d}", f"批量客户{i}"] for i in range(300)]
    content = csv_bytes(["客户名称", "联系人"], rows)
    batch = upload(api, "批量客户.csv", content, import_type="customer").json()["batches"][0]
    assert batch["total_rows"] == 300

    # 模拟中断：仅处理前 100 行后暂停
    paused = do_import(api, batch["id"], stop_after_rows=100).json()
    assert paused["status"] == "PAUSED" and paused["processed_rows"] == 100 and paused["success_count"] == 100
    resumed = api.client.post(f"/api/onboarding/migration/batches/{batch['id']}/resume")
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "COMPLETED"
    assert resumed.json()["success_count"] == 300
    with api.session() as db:
        assert db.query(Customer).filter(Customer.name.like("LARGE-%")).count() == 300

    # 后台任务路径：把 SessionLocal 指向测试 sessionmaker
    monkeypatch.setattr(database, "SessionLocal", api.session)
    content2 = csv_bytes(["客户名称"], [[f"BG-{i:04d}"] for i in range(60)])
    batch2 = upload(api, "后台客户.csv", content2, import_type="customer").json()["batches"][0]
    resp = do_import(api, batch2["id"], background=True)
    assert resp.status_code == 200, resp.text
    detail = batch_detail(api, batch2["id"]).json()
    assert detail["status"] == "COMPLETED" and detail["success_count"] == 60

    # 1000 行性能基线：真实导入，不模拟进度
    perf_content = csv_bytes(["客户名称"], [[f"PERF-{i:05d}"] for i in range(1000)])
    perf_batch = upload(api, "性能客户1000.csv", perf_content, import_type="customer").json()["batches"][0]
    started = time.perf_counter()
    perf_result = do_import(api, perf_batch["id"]).json()
    elapsed = time.perf_counter() - started
    assert perf_result["status"] == "COMPLETED" and perf_result["success_count"] == 1000
    assert elapsed < 30, f"1000 行导入耗时过长：{elapsed:.2f}s"


def test_migration_plan_relations_and_rollback_blocked(api):
    customer_csv = csv_bytes(["客户名称"], [["计划关联客户"]])
    customer_batch = upload(api, "计划客户.csv", customer_csv, import_type="customer").json()["batches"][0]
    sales_csv = csv_bytes(
        ["销售单号", "客户名称", "状态", "商品编码", "数量", "单价", "剩余数量"],
        [
            ["SO-PLAN-1", "计划关联客户", "草稿", "SKU-1001", 2, 150, 2],
            ["SO-PLAN-2", "未知客户", "草稿", "SKU-1001", 1, 150, 1],
        ],
    )
    sales_batch = upload(api, "计划销售.csv", sales_csv, import_type="sales_order", data_mode="connect").json()["batches"][0]
    plan = api.client.get("/api/onboarding/migration/plan")
    assert plan.status_code == 200, plan.text
    plan_data = plan.json()
    assert any(f["id"] == customer_batch["id"] for f in plan_data["files"])
    assert any(r["from"] == "sales_order" and r["to"] == "customer" for r in plan_data["relations"])
    assert plan_data["risks"]["level"] in ("low", "medium", "high")
    assert plan_data["recommended_steps"]

    # 客户导入后创建正式销售订单引用，再回滚客户批次应被阻断并标记 ROLLBACK_PENDING
    assert do_import(api, customer_batch["id"]).json()["status"] == "COMPLETED"
    with api.session() as db:
        customer = db.scalar(select(Customer).where(Customer.name == "计划关联客户"))
        order = SalesOrder(order_no="SO-REF-001", customer_id=customer.id, status="draft", order_date=datetime.now(), total_amount=0, created_by="admin")
        db.add(order)
        db.commit()
    blocked = api.client.post(f"/api/onboarding/migration/batches/{customer_batch['id']}/rollback", json={"reason": "测试引用阻断"})
    assert blocked.status_code == 409
    assert "已被销售订单引用" in blocked.json()["detail"]
    detail = batch_detail(api, customer_batch["id"]).json()
    assert detail["status"] == "ROLLBACK_PENDING"
    status = api.client.get("/api/onboarding/status").json()
    assert status["status"] == "ROLLBACK_PENDING"
    assert any(item["key"] == "failed_batches" and item["status"] == "error" for item in status["checklist"])
    # 恢复初始状态供后续测试独立（每个测试独立数据库，此处仅验证状态机）
    assert api.client.post("/api/onboarding/status", json={"to_status": "IN_PROGRESS", "reason": "引用清理后恢复"}).status_code == 200


def test_duplicate_and_spec_rules_across_files(api):
    first = csv_bytes(["客户名称", "联系人"], [["同名客户", "张三"]])
    batch1 = upload(api, "同名文件.csv", first, import_type="customer").json()["batches"][0]
    assert do_import(api, batch1["id"]).json()["status"] == "COMPLETED"

    # 同名文件不同内容：不能仅按文件名去重
    second = csv_bytes(["客户名称", "联系人"], [["同名文件新客户", "李四"]])
    batch2 = upload(api, "同名文件.csv", second, import_type="customer").json()["batches"][0]
    assert batch2["status"] == "PREVIEWED" and batch2["id"] != batch1["id"]
    assert do_import(api, batch2["id"]).json()["success_count"] == 1

    # 不同文件相同业务数据：文件指纹不同，但业务唯一键重复时跳过
    third = csv_bytes(["客户名称", "联系人"], [["同名客户", "张三-新联系方式"]])
    batch3 = upload(api, "另一个文件名.csv", third, import_type="customer").json()["batches"][0]
    assert batch3["status"] == "PREVIEWED"
    result3 = do_import(api, batch3["id"]).json()
    assert result3["status"] == "COMPLETED" and result3["success_count"] == 0 and result3["skipped_count"] == 1

    # 同一商品不同规格：SKU 相同则跳过，SKU 不同且规格不同允许新增
    product1 = csv_bytes(
        ["商品编码", "商品名称", "规格型号", "计量单位"],
        [["P-SPEC-1", "规格商品", "10mm", "件"], ["P-SPEC-2", "规格商品", "20mm", "件"]],
    )
    batch_p1 = upload(api, "规格商品.csv", product1, import_type="product").json()["batches"][0]
    assert do_import(api, batch_p1["id"]).json()["success_count"] == 2
    product2 = csv_bytes(
        ["商品编码", "商品名称", "规格型号", "计量单位"],
        [["P-SPEC-1", "规格商品", "99mm", "件"]],
    )
    batch_p2 = upload(api, "规格商品-重复SKU.csv", product2, import_type="product").json()["batches"][0]
    result_p2 = do_import(api, batch_p2["id"]).json()
    assert result_p2["status"] == "COMPLETED" and result_p2["skipped_count"] == 1
    with api.session() as db:
        p1 = db.scalar(select(Product).where(Product.sku == "P-SPEC-1"))
        assert p1.spec == "10mm"

    # CSV 自动识别类型后重复上传同一文件也必须识别为重复文件
    csv_dup = csv_bytes(["客户名称", "联系人"], [["CSV重复识别客户", "王五"]])
    csv_first = upload(api, "CSV重复识别.csv", csv_dup).json()["batches"][0]
    assert csv_first["import_type"] == "customer"
    assert do_import(api, csv_first["id"]).json()["status"] == "COMPLETED"
    csv_second = upload(api, "CSV重复识别.csv", csv_dup).json()["batches"][0]
    assert csv_second["status"] == "DUPLICATE" and csv_second["duplicate_of"] == csv_first["id"]

    # request_key 幂等：相同请求键重复提交返回同一批次，不重复创建
    request_content = csv_bytes(["客户名称"], [["幂等客户"]])
    res_a = upload(api, "幂等客户.csv", request_content, import_type="customer", request_key="req-onboard-001").json()["batches"][0]
    res_b = upload(api, "幂等客户.csv", request_content, import_type="customer", request_key="req-onboard-001").json()["batches"][0]
    assert res_a["id"] == res_b["id"]


def test_business_specific_validation_and_bom_unit_conversion(api):
    # 缺少关联客户的订单
    missing_customer = csv_bytes(
        ["销售单号", "客户名称", "状态", "商品编码", "数量", "单价", "剩余数量"],
        [["SO-ERR-C", "不存在的客户", "草稿", "SKU-1001", 1, 150, 1]],
    )
    batch_mc = upload(api, "缺客户订单.csv", missing_customer, import_type="sales_order", data_mode="connect").json()["batches"][0]
    assert do_import(api, batch_mc["id"]).json()["status"] == "FAILED"
    rows_mc = api.client.get(f"/api/onboarding/migration/batches/{batch_mc['id']}/rows").json()["items"]
    assert "客户" in rows_mc[0]["message"] and "不存在" in rows_mc[0]["message"]

    # 不存在商品的订单明细
    missing_product = csv_bytes(
        ["销售单号", "客户名称", "状态", "商品编码", "数量", "单价", "剩余数量"],
        [["SO-ERR-P", "杭州远航机电有限公司", "草稿", "NO-SUCH-SKU", 1, 150, 1]],
    )
    batch_mp = upload(api, "缺商品订单.csv", missing_product, import_type="sales_order", data_mode="connect").json()["batches"][0]
    assert do_import(api, batch_mp["id"]).json()["status"] == "FAILED"
    rows_mp = api.client.get(f"/api/onboarding/migration/batches/{batch_mp['id']}/rows").json()["items"]
    assert "商品" in rows_mp[0]["message"] and "不存在" in rows_mp[0]["message"]

    # 超过剩余可退数量的历史退货
    over_return = csv_bytes(
        ["销售单号", "客户名称", "状态", "商品编码", "数量", "单价", "已出库数量", "已退货数量", "剩余数量"],
        [["SO-ERR-R", "杭州远航机电有限公司", "已确认", "SKU-1001", 10, 150, 5, 6, 0]],
    )
    batch_or = upload(api, "超额退货订单.csv", over_return, import_type="sales_order", data_mode="connect").json()["batches"][0]
    assert do_import(api, batch_or["id"]).json()["status"] == "FAILED"
    rows_or = api.client.get(f"/api/onboarding/migration/batches/{batch_or['id']}/rows").json()["items"]
    assert "退货" in rows_or[0]["message"] and ("超过" in rows_or[0]["message"] or "不能大于" in rows_or[0]["message"])

    # 已存在历史业务重复导入：按单号跳过，不重复生成单据
    dup_history = csv_bytes(
        ["销售单号", "客户名称", "状态", "商品编码", "数量", "单价", "已出库数量", "剩余数量"],
        [["SO-DUP-001", "杭州远航机电有限公司", "已完成", "SKU-1001", 2, 150, 2, 0]],
    )
    batch_d1 = upload(api, "历史订单.csv", dup_history, import_type="sales_order", data_mode="archive").json()["batches"][0]
    assert do_import(api, batch_d1["id"]).json()["success_count"] == 1
    batch_d2 = upload(api, "历史订单-再次上传.csv", dup_history, import_type="sales_order", data_mode="archive", allow_duplicate=True).json()["batches"][0]
    result_d2 = do_import(api, batch_d2["id"]).json()
    assert result_d2["status"] == "COMPLETED" and result_d2["success_count"] == 0 and result_d2["skipped_count"] == 1
    with api.session() as db:
        assert db.query(SalesOrder).filter(SalesOrder.order_no == "SO-DUP-001").count() == 1

    # 错误单位换算：未配置单位组、缺少换算关系、正确换算
    with api.session() as db:
        raw = db.scalar(select(Product).where(Product.sku == "RM-2001"))
        raw_no_group = Product(sku="UNIT-NO-GROUP", name="无单位组物料", product_type="raw_material", unit="个", stock_qty=0)
        group = UnitGroup(code="UG-TEST", name="测试单位组", base_unit="个")
        db.add_all([raw_no_group, group])
        db.flush()
        raw_with_group = Product(
            sku="UNIT-WITH-GROUP",
            name="有单位组物料",
            product_type="raw_material",
            unit="个",
            unit_group_id=group.id,
            stock_qty=0,
        )
        db.add(raw_with_group)
        db.commit()
        group_id = group.id
        raw_id = raw.id

    no_group_bom = csv_bytes(
        ["BOM编号", "父物料编码", "子物料编码", "用量", "单位"],
        [["BOM-UNIT-ERR", "SKU-1001", "UNIT-NO-GROUP", 2, "箱"]],
    )
    batch_ng = upload(api, "BOM单位未配置组.csv", no_group_bom, import_type="bom").json()["batches"][0]
    assert do_import(api, batch_ng["id"]).json()["status"] == "FAILED"
    rows_ng = api.client.get(f"/api/onboarding/migration/batches/{batch_ng['id']}/rows").json()["items"]
    assert "单位换算组" in rows_ng[0]["message"]

    no_conv_bom = csv_bytes(
        ["BOM编号", "父物料编码", "子物料编码", "用量", "单位"],
        [["BOM-UNIT-ERR2", "SKU-1001", "UNIT-WITH-GROUP", 2, "箱"]],
    )
    batch_nc = upload(api, "BOM缺少换算.csv", no_conv_bom, import_type="bom").json()["batches"][0]
    assert do_import(api, batch_nc["id"]).json()["status"] == "FAILED"
    rows_nc = api.client.get(f"/api/onboarding/migration/batches/{batch_nc['id']}/rows").json()["items"]
    assert "缺少有效单位换算" in rows_nc[0]["message"]

    with api.session() as db:
        db.add(UnitConversion(group_id=group_id, unit_name="箱", factor=12, is_active=True))
        db.commit()
    ok_bom = csv_bytes(
        ["BOM编号", "父物料编码", "子物料编码", "用量", "单位", "损耗率", "替代料编码", "替代用量比例"],
        [["BOM-UNIT-OK", "SKU-1001", "UNIT-WITH-GROUP", 2, "箱", 5, "RM-2001", 1]],
    )
    batch_ok = upload(api, "BOM单位换算.csv", ok_bom, import_type="bom").json()["batches"][0]
    result_ok = do_import(api, batch_ok["id"]).json()
    assert result_ok["status"] == "COMPLETED", result_ok
    with api.session() as db:
        bom = db.scalar(select(BillOfMaterials).where(BillOfMaterials.bom_no == "BOM-UNIT-OK"))
        item = db.scalar(select(BomItem).where(BomItem.bom_id == bom.id))
        assert item.quantity == 24
        assert abs(item.loss_rate - 0.05) < 1e-6


def test_error_report_export(api):
    bad_csv = csv_bytes(["商品编码", "商品名称"], [["", "缺编码商品"]])
    batch = upload(api, "错误报告商品.csv", bad_csv, import_type="product").json()["batches"][0]
    result = do_import(api, batch["id"]).json()
    assert result["status"] == "FAILED"
    report = api.client.get(f"/api/onboarding/migration/batches/{batch['id']}/error-report")
    assert report.status_code == 200
    assert report.content[:2] == b"PK"
    wb = load_workbook(io.BytesIO(report.content))
    ws = wb.active
    values = [c.value for c in ws[2]]
    assert values[1] == "failed" and "缺少必填项" in values[2]
