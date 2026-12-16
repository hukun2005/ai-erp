"""PR-17 企业初始化中心：22 步状态、真实数据检测与启用门禁。"""
from __future__ import annotations


def _status(api, token=None):
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    resp = api.client.get("/api/setup/status", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _mark(api, key, status, token=None, note=""):
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return api.client.post(
        f"/api/setup/steps/{key}", json={"status": status, "note": note}, headers=headers
    )


def test_status_has_22_steps_and_detects_real_data(api):
    """向导覆盖任务书 22 步；仓库/商品/客户/供应商来自真实数据自动判定。"""
    body = _status(api)
    assert body["total"] == 22
    assert len(body["steps"]) == 22
    steps = {step["key"]: step for step in body["steps"]}
    assert steps["warehouses"]["auto_detected"] is True
    assert steps["products"]["auto_detected"] is True
    assert steps["customers"]["auto_detected"] is True
    assert steps["suppliers"]["auto_detected"] is True
    # 期初余额尚未导入，不能被自动判定为完成
    assert steps["opening_receivable"]["status"] == "pending"
    assert steps["currency"]["manual"] is True


def test_manual_progress_and_reset(api):
    before = _status(api)
    resp = _mark(api, "currency", "done", note="统一人民币核算")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    steps = {step["key"]: step for step in body["steps"]}
    assert steps["currency"]["status"] == "done"
    assert steps["currency"]["note"] == "统一人民币核算"
    assert body["completion_percent"] >= before["completion_percent"]

    reset = _mark(api, "currency", "pending")
    assert reset.status_code == 200
    steps = {step["key"]: step for step in reset.json()["steps"]}
    assert steps["currency"]["status"] == "pending"


def test_activation_blocked_until_opening_confirmed(api):
    blocked = _mark(api, "activate", "done")
    assert blocked.status_code == 400, blocked.text
    assert "期初" in blocked.json()["detail"]

    for key in ("opening_stock", "opening_receivable", "opening_payable"):
        assert _mark(api, key, "done").status_code == 200

    activated = _mark(api, "activate", "done")
    assert activated.status_code == 200, activated.text
    assert activated.json()["activated"] is True
    assert activated.json()["activation_blockers"] == []


def test_activation_required_steps_cannot_be_skipped(api):
    """期初数据与正式启用属于必填步骤，不能被“跳过”绕过启用门禁。"""
    for key in ("opening_stock", "opening_receivable", "opening_payable", "activate"):
        resp = _mark(api, key, "skipped")
        assert resp.status_code == 400, resp.text
        assert "不能跳过" in resp.json()["detail"]

    # 非强制的可选步骤仍允许跳过和恢复
    assert _mark(api, "currency", "skipped").status_code == 200
    assert _mark(api, "currency", "pending").status_code == 200


def test_write_requires_manage_permission(api):
    resp = _mark(api, "currency", "done", token=api.sales_token)
    assert resp.status_code == 403
    # 只读进度对看板角色开放
    assert _status(api, api.sales_token)["total"] == 22


def test_unknown_step_returns_404(api):
    resp = _mark(api, "not-exist", "done")
    assert resp.status_code == 404
