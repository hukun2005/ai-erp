"""业务标签批量操作测试：add / remove / replace、系统标签保护与租户隔离。"""
from __future__ import annotations

from app.models import BusinessTagAssignment, BusinessTagDefinition


def _create_tag(client, name="重点客户", module_key="sales_order") -> dict:
    response = client.post(
        "/api/business-tags",
        json={"module_key": module_key, "name": name, "shared": True},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _assignments(db, module_key="sales_order", tag_key=""):
    query = db.query(BusinessTagAssignment).filter_by(module_key=module_key)
    if tag_key:
        query = query.filter_by(tag_key=tag_key)
    return query.all()


def test_batch_add_remove_and_replace(api):
    tag = _create_tag(api.client)
    tag_key = tag["tag_key"]
    other = _create_tag(api.client, name="急单")

    added = api.client.post(
        "/api/business-tags/batch",
        json={
            "action": "add",
            "module_key": "sales_order",
            "biz_ids": [1, 2, 3],
            "tag_keys": [tag_key],
        },
    )
    assert added.status_code == 200, added.text
    assert added.json()["assigned"] == 3

    db = api.session()
    try:
        assert len(_assignments(db, tag_key=tag_key)) == 3
    finally:
        db.close()

    # 重复 add 不产生重复分配
    again = api.client.post(
        "/api/business-tags/batch",
        json={
            "action": "add",
            "module_key": "sales_order",
            "biz_ids": [1, 2],
            "tag_keys": [tag_key],
        },
    )
    assert again.json()["assigned"] == 0

    removed = api.client.post(
        "/api/business-tags/batch",
        json={
            "action": "remove",
            "module_key": "sales_order",
            "biz_ids": [2],
            "tag_keys": [tag_key],
        },
    )
    assert removed.json()["removed"] == 1

    # replace：清空这些单据的全部企业标签后写入新标签
    replaced = api.client.post(
        "/api/business-tags/batch",
        json={
            "action": "replace",
            "module_key": "sales_order",
            "biz_ids": [1],
            "tag_keys": [other["tag_key"]],
        },
    )
    assert replaced.status_code == 200, replaced.text
    db = api.session()
    try:
        remain = _assignments(db)
        assert all(row.biz_id != 1 or row.tag_key == other["tag_key"] for row in remain)
        assert any(row.biz_id == 1 and row.tag_key == other["tag_key"] for row in remain)
        assert not any(row.biz_id == 1 and row.tag_key == tag_key for row in remain)
    finally:
        db.close()


def test_batch_rejects_system_tags(api):
    response = api.client.post(
        "/api/business-tags/batch",
        json={
            "action": "add",
            "module_key": "sales_order",
            "biz_ids": [1],
            "tag_keys": ["draft"],
        },
    )
    assert response.status_code == 403
    assert "系统标准标签" in response.json()["detail"]


def test_batch_validates_inputs(api):
    missing_ids = api.client.post(
        "/api/business-tags/batch",
        json={"action": "add", "module_key": "sales_order", "biz_ids": [], "tag_keys": ["x"]},
    )
    assert missing_ids.status_code == 400

    bad_action = api.client.post(
        "/api/business-tags/batch",
        json={"action": "merge", "module_key": "sales_order", "biz_ids": [1], "tag_keys": ["x"]},
    )
    assert bad_action.status_code == 400


def test_batch_cannot_use_other_tenant_tag(api):
    db = api.session()
    try:
        db.add(
            BusinessTagDefinition(
                tenant_id="tenant-b",
                module_key="sales_order",
                tag_key="custom_b_only",
                name="租户B标签",
                kind="custom",
                rule_json={"kind": "custom"},
                shared=True,
                enabled=True,
                created_by="tag-other",
            )
        )
        db.commit()
    finally:
        db.close()

    # 默认租户看不到也引用不到租户 B 的标签
    response = api.client.post(
        "/api/business-tags/batch",
        json={
            "action": "add",
            "module_key": "sales_order",
            "biz_ids": [1],
            "tag_keys": ["custom_b_only"],
        },
    )
    assert response.status_code == 404

    db = api.session()
    try:
        assert not _assignments(db, tag_key="custom_b_only")
    finally:
        db.close()
