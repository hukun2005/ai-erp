"""4.1 PR-A：全业务单据自动关联补齐。

覆盖：报价转订单、采购申请转订单、订单→发票、收款核销、销售退货回溯出库、
反面撤销、重复提交幂等与历史补齐接口。
"""
from __future__ import annotations


def _sales_order(client, customer_id: int, product_id: int, quantity: int = 3, price: float = 150):
    response = client.post(
        "/api/sales-orders",
        json={
            "customer_id": customer_id,
            "items": [{"product_id": product_id, "quantity": quantity, "unit_price": price}],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _confirm_order(client, order_id: int):
    response = client.post(f"/api/sales-orders/{order_id}/status", json={"action": "confirm"})
    assert response.status_code == 200, response.text
    return response.json()


def _links(client, doc_type: str, doc_id: int) -> dict:
    response = client.get(f"/api/doc-links/document/{doc_type}/{doc_id}")
    assert response.status_code == 200, response.text
    return response.json()


def test_quotation_converts_creates_link(api):
    client = api.client
    quote = client.post(
        "/api/quotations",
        json={
            "customer_id": api.customer_id,
            "items": [{"product_id": api.product_id, "quantity": 2, "unit_price": 150}],
        },
    )
    assert quote.status_code == 200, quote.text
    quote_data = quote.json()

    converted = client.post(f"/api/quotations/{quote_data['id']}/convert")
    assert converted.status_code == 200, converted.text
    order_id = converted.json()["order_id"]

    detail = _links(client, "sales_order", order_id)
    assert len(detail["upstream"]) == 1
    link = detail["upstream"][0]
    assert link["relation_type"] == "convert"
    assert link["counterpart"]["doc_no"] == quote_data["quote_no"]
    assert link["amount"] == converted.json()["quote"]["total_amount"]


def test_requisition_converts_creates_link(api):
    client = api.client
    req = client.post(
        "/api/purchase-requisitions",
        json={
            "items": [{"product_id": api.material_id, "quantity": 5, "est_price": 20}],
        },
    )
    assert req.status_code == 200, req.text
    req_data = req.json()
    submitted = client.post(
        f"/api/purchase-requisitions/{req_data['id']}/status", json={"action": "submit"}
    )
    assert submitted.status_code == 200, submitted.text
    approved = client.post(
        f"/api/purchase-requisitions/{req_data['id']}/status", json={"action": "approve"}
    )
    assert approved.status_code == 200, approved.text

    converted = client.post(
        f"/api/purchase-requisitions/{req_data['id']}/convert",
        json={"supplier_id": api.supplier_id},
    )
    assert converted.status_code == 200, converted.text
    order_id = converted.json()["order_id"]

    detail = _links(client, "purchase_order", order_id)
    assert detail["upstream"][0]["relation_type"] == "convert"
    assert detail["upstream"][0]["counterpart"]["doc_no"] == req_data["req_no"]


def test_invoice_link_sync_and_void_reverse(api):
    client = api.client
    order = _sales_order(client, api.customer_id, api.product_id, quantity=2)
    _confirm_order(client, order["id"])

    invoice = client.post(
        "/api/invoices",
        json={
            "invoice_no": "INV-41-0001",
            "direction": "sales",
            "partner_name": "杭州远航机电有限公司",
            "order_no": order["order_no"],
            "amount": 300,
            "tax_amount": 39,
            "total_amount": 339,
        },
    )
    assert invoice.status_code == 200, invoice.text
    invoice_id = invoice.json()["id"]

    detail = _links(client, "sales_order", order["id"])
    assert len(detail["downstream"]) == 1
    link = detail["downstream"][0]
    assert link["relation_type"] == "invoice"
    assert link["amount"] == 339
    first_link_id = link["link_id"]

    # 发票金额调整：同步更新同一关联，不新增第二条
    updated = client.put(f"/api/invoices/{invoice_id}", json={"total_amount": 300})
    assert updated.status_code == 200, updated.text
    detail = _links(client, "sales_order", order["id"])
    assert len(detail["downstream"]) == 1
    assert detail["downstream"][0]["link_id"] == first_link_id
    assert detail["downstream"][0]["amount"] == 300

    # 作废发票：关联保留但状态为 reversed
    voided = client.post(f"/api/invoices/{invoice_id}/status", json={"action": "void"})
    assert voided.status_code == 200, voided.text
    detail = _links(client, "sales_order", order["id"])
    assert detail["downstream"][0]["status"] == "reversed"
    assert detail["downstream"][0]["reverse_reason"] == "发票作废"


def test_payment_allocation_links_and_void(api):
    client = api.client
    order = _sales_order(client, api.customer_id, api.product_id, quantity=3)
    _confirm_order(client, order["id"])

    first = client.post(
        "/api/payments",
        json={
            "customer_id": api.customer_id,
            "amount": 200,
            "allocations": [{"order_id": order["id"], "amount": 200}],
        },
    )
    assert first.status_code == 200, first.text
    second = client.post(
        "/api/payments",
        json={
            "customer_id": api.customer_id,
            "amount": 250,
            "allocations": [{"order_id": order["id"], "amount": 250}],
        },
    )
    assert second.status_code == 200, second.text

    detail = _links(client, "sales_order", order["id"])
    settlements = [row for row in detail["downstream"] if row["relation_type"] == "settlement"]
    assert len(settlements) == 2
    assert round(sum(row["amount"] for row in settlements), 2) == 450
    assert detail["progress"][0]["amount"] == 450

    # 补齐接口重复执行不会产生重复关联
    assert client.post("/api/doc-links/sync").json()["created"] == 0
    detail = _links(client, "sales_order", order["id"])
    settlements = [row for row in detail["downstream"] if row["relation_type"] == "settlement"]
    assert len(settlements) == 2

    voided = client.post(
        f"/api/payments/{second.json()['id']}/void", params={"reason": "退回多付"}
    )
    assert voided.status_code == 200, voided.text
    detail = _links(client, "sales_order", order["id"])
    statuses = {
        row["link_id"]: row["status"]
        for row in detail["downstream"]
        if row["relation_type"] == "settlement"
    }
    reversed_rows = [row for row in detail["downstream"] if row["status"] == "reversed"]
    assert len(reversed_rows) == 1
    assert reversed_rows[0]["reverse_reason"] == "退回多付"
    assert len(statuses) == 2


def test_sales_return_traces_outbound_and_cancel_reverses(api):
    client = api.client
    order = _sales_order(client, api.customer_id, api.product_id, quantity=2)
    _confirm_order(client, order["id"])

    outbound = client.post("/api/outbounds", json={"sales_order_id": order["id"]})
    assert outbound.status_code == 200, outbound.text
    outbound_data = outbound.json()
    shipped = client.post(
        f"/api/outbounds/{outbound_data['id']}/status", json={"action": "ship"}
    )
    assert shipped.status_code == 200, shipped.text

    ret = client.post(
        "/api/returns/sales",
        json={
            "order_id": order["id"],
            "items": [{"product_id": api.product_id, "quantity": 1, "unit_price": 150}],
        },
    )
    assert ret.status_code == 200, ret.text
    ret_data = ret.json()
    confirmed = client.post(
        f"/api/returns/sales/{ret_data['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text

    order_detail = _links(client, "sales_order", order["id"])
    return_links = [row for row in order_detail["downstream"] if row["relation_type"] == "return"]
    assert len(return_links) == 1
    assert return_links[0]["counterpart"]["doc_no"] == ret_data["return_no"]

    outbound_detail = _links(client, "outbound", outbound_data["id"])
    assert any(
        row["relation_type"] == "return" and row["counterpart"]["doc_no"] == ret_data["return_no"]
        for row in outbound_detail["downstream"]
    )

    cancelled = client.post(
        f"/api/returns/sales/{ret_data['id']}/status", json={"action": "cancel"}
    )
    assert cancelled.status_code == 200, cancelled.text
    order_detail = _links(client, "sales_order", order["id"])
    return_links = [row for row in order_detail["downstream"] if row["relation_type"] == "return"]
    assert return_links[0]["status"] == "reversed"


def test_sync_endpoint_is_idempotent(api):
    client = api.client
    order = _sales_order(client, api.customer_id, api.product_id, quantity=1)
    _confirm_order(client, order["id"])
    client.post(
        "/api/invoices",
        json={
            "invoice_no": "INV-41-0002",
            "direction": "sales",
            "order_no": order["order_no"],
            "amount": 150,
            "total_amount": 150,
        },
    )

    first = client.post("/api/doc-links/sync")
    assert first.status_code == 200, first.text
    second = client.post("/api/doc-links/sync")
    assert second.status_code == 200, second.text
    assert second.json()["created"] == 0

    detail = _links(client, "sales_order", order["id"])
    assert len(detail["downstream"]) == 1
