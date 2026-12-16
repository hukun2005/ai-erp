"""PR-19 高级 WMS 升级：库存状态分类、波次拣货、拣货复核、指定批次出库。

覆盖任务书 §8 的真实缺口：
1. 九类库存状态分开报（待检 ≠ 冻结 ≠ 不合格 ≠ 已分配 ≠ 在途 ≠ 报废）；
2. 波次拣货按 FEFO 拆批次，扫码拣货、拣货复核后统一库存服务出库；
3. 波次状态机保证幂等：重复出库、未复核出库、已出库取消都被拒绝；
4. 指定批次出库必须精确命中批次，不能退化成任意批次扣减。
"""
from __future__ import annotations


def _receive(api, quantity: int, batch_no: str) -> dict:
    response = api.client.post(
        "/api/inventory/adjust",
        json={
            "product_id": api.material_id,
            "change_type": "in",
            "quantity": quantity,
            "warehouse_id": api.warehouse_id,
            "location_id": api.location_id,
            "batch_no": batch_no,
            "reason": "WMS 测试备货",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _status(api, product_id: int | None = None) -> dict:
    response = api.client.get(
        "/api/wms/stock-status", params={"product_id": product_id or api.material_id}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["items"], body
    return body["items"][0]


def _balance_id(api, batch_no: str) -> int:
    snapshot = api.client.get(f"/api/inventory/realtime/{api.material_id}").json()
    row = next(item for item in snapshot["balances"] if item["batch_no"] == batch_no)
    return int(row["balance_id"])


def _period(api, batch_no: str) -> int:
    snapshot = api.client.get(f"/api/inventory/realtime/{api.material_id}").json()
    row = next(item for item in snapshot["balances"] if item["batch_no"] == batch_no)
    return int(row["actual_qty"])


def _create_wave(api, lines: list[dict], strategy: str = "fefo") -> dict:
    response = api.client.post(
        "/api/wms/waves",
        json={
            "warehouse_id": api.warehouse_id,
            "lines": lines,
            "strategy": strategy,
            "remark": "PR-19 波次测试",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_stock_status_separates_pending_from_frozen(api):
    """待检冻结与业务冻结分开报，可用量口径仍然只扣一次。"""
    _receive(api, 10, "WMS-STAT-01")
    balance_id = _balance_id(api, "WMS-STAT-01")
    frozen = api.client.post(
        "/api/inventory/frozen",
        json={"balance_id": balance_id, "quantity": 3, "reason": "客诉隔离"},
    )
    assert frozen.status_code == 200, frozen.text

    row = _status(api)
    assert row["on_hand_qty"] == 10
    assert row["frozen_qty"] == 3
    assert row["pending_inspection_qty"] == 0
    assert row["available_qty"] == 7

    # 打开 IQC hold：新入库批次进入「待检库存」，不再混进业务冻结
    assert api.client.put(
        "/api/settings",
        json={"cost_method": "moving_average", "iqc_hold_mode": "hold"},
    ).status_code == 200
    inbound = api.client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "items": [
                {
                    "product_id": api.material_id,
                    "quantity": 4,
                    "unit_price": 10,
                    "batch_no": "WMS-STAT-02",
                }
            ],
        },
    )
    assert inbound.status_code == 200, inbound.text
    confirmed = api.client.post(
        f"/api/inbounds/{inbound.json()['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text

    row = _status(api)
    assert row["on_hand_qty"] == 14
    assert row["pending_inspection_qty"] == 4
    assert row["frozen_qty"] == 3
    assert row["available_qty"] == 7


def test_wave_pick_verify_post_deducts_exact_batches(api):
    """波次按 FEFO 拆批次，复核后才出库，重复出库被拒绝。"""
    _receive(api, 5, "WMS-WAVE-01")
    _receive(api, 5, "WMS-WAVE-02")
    wave = _create_wave(api, [{"product_id": api.material_id, "quantity": 6}])
    assert wave["status"] == "picking"
    assert wave["total_qty"] == 6
    assert len(wave["lines"]) == 2
    assert wave["lines"][0]["quantity"] == 5
    assert wave["lines"][1]["quantity"] == 1

    # 未拣满不能复核，未复核不能出库
    early_verify = api.client.post(f"/api/wms/waves/{wave['id']}/verify")
    assert early_verify.status_code == 400
    early_post = api.client.post(f"/api/wms/waves/{wave['id']}/post")
    assert early_post.status_code == 400

    # 扫码超量被拒绝，错商品被拒绝
    over = api.client.post(
        f"/api/wms/waves/{wave['id']}/pick",
        json={"code": "RM-2001", "quantity": 99, "batch_no": "WMS-WAVE-01"},
    )
    assert over.status_code == 400
    other = api.client.post(
        f"/api/wms/waves/{wave['id']}/pick", json={"code": "SKU-1001", "quantity": 1}
    )
    assert other.status_code == 400

    picked = api.client.post(
        f"/api/wms/waves/{wave['id']}/pick",
        json={"code": "RM-2001", "quantity": 5, "batch_no": "WMS-WAVE-01"},
    )
    assert picked.status_code == 200, picked.text
    assert picked.json()["status"] == "picking"
    picked = api.client.post(
        f"/api/wms/waves/{wave['id']}/pick",
        json={"code": "RM-2001", "quantity": 1, "batch_no": "WMS-WAVE-02"},
    )
    assert picked.status_code == 200, picked.text
    assert picked.json()["status"] == "picked"

    verified = api.client.post(f"/api/wms/waves/{wave['id']}/verify")
    assert verified.status_code == 200, verified.text
    assert verified.json()["status"] == "verified"
    assert verified.json()["verified_by"] == "admin"

    posted = api.client.post(f"/api/wms/waves/{wave['id']}/post")
    assert posted.status_code == 200, posted.text
    assert posted.json()["status"] == "posted"
    assert _period(api, "WMS-WAVE-01") == 0
    assert _period(api, "WMS-WAVE-02") == 4

    again = api.client.post(f"/api/wms/waves/{wave['id']}/post")
    assert again.status_code == 400
    cancelled = api.client.post(
        f"/api/wms/waves/{wave['id']}/cancel", json={"reason": "重复提交测试"}
    )
    assert cancelled.status_code == 400

    logs = api.client.get(
        "/api/inventory/logs", params={"product_id": api.material_id, "page_size": 50}
    ).json()
    wave_logs = [row for row in logs["items"] if row["biz_type"] == "波次拣货出库"]
    assert wave_logs, logs
    assert sum(int(row["change_qty"]) for row in wave_logs) == -6


def test_wave_manual_batch_requires_existing_batch(api):
    """手工指定批次出库（不经出库单）必须命中真实批次。"""
    _receive(api, 3, "WMS-MANUAL-01")
    missing = api.client.post(
        "/api/wms/waves",
        json={
            "warehouse_id": api.warehouse_id,
            "lines": [{"product_id": api.material_id, "quantity": 1, "batch_no": "NOT-EXIST"}],
        },
    )
    assert missing.status_code == 404

    wave = _create_wave(
        api, [{"product_id": api.material_id, "quantity": 2, "batch_no": "WMS-MANUAL-01"}]
    )
    assert wave["strategy"] == "fefo"
    assert wave["lines"][0]["batch_no"] == "WMS-MANUAL-01"
    picked = api.client.post(
        f"/api/wms/waves/{wave['id']}/pick",
        json={"code": "RM-2001", "quantity": 2, "batch_no": "WMS-MANUAL-01"},
    )
    assert picked.status_code == 200, picked.text
    assert api.client.post(f"/api/wms/waves/{wave['id']}/verify").status_code == 200
    posted = api.client.post(f"/api/wms/waves/{wave['id']}/post")
    assert posted.status_code == 200, posted.text
    assert _period(api, "WMS-MANUAL-01") == 1


def test_issue_by_batch_only_touches_requested_batch(api):
    """指定批次出库只扣指定批次，其他批次不受影响。"""
    _receive(api, 3, "WMS-ISSUE-A")
    _receive(api, 3, "WMS-ISSUE-B")

    no_batch = api.client.post(
        "/api/wms/issue",
        json={
            "product_id": api.material_id,
            "warehouse_id": api.warehouse_id,
            "quantity": 1,
            "batch_no": "",
            "reason": "测试",
        },
    )
    assert no_batch.status_code == 400
    no_reason = api.client.post(
        "/api/wms/issue",
        json={
            "product_id": api.material_id,
            "warehouse_id": api.warehouse_id,
            "quantity": 1,
            "batch_no": "WMS-ISSUE-A",
            "reason": "",
        },
    )
    assert no_reason.status_code == 400

    issued = api.client.post(
        "/api/wms/issue",
        json={
            "product_id": api.material_id,
            "warehouse_id": api.warehouse_id,
            "quantity": 2,
            "batch_no": "WMS-ISSUE-A",
            "reason": "客户指定批次发货",
        },
    )
    assert issued.status_code == 200, issued.text
    assert issued.json()["change_qty"] == -2
    assert _period(api, "WMS-ISSUE-A") == 1
    assert _period(api, "WMS-ISSUE-B") == 3

    over = api.client.post(
        "/api/wms/issue",
        json={
            "product_id": api.material_id,
            "warehouse_id": api.warehouse_id,
            "quantity": 5,
            "batch_no": "WMS-ISSUE-A",
            "reason": "超量测试",
        },
    )
    assert over.status_code == 400
