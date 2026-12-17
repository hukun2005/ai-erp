"""PR-20 MES 车间执行：工艺路线派工、工序报工质检转序、返工报废、WIP 与设备 OEE。

覆盖任务书 §9.4–§9.6：
1. 工序来自工艺路线版本，按顺序派工，不能越序开工；
2. 报工数量必须闭合（合格 + 不合格 = 报工），只允许报一次；
3. 质检不通过必须登记不良，不良必须全部返工/报废后才能转序；
4. WIP 与设备 OEE 全部来自真实报工与设备运行记录。
"""
from __future__ import annotations


def _product(client, sku: str, name: str, product_type: str = "finished_good") -> int:
    created = client.post(
        "/api/products",
        json={
            "sku": sku,
            "name": name,
            "category": "电动工具",
            "product_type": product_type,
            "unit": "台",
            "cost_price": 50.0,
            "sale_price": 90.0,
        },
    )
    assert created.status_code == 200, created.text
    return created.json()["id"]


def _bom(client, product_id: int, material_id: int) -> int:
    created = client.post(
        "/api/boms",
        json={
            "product_id": product_id,
            "name": "MES 测试 BOM",
            "items": [{"product_id": material_id, "quantity": 1}],
        },
    )
    assert created.status_code == 200, created.text
    bom_id = created.json()["id"]
    assert client.post(f"/api/boms/{bom_id}/audit", json={"action": "submit"}).status_code == 200
    assert client.post(f"/api/boms/{bom_id}/audit", json={"action": "approve"}).status_code == 200
    return bom_id


def _equipment(client) -> int:
    created = client.post(
        "/api/production-center/equipments",
        json={"code": "EQ-MES-01", "name": "注塑机", "capacity_per_hour": 10},
    )
    assert created.status_code == 200, created.text
    return created.json()["id"]


def _route(client, product_id: int, equipment_id: int) -> dict:
    created = client.post(
        "/api/production-center/route-versions",
        json={
            "product_id": product_id,
            "version_no": "R-MES-1",
            "steps": [
                {"seq": 1, "name": "下料", "std_hours": 1, "equipment_id": equipment_id},
                {"seq": 2, "name": "组装", "std_hours": 2},
            ],
        },
    )
    assert created.status_code == 200, created.text
    return created.json()


def _order(client, api, product_id: int, bom_id: int, quantity: int = 10) -> dict:
    created = client.post(
        "/api/production-orders",
        json={
            "product_id": product_id,
            "bom_id": bom_id,
            "quantity": quantity,
            "warehouse_id": api.warehouse_id,
        },
    )
    assert created.status_code == 200, created.text
    order = created.json()
    released = client.post(
        f"/api/production-orders/{order['id']}/status", json={"action": "release"}
    )
    assert released.status_code == 200, released.text
    return released.json()


def _setup(client, api):
    product_id = _product(client, "FG-MES-01", "MES 成品")
    material_id = _product(client, "RM-MES-01", "MES 原料", product_type="raw_material")
    bom_id = _bom(client, product_id, material_id)
    equipment_id = _equipment(client)
    _route(client, product_id, equipment_id)
    order = _order(client, api, product_id, bom_id)
    steps = client.post(f"/api/mes/orders/{order['id']}/steps", json={})
    assert steps.status_code == 200, steps.text
    return product_id, equipment_id, order, steps.json()["items"]


def test_step_flow_report_inspect_dispose_transfer(api):
    client = api.client
    _product_id, equipment_id, order, steps = _setup(client, api)
    assert len(steps) == 2
    assert steps[0]["status"] == "pending"
    assert steps[0]["equipment_id"] == equipment_id
    first, second = steps

    # 越序开工被拒绝
    skip = client.post(f"/api/mes/steps/{second['id']}/start", json={})
    assert skip.status_code == 400

    started = client.post(f"/api/mes/steps/{first['id']}/start", json={})
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "started"
    orders = client.get("/api/production-orders").json()
    order_row = next(row for row in orders["items"] if row["id"] == order["id"])
    assert order_row["status"] == "in_progress"

    # 暂停必须填原因
    assert client.post(f"/api/mes/steps/{first['id']}/pause", json={"reason": ""}).status_code == 422
    paused = client.post(f"/api/mes/steps/{first['id']}/pause", json={"reason": "等料"})
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    resumed = client.post(f"/api/mes/steps/{first['id']}/start", json={})
    assert resumed.status_code == 200, resumed.text

    # 数量不闭合 / 超计划被拒绝
    bad = client.post(
        f"/api/mes/steps/{first['id']}/report",
        json={"reported_qty": 10, "qualified_qty": 7, "unqualified_qty": 2},
    )
    assert bad.status_code == 400
    over = client.post(
        f"/api/mes/steps/{first['id']}/report",
        json={"reported_qty": 11, "qualified_qty": 11, "unqualified_qty": 0},
    )
    assert over.status_code == 400

    reported = client.post(
        f"/api/mes/steps/{first['id']}/report",
        json={
            "reported_qty": 10,
            "qualified_qty": 7,
            "unqualified_qty": 3,
            "actual_hours": 1.5,
        },
    )
    assert reported.status_code == 200, reported.text
    assert reported.json()["status"] == "reported"
    again = client.post(
        f"/api/mes/steps/{first['id']}/report",
        json={"reported_qty": 1, "qualified_qty": 1, "unqualified_qty": 0},
    )
    assert again.status_code == 400

    # WIP 包含已报工未转序工序
    wip = client.get("/api/mes/wip").json()
    assert wip["total_wip_qty"] >= 10

    # 不能未质检转序
    early = client.post(f"/api/mes/steps/{first['id']}/transfer")
    assert early.status_code == 400

    # 质检通过但存在不良 → 拒绝；不通过必须登记不良
    bad_pass = client.post(f"/api/mes/steps/{first['id']}/inspect", json={"result": "pass"})
    assert bad_pass.status_code == 400
    inspected = client.post(f"/api/mes/steps/{first['id']}/inspect", json={"result": "fail"})
    assert inspected.status_code == 200, inspected.text
    assert inspected.json()["status"] == "inspected"

    # 未处置完不良不能转序
    not_disposed = client.post(f"/api/mes/steps/{first['id']}/transfer")
    assert not_disposed.status_code == 400
    over_dispose = client.post(
        f"/api/mes/steps/{first['id']}/dispose", json={"rework_qty": 2, "scrap_qty": 2}
    )
    assert over_dispose.status_code == 400
    disposed = client.post(
        f"/api/mes/steps/{first['id']}/dispose",
        json={"rework_qty": 2, "scrap_qty": 1, "reason": "外观不良分类处置"},
    )
    assert disposed.status_code == 200, disposed.text
    assert disposed.json()["rework_qty"] == 2
    assert disposed.json()["scrap_qty"] == 1

    transferred = client.post(f"/api/mes/steps/{first['id']}/transfer")
    assert transferred.status_code == 200, transferred.text
    assert transferred.json()["status"] == "transferred"
    duplicate_transfer = client.post(f"/api/mes/steps/{first['id']}/transfer")
    assert duplicate_transfer.status_code == 400

    # 第二道工序可以开工，正常质检通过后转序
    started2 = client.post(f"/api/mes/steps/{second['id']}/start", json={})
    assert started2.status_code == 200, started2.text
    reported2 = client.post(
        f"/api/mes/steps/{second['id']}/report",
        json={"reported_qty": 7, "qualified_qty": 7, "unqualified_qty": 0, "actual_hours": 2},
    )
    assert reported2.status_code == 200, reported2.text
    passed = client.post(f"/api/mes/steps/{second['id']}/inspect", json={"result": "pass"})
    assert passed.status_code == 200, passed.text
    final = client.post(f"/api/mes/steps/{second['id']}/transfer")
    assert final.status_code == 200, final.text

    wip_after = client.get("/api/mes/wip").json()
    assert wip_after["total_wip_qty"] == 0


def test_step_oee_uses_real_runs_and_reports(api):
    client = api.client
    _product_id, equipment_id, _order_row, steps = _setup(client, api)
    client.post(f"/api/mes/steps/{steps[0]['id']}/start", json={})
    client.post(
        f"/api/mes/steps/{steps[0]['id']}/report",
        json={"reported_qty": 10, "qualified_qty": 9, "unqualified_qty": 1, "actual_hours": 1},
    )

    started_run = client.post(
        f"/api/production-center/equipments/{equipment_id}/runs/start", json={}
    )
    assert started_run.status_code == 200, started_run.text
    stopped_run = client.post(
        f"/api/production-center/equipments/{equipment_id}/runs/stop",
        json={"output_qty": 8},
    )
    assert stopped_run.status_code == 200, stopped_run.text

    report = client.get("/api/mes/oee", params={"equipment_id": equipment_id})
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["items"], body
    row = body["items"][0]
    assert row["equipment_id"] == equipment_id
    assert row["run_hours"] >= 0
    assert row["reported_qty"] == 10
    assert row["qualified_qty"] == 9
    assert 0 <= row["oee"] <= 1
    assert row["data_source"] in ("runs+steps", "no_data")
    assert body["overall"]["oee"] >= 0


def test_route_required_and_permissions(api):
    client = api.client
    product_id = _product(client, "FG-MES-02", "无工艺成品")
    material_id = _product(client, "RM-MES-02", "MES 原料2", product_type="raw_material")
    bom_id = _bom(client, product_id, material_id)
    order = _order(client, api, product_id, bom_id)
    missing = client.post(f"/api/mes/orders/{order['id']}/steps", json={})
    assert missing.status_code == 400
    assert "工艺路线" in missing.json()["detail"]

    detail = client.get(f"/api/mes/orders/{order['id']}/steps")
    assert detail.status_code == 200
    assert detail.json()["items"] == []

    # 销售角色没有生产管理权限
    denied = client.post(
        f"/api/mes/orders/{order['id']}/steps",
        json={},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert denied.status_code == 403
