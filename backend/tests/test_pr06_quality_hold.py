"""PR-06 质量与库存状态联动。

覆盖真实缺口：
1. IQC 待检冻结策略（off 兼容旧行为 / hold 冻结待检批次）；
2. 检验合格、部分不合格、授权放行时的解冻口径（不合格数量由 NCR 继续隔离）；
3. 取消已确认入库时释放待检冻结，避免冻结挂在已回滚库存上；
4. NCR 作废释放剩余冻结（需质量审批权限），防止错误单据永久锁库存。
"""
from __future__ import annotations


def _set_hold(api, mode: str = "hold") -> None:
    response = api.client.put(
        "/api/settings",
        json={"cost_method": "moving_average", "iqc_hold_mode": mode},
    )
    assert response.status_code == 200, response.text
    assert response.json()["iqc_hold_mode"] == mode


def _receive(api, quantity: int = 10, batch_no: str = "B-HOLD-01") -> dict:
    response = api.client.post(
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
    assert response.status_code == 200, response.text
    data = response.json()
    confirmed = api.client.post(f"/api/inbounds/{data['id']}/status", json={"action": "confirm"})
    assert confirmed.status_code == 200, confirmed.text
    return data


def _iqc(api, batch_no: str = "B-HOLD-01") -> dict:
    listing = api.client.get(
        "/api/quality/inspections",
        params={"kind": "iqc", "keyword": batch_no, "page_size": 50},
    ).json()
    assert listing["total"] >= 1, listing
    return listing["items"][0]


def _summary(api) -> dict:
    return api.client.get(f"/api/inventory/realtime/{api.material_id}").json()["summary"]


def _frozen(api) -> int:
    return int(_summary(api)["frozen_qty"])


def _stock(api) -> int:
    return int(_summary(api)["actual_qty"])


def test_default_off_keeps_pending_stock_available(api):
    """默认策略不改变旧行为：待检库存立即可用，不产生冻结。"""
    _receive(api, quantity=4, batch_no="B-HOLD-OFF")
    inspection = _iqc(api, "B-HOLD-OFF")
    assert inspection["hold_qty"] == 0
    assert _frozen(api) == 0
    assert _stock(api) == 4
    assert api.client.get("/api/quality/overview").json()["held_qty"] == 0


def test_hold_mode_freezes_pending_batch_until_iqc_pass(api):
    """hold 模式：入库即冻结待检数量，IQC 合格后全部解冻，库存总量不变。"""
    _set_hold(api, "hold")
    _receive(api, quantity=10, batch_no="B-HOLD-02")
    inspection = _iqc(api, "B-HOLD-02")
    assert inspection["hold_qty"] == 10
    assert _frozen(api) == 10
    assert _stock(api) == 10
    assert api.client.get("/api/quality/overview").json()["held_qty"] == 10

    submitted = api.client.post(
        f"/api/quality/inspections/{inspection['id']}/submit",
        json={"sample_qty": 10, "qualified_qty": 10, "unqualified_qty": 0},
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["inspection"]["release_status"] == "released"
    assert submitted.json()["inspection"]["hold_qty"] == 0
    assert submitted.json()["ncr"] is None
    assert _frozen(api) == 0
    assert _stock(api) == 10


def test_hold_mode_partial_failure_only_keeps_unqualified_frozen(api):
    """部分不合格：合格部分释放，只有不合格数量保持冻结并由 NCR 隔离。"""
    _set_hold(api, "hold")
    _receive(api, quantity=10, batch_no="B-HOLD-03")
    inspection = _iqc(api, "B-HOLD-03")
    assert _frozen(api) == 10

    submitted = api.client.post(
        f"/api/quality/inspections/{inspection['id']}/submit",
        json={"sample_qty": 10, "qualified_qty": 8, "unqualified_qty": 2},
    )
    assert submitted.status_code == 200, submitted.text
    body = submitted.json()
    assert body["inspection"]["hold_qty"] == 0
    assert body["ncr"]["remaining_qty"] == 2
    # 只剩不合格数量被冻结，不会出现「待检冻结 + NCR 冻结」双重占用
    assert _frozen(api) == 2
    assert _stock(api) == 10
    assert api.client.get("/api/quality/overview").json()["held_qty"] == 0


def test_waive_releases_hold_for_iqc(api):
    """质量授权放行 IQC：释放持有冻结，库存立即可用。"""
    _set_hold(api, "hold")
    _receive(api, quantity=6, batch_no="B-HOLD-04")
    inspection = _iqc(api, "B-HOLD-04")
    assert _frozen(api) == 6

    denied = api.client.post(
        f"/api/quality/inspections/{inspection['id']}/waive",
        json={"reason": "越权放行尝试"},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert denied.status_code == 403

    waived = api.client.post(
        f"/api/quality/inspections/{inspection['id']}/waive",
        json={"reason": "供应商提供第三方检测报告，让步接收"},
    )
    assert waived.status_code == 200, waived.text
    assert waived.json()["release_status"] == "waived"
    assert waived.json()["hold_qty"] == 0
    assert _frozen(api) == 0


def test_cancel_confirmed_inbound_releases_hold(api):
    """取消已确认入库：先释放待检冻结再回滚库存，否则会被可用量不足卡住。"""
    _set_hold(api, "hold")
    inbound = _receive(api, quantity=8, batch_no="B-HOLD-05")
    assert _frozen(api) == 8

    cancelled = api.client.post(
        f"/api/inbounds/{inbound['id']}/status", json={"action": "cancel"}
    )
    assert cancelled.status_code == 200, cancelled.text
    assert _stock(api) == 0
    assert _frozen(api) == 0
    assert _iqc(api, "B-HOLD-05")["hold_qty"] == 0


def test_void_ncr_releases_remaining_freeze(api):
    """NCR 作废：释放剩余冻结并留审计，重复作废与越权均被拒绝。"""
    _set_hold(api, "hold")
    _receive(api, quantity=10, batch_no="B-HOLD-06")
    inspection = _iqc(api, "B-HOLD-06")
    submitted = api.client.post(
        f"/api/quality/inspections/{inspection['id']}/submit",
        json={"sample_qty": 10, "qualified_qty": 7, "unqualified_qty": 3},
    ).json()
    ncr_id = submitted["ncr"]["id"]
    assert _frozen(api) == 3

    denied = api.client.post(
        f"/api/quality/ncrs/{ncr_id}/void",
        json={"reason": "越权作废"},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert denied.status_code == 403

    empty_reason = api.client.post(f"/api/quality/ncrs/{ncr_id}/void", json={"reason": ""})
    assert empty_reason.status_code in (400, 422)

    voided = api.client.post(
        f"/api/quality/ncrs/{ncr_id}/void", json={"reason": "重复开具，来源检验单号误填"}
    )
    assert voided.status_code == 200, voided.text
    body = voided.json()
    assert body["status"] == "void"
    assert body["isolation_status"] == "released"
    assert body["remaining_qty"] == 0
    assert _frozen(api) == 0
    assert _stock(api) == 10

    again = api.client.post(
        f"/api/quality/ncrs/{ncr_id}/void", json={"reason": "再次作废"}
    )
    assert again.status_code == 400


def test_exempt_inspection_never_holds_stock(api):
    """免检单不冻结库存，避免 hold 模式下免检物料被永久锁住。"""
    _set_hold(api, "hold")
    created = api.client.post(
        "/api/quality/inspections",
        json={
            "kind": "iqc",
            "product_id": api.material_id,
            "warehouse_id": api.warehouse_id,
            "batch_no": "B-HOLD-07",
            "received_qty": 5,
            "inspection_mode": "exempt",
            "exempt_reason": "长期合作供应商免检",
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["hold_qty"] == 0
    assert _frozen(api) == 0
