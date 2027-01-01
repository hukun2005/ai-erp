"""真实企业模拟专项：通过正式业务 API 创建可识别的关联测试数据。

不直接写数据库；所有数据名称/SKU/备注均带 SIM- 前缀，便于清理。
默认连接本地模拟环境 http://127.0.0.1:8000，可通过 SIM_API_BASE 覆盖。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

BASE = os.getenv("SIM_API_BASE", "http://127.0.0.1:8000").rstrip("/")
OUT = Path(__file__).resolve().parents[2] / "docs" / "qa" / "USER_SIMULATION" / "sim_data.json"
PREFIX = "SIM-"


def check(response: httpx.Response, allow=(200, 201)):
    if response.status_code not in allow:
        raise RuntimeError(f"{response.request.method} {response.request.url} -> {response.status_code}: {response.text[:500]}")
    return response.json() if response.content else None


class Api:
    def __init__(self, token: str = ""):
        self.client = httpx.Client(base_url=BASE, timeout=60.0)
        self.token = token

    def headers(self):
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def request(self, method, path, **kwargs):
        kwargs.setdefault("headers", {})
        kwargs["headers"].update(self.headers())
        return self.client.request(method, path, **kwargs)

    def get(self, path, **kwargs):
        return check(self.request("GET", path, **kwargs))

    def post(self, path, **kwargs):
        return check(self.request("POST", path, **kwargs))

    def put(self, path, **kwargs):
        return check(self.request("PUT", path, **kwargs))


def login(username: str, password: str) -> Api:
    client = Api()
    data = client.post("/api/auth/login", json={"username": username, "password": password})
    client.token = data["access_token"]
    return client


def find_or_create(api: Api, list_path: str, keyword: str, match, create_path: str, payload: dict):
    rows = api.get(list_path, params={"keyword": keyword, "page": 1, "page_size": 100})
    items = rows.get("items", rows if isinstance(rows, list) else [])
    for item in items:
        if match(item):
            return item
    return api.post(create_path, json=payload)


def ensure_user(admin: Api, username: str, full_name: str, role: str, password: str = "123456"):
    users = admin.get("/api/users", params={"keyword": username, "page": 1, "page_size": 100})
    for row in users.get("items", []):
        if row["username"] == username:
            return row
    return admin.post(
        "/api/users",
        json={"username": username, "password": password, "full_name": full_name, "role": role},
    )


def main():
    admin = login("admin", "admin123")
    result = {"users": {}, "partners": {}, "products": {}, "bom": {}, "warehouse": {}}

    for username, full_name, role in [
        ("boss01", "SIM-企业负责人", "owner"),
        ("prod01", "SIM-生产计划员", "production_manager"),
        ("plan01", "SIM-车间主任", "production_staff"),
    ]:
        result["users"][username] = ensure_user(admin, username, full_name, role)

    # 模拟管理员按最小必要原则为仓库操作员授予采购收货相关权限：
    # 默认仓库模板保持最小可见范围，采购收货按需授权后才能进入采购中心执行入库。
    roles = admin.get("/api/access/roles")["items"]
    warehouse_role = next((r for r in roles if r["role_key"] == "warehouse"), None)
    if warehouse_role:
        required = {"supplier:view", "purchase:view", "purchase:receive"}
        merged = sorted(set(warehouse_role.get("permissions", [])) | required)
        if merged != sorted(warehouse_role.get("permissions", [])):
            result["warehouse_role_updated"] = admin.put(
                "/api/access/roles/warehouse",
                json={"permissions": merged},
            )

    # 往来单位
    customer = find_or_create(
        admin,
        "/api/customers",
        PREFIX + "华东精密",
        lambda item: item.get("name") == PREFIX + "华东精密制造有限公司",
        "/api/customers",
        {
            "name": PREFIX + "华东精密制造有限公司",
            "contact": "陈经理",
            "phone": "13900001111",
            "address": "江苏省苏州市工业园区 SIM 路 88 号",
            "level": "A",
            "credit_limit": 500000,
            "remark": "真实企业模拟专项测试客户，可清理",
        },
    )
    supplier = find_or_create(
        admin,
        "/api/suppliers",
        PREFIX + "恒力金属",
        lambda item: item.get("name") == PREFIX + "恒力金属材料有限公司",
        "/api/suppliers",
        {
            "name": PREFIX + "恒力金属材料有限公司",
            "contact": "周经理",
            "phone": "13900002222",
            "address": "浙江省宁波市 SIM 工业园 6 号",
            "supply_category": "金属材料/标准件",
            "remark": "真实企业模拟专项测试供应商，可清理",
        },
    )
    supplier2 = find_or_create(
        admin,
        "/api/suppliers",
        PREFIX + "瑞达橡塑",
        lambda item: item.get("name") == PREFIX + "瑞达橡塑制品有限公司",
        "/api/suppliers",
        {
            "name": PREFIX + "瑞达橡塑制品有限公司",
            "contact": "吴经理",
            "phone": "13900003333",
            "address": "上海市松江区 SIM 产业园 12 号",
            "supply_category": "橡塑件",
            "remark": "真实企业模拟专项测试供应商，可清理",
        },
    )
    result["partners"] = {"customer": customer, "supplier": supplier, "supplier2": supplier2}

    warehouses = admin.get("/api/warehouses/options")
    main_wh = next((w for w in warehouses if w.get("is_default")), warehouses[0])
    result["warehouse"] = main_wh

    product_specs = [
        {
            "sku": "SIM-RM-01",
            "name": "SIM-冷轧钢板",
            "product_type": "raw_material",
            "category": "SIM-原材料",
            "unit": "张",
            "spec": "1.5mm Q235",
            "cost_price": 42.0,
            "sale_price": 0.0,
            "safety_stock": 80,
            "lead_time_days": 5,
            "default_supplier_id": supplier["id"],
        },
        {
            "sku": "SIM-RM-02",
            "name": "SIM-丁腈橡胶",
            "product_type": "raw_material",
            "category": "SIM-原材料",
            "unit": "千克",
            "spec": "NBR 70A",
            "cost_price": 26.0,
            "sale_price": 0.0,
            "safety_stock": 50,
            "lead_time_days": 4,
            "default_supplier_id": supplier2["id"],
        },
        {
            "sku": "SIM-RM-03",
            "name": "SIM-标准紧固件",
            "product_type": "raw_material",
            "category": "SIM-原材料",
            "unit": "套",
            "spec": "M8 不锈钢",
            "cost_price": 8.0,
            "sale_price": 0.0,
            "safety_stock": 150,
            "lead_time_days": 3,
            "default_supplier_id": supplier["id"],
        },
        {
            "sku": "SIM-SEMI-01",
            "name": "SIM-驱动组件",
            "product_type": "finished_good",
            "category": "SIM-半成品",
            "unit": "套",
            "spec": "半成品组件",
            "cost_price": 120.0,
            "sale_price": 220.0,
            "safety_stock": 10,
            "lead_time_days": 2,
        },
        {
            "sku": "SIM-FG-01",
            "name": "SIM-智能装配机",
            "product_type": "finished_good",
            "category": "SIM-成品",
            "unit": "台",
            "spec": "SIM-FG-01 标准版",
            "cost_price": 500.0,
            "sale_price": 980.0,
            "safety_stock": 5,
            "lead_time_days": 3,
        },
    ]
    products = {}
    for spec in product_specs:
        item = find_or_create(
            admin,
            "/api/products",
            spec["sku"],
            lambda row, sku=spec["sku"]: row.get("sku") == sku,
            "/api/products",
            {**spec, "is_active": True},
        )
        products[spec["sku"]] = item
    result["products"] = products

    # 期初库存（通过库存调整接口，reason 标记 SIM 期初）
    opening = {
        "SIM-RM-01": 60,
        "SIM-RM-02": 40,
        "SIM-RM-03": 100,
        "SIM-FG-01": 2,
    }
    stock = admin.get("/api/inventory/stock", params={"warehouse_id": main_wh["id"], "page": 1, "page_size": 200})
    stock_rows = stock.get("items", [])
    for sku, qty in opening.items():
        product = products[sku]
        current = sum(
            float(row.get("quantity", 0))
            for row in stock_rows
            if row.get("product_id") == product["id"] and row.get("warehouse_id") == main_wh["id"]
        )
        if current == 0:
            admin.post(
                "/api/inventory/adjust",
                json={
                    "product_id": product["id"],
                    "change_type": "in",
                    "quantity": qty,
                    "warehouse_id": main_wh["id"],
                    "reason": "SIM-期初库存导入",
                },
            )
    result["opening_stock"] = opening

    # 多级 BOM：成品 -> 半成品 -> 原材料
    def ensure_bom(parent_sku: str, items: list[dict], name: str):
        existing = admin.get("/api/boms", params={"keyword": parent_sku, "page": 1, "page_size": 100})
        for row in existing.get("items", []):
            if row.get("product_id") == products[parent_sku]["id"] and row.get("audit_status") == "approved":
                return row
        bom = admin.post(
            "/api/boms",
            json={
                "product_id": products[parent_sku]["id"],
                "name": name,
                "version": "V1.0",
                "base_qty": 1,
                "status": "active",
                "items": items,
            },
        )
        admin.post(f"/api/boms/{bom['id']}/audit", json={"action": "submit", "comment": "SIM 提交审核"})
        admin.post(f"/api/boms/{bom['id']}/audit", json={"action": "approve", "comment": "SIM 审核通过"})
        return admin.get(f"/api/boms/{bom['id']}")

    semi_bom = ensure_bom(
        "SIM-SEMI-01",
        [
            {"product_id": products["SIM-RM-01"]["id"], "quantity": 2, "loss_rate": 0.02},
            {"product_id": products["SIM-RM-02"]["id"], "quantity": 1, "loss_rate": 0.02},
            {"product_id": products["SIM-RM-03"]["id"], "quantity": 4, "loss_rate": 0},
        ],
        "SIM-驱动组件 BOM（两级）",
    )
    fg_bom = ensure_bom(
        "SIM-FG-01",
        [
            {"product_id": products["SIM-SEMI-01"]["id"], "quantity": 2, "loss_rate": 0},
            {"product_id": products["SIM-RM-03"]["id"], "quantity": 6, "loss_rate": 0},
        ],
        "SIM-智能装配机 BOM（三级展开）",
    )
    result["bom"] = {"semi": semi_bom, "fg": fg_bom}

    tree = admin.get(f"/api/boms/{fg_bom['id']}/tree", params={"quantity": 10})
    result["bom_tree_sample"] = tree
    result["onboarding"] = admin.get("/api/onboarding/status")
    result["summary"] = {
        "users": admin.get("/api/users", params={"page": 1, "page_size": 100}).get("total"),
        "customers": admin.get("/api/customers", params={"page": 1, "page_size": 1}).get("total"),
        "suppliers": admin.get("/api/suppliers", params={"page": 1, "page_size": 1}).get("total"),
        "products": admin.get("/api/products", params={"page": 1, "page_size": 1}).get("total"),
        "boms": admin.get("/api/boms", params={"page": 1, "page_size": 1}).get("total"),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "output": str(OUT), "summary": result["summary"]}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
