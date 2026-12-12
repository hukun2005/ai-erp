"""全业务动态字段与标签配置中心 V2。

覆盖：销售订单 24 字段逐项可用性、待接入字段不返回数据、四级别名（改名不提权）、
系统标签真实计算与企业标签分配/筛选、客户/供应商/应收/应付接入、岗位智能推荐、
打印标题与标签快照、租户隔离。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from app.models import (
    BusinessTagDefinition,
    Customer,
    Payment,
    PaymentAllocation,
    SalesOrder,
    SalesOrderItem,
    User,
)
from app.security import create_access_token
from app.services.field_registry import catalog


def _token_for(api, username: str, role: str, department: str = "", position: str = "") -> str:
    db = api.session()
    try:
        user = User(
            username=username,
            hashed_password="x",
            full_name=username,
            role=role,
            is_active=True,
            department=department,
            position=position,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return create_access_token(user.id, user.username)
    finally:
        db.close()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_sales_order(api, order_no: str = "SO-TEST-1", status: str = "draft") -> int:
    db = api.session()
    try:
        order = SalesOrder(
            order_no=order_no,
            customer_id=api.customer_id,
            status=status,
            order_date=datetime.now(),
            total_amount=300.0,
            created_by="sales",
            approval_required=1,
        )
        db.add(order)
        db.flush()
        db.add(
            SalesOrderItem(
                order_id=order.id,
                product_id=api.product_id,
                quantity=2,
                unit_price=150.0,
                amount=300.0,
            )
        )
        db.commit()
        return order.id
    finally:
        db.close()


def _add_payment(api, order_id: int, amount: float) -> None:
    db = api.session()
    try:
        payment = Payment(
            payment_no=f"PAY-{order_id}-{int(amount)}",
            customer_id=api.customer_id,
            amount=amount,
            status="posted",
            created_by="finance",
        )
        db.add(payment)
        db.flush()
        db.add(PaymentAllocation(payment_id=payment.id, order_id=order_id, amount=amount))
        db.commit()
    finally:
        db.close()


def test_sales_order_24_fields_and_pending_reasons(api):
    client = api.client
    fields = client.get(
        "/api/field-registry/fields", params={"module_key": "sales_order"}
    ).json()["fields"]
    keys = {field["field_key"] for field in fields}
    # 19 个有真实来源的字段必须全部接入
    for key in catalog.DEFAULT_LIST["sales_order"]:
        assert key in keys, key

    pending = client.get(
        "/api/field-registry/pending", params={"module_key": "sales_order"}
    ).json()["items"]
    pending_keys = {item["field_key"] for item in pending}
    assert {"required_delivery_date", "order_type", "priority", "customer_code",
            "planned_ship_date"} <= pending_keys
    for item in pending:
        assert item["status"] == "pending"
        assert item["unavailable_reason"]
        assert item["listable"] is False and item["printable"] is False

    effective = client.get(
        "/api/view-config/effective", params={"module_key": "sales_order"}
    ).json()
    columns = [column["field_key"] for column in effective["columns"]]
    assert columns == catalog.DEFAULT_LIST["sales_order"]


def test_sales_order_dynamic_list_uses_real_aggregates(api):
    order_id = _make_sales_order(api)
    _add_payment(api, order_id, 100.0)
    payload = api.client.get("/api/dynamic-view/sales_order").json()
    row = next(item for item in payload["rows"] if item["id"] == order_id)
    assert row["cells"]["order_no"] == "SO-TEST-1"
    assert row["cells"]["product_name"] == "冲击钻"
    assert row["cells"]["quantity"] == "2"
    assert row["cells"]["total_amount"] == "¥300.00"
    assert row["cells"]["received_amount"] == "¥100.00"
    assert row["cells"]["unreceived_amount"] == "¥200.00"
    assert row["cells"]["avg_unit_price"] == "¥150.00"
    assert "待确认" in [tag["name"] for tag in row["tags"]]

    detail = api.client.get(f"/api/dynamic-view/sales_order/{order_id}").json()
    assert detail["title"] == "SO-TEST-1"
    assert detail["items"]
    assert any(group["key"] == "quantity" for group in detail["groups"])

    preview = api.client.get("/api/dynamic-view/sales_order/preview").json()
    assert preview["cells"]["order_no"]
    assert "total_amount" in preview["cells"]


def test_view_fixed_columns_and_width_are_persisted(api):
    created = api.client.post(
        "/api/view-config/views",
        json={
            "module_key": "sales_order",
            "level_type": "enterprise",
            "name": "固定列视图",
            "columns": {
                "columns": ["order_no", "customer_name", "total_amount"],
                "hidden": [],
                "widths": {"order_no": 200},
                "fixed": {"order_no": "left"},
                "align": {"order_no": "center", "total_amount": "right"},
            },
            "is_default": True,
        },
    )
    assert created.status_code == 200, created.text

    effective = api.client.get(
        "/api/view-config/effective", params={"module_key": "sales_order"}
    ).json()
    order_no = next(
        column for column in effective["columns"] if column["field_key"] == "order_no"
    )
    assert order_no["fixed"] == "left"
    assert order_no["width"] == 200
    assert order_no["align"] == "center"


def test_field_alias_four_levels_and_no_privilege_escalation(api):
    client = api.client
    sales_token = _token_for(api, "sales_alias", "sales", department="销售部", position="销售员")

    saved = client.put(
        "/api/field-registry/aliases",
        json={"module_key": "sales_order", "field_key": "order_no",
              "level_type": "enterprise", "alias": "合同编号"},
    )
    assert saved.status_code == 200, saved.text

    personal = client.put(
        "/api/field-registry/aliases",
        json={"module_key": "sales_order", "field_key": "order_no",
              "level_type": "personal", "alias": "我的订单号"},
        headers=_auth(sales_token),
    )
    assert personal.status_code == 200, personal.text

    # 个人优先于企业
    fields = client.get(
        "/api/field-registry/fields", params={"module_key": "sales_order"},
        headers=_auth(sales_token),
    ).json()["fields"]
    order_no = next(field for field in fields if field["field_key"] == "order_no")
    assert order_no["label"] == "我的订单号"
    assert order_no["default_label"] == "订单编号"
    assert order_no["field_key"] == "order_no"

    # 普通销售不能维护企业级名称
    denied = client.put(
        "/api/field-registry/aliases",
        json={"module_key": "sales_order", "field_key": "order_no",
              "level_type": "enterprise", "alias": "越权名称"},
        headers=_auth(sales_token),
    )
    assert denied.status_code == 403

    # 敏感字段改名不能让销售看到成本
    client.put(
        "/api/field-registry/aliases",
        json={"module_key": "bom", "field_key": "material_cost_total",
              "level_type": "enterprise", "alias": "普通字段"},
    )
    bom_fields = client.get(
        "/api/field-registry/fields", params={"module_key": "bom"},
        headers=_auth(sales_token),
    ).json()["fields"]
    assert "material_cost_total" not in {field["field_key"] for field in bom_fields}

    # 清空别名即恢复上级名称
    client.put(
        "/api/field-registry/aliases",
        json={"module_key": "sales_order", "field_key": "order_no",
              "level_type": "personal", "alias": ""},
        headers=_auth(sales_token),
    )
    restored = client.get(
        "/api/field-registry/fields", params={"module_key": "sales_order"},
        headers=_auth(sales_token),
    ).json()["fields"]
    assert next(f for f in restored if f["field_key"] == "order_no")["label"] == "合同编号"


def test_system_and_custom_tags(api):
    client = api.client
    order_id = _make_sales_order(api, order_no="SO-TAG-1")
    sales_token = _token_for(api, "sales_tag", "sales")

    tags = client.get("/api/business-tags", params={"module_key": "sales_order"}).json()["items"]
    assert {"draft", "pending_approval", "overdue"} <= {tag["tag_key"] for tag in tags}

    # 普通销售不能创建企业标准标签
    denied = client.post(
        "/api/business-tags",
        json={"module_key": "sales_order", "name": "重点客户", "color": "#f56c6c"},
        headers=_auth(sales_token),
    )
    assert denied.status_code == 403

    created = client.post(
        "/api/business-tags",
        json={"module_key": "sales_order", "name": "重点客户", "tag_key": "vip_customer",
              "color": "#f56c6c", "shared": True},
    )
    assert created.status_code == 200, created.text

    # 系统标签不能被手工勾选
    system_assign = client.post(
        "/api/business-tags/assign",
        json={"module_key": "sales_order", "biz_id": order_id, "tag_key": "draft"},
    )
    assert system_assign.status_code == 403

    assigned = client.post(
        "/api/business-tags/assign",
        json={"module_key": "sales_order", "biz_id": order_id, "tag_key": "vip_customer"},
    )
    assert assigned.status_code == 200, assigned.text

    filtered = client.get(
        "/api/dynamic-view/sales_order", params={"tag": "vip_customer"}
    ).json()
    assert filtered["total"] == 1
    assert filtered["rows"][0]["id"] == order_id
    assert "重点客户" in [tag["name"] for tag in filtered["rows"][0]["tags"]]

    client.post(
        "/api/business-tags/unassign",
        json={"module_key": "sales_order", "biz_id": order_id, "tag_key": "vip_customer"},
    )
    again = client.get("/api/dynamic-view/sales_order", params={"tag": "vip_customer"}).json()
    assert again["total"] == 0


def test_customer_supplier_receivable_payable_modules(api):
    order_id = _make_sales_order(api, order_no="SO-FIN-1", status="confirmed")
    _add_payment(api, order_id, 50.0)

    customers = api.client.get("/api/dynamic-view/customer").json()
    assert customers["total"] >= 1
    assert "name" in customers["rows"][0]["cells"]

    suppliers = api.client.get("/api/dynamic-view/supplier").json()
    assert suppliers["total"] >= 1

    receivable = api.client.get("/api/dynamic-view/receivable").json()
    assert receivable["total"] >= 1
    row = receivable["rows"][0]
    assert "balance_amount" in row["cells"]
    assert {tag["tag_key"] for tag in row["tags"]} & {"pending_receipt", "partial_receipt"}

    payable = api.client.get("/api/dynamic-view/payable").json()
    assert "total" in payable


def test_position_recommendation_respects_permissions(api):
    client = api.client
    finance_view = client.get(
        "/api/view-config/recommend",
        params={"module_key": "sales_order", "position": "财务主管"},
    ).json()
    assert finance_view["source"] == "rule"
    assert "total_amount" in finance_view["header"]

    sales_token = _token_for(api, "sales_rec", "sales", position="销售员")
    sales_view = client.get(
        "/api/view-config/recommend",
        params={"module_key": "sales_order", "position": "财务主管"},
        headers=_auth(sales_token),
    ).json()
    # 岗位只影响默认字段，不能突破字段权限：销售角色看不到金额字段
    assert "total_amount" not in sales_view["header"]
    assert "order_no" in sales_view["header"]

    ai_view = client.get(
        "/api/view-config/recommend",
        params={"module_key": "sales_order", "position": "仓管员", "use_ai": "true"},
    ).json()
    assert ai_view["source"] == "rule"
    assert any("AI 暂不可用" in note for note in ai_view["notes"])


def test_print_title_and_tags_snapshot(api):
    bom = api.client.post(
        "/api/boms",
        json={"product_id": 1, "name": "打印标题 BOM", "items": [{"product_id": 2, "quantity": 1}]},
    ).json()
    response = api.client.post(
        "/api/print-center/pdf",
        json={
            "module_key": "bom",
            "biz_id": bom["id"],
            "fields": {"header": ["bom_no", "product_name"], "items": ["item.product_sku"]},
            "options": {"title": "车间领料单", "show_tags": True},
        },
    )
    assert response.status_code == 200, response.text
    history = api.client.get("/api/print-center/history").json()["items"]
    detail = api.client.get(f"/api/print-center/history/{history[0]['id']}").json()
    assert detail["snapshot"]["title"] == "车间领料单"
    assert detail["snapshot"]["options"]["title"] == "车间领料单"


def test_tag_and_alias_tenant_isolation(api):
    db = api.session()
    try:
        db.add(
            BusinessTagDefinition(
                tenant_id="other-tenant",
                module_key="sales_order",
                tag_key="other_only",
                name="别的租户标签",
                kind="custom",
                shared=True,
                enabled=True,
            )
        )
        db.commit()
    finally:
        db.close()
    tags = api.client.get("/api/business-tags", params={"module_key": "sales_order"}).json()["items"]
    assert all(tag["tag_key"] != "other_only" for tag in tags)

    aliases = api.client.get(
        "/api/field-registry/aliases", params={"module_key": "sales_order"}
    ).json()
    assert all(item["alias"] != "别的租户别名" for item in aliases["items"])


def test_sales_owner_comes_from_customer_profile(api):
    db = api.session()
    try:
        customer = db.get(Customer, api.customer_id)
        customer.owner = "sales01"
        db.commit()
    finally:
        db.close()
    order_id = _make_sales_order(api, order_no="SO-OWNER-1")
    payload = api.client.get("/api/dynamic-view/sales_order").json()
    row = next(item for item in payload["rows"] if item["id"] == order_id)
    assert row["cells"]["sales_owner"] == "sales01"


def test_overdue_tag_uses_order_age(api):
    db = api.session()
    try:
        order = SalesOrder(
            order_no="SO-OLD-1",
            customer_id=api.customer_id,
            status="confirmed",
            order_date=datetime.now() - timedelta(days=45),
            total_amount=500.0,
            created_by="sales",
        )
        db.add(order)
        db.commit()
        order_id = order.id
    finally:
        db.close()
    payload = api.client.get("/api/dynamic-view/sales_order").json()
    row = next(item for item in payload["rows"] if item["id"] == order_id)
    assert "已逾期" in [tag["name"] for tag in row["tags"]]
