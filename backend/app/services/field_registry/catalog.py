"""全业务字段目录（代码内唯一事实来源）。

这里登记的字段全部能在真实模型/服务里找到来源：主表列、明细列、关联表列、
审批日志或已存在的计算逻辑。任务书示例里 BOM 的「生产线 / 损耗率 / 工艺要求 /
材料总成本」在 BOM 表中并不存在，因此只登记可追溯的等价字段：

- 生产线：来自生产订单 `production_orders.line_id`，不在 BOM 上伪造；
- 物料成本：来自 `products.cost_price`，按 BOM 明细批量读取；
- 材料总成本 / 单位材料成本：由明细数量 × 物料成本计算，标注 source=computed；
- 审批人 / 审批时间：BOM 未接入审批流，因此不登记，界面上不会出现永远为空的假字段。

运行时不得把任意数据库列直接暴露给前端，只有本目录里的字段才可能出现在
列表、详情、打印与导出中。
"""
from __future__ import annotations

from typing import Dict, List

GROUP_LABELS: Dict[str, str] = {
    "basic": "基础信息",
    "product": "产品信息",
    "material": "物料信息",
    "quantity": "数量信息",
    "cost": "成本信息",
    "approval": "审批信息",
    "people": "人员信息",
    "time": "时间信息",
    "warehouse": "仓库信息",
    "finance": "财务信息",
    "other": "其他信息",
}

# 详情页默认分组顺序（模块可在 MODULES 里覆盖）
DEFAULT_DETAIL_GROUPS: List[str] = [
    "basic",
    "product",
    "material",
    "quantity",
    "cost",
    "approval",
    "people",
    "time",
    "warehouse",
    "finance",
    "other",
]

MODULES: List[dict] = [
    {
        "key": "bom",
        "name": "BOM 清单",
        "permission": "bom:view",
        "description": "成品标准用料清单，含明细物料与材料成本",
        "item_scope": True,
        "item_label": "用料明细",
    },
    {
        "key": "product",
        "name": "商品档案",
        "permission": "product:view",
        "description": "商品/物料主数据",
    },
    {
        "key": "sales_order",
        "name": "销售订单",
        "permission": "sales:view",
        "description": "销售订单及明细",
        "item_scope": True,
        "item_label": "商品明细",
    },
    {
        "key": "purchase_order",
        "name": "采购订单",
        "permission": "purchase:view",
        "description": "采购订单及明细",
        "item_scope": True,
        "item_label": "采购明细",
    },
    {
        "key": "inventory",
        "name": "库存",
        "permission": "inventory:view",
        "description": "商品现存量、可用量与库存金额",
    },
    {
        "key": "production_order",
        "name": "生产工单",
        "permission": "production:view",
        "description": "生产订单与工序进度",
    },
    {
        "key": "customer",
        "name": "客户",
        "permission": "customer:view",
        "description": "客户档案与信用额度",
    },
    {
        "key": "supplier",
        "name": "供应商",
        "permission": "supplier:view",
        "description": "供应商档案",
    },
]

MODULE_MAP: Dict[str, dict] = {module["key"]: module for module in MODULES}


def _f(
    module: str,
    key: str,
    label: str,
    field_type: str = "text",
    group: str = "basic",
    source: str = "",
    *,
    scope: str = "header",
    sensitive: bool = False,
    sensitive_group: str = "",
    listable: bool = True,
    detailable: bool = True,
    printable: bool = True,
    exportable: bool = True,
    filterable: bool = False,
    sortable: bool = False,
    aggregatable: bool = False,
    editable: bool = False,
    fmt: str = "text",
    enum_options: List[str] = None,
    width: int = 140,
    align: str = "left",
    description: str = "",
) -> dict:
    """声明一个字段；能力位默认全开，敏感字段必须显式给出来源与分组。"""
    return {
        "module_key": module,
        "field_key": key,
        "label": label,
        "field_type": field_type,
        "group_key": group,
        "group_label": GROUP_LABELS.get(group, "其他信息"),
        "source": source,
        "scope": scope,
        "sensitive": sensitive,
        "sensitive_group": sensitive_group,
        "listable": listable,
        "detailable": detailable,
        "printable": printable,
        "exportable": exportable,
        "filterable": filterable,
        "sortable": sortable,
        "aggregatable": aggregatable,
        "editable": editable,
        "format": fmt,
        "enum_options": list(enum_options or []),
        "default_width": width,
        "align": align,
        "description": description,
    }


STATUS_ENUM = ["draft", "pending", "confirmed", "approved", "completed", "cancelled"]

FIELDS: List[dict] = [
    # ---------------- BOM ----------------
    _f("bom", "bom_no", "BOM 编号", source="boms.bom_no", filterable=True, sortable=True, width=170),
    _f("bom", "name", "BOM 名称", source="boms.name", filterable=True, sortable=True, width=180),
    _f("bom", "version", "版本", source="boms.version", sortable=True, width=90, align="center"),
    _f("bom", "status", "状态", "enum", source="boms.status", enum_options=["active", "inactive"],
       filterable=True, sortable=True, width=90, align="center", fmt="enum"),
    _f("bom", "product_sku", "成品代码", source="products.sku (join)", group="product", filterable=True, sortable=True, width=140),
    _f("bom", "product_name", "成品名称", source="products.name (join)", group="product", filterable=True, sortable=True, width=160),
    _f("bom", "product_type", "成品类型", "enum", source="products.product_type (join)", group="product",
       enum_options=["finished_good", "raw_material"], fmt="enum", width=110),
    _f("bom", "unit", "单位", source="products.unit (join)", group="product", width=80, align="center"),
    _f("bom", "base_qty", "标准产出", "number", source="boms.base_qty", group="quantity", width=110, align="right", fmt="number"),
    _f("bom", "item_count", "用料行数", "number", source="bom_items (count)", group="quantity",
       width=100, align="right", aggregatable=True, fmt="number"),
    _f("bom", "item.product_sku", "物料代码", source="bom_items → products.sku", group="material",
       scope="item", width=140),
    _f("bom", "item.product_name", "物料名称", source="bom_items → products.name", group="material",
       scope="item", width=170),
    _f("bom", "item.unit", "物料单位", source="bom_items → products.unit", group="material",
       scope="item", width=90, align="center"),
    _f("bom", "item.quantity", "物料数量", "number", source="bom_items.quantity", group="quantity",
       scope="item", width=110, align="right", fmt="number", aggregatable=True),
    _f("bom", "item.cost_price", "物料成本", "money", source="bom_items → products.cost_price",
       group="cost", scope="item", sensitive=True, sensitive_group="cost", width=120, align="right",
       fmt="money", description="物料成本来自商品档案成本价，仅成本权限角色可见"),
    _f("bom", "item.amount", "物料成本小计", "money", source="computed: quantity × cost_price",
       group="cost", scope="item", sensitive=True, sensitive_group="cost", width=130, align="right",
       fmt="money", aggregatable=True),
    _f("bom", "item.remark", "物料备注", source="bom_items.remark", group="other", scope="item", width=140),
    _f("bom", "material_cost_total", "材料总成本", "money", source="computed: Σ(数量 × 物料成本)",
       group="cost", sensitive=True, sensitive_group="cost", printable=True, width=130,
       align="right", fmt="money", aggregatable=True,
       description="按 BOM 全部明细计算的材料成本合计，成本权限角色可见"),
    _f("bom", "unit_material_cost", "单位材料成本", "money",
       source="computed: 材料总成本 ÷ 标准产出", group="cost", sensitive=True, sensitive_group="cost",
       width=130, align="right", fmt="money"),
    _f("bom", "remark", "备注", source="boms.remark", group="other", width=180),
    _f("bom", "created_by", "创建人", "user", source="boms.created_by → users.username",
       group="people", width=110),
    _f("bom", "created_at", "创建时间", "datetime", source="boms.created_at", group="time",
       sortable=True, width=160, fmt="datetime"),
    _f("bom", "updated_at", "修改时间", "datetime", source="boms.updated_at", group="time",
       sortable=True, width=160, fmt="datetime"),

    # ---------------- 商品 ----------------
    _f("product", "sku", "商品编码", source="products.sku", filterable=True, sortable=True, width=140),
    _f("product", "barcode", "条码", source="products.barcode", filterable=True, width=130),
    _f("product", "name", "商品名称", source="products.name", filterable=True, sortable=True, width=180),
    _f("product", "category", "分类", source="products.category", group="product", filterable=True, width=120),
    _f("product", "spec", "规格", source="products.spec", group="product", width=140),
    _f("product", "unit", "单位", source="products.unit", group="product", width=80, align="center"),
    _f("product", "product_type", "物料类型", "enum", source="products.product_type", group="product",
       enum_options=["finished_good", "raw_material"], fmt="enum", width=110),
    _f("product", "cost_price", "成本价", "money", source="products.cost_price", group="cost",
       sensitive=True, sensitive_group="cost", width=110, align="right", fmt="money"),
    _f("product", "avg_cost", "移动平均成本", "money", source="products.avg_cost", group="cost",
       sensitive=True, sensitive_group="cost", width=130, align="right", fmt="money"),
    _f("product", "sale_price", "销售价", "money", source="products.sale_price", group="cost",
       sensitive=True, sensitive_group="price", width=110, align="right", fmt="money"),
    _f("product", "stock_qty", "库存数量", "number", source="products.stock_qty", group="quantity",
       width=110, align="right", fmt="number", aggregatable=True),
    _f("product", "safety_stock", "安全库存", "number", source="products.safety_stock", group="quantity",
       width=110, align="right", fmt="number"),
    _f("product", "batch_managed", "批次管理", "boolean", source="products.batch_managed",
       group="warehouse", width=100, align="center", fmt="boolean"),
    _f("product", "is_active", "启用", "boolean", source="products.is_active", width=80,
       align="center", fmt="boolean"),
    _f("product", "created_at", "创建时间", "datetime", source="products.created_at", group="time",
       sortable=True, fmt="datetime", width=160),

    # ---------------- 销售订单 ----------------
    _f("sales_order", "order_no", "订单号", source="sales_orders.order_no", filterable=True, sortable=True, width=170),
    _f("sales_order", "customer_name", "客户", source="sales_orders → customers.name", filterable=True, sortable=True, width=180),
    _f("sales_order", "customer_contact", "联系人", source="customers.contact", group="people", width=110),
    _f("sales_order", "customer_phone", "联系电话", source="customers.phone", group="people", width=130),
    _f("sales_order", "customer_address", "客户地址", source="customers.address", group="other", width=200),
    _f("sales_order", "customer_order_no", "客户订单号", source="sales_orders.customer_order_no", filterable=True, width=150),
    _f("sales_order", "order_date", "下单日期", "date", source="sales_orders.order_date", group="time",
       sortable=True, fmt="date", width=120),
    _f("sales_order", "status", "状态", "enum", source="sales_orders.status", enum_options=STATUS_ENUM,
       filterable=True, sortable=True, fmt="enum", width=100, align="center"),
    _f("sales_order", "total_amount", "订单金额", "money", source="sales_orders.total_amount",
       group="finance", sensitive=True, sensitive_group="finance", width=130, align="right", fmt="money",
       aggregatable=True),
    _f("sales_order", "discount_amount", "优惠金额", "money", source="sales_orders.discount_amount",
       group="finance", sensitive=True, sensitive_group="finance", width=120, align="right", fmt="money"),
    _f("sales_order", "tax_rate", "税率", "percent", source="sales_orders.tax_rate", group="finance",
       sensitive=True, sensitive_group="finance", width=90, align="right", fmt="percent"),
    _f("sales_order", "approval_required", "需审批", "boolean", source="sales_orders.approval_required",
       group="approval", width=90, align="center", fmt="boolean"),
    _f("sales_order", "approval_approved", "审批通过", "boolean", source="sales_orders.approval_approved",
       group="approval", width=100, align="center", fmt="boolean"),
    _f("sales_order", "approver", "审批人", "user", source="approval_logs.operator (action=approve)",
       group="approval", width=110, description="取自真实审批日志，未审批时显示为空"),
    _f("sales_order", "approved_at", "审批时间", "datetime",
       source="approval_logs.created_at (action=approve)", group="approval", fmt="datetime", width=160),
    _f("sales_order", "created_by", "创建人", "user", source="sales_orders.created_by",
       group="people", width=110),
    _f("sales_order", "created_at", "创建时间", "datetime", source="sales_orders.created_at",
       group="time", sortable=True, fmt="datetime", width=160),
    _f("sales_order", "remark", "备注", source="sales_orders.remark", group="other", width=180),
    _f("sales_order", "item.product_sku", "商品编码", source="sales_order_items → products.sku",
       group="product", scope="item", width=140),
    _f("sales_order", "item.product_name", "商品名称", source="sales_order_items → products.name",
       group="product", scope="item", width=170),
    _f("sales_order", "item.quantity", "数量", "number", source="sales_order_items.quantity",
       group="quantity", scope="item", width=100, align="right", fmt="number", aggregatable=True),
    _f("sales_order", "item.unit", "单位", source="products.unit", group="product", scope="item",
       width=80, align="center"),
    _f("sales_order", "item.unit_price", "单价", "money", source="sales_order_items.unit_price",
       group="finance", scope="item", sensitive=True, sensitive_group="finance",
       width=110, align="right", fmt="money"),
    _f("sales_order", "item.amount", "金额", "money", source="sales_order_items.amount",
       group="finance", scope="item", sensitive=True, sensitive_group="finance",
       width=120, align="right", fmt="money", aggregatable=True),

    # ---------------- 采购订单 ----------------
    _f("purchase_order", "order_no", "订单号", source="purchase_orders.order_no", filterable=True, sortable=True, width=170),
    _f("purchase_order", "supplier_name", "供应商", source="purchase_orders → suppliers.name", filterable=True, width=180),
    _f("purchase_order", "supplier_contact", "联系人", source="suppliers.contact", group="people", width=110),
    _f("purchase_order", "supplier_phone", "联系电话", source="suppliers.phone", group="people", width=130),
    _f("purchase_order", "order_date", "下单日期", "date", source="purchase_orders.order_date",
       group="time", sortable=True, fmt="date", width=120),
    _f("purchase_order", "status", "状态", "enum", source="purchase_orders.status",
       enum_options=STATUS_ENUM, filterable=True, sortable=True, fmt="enum", width=100, align="center"),
    _f("purchase_order", "total_amount", "采购金额", "money", source="purchase_orders.total_amount",
       group="finance", sensitive=True, sensitive_group="finance", width=130, align="right",
       fmt="money", aggregatable=True),
    _f("purchase_order", "tax_rate", "税率", "percent", source="purchase_orders.tax_rate",
       group="finance", sensitive=True, sensitive_group="finance", width=90, align="right", fmt="percent"),
    _f("purchase_order", "approval_required", "需审批", "boolean",
       source="purchase_orders.approval_required", group="approval", width=90, align="center", fmt="boolean"),
    _f("purchase_order", "approval_approved", "审批通过", "boolean",
       source="purchase_orders.approval_approved", group="approval", width=100, align="center", fmt="boolean"),
    _f("purchase_order", "approver", "审批人", "user", source="approval_logs.operator (action=approve)",
       group="approval", width=110),
    _f("purchase_order", "approved_at", "审批时间", "datetime",
       source="approval_logs.created_at (action=approve)", group="approval", fmt="datetime", width=160),
    _f("purchase_order", "created_by", "创建人", "user", source="purchase_orders.created_by",
       group="people", width=110),
    _f("purchase_order", "created_at", "创建时间", "datetime", source="purchase_orders.created_at",
       group="time", sortable=True, fmt="datetime", width=160),
    _f("purchase_order", "remark", "备注", source="purchase_orders.remark", group="other", width=180),
    _f("purchase_order", "item.product_sku", "商品编码", source="purchase_order_items → products.sku",
       group="product", scope="item", width=140),
    _f("purchase_order", "item.product_name", "商品名称", source="purchase_order_items → products.name",
       group="product", scope="item", width=170),
    _f("purchase_order", "item.quantity", "数量", "number", source="purchase_order_items.quantity",
       group="quantity", scope="item", width=100, align="right", fmt="number", aggregatable=True),
    _f("purchase_order", "item.unit_price", "采购单价", "money", source="purchase_order_items.unit_price",
       group="finance", scope="item", sensitive=True, sensitive_group="price",
       width=110, align="right", fmt="money"),
    _f("purchase_order", "item.amount", "金额", "money", source="purchase_order_items.amount",
       group="finance", scope="item", sensitive=True, sensitive_group="finance",
       width=120, align="right", fmt="money", aggregatable=True),
    _f("purchase_order", "item.received_qty", "已入库数量", "number",
       source="purchase_order_items.received_qty", group="quantity", scope="item",
       width=120, align="right", fmt="number"),

    # ---------------- 库存 ----------------
    _f("inventory", "sku", "商品编码", source="products.sku", filterable=True, sortable=True, width=140),
    _f("inventory", "name", "商品名称", source="products.name", filterable=True, sortable=True, width=180),
    _f("inventory", "category", "分类", source="products.category", group="product", filterable=True, width=120),
    _f("inventory", "product_type", "物料类型", "enum", source="products.product_type", group="product",
       enum_options=["finished_good", "raw_material"], fmt="enum", width=110),
    _f("inventory", "unit", "单位", source="products.unit", group="product", width=80, align="center"),
    _f("inventory", "stock_qty", "现存数量", "number", source="products.stock_qty", group="quantity",
       width=110, align="right", fmt="number", aggregatable=True),
    _f("inventory", "reserved_qty", "已占用", "number", source="stock_reservations (sum active)",
       group="quantity", width=100, align="right", fmt="number"),
    _f("inventory", "available_qty", "可用数量", "number", source="computed: 现存 − 已占用",
       group="quantity", width=110, align="right", fmt="number"),
    _f("inventory", "in_transit_qty", "在途数量", "number", source="transfers (in_transit)",
       group="warehouse", width=110, align="right", fmt="number"),
    _f("inventory", "safety_stock", "安全库存", "number", source="products.safety_stock",
       group="quantity", width=110, align="right", fmt="number"),
    _f("inventory", "cost_price", "成本价", "money", source="products.cost_price", group="cost",
       sensitive=True, sensitive_group="cost", width=110, align="right", fmt="money"),
    _f("inventory", "stock_value", "库存金额", "money", source="computed: 现存 × 成本价",
       group="cost", sensitive=True, sensitive_group="cost", width=130, align="right",
       fmt="money", aggregatable=True),
    _f("inventory", "status", "库存状态", "enum", source="computed: 缺货/预警/正常", fmt="enum",
       width=100, align="center"),

    # ---------------- 生产工单 ----------------
    _f("production_order", "order_no", "工单号", source="production_orders.order_no",
       filterable=True, sortable=True, width=170),
    _f("production_order", "product_sku", "成品代码", source="products.sku", group="product", width=140),
    _f("production_order", "product_name", "成品名称", source="products.name", group="product", width=170),
    _f("production_order", "bom_no", "BOM 编号", source="production_orders → boms.bom_no", group="material", width=160),
    _f("production_order", "quantity", "计划数量", "number", source="production_orders.quantity",
       group="quantity", width=110, align="right", fmt="number", aggregatable=True),
    _f("production_order", "reported_qty", "已报工", "number", source="production_orders.reported_qty",
       group="quantity", width=100, align="right", fmt="number"),
    _f("production_order", "warehouse_name", "领料仓库", source="production_orders → warehouses.name",
       group="warehouse", width=130),
    _f("production_order", "status", "状态", "enum", source="production_orders.status",
       enum_options=["draft", "released", "in_progress", "completed", "cancelled"],
       filterable=True, sortable=True, fmt="enum", width=110, align="center"),
    _f("production_order", "plan_start", "计划开工", "date", source="production_orders.plan_start",
       group="time", sortable=True, fmt="date", width=120),
    _f("production_order", "plan_end", "计划完工", "date", source="production_orders.plan_end",
       group="time", sortable=True, fmt="date", width=120),
    _f("production_order", "progress", "工序进度", "percent", source="computed: 已完成工序 / 总工序",
       width=110, align="right", fmt="percent"),
    _f("production_order", "material_cost", "材料成本", "money", source="production_orders.material_cost",
       group="cost", sensitive=True, sensitive_group="cost", width=120, align="right", fmt="money"),
    _f("production_order", "total_cost", "总成本", "money", source="production_orders.total_cost",
       group="cost", sensitive=True, sensitive_group="cost", width=120, align="right", fmt="money"),
    _f("production_order", "created_by", "创建人", "user", source="production_orders.created_by",
       group="people", width=110),
    _f("production_order", "created_at", "创建时间", "datetime", source="production_orders.created_at",
       group="time", sortable=True, fmt="datetime", width=160),
    _f("production_order", "remark", "备注", source="production_orders.remark", group="other", width=180),

    # ---------------- 客户 ----------------
    _f("customer", "name", "客户名称", source="customers.name", filterable=True, sortable=True, width=190),
    _f("customer", "contact", "联系人", source="customers.contact", group="people", width=110),
    _f("customer", "phone", "联系电话", source="customers.phone", group="people", width=130),
    _f("customer", "email", "邮箱", source="customers.email", group="people", width=170),
    _f("customer", "address", "地址", source="customers.address", group="other", width=200),
    _f("customer", "level", "客户等级", "enum", source="customers.level", enum_options=["A", "B", "C"],
       fmt="enum", width=100, align="center"),
    _f("customer", "credit_limit", "信用额度", "money", source="customers.credit_limit",
       group="finance", sensitive=True, sensitive_group="finance", width=130, align="right", fmt="money"),
    _f("customer", "owner", "归属销售", "user", source="customers.owner", group="people", width=110),
    _f("customer", "remark", "备注", source="customers.remark", group="other", width=180),
    _f("customer", "created_at", "创建时间", "datetime", source="customers.created_at",
       group="time", sortable=True, fmt="datetime", width=160),

    # ---------------- 供应商 ----------------
    _f("supplier", "name", "供应商名称", source="suppliers.name", filterable=True, sortable=True, width=190),
    _f("supplier", "contact", "联系人", source="suppliers.contact", group="people", width=110),
    _f("supplier", "phone", "联系电话", source="suppliers.phone", group="people", width=130),
    _f("supplier", "email", "邮箱", source="suppliers.email", group="people", width=170),
    _f("supplier", "address", "地址", source="suppliers.address", group="other", width=200),
    _f("supplier", "supply_category", "供货类别", source="suppliers.supply_category", group="product", width=140),
    _f("supplier", "remark", "备注", source="suppliers.remark", group="other", width=180),
    _f("supplier", "created_at", "创建时间", "datetime", source="suppliers.created_at",
       group="time", sortable=True, fmt="datetime", width=160),
]

FIELD_MAP: Dict[str, List[dict]] = {}
for _item in FIELDS:
    FIELD_MAP.setdefault(_item["module_key"], []).append(_item)

# 系统默认列表字段：按目录顺序取可列表字段，保证「没有配置时页面照旧可用」
SYSTEM_DEFAULT_LIST: Dict[str, List[str]] = {
    module: [item["field_key"] for item in fields if item["listable"] and item["scope"] == "header"]
    for module, fields in FIELD_MAP.items()
}


def fields_of(module_key: str) -> List[dict]:
    return FIELD_MAP.get(module_key, [])


def field_of(module_key: str, field_key: str) -> dict | None:
    for item in FIELD_MAP.get(module_key, []):
        if item["field_key"] == field_key:
            return item
    return None


def module_of(module_key: str) -> dict | None:
    return MODULE_MAP.get(module_key)


def field_catalog_version() -> str:
    """字段目录指纹：目录变更时用于配置缓存失效。"""
    import hashlib

    raw = "|".join(
        f"{item['module_key']}:{item['field_key']}:{item['field_type']}:{int(item['printable'])}"
        for item in FIELDS
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
