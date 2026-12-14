"""PR-D QMS 自动化回归：检验标准版本、自动触发幂等、质量指标。"""
from __future__ import annotations

from types import SimpleNamespace

from app.models import QualityInspection
from app.services import quality as quality_service


def _session(api):
    return api.session()


def test_standard_versioning_and_snapshot(api):
    payload = {
        "standard_no": "QS-IQC-RM2001",
        "name": "不锈钢法兰来料检验",
        "kind": "iqc",
        "product_id": api.material_id,
        "inspection_mode": "sample",
        "aql": 1.5,
        "sample_level": "II",
        "items": [
            {"item_name": "外径", "standard": "±0.1mm", "method": "卡尺", "sample_qty": 5},
        ],
    }
    first = api.client.post("/api/quality/standards", json=payload)
    assert first.status_code == 200
    assert first.json()["version"] == 1
    assert first.json()["status"] == "active"

    second = api.client.post("/api/quality/standards", json={**payload, "aql": 1.0})
    assert second.status_code == 200
    assert second.json()["version"] == 2

    rows = api.client.get(
        f"/api/quality/standards?kind=iqc&product_id={api.material_id}"
    ).json()
    assert rows["total"] == 2
    status_by_version = {row["version"]: row["status"] for row in rows["items"]}
    assert status_by_version == {1: "archived", 2: "active"}

    inspection = api.client.post(
        "/api/quality/inspections",
        json={
            "kind": "iqc",
            "source_type": "manual",
            "product_id": api.material_id,
            "received_qty": 10,
        },
    )
    assert inspection.status_code == 200
    data = inspection.json()
    assert data["standard_version"] == 2
    assert data["standard_id"] is not None
    assert data["aql"] == 1.0
    # 检验项目按标准快照带入，标准升版后历史检验仍可还原
    assert [item["item_name"] for item in data["items"]] == ["外径"]


def test_auto_ipqc_fqc_and_oqc_are_idempotent(api):
    session = _session(api)
    user = SimpleNamespace(username="qc-auto", role="quality")

    order = SimpleNamespace(
        id=9901, order_no="MO-AUTO-1", product_id=api.product_id,
        quantity=5, warehouse_id=api.warehouse_id, batch_no="B-AUTO-1",
    )
    first_process = SimpleNamespace(name="下料", seq=1)
    second_process = SimpleNamespace(name="装配", seq=2)

    created = quality_service.auto_ipqc_for_process(session, order, first_process, user)
    session.commit()
    assert len(created) == 2  # IPQC + 首件检验
    assert quality_service.auto_ipqc_for_process(session, order, first_process, user) == []
    assert quality_service.auto_ipqc_for_process(session, order, second_process, user) != []
    session.commit()

    assert quality_service.auto_fqc_for_production(session, order, user) is not None
    session.commit()
    assert quality_service.auto_fqc_for_production(session, order, user) is None

    outbound = SimpleNamespace(
        id=7701, outbound_no="OB-AUTO-1", warehouse_id=api.warehouse_id,
        customer_id=api.customer_id,
        items=[SimpleNamespace(product_id=api.product_id, quantity=2, batch_no="B-AUTO-1")],
    )
    assert len(quality_service.auto_oqc_for_outbound(session, outbound, user)) == 1
    session.commit()
    assert quality_service.auto_oqc_for_outbound(session, outbound, user) == []

    kinds = {
        row.kind for row in session.query(QualityInspection).all()
    }
    assert {"ipqc", "fqc", "oqc"} <= kinds


def test_quality_metrics_use_real_records(api):
    session = _session(api)
    user = SimpleNamespace(username="qc-metrics", role="quality")
    quality_service.create_inspection(
        session,
        {
            "kind": "iqc",
            "source_type": "manual",
            "product_id": api.material_id,
            "received_qty": 100,
            "sample_qty": 100,
            "qualified_qty": 95,
            "unqualified_qty": 5,
        },
        user,
        commit=True,
    )
    metrics = api.client.get("/api/quality/metrics?days=30").json()
    assert metrics["inspection_total"] >= 1
    assert metrics["received_qty"] >= 100
    assert metrics["unqualified_qty"] >= 5
    assert metrics["defect_rate"] > 0
    assert any(item["kind"] == "iqc" for item in metrics["by_kind"])
    assert "capa" in metrics
