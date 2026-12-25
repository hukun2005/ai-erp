"""ERP 可导入模块与字段白名单。

AI 与规则引擎只能映射到这里声明的字段，模型无法凭空发明数据库字段；
不存在的模块会明确标记为不支持，而不是假装导入成功。
"""
from __future__ import annotations
from typing import Dict, List

# 字段类型：text / int / float / date / enum
# item=True 表示该字段属于单据明细行，其余为单据表头
MODULES: Dict[str, dict] = {
    "customer": {
        "label": "客户管理",
        "supported": True,
        "permission": "customer:manage",
        "entity": "Customer",
        "fields": {
            "name": {"label": "客户名称", "type": "text", "required": True},
            "credit_code": {"label": "统一社会信用代码", "type": "text"},
            "contact": {"label": "联系人", "type": "text"},
            "phone": {"label": "联系电话", "type": "text"},
            "email": {"label": "邮箱", "type": "text"},
            "address": {"label": "地址", "type": "text"},
            "level": {"label": "客户等级", "type": "enum", "enum": ["A", "B", "C"]},
            "credit_limit": {"label": "信用额度", "type": "float"},
            "remark": {"label": "备注", "type": "text"},
        },
    },
    "supplier": {
        "label": "供应商管理",
        "supported": True,
        "permission": "supplier:manage",
        "entity": "Supplier",
        "fields": {
            "name": {"label": "供应商名称", "type": "text", "required": True},
            "credit_code": {"label": "统一社会信用代码", "type": "text"},
            "contact": {"label": "联系人", "type": "text"},
            "phone": {"label": "联系电话", "type": "text"},
            "email": {"label": "邮箱", "type": "text"},
            "address": {"label": "地址", "type": "text"},
            "supply_category": {"label": "供应类别", "type": "text"},
            "remark": {"label": "备注", "type": "text"},
        },
    },
    "product": {
        "label": "商品管理",
        "supported": True,
        "permission": "product:manage",
        "entity": "Product",
        "fields": {
            "sku": {"label": "商品编码", "type": "text"},
            "barcode": {"label": "条码", "type": "text"},
            "name": {"label": "商品名称", "type": "text", "required": True},
            "category": {"label": "分类", "type": "text"},
            "product_type": {"label": "物料类型", "type": "enum", "enum": ["raw_material", "finished_good"]},
            "unit": {"label": "单位", "type": "text"},
            "spec": {"label": "规格", "type": "text"},
            "cost_price": {"label": "成本价", "type": "float"},
            "sale_price": {"label": "售价", "type": "float"},
            "safety_stock": {"label": "安全库存", "type": "int"},
            "opening_stock": {"label": "期初库存", "type": "int"},
        },
    },
    "inventory": {
        "label": "库存管理",
        "supported": True,
        "permission": "inventory:adjust",
        "entity": "StockBalance",
        "fields": {
            "sku": {"label": "商品编码", "type": "text"},
            "product_name": {"label": "商品名称", "type": "text", "required": True},
            "quantity": {"label": "库存数量", "type": "int", "required": True},
            "unit": {"label": "单位", "type": "text"},
            "warehouse_name": {"label": "仓库", "type": "text"},
            "batch_no": {"label": "批次号", "type": "text"},
            "expiry_date": {"label": "有效期", "type": "date"},
        },
    },
    "purchase_order": {
        "label": "采购管理",
        "supported": True,
        "permission": "purchase:manage",
        "entity": "PurchaseOrder",
        "fields": {
            "supplier_name": {"label": "供应商", "type": "text", "required": True},
            "order_no": {"label": "采购单号", "type": "text"},
            "order_date": {"label": "订单日期", "type": "date"},
            "tax_rate": {"label": "税率", "type": "float"},
            "remark": {"label": "备注", "type": "text"},
            "item.product_name": {"label": "商品名称", "type": "text", "required": True, "item": True},
            "item.sku": {"label": "商品编码", "type": "text", "item": True},
            "item.quantity": {"label": "数量", "type": "int", "required": True, "item": True},
            "item.unit_price": {"label": "单价", "type": "float", "required": True, "item": True},
            "item.amount": {"label": "金额", "type": "float", "item": True},
        },
    },
    "sales_order": {
        "label": "销售管理",
        "supported": True,
        "permission": "sales:manage",
        "entity": "SalesOrder",
        "fields": {
            "customer_name": {"label": "客户", "type": "text", "required": True},
            "order_no": {"label": "销售单号", "type": "text"},
            "order_date": {"label": "订单日期", "type": "date"},
            "discount_amount": {"label": "优惠金额", "type": "float"},
            "tax_rate": {"label": "税率", "type": "float"},
            "remark": {"label": "备注", "type": "text"},
            "item.product_name": {"label": "商品名称", "type": "text", "required": True, "item": True},
            "item.sku": {"label": "商品编码", "type": "text", "item": True},
            "item.quantity": {"label": "数量", "type": "int", "required": True, "item": True},
            "item.unit_price": {"label": "单价", "type": "float", "required": True, "item": True},
            "item.amount": {"label": "金额", "type": "float", "item": True},
        },
    },
    "quotation": {
        "label": "报价管理",
        "supported": True,
        "permission": "quote:manage",
        "entity": "Quotation",
        "fields": {
            "customer_name": {"label": "客户", "type": "text", "required": True},
            "quote_no": {"label": "报价单号", "type": "text"},
            "valid_until": {"label": "有效期至", "type": "date"},
            "discount_amount": {"label": "优惠金额", "type": "float"},
            "remark": {"label": "备注", "type": "text"},
            "item.product_name": {"label": "商品名称", "type": "text", "required": True, "item": True},
            "item.sku": {"label": "商品编码", "type": "text", "item": True},
            "item.quantity": {"label": "数量", "type": "int", "required": True, "item": True},
            "item.unit_price": {"label": "单价", "type": "float", "required": True, "item": True},
            "item.amount": {"label": "金额", "type": "float", "item": True},
        },
    },
    "inbound": {
        "label": "入库单",
        "supported": True,
        "permission": "inbound:manage",
        "entity": "InboundOrder",
        "fields": {
            # ---- 表头区：来自「标签：值」信息块；除备注外也可作为平铺表的列 ----
            "inbound_no": {"label": "入库单号", "type": "text"},
            "inbound_type": {"label": "入库类型", "type": "text"},
            "supplier_name": {"label": "供应商", "type": "text"},
            "purchase_order_no": {"label": "关联采购订单", "type": "text"},
            "warehouse_name": {"label": "入库仓库", "type": "text"},
            "receipt_date": {"label": "入库日期", "type": "date"},
            "handler": {"label": "经办人", "type": "text"},
            "remark": {"label": "单据备注", "type": "text", "context_only": True},
            # ---- 明细列：一行一条入库明细 ----
            "item.sku": {"label": "商品编码", "type": "text", "item": True},
            "item.product_name": {"label": "商品名称", "type": "text", "item": True},
            "item.spec": {"label": "规格", "type": "text", "item": True},
            "item.unit": {"label": "单位", "type": "text", "item": True},
            "item.quantity": {"label": "数量", "type": "number", "required": True, "item": True},
            "item.unit_price": {"label": "单价", "type": "float", "required": True, "item": True},
            "item.tax_rate": {"label": "税率", "type": "float", "item": True},
            "item.batch_no": {"label": "批次号", "type": "text", "item": True},
            "item.production_date": {"label": "生产日期", "type": "date", "item": True},
            "item.expiry_date": {"label": "有效期", "type": "date", "item": True},
            "item.remark": {"label": "明细备注", "type": "text", "item": True},
        },
    },
    # 以下业务在现有 ERP 中存在页面与数据模型，但缺少可安全复用的导入入口
    "outbound": {
        "label": "仓库管理（出库单）",
        "supported": False,
        "permission": "outbound:manage",
        "reason": "出库单必须关联销售订单并校验库存，首期请使用销售出库页面建单",
        "fields": {},
    },
    "return": {
        "label": "退货管理",
        "supported": False,
        "permission": "return:manage",
        "reason": "退货必须关联原订单行并冲减应收/应付，需在退货管理页确认后录入",
        "fields": {},
    },
    "receivable": {
        "label": "财务管理（应收）",
        "supported": False,
        "permission": "finance:manage",
        "reason": "应收由已确认订单与收款核销推导，不允许直接写入，请在应收与对账页处理",
        "fields": {},
    },
    "payable": {
        "label": "财务管理（应付）",
        "supported": False,
        "permission": "payable:manage",
        "reason": "应付由采购订单与付款核销推导，不允许直接写入，请在应付与付款页处理",
        "fields": {},
    },
    "bank_statement": {
        "label": "银行对账",
        "supported": False,
        "permission": "bank:manage",
        "reason": "银行流水请使用「银行对账」页的专用导入（含自动匹配与去重）",
        "fields": {},
    },
    "employee": {
        "label": "人员管理",
        "supported": False,
        "permission": "user:manage",
        "reason": "现有系统只有登录账号（用户与角色），没有员工主数据模块，不能虚构导入接口",
        "fields": {},
    },
    "bom": {
        "label": "生产管理（BOM）",
        "supported": True,
        "permission": "bom:manage",
        "entity": "BillOfMaterials",
        "fields": {
            # ---- 表头区：由「标签：值」信息块解析，不参与明细列映射 ----
            "bom_no": {"label": "BOM 编号", "type": "text", "context_only": True},
            "bom_group": {"label": "BOM 组别", "type": "text", "context_only": True},
            "parent_sku": {"label": "成品物料编码", "type": "text", "context_only": True},
            "parent_name": {"label": "成品物料名称", "type": "text", "context_only": True},
            "parent_spec": {"label": "成品规格", "type": "text", "context_only": True},
            "parent_unit": {"label": "成品单位", "type": "text", "context_only": True},
            "base_qty": {"label": "标准产出数量", "type": "number", "context_only": True},
            "version": {"label": "版本", "type": "text", "context_only": True},
            "bom_remark": {"label": "BOM 备注", "type": "text", "context_only": True},
            # ---- 单据级历史元数据：来自表头/表尾信息区，单独展示与提交 ----
            "created_by": {"label": "建立人员", "type": "text", "context_only": True, "metadata": True},
            "created_at": {"label": "建立日期", "type": "datetime", "context_only": True, "metadata": True},
            "auditor": {"label": "审核人员", "type": "text", "context_only": True, "metadata": True},
            "audited_at": {"label": "审核日期", "type": "datetime", "context_only": True, "metadata": True},
            "updated_by": {"label": "最后更新人员", "type": "text", "context_only": True, "metadata": True},
            "updated_at": {"label": "最后更新日期", "type": "datetime", "context_only": True, "metadata": True},
            # ---- 明细列：一行一个子件 ----
            "seq": {"label": "顺序号", "type": "int", "item": True},
            "sku": {"label": "子件物料编码", "type": "text", "item": True},
            "product_name": {"label": "子件物料名称", "type": "text", "required": True, "item": True},
            "spec": {"label": "子件规格型号", "type": "text", "item": True},
            "unit": {"label": "单位", "type": "text", "item": True},
            "quantity": {"label": "用量", "type": "number", "required": True, "item": True},
            "loss_rate": {"label": "损耗率(%)", "type": "number", "item": True},
            "warehouse_name": {"label": "发料仓库", "type": "text", "item": True},
            "remark": {"label": "备注", "type": "text", "item": True},
        },
    },
}

MODULE_LABELS = {key: value["label"] for key, value in MODULES.items()}

# 表头别名：只用于规则映射与 AI 校验，不代表可以创建新字段
ALIASES: Dict[str, List[str]] = {
    "customer.name": [
        "客户名称", "客户", "公司名称", "公司", "单位名称", "单位", "客户全称", "客户姓名",
        "往来单位", "购货单位", "买方", "客户资料", "customer", "customer name", "company", "client",
    ],
    "customer.credit_code": [
        "统一社会信用代码", "信用代码", "社会信用代码", "税号", "纳税人识别号", "uscc", "credit code",
    ],
    "customer.contact": ["联系人", "联系人员", "联系人姓名", "对接人", "contact", "contact person", "linkman"],
    "customer.phone": ["电话", "联系电话", "手机", "手机号", "电话号码", "联系方式", "tel", "phone", "mobile"],
    "customer.email": ["邮箱", "电子邮箱", "邮件", "email", "e-mail", "mail"],
    "customer.address": ["地址", "联系地址", "客户地址", "收货地址", "通讯地址", "address"],
    "customer.level": ["等级", "客户等级", "级别", "客户级别", "level"],
    "customer.credit_limit": ["信用额度", "授信额度", "信用限额", "信用上限", "credit limit", "credit"],
    "customer.remark": ["备注", "说明", "其他", "remarks", "remark", "note"],
    "supplier.name": [
        "供应商名称", "供应商", "供货单位", "供货商", "供应单位", "厂商", "厂家", "供应商全称",
        "supplier", "supplier name", "vendor",
    ],
    "supplier.credit_code": [
        "统一社会信用代码", "信用代码", "社会信用代码", "税号", "纳税人识别号", "uscc", "credit code",
    ],
    "supplier.contact": ["联系人", "联系人员", "业务联系人", "contact", "contact person"],
    "supplier.phone": ["电话", "联系电话", "手机", "手机号", "联系方式", "tel", "phone", "mobile"],
    "supplier.email": ["邮箱", "电子邮箱", "邮件", "email", "e-mail"],
    "supplier.address": ["地址", "联系地址", "供应商地址", "供货地址", "address"],
    "supplier.supply_category": ["供应类别", "供货类别", "供应品类", "主营产品", "供货范围", "category"],
    "supplier.remark": ["备注", "说明", "remarks", "remark", "note"],
    "product.sku": [
        "sku", "商品编码", "商品编号", "产品编码", "产品编号", "物料编码", "物料编号", "货号",
        "编码", "商品代码", "item code", "product code", "code",
    ],
    "product.barcode": ["条码", "条形码", "商品条码", "barcode", "bar code"],
    "product.name": ["商品名称", "产品名称", "品名", "名称", "物料名称", "商品", "产品", "name", "product name"],
    "product.category": ["分类", "商品分类", "类别", "产品分类", "品类", "category"],
    "product.product_type": ["物料类型", "商品类型", "产品类型", "类型", "type"],
    "product.unit": ["单位", "计量单位", "基本单位", "unit", "uom"],
    "product.spec": ["规格", "型号", "规格型号", "规格/型号", "规格及型号", "spec", "model", "specification"],
    "product.cost_price": ["成本价", "成本单价", "采购价", "进价", "成本", "cost", "cost price"],
    "product.sale_price": ["售价", "销售价", "零售价", "批发价", "销售单价", "sale price", "price"],
    "product.safety_stock": ["安全库存", "最低库存", "库存下限", "警戒库存", "safety stock"],
    "product.opening_stock": ["期初库存", "期初数量", "现有库存", "当前库存", "库存数量", "结存数量", "库存"],
    "inventory.sku": ["商品编码", "商品编号", "货号", "sku", "物料编码"],
    "inventory.product_name": ["商品名称", "产品名称", "品名", "物料名称", "商品", "product name"],
    "inventory.quantity": ["库存数量", "盘点数量", "实盘数量", "结存数量", "数量", "qty", "quantity"],
    "inventory.unit": ["单位", "计量单位", "unit"],
    "inventory.warehouse_name": ["仓库", "仓库名称", "所属仓库", "存放仓库", "warehouse"],
    "inventory.batch_no": ["批次", "批次号", "批号", "batch", "batch no"],
    "inventory.expiry_date": ["有效期", "到期日", "失效日期", "效期", "expiry", "expiry date"],
    "purchase_order.supplier_name": ["供应商", "供应商名称", "供货单位", "供货商", "厂家", "supplier", "vendor"],
    "purchase_order.order_no": [
        "采购单号", "采购订单号", "订单编号", "订单号", "单据编号", "单号", "po", "po no", "order no",
    ],
    "purchase_order.order_date": ["订单日期", "采购日期", "下单日期", "日期", "date", "order date"],
    "purchase_order.tax_rate": ["税率", "增值税率", "tax rate", "tax"],
    "purchase_order.remark": ["备注", "说明", "付款条件", "remarks", "remark"],
    "sales_order.customer_name": ["客户", "客户名称", "客户单位", "购货单位", "买方", "客户全称", "customer"],
    "sales_order.order_no": [
        "销售单号", "销售订单号", "订单编号", "订单号", "单据编号", "单号", "so", "so no", "order no",
    ],
    "sales_order.order_date": ["订单日期", "销售日期", "下单日期", "日期", "date", "order date"],
    "sales_order.discount_amount": ["优惠金额", "折扣金额", "折扣", "优惠", "discount"],
    "sales_order.tax_rate": ["税率", "增值税率", "tax rate", "tax"],
    "sales_order.remark": ["备注", "说明", "付款条件", "remarks", "remark"],
    "quotation.customer_name": ["客户", "客户名称", "客户单位", "报价客户", "customer"],
    "quotation.quote_no": ["报价单号", "报价编号", "报价单编号", "单号", "quote no", "quotation no"],
    "quotation.valid_until": ["有效期", "报价有效期", "有效期至", "截止日期", "valid until", "validity"],
    "quotation.discount_amount": ["优惠金额", "折扣金额", "折扣", "discount"],
    "quotation.remark": ["备注", "说明", "remarks", "remark"],
}

ITEM_ALIASES = {
    "product_name": ["商品名称", "产品名称", "品名", "物料名称", "商品", "产品", "product name", "item"],
    "sku": ["商品编码", "商品编号", "产品编码", "物料编码", "货号", "sku", "item code", "code"],
    "quantity": ["数量", "采购数量", "销售数量", "订购数量", "订货数量", "qty", "quantity"],
    "unit_price": ["单价", "采购单价", "销售单价", "含税单价", "不含税单价", "价格", "unit price", "price"],
    "amount": ["金额", "小计", "合计", "总价", "价税合计", "amount", "total"],
}
for _module in ("purchase_order", "sales_order", "quotation"):
    for _field, _names in ITEM_ALIASES.items():
        ALIASES["%s.item.%s" % (_module, _field)] = list(_names)
del _module, _field, _names

# BOM 明细列：一行一个子件；表头字段只从信息块读取，不参与列名匹配
ALIASES.update(
    {
        "bom.seq": ["顺序号", "序号", "行号", "项次"],
        "bom.sku": ["物料代码", "物料编号", "子件编码", "子件物料编码", "子件编号", "组件编码", "料号"],
        "bom.product_name": ["物料名称", "子件名称", "子件物料名称", "组件名称", "品名"],
        "bom.spec": ["规格型号", "规格", "型号", "子件规格"],
        "bom.unit": ["单位", "计量单位", "基本单位", "单位(*)"],
        "bom.quantity": ["用量", "单耗", "单位用量", "组成用量", "使用数量"],
        "bom.loss_rate": ["损耗率", "损耗率(%)", "损耗", "不良率"],
        "bom.warehouse_name": ["发料仓库", "领料仓库", "发料仓", "仓库", "仓别"],
        "bom.remark": ["备注", "说明"],
    }
)

# 表头信息区的标签：与明细列分开匹配，避免「物料代码」同时命中成品与子件
CONTEXT_ALIASES: Dict[str, Dict[str, List[str]]] = {
    "bom": {
        "bom_no": ["BOM单编号", "BOM编号", "BOM单号", "物料清单编号", "清单编号"],
        "bom_group": ["BOM单组别", "BOM组别", "BOM分类", "产品组别", "组别"],
        "parent_sku": ["物料代码", "成品物料代码", "成品编码", "产品编码", "产品料号", "父件编码"],
        "parent_name": ["物料名称", "成品物料名称", "成品名称", "产品名称", "父件名称"],
        "parent_spec": ["规格", "规格型号", "成品规格", "型号"],
        "parent_unit": ["单位", "成品单位", "基本单位"],
        "base_qty": ["数量", "产出数量", "标准产出", "成品数量"],
        "version": ["版本", "版本号"],
        "bom_remark": ["备注", "说明"],
        # 历史管理信息：只在表尾/表头信息区按标签精确匹配，不参与明细列映射
        "created_by": ["建立人员", "创建人员", "制单人", "制单人员", "创建人"],
        "created_at": ["建立日期", "创建日期", "制单日期"],
        "auditor": ["审核人员", "审核人", "审核员"],
        "audited_at": ["审核日期", "审核时间"],
        "updated_by": ["最后更新人员", "最后修改人员", "最后更新人", "最后修改人", "更新人员"],
        "updated_at": ["最后更新日期", "最后修改日期", "更新日期", "最后更新时间"],
    },
}

# 入库单表头：入库单号/入库类型/供应商/关联采购订单/入库仓库/入库日期/经办人/备注。
# 除备注外这些字段也可以直接作为平铺表（CSV 每行重复表头值）的列。
INBOUND_HEADER_ALIASES: Dict[str, List[str]] = {
    "inbound_no": [
        "入库单号", "入库单编号", "入库编号", "收货单号", "到货单号", "入库单据号",
        "单据编号", "单据号", "单号", "inbound no", "inbound_no", "receipt no",
    ],
    "inbound_type": ["入库类型", "入库方式", "入库业务类型", "业务类型", "类型", "inbound type"],
    "supplier_name": [
        "供应商", "供应商名称", "供货单位", "供货商", "供货单位名称", "供应单位", "厂家",
        "supplier", "supplier name", "vendor",
    ],
    "purchase_order_no": [
        "关联采购订单", "关联采购单", "采购订单号", "采购订单编号", "采购订单", "采购单号",
        "采购单编号", "采购单", "po no", "purchase order no", "purchase order",
    ],
    "warehouse_name": [
        "入库仓库", "收货仓库", "到货仓库", "仓库", "仓库名称", "入库仓", "warehouse",
        "warehouse name",
    ],
    "receipt_date": ["入库日期", "收货日期", "到货日期", "入库时间", "日期", "receipt date", "inbound date", "date"],
    "handler": ["经办人", "经办", "经办人员", "制单人", "制单员", "收货人", "操作员", "handler", "operator"],
    "remark": ["备注", "单据备注", "说明", "remark", "remarks", "note"],
}
CONTEXT_ALIASES["inbound"] = {field: list(names) for field, names in INBOUND_HEADER_ALIASES.items()}
for _field, _names in INBOUND_HEADER_ALIASES.items():
    if _field != "remark":  # 单据备注只从表头信息区读取，表内「备注」列归明细备注
        ALIASES["inbound.%s" % _field] = list(_names)
del _field, _names

# 入库单明细列：一行一条入库明细；规格/单位用于匹配商品与校验单位换算
ALIASES.update(
    {
        "inbound.item.sku": [
            "商品编码", "商品编号", "产品编码", "产品编号", "物料编码", "物料编号", "货号", "料号",
            "编码", "商品代码", "sku", "item code", "product code", "code",
        ],
        "inbound.item.product_name": [
            "商品名称", "产品名称", "品名", "物料名称", "货品名称", "名称", "商品", "产品",
            "product name", "item name", "name",
        ],
        "inbound.item.spec": ["规格", "规格型号", "型号", "规格/型号", "规格及型号", "spec", "model", "specification"],
        "inbound.item.unit": ["单位", "计量单位", "基本单位", "交易单位", "unit", "uom"],
        "inbound.item.quantity": [
            "数量", "入库数量", "实收数量", "收货数量", "到货数量", "qty", "quantity",
        ],
        "inbound.item.unit_price": [
            "单价", "入库单价", "采购单价", "含税单价", "不含税单价", "价格", "unit price", "price",
        ],
        "inbound.item.tax_rate": ["税率", "进项税率", "增值税率", "tax rate", "tax"],
        "inbound.item.batch_no": ["批次", "批次号", "批号", "batch", "batch no"],
        "inbound.item.production_date": ["生产日期", "制造日期", "production date", "mfg date"],
        "inbound.item.expiry_date": [
            "有效期", "有效期至", "到期日", "失效日期", "失效期", "效期", "expiry", "expiry date",
            "expiration date", "expire date",
        ],
        "inbound.item.remark": ["备注", "明细备注", "行备注", "入库备注", "说明", "remarks", "remark", "note"],
    }
)


CLASSIFY_KEYWORDS: Dict[str, List[str]] = {
    "customer": ["客户资料", "客户信息", "客户名称", "客户清单", "客户列表", "联系人", "联系电话", "信用额度", "客户等级"],
    "supplier": ["供应商资料", "供应商信息", "供应商名称", "供应商清单", "供货单位", "供货商", "供应类别"],
    "product": ["商品资料", "商品清单", "商品名称", "产品名称", "商品编码", "规格型号", "条码", "售价", "成本价", "产品规格"],
    "inventory": ["库存明细", "库存盘点", "盘点表", "实盘数量", "库存数量", "结存", "库位", "库存余额", "仓库"],
    "purchase_order": ["采购订单", "采购单", "采购日期", "采购数量", "采购单价", "订购", "供应商"],
    "sales_order": ["销售订单", "销售单", "销售日期", "销售数量", "销售单价", "购货单位", "订货"],
    "quotation": ["报价单", "报价", "报价日期", "有效期", "报价明细", "销售报价"],
    "inbound": ["入库单", "采购入库", "入库", "收货单", "到货单", "送货单", "送货", "收料单", "入库通知单"],
    "outbound": ["出库单", "出库", "发货单", "销售出库单"],
    "return": ["退货单", "退货", "退款", "退料"],
    "receivable": ["应收账款", "应收", "欠款", "账单", "对账单"],
    "payable": ["应付账款", "应付", "付款计划", "供应商对账"],
    "bank_statement": ["银行流水", "交易日期", "对方户名", "借方金额", "贷方金额", "账户余额", "流水号"],
    "employee": ["员工资料", "员工信息", "工号", "入职日期", "部门", "岗位", "员工名单"],
    "bom": ["bom", "物料清单", "用料表", "子件", "组成结构", "单耗", "损耗率", "发料仓库", "用量"],
}


def module_meta(module: str) -> dict:
    return MODULES.get(module, {})


# ---------------------------------------------------------------------------
# 单据表头/表尾扩展：单据级历史元数据、合计行字段、明细扩展字段与更多单据类型。
# 历史人员/日期只作为「外部单据元数据」保存，不触发当前 ERP 的审核流程。
# ---------------------------------------------------------------------------
METADATA_FIELD_DEFS: Dict[str, dict] = {
    "created_by": {"label": "建立人员", "type": "text", "context_only": True, "metadata": True},
    "created_at": {"label": "建立日期", "type": "datetime", "context_only": True, "metadata": True},
    "auditor": {"label": "审核人员", "type": "text", "context_only": True, "metadata": True},
    "audited_at": {"label": "审核日期", "type": "datetime", "context_only": True, "metadata": True},
    "updated_by": {"label": "最后更新人员", "type": "text", "context_only": True, "metadata": True},
    "updated_at": {"label": "最后更新日期", "type": "datetime", "context_only": True, "metadata": True},
}
TOTAL_FIELD_DEFS: Dict[str, dict] = {
    "total_quantity": {"label": "合计数量", "type": "number", "context_only": True, "metadata": True},
    "total_amount": {"label": "合计金额", "type": "float", "context_only": True, "metadata": True},
    "tax_amount": {"label": "合计税额", "type": "float", "context_only": True, "metadata": True},
}
METADATA_ALIASES: Dict[str, List[str]] = {
    "created_by": ["建立人员", "创建人员", "制单人", "制单人员", "创建人"],
    "created_at": ["建立日期", "创建日期", "制单日期"],
    "auditor": ["审核人员", "审核人", "审核员"],
    "audited_at": ["审核日期", "审核时间"],
    "updated_by": ["最后更新人员", "最后修改人员", "最后更新人", "最后修改人", "更新人员"],
    "updated_at": ["最后更新日期", "最后修改日期", "更新日期", "最后更新时间"],
}
TOTAL_ALIASES: Dict[str, List[str]] = {
    "total_quantity": ["合计数量", "数量合计", "总数量", "合计"],
    "total_amount": ["合计金额", "金额合计", "总金额", "价税合计", "合计"],
    "tax_amount": ["合计税额", "税额合计", "总税额"],
}

# 单据明细扩展字段：规格、单位、税率、税额、供应商商品编码
_EXTRA_ORDER_ITEM_FIELDS = {
    "item.spec": {"label": "规格", "type": "text", "item": True},
    "item.unit": {"label": "单位", "type": "text", "item": True},
    "item.tax_rate": {"label": "税率", "type": "float", "item": True},
    "item.tax_amount": {"label": "税额", "type": "float", "item": True},
    "item.supplier_code": {"label": "供应商商品编码", "type": "text", "item": True},
}
for _module in ("purchase_order", "sales_order", "quotation"):
    MODULES[_module]["fields"].update(_EXTRA_ORDER_ITEM_FIELDS)
MODULES["inbound"]["fields"].update(
    {
        "item.supplier_code": {"label": "供应商商品编码", "type": "text", "item": True},
        "item.tax_amount": {"label": "税额", "type": "float", "item": True},
    }
)
for _module in ("purchase_order", "sales_order", "quotation", "inbound"):
    MODULES[_module]["fields"].update(METADATA_FIELD_DEFS)
    MODULES[_module]["fields"].update(TOTAL_FIELD_DEFS)
del _module

# 明细扩展字段别名
_EXTRA_ITEM_ALIASES = {
    "spec": ["规格", "规格型号", "型号", "规格/型号", "spec", "model", "specification"],
    "unit": ["单位", "计量单位", "基本单位", "交易单位", "unit", "uom"],
    "tax_rate": ["税率", "增值税率", "进项税率", "销项税率", "tax rate", "tax"],
    "tax_amount": ["税额", "税金", "增值税额", "tax amount"],
    "supplier_code": ["供应商商品编码", "供方编码", "供应商编码", "供方商品编码", "supplier code", "vendor code"],
}
for _module in ("purchase_order", "sales_order", "quotation"):
    for _field, _names in _EXTRA_ITEM_ALIASES.items():
        ALIASES["%s.item.%s" % (_module, _field)] = list(_names)
ALIASES["inbound.item.supplier_code"] = list(_EXTRA_ITEM_ALIASES["supplier_code"])
ALIASES["inbound.item.tax_amount"] = list(_EXTRA_ITEM_ALIASES["tax_amount"])
del _module, _field, _names

# 订单/报价/入库单表头信息区：既有表头字段 + 历史元数据 + 合计字段
for _module in ("purchase_order", "sales_order", "quotation"):
    _context = {}
    for _field in (
        "supplier_name", "customer_name", "order_no", "quote_no", "order_date",
        "valid_until", "discount_amount", "tax_rate", "remark",
    ):
        _key = "%s.%s" % (_module, _field)
        if _key in ALIASES:
            _context[_field] = list(ALIASES[_key])
    _context.update({k: list(v) for k, v in METADATA_ALIASES.items()})
    _context.update({k: list(v) for k, v in TOTAL_ALIASES.items()})
    CONTEXT_ALIASES[_module] = _context
del _module, _context, _field, _key

CONTEXT_ALIASES["inbound"].update({k: list(v) for k, v in METADATA_ALIASES.items()})
CONTEXT_ALIASES["inbound"].update({k: list(v) for k, v in TOTAL_ALIASES.items()})

# 项目内存在页面/模型但必须走原有审核、关联与库存流程的单据：识别出来但不开放直接导入
_UNSUPPORTED_DOCS: Dict[str, dict] = {
    "other_inbound": {
        "label": "其他入库单",
        "permission": "inbound:manage",
        "reason": "其他入库需选择入库类型并走审核，请使用入库单页面创建",
    },
    "production_issue": {
        "label": "生产领料单",
        "permission": "production:manage",
        "reason": "生产领料必须关联生产工单与 BOM 并扣减库存，请在领料页面确认",
    },
    "production_return": {
        "label": "生产退料单",
        "permission": "production:manage",
        "reason": "生产退料必须关联生产工单与领料记录，请在退料页面确认",
    },
    "supplier_quotation": {
        "label": "供应商报价单",
        "permission": "purchase:manage",
        "reason": "系统当前没有供应商报价单模型，请将报价录入采购订单或商品价格资料",
    },
}
for _key, _meta in _UNSUPPORTED_DOCS.items():
    MODULES[_key] = {"supported": False, "fields": {}, **_meta}
del _key, _meta
MODULE_LABELS.update({k: meta["label"] for k, meta in MODULES.items() if k not in MODULE_LABELS})

CLASSIFY_KEYWORDS["outbound"] = list(CLASSIFY_KEYWORDS.get("outbound", [])) + [
    "销售出库单", "销售出库", "其他出库单", "其他出库",
]
CLASSIFY_KEYWORDS["return"] = list(CLASSIFY_KEYWORDS.get("return", [])) + [
    "销售退货单", "销售退货", "客户退货", "采购退货单", "采购退货", "供应商退货", "退货入库", "退货出库",
]
CLASSIFY_KEYWORDS.update(
    {
        "other_inbound": ["其他入库单", "其他入库"],
        "production_issue": ["生产领料单", "领料单", "领料出库"],
        "production_return": ["生产退料单", "退料单", "生产退料"],
        "supplier_quotation": ["供应商报价单", "供应商报价", "采购报价单", "供方报价"],
    }
)


def is_supported(module: str) -> bool:
    return bool(MODULES.get(module, {}).get("supported"))


def field_label(module: str, field: str) -> str:
    return MODULES.get(module, {}).get("fields", {}).get(field, {}).get("label", field)


def required_fields(module: str) -> List[str]:
    fields = MODULES.get(module, {}).get("fields", {})
    return [name for name, meta in fields.items() if meta.get("required")]


def allowed_fields(module: str) -> List[str]:
    return list(MODULES.get(module, {}).get("fields", {}).keys())


def is_context_only(module: str, field: str) -> bool:
    """表头区字段（如 BOM 成品编码）只从信息块读取，不参与明细列匹配。"""
    return bool(MODULES.get(module, {}).get("fields", {}).get(field, {}).get("context_only"))


def metadata_fields(module: str) -> Dict[str, dict]:
    """单据级历史元数据字段定义（按声明顺序）。"""
    fields = MODULES.get(module, {}).get("fields", {})
    return {name: meta for name, meta in fields.items() if meta.get("metadata")}


def is_metadata_field(module: str, field: str) -> bool:
    return bool(metadata_fields(module).get(field))
