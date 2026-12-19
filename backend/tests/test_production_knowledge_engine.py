"""企业生产知识自主学习 / 能力建模 / 日期预测 / 模拟器 / 自我纠错测试。

全部断言基于真实 SQLite 业务数据：真实工单、报工、领料、完工入库、设备停机记录。
不使用 Mock 产能，也不允许系统在没有数据时编造产能或交期。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import select

from app.models import (
    BillOfMaterials,
    BomItem,
    Product,
    ProductionCapacityModel,
    ProductionCapacityModelVersion,
    ProductionChangeRequest,
    ProductionKnowledgeSample,
    ProductionLearningLog,
    ProductionLine,
    ProductionMaterial,
    ProductionOrder,
    ProductionReport,
    ProductionSimulationScenario,
    StockBalance,
)

API = "/api/production-center"


def _db(api):
    return api.session()


def _bom(api, *, product_id=None, material_qty=1, stock=1000):
    db = _db(api)
    try:
        product_id = product_id or api.product_id
        bom = BillOfMaterials(
            bom_no=f"BOM-{uuid.uuid4().hex[:10]}",
            product_id=product_id,
            name="知识引擎测试 BOM",
            base_qty=1,
            status="active",
            version="V1",
            created_by="admin",
        )
        db.add(bom)
        db.flush()
        db.add(BomItem(bom_id=bom.id, product_id=api.material_id, quantity=material_qty))
        row = db.scalar(
            select(StockBalance)
            .where(StockBalance.product_id == api.material_id)
            .where(StockBalance.location_id == api.location_id)
        )
        if row:
            row.quantity = stock
        else:
            db.add(
                StockBalance(
                    product_id=api.material_id,
                    warehouse_id=api.warehouse_id,
                    location_id=api.location_id,
                    quantity=stock,
                )
            )
        db.get(Product, api.material_id).stock_qty = stock
        db.commit()
        return bom.id
    finally:
        db.close()


def _line(api, *, name="知识一线", speed=10, status="normal"):
    response = api.client.post(
        f"{API}/lines",
        json={
            "code": f"L-{uuid.uuid4().hex[:6]}",
            "name": name,
            "speed": speed,
            "shift_hours": 8,
            "shifts": 1,
            "efficiency": 1,
            "changeover_minutes": 0,
            "status": status,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _capability(api, line_id, product_id=None):
    response = api.client.post(
        f"{API}/lines/{line_id}/capabilities",
        json={"product_id": product_id or api.product_id, "priority": 1},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _order(api, *, quantity=10, product_id=None, source_type="manual"):
    response = api.client.post(
        f"{API}/orders",
        json={
            "product_id": product_id or api.product_id,
            "quantity": quantity,
            "warehouse_id": api.warehouse_id,
            "priority": 5,
            "remark": "知识引擎测试工单",
        },
    )
    assert response.status_code == 200, response.text
    row = response.json()
    if source_type != "manual":
        db = _db(api)
        try:
            order = db.get(ProductionOrder, row["id"])
            order.source_type = source_type
            db.commit()
        finally:
            db.close()
    return row


def _release(api, order_id):
    response = api.client.post(f"{API}/orders/{order_id}/release")
    assert response.status_code == 200, response.text
    return response.json()


def _historical_order(
    api,
    *,
    line_id,
    quantity=100,
    hours=10.0,
    days_ago=5,
    product_id=None,
    started=True,
    status="completed",
    source_type="manual",
):
    """构造历史完工工单：只写正式业务字段，模拟企业已有历史数据。"""
    order = _order(api, quantity=quantity, product_id=product_id, source_type=source_type)
    _release(api, order["id"])
    start = datetime.now() - timedelta(days=days_ago, hours=hours)
    end = start + timedelta(hours=hours)
    db = _db(api)
    try:
        row = db.get(ProductionOrder, order["id"])
        row.line_id = line_id
        row.started_at = start
        row.completed_at = end if status == "completed" else None
        row.reported_qty = float(quantity)
        row.good_qty = float(quantity)
        row.status = status
        db.add(
            ProductionReport(
                production_id=row.id,
                line_id=line_id,
                shift="白班",
                input_qty=float(quantity),
                good_qty=float(quantity),
                operator="张三",
                reported_at=end if status == "completed" else start + timedelta(hours=1),
                created_by="admin",
            )
        )
        db.commit()
    finally:
        db.close()
    return order["id"]


def _predict(api, **payload):
    response = api.client.post(f"{API}/knowledge/predict", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


# ---------------- A. 冷启动 ----------------
def test_cold_start_never_invents_capacity(api):
    _bom(api)
    line = _line(api, speed=0)
    _capability(api, line["id"])

    empty = _predict(api, product_id=api.product_id, quantity=50)
    assert empty["chosen"] is None
    assert empty["dates"]["expected_finish"] is None
    assert empty["candidates"][0]["feasible"] is False
    assert "产能未知" in empty["candidates"][0]["reason"]

    overview = api.client.get(f"{API}/knowledge/overview").json()
    assert overview["products_modeled"] == 0
    assert overview["samples_total"] == 0

    order_id = _historical_order(
        api, line_id=line["id"], quantity=100, hours=8, days_ago=1, source_type="trial"
    )
    collected = api.client.post(f"{API}/knowledge/collect", json={"days": 365}).json()
    assert collected["collected"] == 1
    trained = api.client.post(f"{API}/knowledge/train", json={}).json()
    assert trained["updated"] == 1
    model = trained["models"][0]
    assert model["source_type"] == "real"
    assert model["speed_per_hour"] == round(100 / 8, 3)
    assert model["confidence_level"] in ("low", "medium")
    assert model["valid_sample_count"] == 1

    sample = api.client.get(f"{API}/knowledge/samples").json()["items"][0]
    assert sample["sample_kind"] == "trial"
    assert sample["valid"] is True
    assert sample["production_id"] == order_id

    result = _predict(api, product_id=api.product_id, quantity=100)
    assert result["chosen"]["feasible"] is True
    assert result["chosen"]["speed_per_hour"] == round(100 / 8, 3)
    assert result["dates"]["earliest_start"] is not None
    assert result["dates"]["expected_finish"] > result["dates"]["earliest_start"]
    assert result["confidence"]["level"] in ("low", "medium")


# ---------------- B. 历史数据学习 ----------------
def test_historical_learning_isolated_and_versioned(api):
    _bom(api)
    line_a = _line(api, name="学习一线", speed=0)
    line_b = _line(api, name="学习二线", speed=0)
    _capability(api, line_a["id"])
    _capability(api, line_b["id"])
    other_product = api.client.post(
        "/api/products",
        json={"sku": f"P-{uuid.uuid4().hex[:6]}", "name": "学习用第二产品", "unit": "台"},
    )
    assert other_product.status_code == 200, other_product.text
    other_id = other_product.json()["id"]
    _bom(api, product_id=other_id)
    _capability(api, line_a["id"], product_id=other_id)

    for _ in range(3):
        _historical_order(api, line_id=line_a["id"], quantity=120, hours=10, days_ago=4)
    _historical_order(api, line_id=line_b["id"], quantity=60, hours=10, days_ago=3)
    _historical_order(
        api, line_id=line_a["id"], quantity=50, hours=10, days_ago=2, product_id=other_id
    )
    # 无效样本：没有开工时间
    invalid = _order(api, quantity=30)
    _release(api, invalid["id"])
    db = _db(api)
    try:
        row = db.get(ProductionOrder, invalid["id"])
        row.status = "completed"
        row.completed_at = datetime.now()
        row.good_qty = 30
        row.reported_qty = 30
        row.line_id = line_a["id"]
        db.commit()
    finally:
        db.close()

    collected = api.client.post(f"{API}/knowledge/collect", json={"days": 365}).json()
    assert collected["collected"] == 5
    assert collected["rejected"] == 1

    trained = api.client.post(f"{API}/knowledge/train", json={}).json()
    assert trained["updated"] == 3
    models = {(row["product_id"], row["line_id"]): row for row in trained["models"]}
    assert models[(api.product_id, line_a["id"])]["speed_per_hour"] == 12.0
    assert models[(api.product_id, line_b["id"])]["speed_per_hour"] == 6.0
    assert models[(other_id, line_a["id"])]["speed_per_hour"] == 5.0
    # 无效样本不进入任何模型
    assert all(row["valid_sample_count"] <= 3 for row in trained["models"])

    db = _db(api)
    try:
        assert db.scalar(select(ProductionKnowledgeSample).where(ProductionKnowledgeSample.valid == False)) is not None  # noqa: E712
        versions = db.scalars(select(ProductionCapacityModelVersion)).all()
        assert len(versions) == 3
        assert all(row.status in ("active", "superseded") for row in versions)
    finally:
        db.close()

    # 新增一个样本后模型版本递增，历史版本保留
    _historical_order(api, line_id=line_a["id"], quantity=240, hours=10, days_ago=1)
    api.client.post(f"{API}/knowledge/collect", json={"days": 365})
    again = api.client.post(f"{API}/knowledge/train", json={}).json()
    target = next(
        row for row in again["models"] if row["product_id"] == api.product_id and row["line_id"] == line_a["id"]
    )
    assert target["version"] == 2
    versions = api.client.get(f"{API}/knowledge/models/{target['id']}/versions").json()
    assert len(versions) >= 2
    assert versions[0]["status"] == "active"

    rolled = api.client.post(
        f"{API}/knowledge/models/{target['id']}/rollback",
        json={"version_id": versions[-1]["id"], "reason": "验证回滚"},
    )
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["model"]["version"] == target["version"] + 1

    records = api.client.get(f"{API}/knowledge/records").json()
    assert any(row["learning_type"] == "rollback" for row in records)
    assert any(row["learning_type"] == "train" for row in records)


# ---------------- C. 生产日期预测 ----------------
def test_date_prediction_respects_material_calendar_and_maintenance(api):
    _bom(api, material_qty=2, stock=1000)
    line = _line(api, speed=10)
    _capability(api, line["id"])

    result = _predict(api, product_id=api.product_id, quantity=100)
    chosen = result["chosen"]
    assert chosen["feasible"] is True
    start = datetime.fromisoformat(chosen["plan_start"])
    finish = datetime.fromisoformat(chosen["plan_end"])
    # 100 件 / 10 件每小时 = 10 小时，单班 8 小时必须跨天，不能当天做完
    assert finish > start
    assert chosen["hours"] >= 10
    assert result["dates"]["estimated_ship_date"] is None
    assert "生产完工日期不等于客户交付日期" in result["dates"]["ship_note"]

    due = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    risk = _predict(api, product_id=api.product_id, quantity=100, due_date=due)
    assert risk["dates"]["delay_probability"] is not None
    assert risk["dates"]["delay_probability"] > 0.5

    # 原料不足：不得给出确定开工日期
    _bom(api, material_qty=2, stock=0)
    blocked = _predict(api, product_id=api.product_id, quantity=100)
    assert blocked["materials"]["ready"] is False
    assert blocked["candidates"][0]["feasible"] is False
    assert blocked["dates"]["earliest_start"] is None
    assert any(row["type"] == "material_shortage" for row in blocked["risks"])
    assert blocked["confidence"]["score"] <= 0.25

    # 维护窗口：期间不能排产
    # 维护窗口从"当前时刻前 1 分钟"开始，覆盖接下来两天，保证无论用例在几点运行，
    # 当前班次都落在停机窗口内，排产必须跳到窗口结束后，断言结果与运行时间无关。
    _bom(api, material_qty=2, stock=1000)
    start_at = datetime.now() - timedelta(minutes=1)
    end_at = start_at + timedelta(days=2)
    added = api.client.post(
        f"{API}/lines/{line['id']}/maintenances",
        json={
            "start_at": start_at.isoformat(timespec="minutes"),
            "end_at": end_at.isoformat(timespec="minutes"),
            "kind": "downtime",
            "reason": "计划停机",
        },
    )
    assert added.status_code == 200, added.text
    after = _predict(api, product_id=api.product_id, quantity=100)
    assert datetime.fromisoformat(after["chosen"]["plan_start"]) >= end_at - timedelta(minutes=1)


# ---------------- D. 多生产线选择 ----------------
def test_multi_line_choice_and_conflicts(api):
    _bom(api)
    slow = _line(api, name="慢线", speed=5)
    fast = _line(api, name="快线", speed=20)
    _capability(api, slow["id"])
    _capability(api, fast["id"])

    result = _predict(api, product_id=api.product_id, quantity=100)
    assert len(result["candidates"]) == 2
    assert result["chosen"]["line_id"] == fast["id"]
    assert "交期优先" in result["chosen"]["reason"]

    # 快线被故障占用时不能继续选它
    db = _db(api)
    try:
        db.get(ProductionLine, fast["id"]).status = "fault"
        db.commit()
    finally:
        db.close()
    faulted = _predict(api, product_id=api.product_id, quantity=100)
    assert faulted["chosen"]["line_id"] == slow["id"]
    assert all(row["line_id"] != fast["id"] for row in faulted["candidates"])

    db = _db(api)
    try:
        db.get(ProductionLine, fast["id"]).status = "normal"
        db.commit()
    finally:
        db.close()

    # 快线被已排工单占满 3 天时，应改选慢线
    db = _db(api)
    try:
        db.add(
            ProductionOrder(
                order_no=f"MO-OCC-{uuid.uuid4().hex[:6]}",
                product_id=api.product_id,
                warehouse_id=api.warehouse_id,
                quantity=10,
                status="planned",
                line_id=fast["id"],
                plan_start=datetime.now(),
                plan_end=datetime.now() + timedelta(days=7),
            )
        )
        db.commit()
    finally:
        db.close()
    conflict = _predict(api, product_id=api.product_id, quantity=100)
    fast_row = next(row for row in conflict["candidates"] if row["line_id"] == fast["id"])
    assert datetime.fromisoformat(fast_row["plan_start"]) >= datetime.now() + timedelta(days=6)
    assert conflict["chosen"]["line_id"] == slow["id"]


# ---------------- E. 人员与班次 ----------------
def test_staffing_model_requires_real_samples(api):
    _bom(api)
    line = _line(api, speed=10)
    _capability(api, line["id"])
    order = _order(api, quantity=80)
    _release(api, order["id"])

    missing = api.client.post(
        f"{API}/simulator/scenarios",
        json={
            "scenario_type": "staffing_add",
            "order_id": order["id"],
            "people_count": 6,
            "line_id": line["id"],
        },
    )
    assert missing.status_code == 200, missing.text
    assert missing.json()["result"]["feasible"] is False
    assert "缺少 6 人配置下的真实产出样本" in missing.json()["result"]["reason"]

    saved = api.client.post(
        f"{API}/knowledge/staffing",
        json={
            "line_id": line["id"],
            "people_count": 6,
            "labor_hour_cost": 30,
            "overtime_multiplier": 1.5,
            "roles": ["操作工", "质检"],
        },
    )
    assert saved.status_code == 200, saved.text

    for people, qty, hours in ((3, 35, 1), (6, 50, 1)):
        order_id = _historical_order(api, line_id=line["id"], quantity=qty, hours=hours, days_ago=2)
        db = _db(api)
        try:
            row = db.get(ProductionOrder, order_id)
            row.product_id = api.product_id
            db.commit()
        finally:
            db.close()
        sample = api.client.post(f"{API}/knowledge/collect", json={"days": 365}).json()
        assert sample["collected"] >= 1
    db = _db(api)
    try:
        rows = db.scalars(select(ProductionKnowledgeSample).order_by(ProductionKnowledgeSample.id)).all()
        for row in rows:
            row.people_count = 3 if float(row.good_qty) == 35 else 6
        db.commit()
    finally:
        db.close()

    learned = api.client.post(f"{API}/knowledge/staffing/learn", json={}).json()
    assert learned["updated"] >= 2
    configs = api.client.get(f"{API}/knowledge/staffing", params={"line_id": line["id"]}).json()
    by_people = {row["people_count"]: row for row in configs}
    assert by_people[3]["measured_speed_per_hour"] == 35
    assert by_people[6]["measured_speed_per_hour"] == 50
    assert by_people[6]["source"] == "learned"

    scenario = api.client.post(
        f"{API}/simulator/scenarios",
        json={
            "scenario_type": "staffing_add",
            "order_id": order["id"],
            "people_count": 6,
            "line_id": line["id"],
        },
    ).json()
    assert scenario["result"]["feasible"] is True, scenario["result"]
    assert scenario["result"]["cost"]["labor_cost"] is not None


# ---------------- F. 模拟器只读隔离 ----------------
def test_simulator_is_read_only(api):
    _bom(api)
    line = _line(api, speed=10)
    alt = _line(api, name="备选线", speed=16)
    _capability(api, line["id"])
    _capability(api, alt["id"])
    order = _order(api, quantity=100)
    _release(api, order["id"])

    db = _db(api)
    try:
        before = db.get(ProductionOrder, order["id"])
        snapshot = {
            "status": before.status,
            "plan_start": before.plan_start,
            "plan_end": before.plan_end,
            "line_id": before.line_id,
            "reported": before.reported_qty,
        }
        material_before = db.scalar(
            select(StockBalance.quantity)
            .where(StockBalance.product_id == api.material_id)
            .where(StockBalance.location_id == api.location_id)
        )
    finally:
        db.close()

    scenarios = [
        {"scenario_type": "line_change", "order_id": order["id"], "line_id": alt["id"]},
        {"scenario_type": "shift_add", "order_id": order["id"], "extra_shifts": 1},
        {"scenario_type": "hours_extend", "order_id": order["id"], "extra_hours": 2},
        {"scenario_type": "supplier_delay", "order_id": order["id"], "delay_days": 2},
        {"scenario_type": "equipment_downtime", "order_id": order["id"], "downtime_days": 1},
        {"scenario_type": "urgent_order", "order_id": order["id"], "quantity": 30},
        {"scenario_type": "order_reorder", "order_id": order["id"]},
        {"scenario_type": "due_change", "order_id": order["id"], "due_date": "2027-01-01"},
        {"scenario_type": "early_build", "product_id": api.product_id, "quantity": 60},
    ]
    for payload in scenarios:
        response = api.client.post(f"{API}/simulator/scenarios", json=payload)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["read_only"] is True
        assert data["comparison"]
        assert data["scenario"]["status"] == "simulated"

    db = _db(api)
    try:
        after = db.get(ProductionOrder, order["id"])
        assert after.status == snapshot["status"]
        assert after.plan_start == snapshot["plan_start"]
        assert after.plan_end == snapshot["plan_end"]
        assert after.line_id == snapshot["line_id"]
        assert after.reported_qty == snapshot["reported"]
        assert (
            db.scalar(
                select(StockBalance.quantity)
                .where(StockBalance.product_id == api.material_id)
                .where(StockBalance.location_id == api.location_id)
            )
            == material_before
        )
        assert db.scalar(select(ProductionSimulationScenario).order_by(ProductionSimulationScenario.id)) is not None
        assert db.scalar(select(ProductionMaterial).where(ProductionMaterial.production_id == order["id"]))
    finally:
        db.close()

    listed = api.client.get(f"{API}/simulator/scenarios").json()
    assert len(listed) >= len(scenarios)


# ---------------- G. 自我纠错 ----------------
def test_self_correction_low_risk_auto_high_risk_approval(api):
    _bom(api)
    line = _line(api, speed=10)
    _capability(api, line["id"])

    low = _order(api, quantity=100)
    _release(api, low["id"])
    db = _db(api)
    try:
        row = db.get(ProductionOrder, low["id"])
        row.line_id = line["id"]
        row.plan_start = datetime.now() - timedelta(days=3)
        # 低风险自动顺延基线：截止日期需落在当前班次日历的预计完工之后。
        # 仅 +2 天时若测试恰逢周五下午/周末，place_forward 会跳过周末并超过 1.5 天阈值，
        # 使同一低风险场景因 CI 运行时刻不同被判为 medium；改用跨完整一周的截止日期。
        row.plan_end = datetime.now() + timedelta(days=7)
        row.status = "planned"
        db.commit()
    finally:
        db.close()

    scan = api.client.get(f"{API}/knowledge/deviations").json()
    assert scan["created"] >= 1

    preview = api.client.post(f"{API}/knowledge/correct", json={"dry_run": True}).json()
    assert preview["dry_run"] is True
    low_item = next(row for row in preview["handled"] if row["order_id"] == low["id"])
    assert low_item["risk_level"] == "low"
    assert low_item["action"] == "would_adjust"

    applied = api.client.post(f"{API}/knowledge/correct", json={"dry_run": False}).json()
    low_item = next(row for row in applied["handled"] if row["order_id"] == low["id"])
    assert low_item["action"] == "auto_rescheduled"
    db = _db(api)
    try:
        row = db.get(ProductionOrder, low["id"])
        assert row.plan_end > datetime.now()
        assert "自我纠错" in row.ai_reason
        versions = api.client.get(f"{API}/plan-versions", params={"limit": 20}).json()
        assert any(item["source"] == "self_correction" for item in versions)
    finally:
        db.close()

    again = api.client.post(f"{API}/knowledge/correct", json={"dry_run": False}).json()
    assert any("幂等" in row["reason"] for row in again["skipped"])

    # 已开工工单：必须走审批，计划不能被自动改写
    high = _order(api, quantity=100)
    _release(api, high["id"])
    db = _db(api)
    try:
        row = db.get(ProductionOrder, high["id"])
        row.line_id = line["id"]
        row.status = "in_progress"
        row.started_at = datetime.now() - timedelta(days=2)
        row.reported_qty = 20
        row.good_qty = 20
        row.plan_start = datetime.now() - timedelta(days=3)
        row.plan_end = datetime.now() - timedelta(days=1)
        plan_end_before = row.plan_end
        db.commit()
    finally:
        db.close()

    api.client.get(f"{API}/knowledge/deviations")
    result = api.client.post(f"{API}/knowledge/correct", json={"dry_run": False}).json()
    high_item = next(row for row in result["handled"] if row["order_id"] == high["id"])
    assert high_item["risk_level"] == "high"
    assert high_item["action"] == "approval_requested"
    db = _db(api)
    try:
        row = db.get(ProductionOrder, high["id"])
        assert row.plan_end == plan_end_before
        change = db.scalar(
            select(ProductionChangeRequest)
            .where(ProductionChangeRequest.production_id == high["id"])
            .where(ProductionChangeRequest.status == "pending")
        )
        assert change is not None
        assert change.risk_level == "high"
    finally:
        db.close()

    # 完工后反馈学习：新样本进入模型
    db = _db(api)
    try:
        row = db.get(ProductionOrder, high["id"])
        row.status = "completed"
        row.completed_at = datetime.now()
        row.good_qty = 100
        row.reported_qty = 100
        db.commit()
    finally:
        db.close()
    feedback = api.client.post(f"{API}/knowledge/feedback", json={"limit": 50}).json()
    assert feedback["collected"] >= 1
    db = _db(api)
    try:
        assert db.scalar(select(ProductionCapacityModel)) is not None
        assert db.scalar(select(ProductionLearningLog).where(ProductionLearningLog.learning_type == "train"))
    finally:
        db.close()


# ---------------- H. 端到端 ----------------
def test_end_to_end_knowledge_flow(api):
    _bom(api, material_qty=2, stock=1000)
    line = _line(api, speed=0)
    _capability(api, line["id"])

    order = _order(api, quantity=100)
    _release(api, order["id"])
    issued = api.client.post(
        f"{API}/orders/{order['id']}/issue",
        json={"warehouse_id": api.warehouse_id},
    )
    assert issued.status_code == 200, issued.text
    db = _db(api)
    try:
        row = db.get(ProductionOrder, order["id"])
        row.line_id = line["id"]
        row.started_at = datetime.now() - timedelta(hours=8)
        db.commit()
    finally:
        db.close()
    reported = api.client.post(
        f"{API}/orders/{order['id']}/report",
        json={"good_qty": 100, "defect_qty": 0, "rework_qty": 0, "scrap_qty": 0, "input_qty": 100, "shift": "白班"},
    )
    assert reported.status_code == 200, reported.text
    completed = api.client.post(f"{API}/orders/{order['id']}/complete", json={})
    assert completed.status_code == 200, completed.text

    db = _db(api)
    try:
        row = db.get(ProductionOrder, order["id"])
        assert row.status == "completed"
        assert row.material_cost > 0
        issued_qty = sum(float(item.issued_qty or 0) for item in row.materials)
        consumed = sum(float(item.consumed_qty or 0) for item in row.materials)
        returned = sum(float(item.returned_qty or 0) for item in row.materials)
        assert abs(issued_qty - consumed - returned) < 0.001
        finished_stock = db.get(Product, api.product_id).stock_qty
    finally:
        db.close()
    assert finished_stock >= 100

    collected = api.client.post(f"{API}/knowledge/collect", json={"days": 30}).json()
    assert collected["collected"] == 1
    trained = api.client.post(f"{API}/knowledge/train", json={}).json()
    assert trained["updated"] == 1
    model = trained["models"][0]
    assert model["speed_per_hour"] > 0

    prediction = api.client.get(f"{API}/orders/{order['id']}/prediction")
    assert prediction.status_code == 200, prediction.text

    next_order = _order(api, quantity=200)
    forecast = api.client.get(f"{API}/orders/{next_order['id']}/prediction").json()
    assert forecast["chosen"]["feasible"] is True
    assert forecast["chosen"]["speed_source"] == "real"

    simulate = api.client.post(
        f"{API}/simulator/scenarios",
        json={"scenario_type": "shift_add", "order_id": next_order["id"], "extra_shifts": 1},
    )
    assert simulate.status_code == 200, simulate.text
    assert simulate.json()["read_only"] is True

    deviation = api.client.get(f"{API}/knowledge/deviations")
    assert deviation.status_code == 200, deviation.text
    feedback = api.client.post(f"{API}/knowledge/feedback", json={"limit": 20}).json()
    assert feedback["models_updated"] >= 1

    variance = api.client.get(f"{API}/orders/{order['id']}/plan-vs-actual").json()
    assert variance["speed"]["actual_speed_per_hour"] > 0
    assert variance["sample"]["valid"] is True

    overview = api.client.get(f"{API}/knowledge/overview").json()
    assert overview["products_modeled"] >= 1
    assert overview["samples_valid"] >= 1
    assert overview["data_completeness"] > 0
