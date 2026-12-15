"""扩展打印单据：生产 / 仓储 / 质量 / 财务共 15 类单据的取数与 PDF 输出。

覆盖任务书 §10.4 要求的 18 类单据（核心 4 类见 test_print.py，收付款拆为收款单/付款单）。
用例直接落库造单据，只验证真实打印链路：build_spec → pdf_render → HTTP 响应。
"""
from __future__ import annotations

import json
from io import BytesIO

import pytest
from pypdf import PdfReader

from app.models import (
    Customer,
    NcrDisposition,
    NonConformanceReport,
    Payment,
    PaymentAllocation,
    Product,
    ProductionFinishedReceipt,
    ProductionMaterial,
    ProductionOrder,
    ProductionReturnRecord,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseRequisition,
    PurchaseRequisitionItem,
    PurchaseReturn,
    PurchaseReturnItem,
    QualityInspection,
    QualityInspectionItem,
    SalesOrder,
    SalesOrderItem,
    SalesReturn,
    SalesReturnItem,
    StatementSnapshot,
    StocktakeItem,
    StocktakeOrder,
    Supplier,
    SupplierPayment,
    SupplierPaymentAllocation,
    TransferItem,
    TransferOrder,
    Warehouse,
)
from app.services import print_data


def _pages(pdf: bytes) -> int:
    return len(PdfReader(BytesIO(pdf)).pages)


def _text(pdf: bytes, page: int = 0) -> str:
    return PdfReader(BytesIO(pdf)).pages[page].extract_text() or ""


def test_registry_covers_required_document_types():
    required = {
        "purchase_requisition",
        "purchase_order",
        "inbound",
        "purchase_return",
        "sales_order",
        "outbound",
        "sales_return",
        "production_plan",
        "production_order",
        "material_issue",
        "production_return",
        "finished_receipt",
        "transfer",
        "stocktake",
        "quality_inspection",
        "ncr",
        "statement",
        "payment",
    }
    assert required.issubset(set(print_data.DOC_TYPES))
    # 每种可打印类型都必须有独立权限，避免新增类型绕过鉴权
    from app.routers.print_jobs import DOC_PERMISSIONS

    assert set(print_data.DOC_TYPES) == set(DOC_PERMISSIONS)


@pytest.fixture()
def docs(api):
    """造齐 15 类扩展单据，返回 doc_type → (单据 id, 期望出现在 PDF 里的单号)。"""
    session = api.session()
    try:
        product = session.get(Product, api.product_id)
        material = session.get(Product, api.material_id)
        customer = session.get(Customer, api.customer_id)
        supplier = session.get(Supplier, api.supplier_id)
        warehouse = session.get(Warehouse, api.warehouse_id)
        warehouse2 = Warehouse(code="SECOND", name="二号仓", is_active=True)
        session.add(warehouse2)
        session.flush()

        sales_order = SalesOrder(
            order_no="SO-PRINT-01", customer_id=customer.id, status="confirmed", total_amount=150.0
        )
        session.add(sales_order)
        purchase_order = PurchaseOrder(
            order_no="PO-PRINT-01", supplier_id=supplier.id, status="ordered", total_amount=77.0
        )
        session.add(purchase_order)
        session.flush()
        session.add(
            SalesOrderItem(
                order_id=sales_order.id, product_id=product.id, quantity=1, unit_price=150.0, amount=150.0
            )
        )
        session.add(
            PurchaseOrderItem(
                order_id=purchase_order.id, product_id=material.id, quantity=2, unit_price=38.5, amount=77.0
            )
        )

        requisition = PurchaseRequisition(req_no="PR-PRINT-01", status="approved", created_by="采购员")
        session.add(requisition)
        session.flush()
        session.add(
            PurchaseRequisitionItem(
                requisition_id=requisition.id, product_id=material.id, quantity=10, est_price=38.5, amount=385.0
            )
        )

        purchase_return = PurchaseReturn(
            return_no="PRT-PRINT-01",
            order_id=purchase_order.id,
            supplier_id=supplier.id,
            warehouse_id=warehouse.id,
            status="confirmed",
            total_amount=38.5,
            reason="来料不合格",
        )
        session.add(purchase_return)
        sales_return = SalesReturn(
            return_no="SRT-PRINT-01",
            order_id=sales_order.id,
            customer_id=customer.id,
            warehouse_id=warehouse.id,
            status="confirmed",
            total_amount=150.0,
            reason="客户退回",
        )
        session.add(sales_return)
        session.flush()
        session.add(
            PurchaseReturnItem(
                return_id=purchase_return.id, product_id=material.id, quantity=1, unit_price=38.5, amount=38.5
            )
        )
        session.add(
            SalesReturnItem(
                return_id=sales_return.id, product_id=product.id, quantity=1, unit_price=150.0, amount=150.0
            )
        )

        production = ProductionOrder(
            order_no="MO-PRINT-01",
            product_id=product.id,
            quantity=3,
            warehouse_id=warehouse.id,
            status="released",
            created_by="生产员",
            total_cost=320.0,
            material_cost=300.0,
        )
        session.add(production)
        session.flush()
        session.add(
            ProductionMaterial(
                production_id=production.id,
                product_id=material.id,
                required_qty=6,
                issued_qty=4,
                returned_qty=1,
            )
        )
        finished = ProductionFinishedReceipt(
            production_id=production.id,
            product_id=product.id,
            warehouse_id=warehouse.id,
            batch_no="B-PRINT-01",
            good_qty=3,
            defect_qty=0,
            created_by="生产员",
        )
        material_return = ProductionReturnRecord(
            return_no="MRT-PRINT-01",
            production_id=production.id,
            product_id=material.id,
            warehouse_id=warehouse.id,
            batch_no="B-PRINT-01",
            quantity=1,
            quality="qualified",
            reason="余料退回",
            stock_entered=True,
            returned_by="生产员",
        )
        session.add_all([finished, material_return])

        transfer = TransferOrder(
            transfer_no="TR-PRINT-01",
            from_warehouse_id=warehouse.id,
            to_warehouse_id=warehouse2.id,
            status="in_transit",
            created_by="仓管员",
        )
        session.add(transfer)
        session.flush()
        session.add(
            TransferItem(
                transfer_id=transfer.id,
                product_id=product.id,
                quantity=2,
                from_location_id=api.location_id,
                to_location_id=api.location_id,
            )
        )

        stocktake = StocktakeOrder(
            stocktake_no="ST-PRINT-01",
            warehouse_id=warehouse.id,
            status="completed",
            created_by="仓管员",
            approved_by="主管",
        )
        session.add(stocktake)
        session.flush()
        session.add(
            StocktakeItem(
                stocktake_id=stocktake.id,
                product_id=product.id,
                location_id=api.location_id,
                book_qty=5,
                actual_qty=4,
                diff_qty=-1,
            )
        )

        inspection = QualityInspection(
            inspection_no="QI-PRINT-01",
            kind="iqc",
            source_type="inbound",
            source_no="IN-PRINT-01",
            product_id=material.id,
            batch_no="B-PRINT-01",
            supplier_id=supplier.id,
            received_qty=10,
            sample_qty=3,
            qualified_qty=2,
            unqualified_qty=1,
            result="partial",
            release_status="held",
            inspector="质检员",
        )
        session.add(inspection)
        session.flush()
        session.add(
            QualityInspectionItem(
                inspection_id=inspection.id,
                seq=1,
                item_name="外观",
                standard="无划伤",
                method="目视",
                sample_qty=3,
                qualified_qty=2,
                unqualified_qty=1,
                result="fail",
                defect_type="划伤",
            )
        )

        ncr = NonConformanceReport(
            ncr_no="NCR-PRINT-01",
            inspection_id=inspection.id,
            source_type="inbound",
            source_no="IN-PRINT-01",
            product_id=material.id,
            batch_no="B-PRINT-01",
            qty=1,
            processed_qty=0,
            remaining_qty=1,
            reason="外观划伤",
            status="open",
            isolation_status="frozen",
            owner="质检员",
        )
        session.add(ncr)
        session.flush()
        session.add(NcrDisposition(ncr_id=ncr.id, method="return", qty=1, status="executed"))

        statement = StatementSnapshot(
            statement_no="STM-PRINT-01",
            customer_id=customer.id,
            period_start="2026-12-01",
            period_end="2026-12-31",
            version=1,
            opening_amount=0.0,
            increase_amount=150.0,
            decrease_amount=0.0,
            closing_amount=150.0,
            payload=json.dumps(
                {
                    "lines": [
                        {
                            "date": "2026-12-10",
                            "type": "order",
                            "no": "SO-PRINT-01",
                            "increase": 150.0,
                            "decrease": 0.0,
                            "balance": 150.0,
                        }
                    ]
                },
                ensure_ascii=False,
            ),
        )
        session.add(statement)

        payment = Payment(
            payment_no="RC-PRINT-01",
            customer_id=customer.id,
            amount=100.0,
            method="银行转账",
            status="posted",
            created_by="财务",
        )
        supplier_payment = SupplierPayment(
            payment_no="PY-PRINT-01",
            supplier_id=supplier.id,
            amount=77.0,
            method="银行转账",
            status="posted",
            created_by="财务",
        )
        session.add_all([payment, supplier_payment])
        session.flush()
        session.add(PaymentAllocation(payment_id=payment.id, order_id=sales_order.id, amount=100.0))
        session.add(
            SupplierPaymentAllocation(payment_id=supplier_payment.id, order_id=purchase_order.id, amount=77.0)
        )

        session.commit()
        return {
            "purchase_requisition": (requisition.id, "PR-PRINT-01"),
            "purchase_return": (purchase_return.id, "PRT-PRINT-01"),
            "sales_return": (sales_return.id, "SRT-PRINT-01"),
            "production_plan": (production.id, "MO-PRINT-01"),
            "production_order": (production.id, "MO-PRINT-01"),
            "material_issue": (production.id, "MO-PRINT-01"),
            "production_return": (material_return.id, "MRT-PRINT-01"),
            "finished_receipt": (finished.id, "MO-PRINT-01"),
            "transfer": (transfer.id, "TR-PRINT-01"),
            "stocktake": (stocktake.id, "ST-PRINT-01"),
            "quality_inspection": (inspection.id, "QI-PRINT-01"),
            "ncr": (ncr.id, "NCR-PRINT-01"),
            "statement": (statement.id, "STM-PRINT-01"),
            "payment": (payment.id, "RC-PRINT-01"),
            "supplier_payment": (supplier_payment.id, "PY-PRINT-01"),
        }
    finally:
        session.close()


@pytest.mark.parametrize(
    "doc_type",
    [
        "purchase_requisition",
        "purchase_return",
        "sales_return",
        "production_plan",
        "production_order",
        "material_issue",
        "production_return",
        "finished_receipt",
        "transfer",
        "stocktake",
        "quality_inspection",
        "ncr",
        "statement",
        "payment",
        "supplier_payment",
    ],
)
def test_extended_document_prints_real_data(api, docs, doc_type):
    doc_id, doc_no = docs[doc_type]
    response = api.client.get(f"/api/print/{doc_type}/{doc_id}/pdf")
    assert response.status_code == 200, response.text
    assert response.content[:4] == b"%PDF"
    assert _pages(response.content) == 1
    body = _text(response.content)
    assert doc_no in body
    assert print_data.DOC_TYPES[doc_type] in body


def test_unknown_doc_type_is_rejected(api):
    response = api.client.get("/api/print/unknown_doc/1/pdf")
    assert response.status_code == 400
    assert "不支持的打印单据类型" in response.json()["detail"]


def test_missing_document_returns_404(api):
    response = api.client.get("/api/print/stocktake/99999/pdf")
    assert response.status_code == 404


def test_batch_print_supports_extended_type(api, docs):
    first_id, _ = docs["stocktake"]
    response = api.client.post(
        "/api/print/batch", json={"doc_type": "stocktake", "ids": [first_id]}
    )
    assert response.status_code == 200, response.text
    assert _pages(response.content) == 1
