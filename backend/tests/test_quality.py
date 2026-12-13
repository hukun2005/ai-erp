"""阶段三：企业质量管理 QMS。

覆盖：入库自动生成 IQC、检验不合格自动生成 NCR 并冻结库存、返工处理解冻、
报废处理真实扣减库存、超量处理拦截、CAPA 关闭校验、供应商质量档案与批次追溯。
"""
from __future__ import annotations


def _receive(api, quantity: int = 10, batch_no: str = "B-QA-01") -> dict:
    inbound = api.client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "items": [
                {
                    "product_id": api.material_id,
                    "quantity": quantity,
                    "unit_price": 10,
                    "batch_no": batch_no,
                }
            ],
        },
    )
    assert inbound.status_code == 200, inbound.text
    data = inbound.json()
    confirmed = api.client.post(f"/api/inbounds/{data['id']}/status", json={"action": "confirm"})
    assert confirmed.status_code == 200, confirmed.text
    return data


def _iqc(api) -> dict:
    listing = api.client.get(
        "/api/quality/inspections", params={"kind": "iqc", "page_size": 50}
    ).json()
    assert listing["total"] >= 1
    return listing["items"][0]


def _frozen(api) -> int:
    snapshot = api.client.get(f"/api/inventory/realtime/{api.material_id}").json()
    return int(snapshot["summary"]["frozen_qty"])


def _stock(api) -> int:
    snapshot = api.client.get(f"/api/inventory/realtime/{api.material_id}").json()
    return int(snapshot["summary"]["actual_qty"])


def test_inbound_creates_iqc_and_failed_result_freezes_stock(api):
    _receive(api)
    inspection = _iqc(api)
    assert inspection["release_status"] == "pending"
    assert inspection["kind"] == "iqc"
    assert inspection["supplier_id"] == api.supplier_id

    submitted = api.client.post(
        f"/api/quality/inspections/{inspection['id']}/submit",
        json={
            "sample_qty": 10,
            "qualified_qty": 8,
            "unqualified_qty": 2,
            "items": [
                {"item_name": "外观", "sample_qty": 10, "qualified_qty": 8, "unqualified_qty": 2}
            ],
        },
    )
    assert submitted.status_code == 200, submitted.text
    result = submitted.json()
    assert result["inspection"]["result"] == "partial"
    assert result["inspection"]["release_status"] == "held"
    assert result["ncr"]["remaining_qty"] == 2
    # 不合格数量已冻结，出库可用量同步减少
    assert _frozen(api) == 2

    ncr_id = result["ncr"]["id"]
    disposed = api.client.post(
        f"/api/quality/ncrs/{ncr_id}/dispose",
        json={"method": "rework", "qty": 2, "remark": "返工后复检合格"},
    )
    assert disposed.status_code == 200, disposed.text
    assert disposed.json()["ncr"]["status"] == "closed"
    assert _frozen(api) == 0
    # 返工不减少库存
    assert _stock(api) == 10

    # 已关闭 NCR 不能继续处理
    blocked = api.client.post(
        f"/api/quality/ncrs/{ncr_id}/dispose",
        json={"method": "rework", "qty": 1},
    )
    assert blocked.status_code == 400


def test_scrap_reduces_stock_and_over_dispose_is_rejected(api):
    _receive(api, quantity=10, batch_no="B-QA-SCRAP")
    inspection = _iqc(api)
    submitted = api.client.post(
        f"/api/quality/inspections/{inspection['id']}/submit",
        json={"sample_qty": 10, "qualified_qty": 7, "unqualified_qty": 3},
    ).json()
    ncr_id = submitted["ncr"]["id"]
    assert _frozen(api) == 3

    # 处理数量不能超过剩余不合格数量
    over = api.client.post(
        f"/api/quality/ncrs/{ncr_id}/dispose", json={"method": "rework", "qty": 4}
    )
    assert over.status_code == 400

    # 部分处理：先返修 1，再报废 2
    part = api.client.post(
        f"/api/quality/ncrs/{ncr_id}/dispose", json={"method": "repair", "qty": 1}
    )
    assert part.status_code == 200, part.text
    assert part.json()["ncr"]["remaining_qty"] == 2

    scrap = api.client.post(
        f"/api/quality/ncrs/{ncr_id}/dispose",
        json={"method": "scrap", "qty": 2, "remark": "无法修复报废"},
    )
    assert scrap.status_code == 200, scrap.text
    assert scrap.json()["ncr"]["status"] == "closed"
    # 报废真实扣减库存：10 - 2 = 8
    assert _stock(api) == 8
    assert _frozen(api) == 0

    # 历史处理记录保留
    detail = api.client.get(f"/api/quality/ncrs/{ncr_id}").json()
    assert [row["method"] for row in detail["dispositions"]] == ["repair", "scrap"]


def test_quality_permissions_capa_and_supplier_profile(api):
    _receive(api, quantity=5, batch_no="B-QA-CAPA")
    inspection = _iqc(api)
    api.client.post(
        f"/api/quality/inspections/{inspection['id']}/submit",
        json={"sample_qty": 5, "qualified_qty": 4, "unqualified_qty": 1},
    )

    # 销售角色无质量权限
    denied = api.client.get(
        "/api/quality/inspections",
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert denied.status_code == 403

    capa = api.client.post(
        "/api/quality/capas",
        json={"problem": "来料尺寸超差", "product_id": api.material_id, "owner": "质量部"},
    )
    assert capa.status_code == 200, capa.text
    capa_id = capa.json()["id"]

    no_verification = api.client.post(
        f"/api/quality/capas/{capa_id}/close", json={"verification": ""}
    )
    assert no_verification.status_code in (400, 422)

    not_allowed = api.client.post(
        f"/api/quality/capas/{capa_id}/close",
        json={"verification": "连续三批复检合格"},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert not_allowed.status_code == 403

    updated = api.client.put(
        f"/api/quality/capas/{capa_id}",
        json={"root_cause": "供应商模具磨损", "corrective": "更换模具", "preventive": "首件检验"},
    )
    assert updated.status_code == 200, updated.text

    closed = api.client.post(
        f"/api/quality/capas/{capa_id}/close", json={"verification": "连续三批复检合格"}
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "closed"

    profile = api.client.get("/api/quality/suppliers").json()
    assert profile["total_suppliers"] >= 1
    row = profile["items"][0]
    assert row["supplier_id"] == api.supplier_id
    assert 0 < row["pass_rate"] <= 1
    assert row["batches"] >= 1

    trace = api.client.get("/api/quality/batch-trace", params={"batch_no": "B-QA-CAPA"}).json()
    assert trace["batch_no"] == "B-QA-CAPA"
    assert trace["inspections"]
    assert trace["inbounds"][0]["quantity"] == 5
    assert trace["movements"]
