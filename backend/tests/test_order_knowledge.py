"""客户订单知识学习测试：只学已确认样本、客户隔离、版本回滚。"""
from __future__ import annotations

from sqlalchemy import func, select

from app.models import CustomerOrderKnowledge, CustomerProductMapping, Customer, Product

CSV_TEMPLATE = (
    "客户名称:%s\n"
    "客户订单号:%s\n"
    "订单日期:2026-12-01\n"
    "商品名称,客户商品编码,数量,单价,金额,单位\n"
    "冲击钻,DRILL-X1,%d,150,%d,台\n"
)


def _upload(api, customer_name="杭州远航机电有限公司", order_no="PO-K-001", qty=3):
    content = CSV_TEMPLATE % (customer_name, order_no, qty, qty * 150)
    response = api.client.post(
        "/api/order-intake/upload",
        files=[("files", ("knowledge.csv", content.encode("utf-8"), "text/csv"))],
        data={"process_now": "true"},
    )
    assert response.status_code == 200, response.text
    return response.json()["files"][0]["file"]["intake_id"]


def _confirm(api, intake_id):
    response = api.client.post(
        "/api/order-intake/intakes/%d/confirm" % intake_id, params={"confirm": "true"}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_only_confirmed_sample_is_learned(api):
    intake_id = _upload(api)
    db = api.session()
    try:
        assert db.scalar(select(func.count()).select_from(CustomerProductMapping)) == 0
    finally:
        db.close()

    _confirm(api, intake_id)
    db = api.session()
    try:
        mapping = db.scalar(select(CustomerProductMapping))
        assert mapping is not None
        assert mapping.customer_id == api.customer_id
        assert mapping.product_id == api.product_id
        assert mapping.source_code == "DRILL-X1"
        assert mapping.status == "active"
        assert mapping.version == 1
    finally:
        db.close()


def test_second_confirmed_order_reuses_mapping_without_new_version(api):
    first = _upload(api, order_no="PO-K-001")
    _confirm(api, first)
    second = _upload(api, order_no="PO-K-002")
    detail = api.client.get("/api/order-intake/intakes/%d" % second).json()
    assert detail["product_matches"][0]["method"].startswith("客户商品编码映射")
    _confirm(api, second)

    db = api.session()
    try:
        assert db.scalar(select(func.count()).select_from(CustomerProductMapping)) == 1
        mapping = db.scalar(select(CustomerProductMapping))
        assert mapping.version == 1
    finally:
        db.close()


def test_mapping_is_isolated_by_customer(api):
    db = api.session()
    try:
        second = Customer(name="宁波另一家客户", contact="李经理", phone="13700000000")
        db.add(second)
        db.commit()
        second_id = second.id
    finally:
        db.close()

    intake_id = _upload(api)
    _confirm(api, intake_id)

    other = api.client.get("/api/order-intake/mappings", params={"customer_id": second_id}).json()
    assert other["items"] == []
    mine = api.client.get("/api/order-intake/mappings", params={"customer_id": api.customer_id}).json()
    assert len(mine["items"]) == 1


def test_manual_mapping_version_and_rollback(api):
    db = api.session()
    try:
        material = Product(
            sku="SKU-1002", name="角磨机", category="电动工具", unit="台",
            cost_price=200, sale_price=280, stock_qty=10,
        )
        db.add(material)
        db.commit()
        product_id = material.id
    finally:
        db.close()

    first = api.client.post(
        "/api/order-intake/mappings",
        json={
            "customer_id": api.customer_id,
            "product_id": api.product_id,
            "source_code": "DRILL-X1",
            "source_name": "冲击钻（客户叫法）",
        },
    )
    assert first.status_code == 200, first.text

    created = api.client.post(
        "/api/order-intake/mappings",
        json={
            "customer_id": api.customer_id,
            "product_id": product_id,
            "source_code": "DRILL-X1",
            "source_name": "冲击钻（客户叫法）",
            "unit_factor": 2,
        },
    )
    assert created.status_code == 200, created.text
    mapping_id = created.json()["id"]

    rows = api.client.get(
        "/api/order-intake/mappings",
        params={"customer_id": api.customer_id, "include_history": "true"},
    ).json()["items"]
    versions = sorted(row["version"] for row in rows)
    assert versions == [1, 2]

    rolled = api.client.post("/api/order-intake/mappings/%d/rollback" % mapping_id)
    assert rolled.status_code == 200, rolled.text
    active = api.client.get(
        "/api/order-intake/mappings", params={"customer_id": api.customer_id}
    ).json()["items"]
    assert len(active) == 1
    assert active[0]["version"] == 1
    assert active[0]["product_id"] == api.product_id


def test_unit_conversion_knowledge_is_applied_and_isolated(api):
    created = api.client.post(
        "/api/order-intake/knowledge",
        json={
            "customer_id": api.customer_id,
            "kind": "unit_conversion",
            "key": "箱",
            "value": "台",
            "factor": 12,
        },
    )
    assert created.status_code == 200, created.text

    content = (
        "客户名称:杭州远航机电有限公司\n"
        "客户订单号:PO-K-010\n"
        "商品名称,数量,单价,金额,单位\n"
        "冲击钻,2,150,300,箱\n"
    )
    response = api.client.post(
        "/api/order-intake/upload",
        files=[("files", ("unit.csv", content.encode("utf-8"), "text/csv"))],
        data={"process_now": "true"},
    )
    assert response.status_code == 200, response.text
    intake_id = response.json()["files"][0]["file"]["intake_id"]
    detail = api.client.get("/api/order-intake/intakes/%d" % intake_id).json()
    assert detail["product_matches"][0]["unit_factor"] == 12.0

    confirmed = _confirm(api, intake_id)
    assert confirmed["sales_order"]["total_amount"] == 300.0


def test_knowledge_versions_and_rollback(api):
    first = api.client.post(
        "/api/order-intake/knowledge",
        json={"customer_id": api.customer_id, "kind": "delivery_requirement", "key": "default", "value": "送货前电话联系"},
    ).json()
    second = api.client.post(
        "/api/order-intake/knowledge",
        json={"customer_id": api.customer_id, "kind": "delivery_requirement", "key": "default", "value": "必须上午送达"},
    ).json()
    assert second["version"] == 2

    rolled = api.client.post("/api/order-intake/knowledge/%d/rollback" % second["id"])
    assert rolled.status_code == 200
    active = api.client.get(
        "/api/order-intake/knowledge",
        params={"customer_id": api.customer_id, "kind": "delivery_requirement"},
    ).json()["items"]
    assert len(active) == 1
    assert active[0]["value"] == "送货前电话联系"
    assert active[0]["id"] == first["id"]

    db = api.session()
    try:
        assert db.scalar(select(func.count()).select_from(CustomerOrderKnowledge)) == 2
    finally:
        db.close()
