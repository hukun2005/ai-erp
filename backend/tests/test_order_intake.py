"""客户订单智能收件箱与销售确认测试。

覆盖：多格式上传、类型判定、字段溯源、客户/商品匹配、重复检测、确认幂等、
修改版本、重新识别、询价单/修改通知不建单、文件安全校验与权限。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select

from app.models import (
    AutonomousTask,
    CustomerProductMapping,
    OrderIntake,
    OrderIntakeFile,
    SalesOrder,
    User,
)

# 订单日期 / 交货日期使用相对当前日期的未来日期：历史固定日期过期后会触发
# 「交期已过期」高风险审批分支，导致本文件断言普通确认路径的用例随日历失效。
_TODAY = datetime.now()
_ORDER_DATE = _TODAY.strftime("%Y-%m-%d")
_DELIVERY_DATE = (_TODAY + timedelta(days=7)).strftime("%Y-%m-%d")

CSV_ORDER = (
    "客户名称:杭州远航机电有限公司\n"
    "客户订单号:PO-2026-001\n"
    f"订单日期:{_ORDER_DATE}\n"
    f"交货日期:{_DELIVERY_DATE}\n"
    "商品名称,数量,单价,金额,单位\n"
    "冲击钻,3,150,450,台\n"
)


def _upload(api, content: bytes, filename: str = "customer_order.csv", **form):
    data = {"customer_hint": "", "source_channel": "upload", "remark": "", "process_now": "true"}
    data.update({key: str(value) for key, value in form.items()})
    return api.client.post(
        "/api/order-intake/upload",
        files=[("files", (filename, content, "application/octet-stream"))],
        data=data,
    )


def _intake_id(response) -> int:
    body = response.json()
    assert body["files"], body
    intake_id = body["files"][0]["file"]["intake_id"]
    assert intake_id, body
    return intake_id


def test_upload_csv_creates_pending_intake_with_provenance(api):
    response = _upload(api, CSV_ORDER.encode("utf-8"))
    assert response.status_code == 200, response.text
    body = response.json()
    file_info = body["files"][0]["file"]
    assert file_info["file_type"] == "csv"
    assert file_info["status"] == "PARSED"
    assert file_info["doc_kind"] == "purchase_order"

    intake_id = file_info["intake_id"]
    detail = api.client.get("/api/order-intake/intakes/%d" % intake_id).json()
    assert detail["status"] == "WAITING_CONFIRMATION"
    assert detail["customer_id"] == detail["customer_match"]["entity_id"]
    assert detail["customer_order_no"] == "PO-2026-001"
    assert detail["items"], detail
    item = detail["items"][0]
    assert item["product_id"]
    assert item["quantity"] == 3
    assert item["fields"]["quantity"]["source"]
    assert item["fields"]["quantity"]["raw"] == "3"
    assert detail["version"] == 1

    # 识别走持久化任务，可追溯
    db = api.session()
    try:
        task = db.scalar(
            select(AutonomousTask).where(AutonomousTask.task_type == "order.intake.extract")
        )
        assert task is not None
        assert task.status == "COMPLETED"
        assert db.scalar(select(func.count()).select_from(OrderIntakeFile)) == 1
    finally:
        db.close()


def test_confirm_creates_confirmed_order_and_is_idempotent(api):
    intake_id = _intake_id(_upload(api, CSV_ORDER.encode("utf-8")))

    missing_flag = api.client.post("/api/order-intake/intakes/%d/confirm" % intake_id)
    assert missing_flag.status_code == 400

    response = api.client.post(
        "/api/order-intake/intakes/%d/confirm" % intake_id, params={"confirm": "true"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    order = body["sales_order"]
    assert order["status"] == "confirmed"
    assert order["customer_order_no"] == "PO-2026-001"
    assert order["source_intake_id"] == intake_id
    assert order["total_amount"] == 450.0

    again = api.client.post(
        "/api/order-intake/intakes/%d/confirm" % intake_id, params={"confirm": "true"}
    )
    assert again.status_code == 200
    assert again.json()["already_confirmed"] is True

    db = api.session()
    try:
        assert db.scalar(select(func.count()).select_from(SalesOrder)) == 1
        intake = db.get(OrderIntake, intake_id)
        assert intake.status == "CONFIRMED"
        followup = db.scalar(
            select(AutonomousTask).where(AutonomousTask.task_type == "sales.order.followup")
        )
        assert followup is not None
        assert followup.status in ("QUEUED", "COMPLETED", "BLOCKED")
    finally:
        db.close()


def test_inquiry_file_never_creates_order(api):
    content = (
        "客户名称:杭州远航机电有限公司\n"
        "询价单\n"
        "商品名称,数量,单价\n"
        "冲击钻,3,150\n"
    )
    response = _upload(api, content.encode("utf-8"), filename="询价单-2026.csv")
    assert response.status_code == 200, response.text
    intake_id = _intake_id(response)
    detail = api.client.get("/api/order-intake/intakes/%d" % intake_id).json()
    assert detail["doc_kind"] == "inquiry"
    assert detail["status"] == "BLOCKED"

    confirm = api.client.post(
        "/api/order-intake/intakes/%d/confirm" % intake_id, params={"confirm": "true"}
    )
    assert confirm.status_code == 400
    db = api.session()
    try:
        assert db.scalar(select(func.count()).select_from(SalesOrder)) == 0
    finally:
        db.close()


def test_macro_and_fake_image_are_rejected(api):
    macro = _upload(api, b"PK\x03\x04fake", filename="order.xlsm")
    assert macro.status_code == 400
    assert "宏" in macro.json()["detail"]

    fake = _upload(api, b"not-a-real-png", filename="order.png")
    assert fake.status_code == 400
    assert "内容不一致" in fake.json()["detail"]

    big = _upload(api, b"%PDF" + b"0" * (21 * 1024 * 1024), filename="big.pdf")
    assert big.status_code == 400
    assert "20MB" in big.json()["detail"]


def test_duplicate_file_is_flagged(api):
    first = _upload(api, CSV_ORDER.encode("utf-8"))
    assert first.status_code == 200
    second = _upload(api, CSV_ORDER.encode("utf-8"))
    assert second.status_code == 200
    body = second.json()["files"][0]
    assert body["duplicated"] is True
    detail = api.client.get("/api/order-intake/intakes/%d" % body["file"]["intake_id"]).json()
    codes = {issue["code"] for issue in detail["issues"]}
    assert "duplicate_file" in codes or "duplicate_pending" in codes


def test_manual_update_bumps_version_and_keeps_history(api):
    intake_id = _intake_id(_upload(api, CSV_ORDER.encode("utf-8")))
    response = api.client.put(
        "/api/order-intake/intakes/%d" % intake_id,
        json={
            "header": {"customer_order_no": "PO-2026-001-A"},
            "items": [{"item_index": 0, "fields": {"quantity": "4"}}],
            "change_reason": "客户电话确认数量",
        },
    )
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["version"] == 2
    assert detail["customer_order_no"] == "PO-2026-001-A"
    assert detail["items"][0]["quantity"] == 4
    assert detail["items"][0]["fields"]["quantity"]["edited"] is True

    versions = api.client.get("/api/order-intake/intakes/%d/versions" % intake_id).json()["items"]
    assert len(versions) >= 3  # 识别快照 + 修改前快照 + 修改后快照


def test_reprocess_creates_new_intake_version_without_order(api):
    intake_id = _intake_id(_upload(api, CSV_ORDER.encode("utf-8")))
    detail = api.client.get("/api/order-intake/intakes/%d" % intake_id).json()
    file_id = detail["file"]["id"]

    response = api.client.post("/api/order-intake/files/%d/reprocess" % file_id)
    assert response.status_code == 200, response.text
    new_id = response.json()["file"]["intake_id"]
    assert new_id != intake_id

    new_detail = api.client.get("/api/order-intake/intakes/%d" % new_id).json()
    assert new_detail["version"] == 2
    assert new_detail["previous_id"] == intake_id
    db = api.session()
    try:
        assert db.scalar(select(func.count()).select_from(SalesOrder)) == 0
    finally:
        db.close()


def test_order_change_links_previous_and_blocks_duplicate_order(api):
    first_id = _intake_id(_upload(api, CSV_ORDER.encode("utf-8")))
    api.client.post("/api/order-intake/intakes/%d/confirm" % first_id, params={"confirm": "true"})

    changed = CSV_ORDER.replace("冲击钻,3,150,450,台", "冲击钻,5,150,750,台")
    response = _upload(
        api,
        ("订单修改通知\n" + changed).encode("utf-8"),
        filename="订单修改通知-PO-2026-001.csv",
    )
    assert response.status_code == 200, response.text
    second_id = _intake_id(response)
    detail = api.client.get("/api/order-intake/intakes/%d" % second_id).json()
    assert detail["doc_kind"] == "order_change"
    assert detail["previous_id"] == first_id
    assert detail["version"] == 2

    confirm = api.client.post(
        "/api/order-intake/intakes/%d/confirm" % second_id, params={"confirm": "true"}
    )
    assert confirm.status_code == 400
    db = api.session()
    try:
        assert db.scalar(select(func.count()).select_from(SalesOrder)) == 1
    finally:
        db.close()


def test_unmatched_customer_blocks_confirm_until_selected(api):
    content = CSV_ORDER.replace("杭州远航机电有限公司", "完全陌生的客户XYZ")
    intake_id = _intake_id(_upload(api, content.encode("utf-8")))
    detail = api.client.get("/api/order-intake/intakes/%d" % intake_id).json()
    assert detail["customer_id"] is None
    assert detail["status"] == "WAITING_CONFIRMATION"

    blocked = api.client.post(
        "/api/order-intake/intakes/%d/confirm" % intake_id, params={"confirm": "true"}
    )
    assert blocked.status_code == 400

    fixed = api.client.put(
        "/api/order-intake/intakes/%d" % intake_id,
        json={"customer_id": api.customer_id, "change_reason": "人工选择客户"},
    )
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["customer_id"] == api.customer_id

    confirmed = api.client.post(
        "/api/order-intake/intakes/%d/confirm" % intake_id, params={"confirm": "true"}
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["sales_order"]["status"] == "confirmed"


def test_sales_role_can_upload_and_confirm(api):
    headers = {"Authorization": "Bearer %s" % api.sales_token}
    response = api.client.post(
        "/api/order-intake/upload",
        files=[("files", ("customer_order.csv", CSV_ORDER.encode("utf-8"), "text/csv"))],
        data={"process_now": "true"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    intake_id = response.json()["files"][0]["file"]["intake_id"]
    confirmed = api.client.post(
        "/api/order-intake/intakes/%d/confirm" % intake_id,
        params={"confirm": "true"},
        headers=headers,
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["sales_order"]["status"] == "confirmed"


def test_staff_role_cannot_upload(api):
    db = api.session()
    try:
        staff = User(username="staff1", hashed_password="x", full_name="普通员工", role="staff", is_active=True)
        db.add(staff)
        db.commit()
        from app.security import create_access_token

        token = create_access_token(staff.id, staff.username)
    finally:
        db.close()
    response = api.client.post(
        "/api/order-intake/upload",
        files=[("files", ("a.csv", CSV_ORDER.encode("utf-8"), "text/csv"))],
        data={"process_now": "true"},
        headers={"Authorization": "Bearer %s" % token},
    )
    assert response.status_code == 403
