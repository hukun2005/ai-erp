"""企业初始化与数据迁移模板目录。

模板是版本化代码目录：字段白名单决定 AI 与规则映射可以落到哪些目标字段，
不能凭空发明数据库字段；模板升级保留版本号与字段说明，历史批次保留当时映射。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _field(key: str, label: str, type_: str = "text", required: bool = False, aliases: Optional[List[str]] = None, note: str = "") -> dict:
    return {
        "key": key,
        "label": label,
        "type": type_,
        "required": required,
        "aliases": aliases or [],
        "note": note,
    }


TEMPLATES: Dict[str, dict] = {
    "customer": {
        "label": "客户资料",
        "version": "1.0",
        "stage": "master_data",
        "permission": "customer:manage",
        "modes": ["both"],
        "dependencies": [],
        "notes": "按客户名称去重；同一文件重复上传会被识别，已存在客户跳过并记录原因。",
        "fields": [
            _field("name", "客户名称", required=True, aliases=["客户", "客户全称", "名称", "客户名"]),
            _field("credit_code", "统一社会信用代码", aliases=["信用代码", "税号", "纳税人识别号"]),
            _field("contact", "联系人", aliases=["联系人姓名", "联络人"]),
            _field("phone", "联系电话", aliases=["电话", "手机", "联系方式"]),
            _field("email", "邮箱", aliases=["电子邮箱", "邮件"]),
            _field("address", "地址", aliases=["联系地址", "客户地址"]),
            _field("level", "客户等级", "enum", aliases=["等级", "客户级别"], note="A/B/C"),
            _field("credit_limit", "信用额度", "float", aliases=["信用限额", "额度"]),
            _field("remark", "备注", aliases=["说明"]),
            _field("opening_receivable", "期初应收", "float", aliases=["应收期初", "期初余额"]),
            _field("opening_receivable_date", "期初应收日期", "date", aliases=["应收日期", "期初日期"]),
        ],
        "sample": [["示例客户有限公司", "91330000EXAMPLE01", "张三", "13800000000", "demo@example.com", "杭州市", "B", 50000, "", 12000, "2026-01-01"]],
    },
    "supplier": {
        "label": "供应商资料",
        "version": "1.0",
        "stage": "master_data",
        "permission": "supplier:manage",
        "modes": ["both"],
        "dependencies": [],
        "notes": "按供应商名称去重；期初应付按供应商覆盖写入 OpeningBalance。",
        "fields": [
            _field("name", "供应商名称", required=True, aliases=["供应商", "供应商全称", "名称"]),
            _field("credit_code", "统一社会信用代码", aliases=["信用代码", "税号"]),
            _field("contact", "联系人", aliases=["联系人姓名"]),
            _field("phone", "联系电话", aliases=["电话", "手机"]),
            _field("email", "邮箱", aliases=["电子邮箱"]),
            _field("address", "地址", aliases=["联系地址"]),
            _field("supply_category", "供应类别", aliases=["供应分类", "类别"]),
            _field("remark", "备注", aliases=["说明"]),
            _field("opening_payable", "期初应付", "float", aliases=["应付期初", "期初余额"]),
            _field("opening_payable_date", "期初应付日期", "date", aliases=["应付日期", "期初日期"]),
        ],
        "sample": [["示例供应商有限公司", "91330000EXAMPLE02", "李四", "13900000000", "vendor@example.com", "上海市", "原材料", "", 30000, "2026-01-01"]],
    },
    "product": {
        "label": "商品资料",
        "version": "1.0",
        "stage": "master_data",
        "permission": "product:manage",
        "modes": ["both"],
        "dependencies": [],
        "notes": "SKU 唯一；重复 SKU 跳过。物料类型可选成品/原材料/半成品（半成品按成品管理并标记）。",
        "fields": [
            _field("sku", "商品编码", required=True, aliases=["SKU", "物料编码", "产品编码", "编码"]),
            _field("name", "商品名称", required=True, aliases=["物料名称", "产品名称", "名称"]),
            _field("category", "商品分类", aliases=["分类", "类别", "物料分类"]),
            _field("product_type", "物料类型", "enum", aliases=["类型", "物料类别"], note="成品/原材料/半成品"),
            _field("unit", "计量单位", aliases=["单位", "基本单位"]),
            _field("spec", "规格型号", aliases=["规格", "型号"]),
            _field("barcode", "商品条码", aliases=["条码", "条形码"]),
            _field("cost_price", "成本价", "float", aliases=["参考成本", "成本单价"]),
            _field("sale_price", "销售价", "float", aliases=["售价", "参考单价", "销售单价"]),
            _field("safety_stock", "安全库存", "int", aliases=["安全库存量"]),
            _field("batch_managed", "批次管理", "bool", aliases=["启用批次", "批次管理"]),
            _field("serial_managed", "序列号管理", "bool", aliases=["启用序列号"]),
            _field("remark", "备注", aliases=["说明"]),
        ],
        "sample": [["P0001", "示例成品", "默认分类", "成品", "件", "规格 A", "6901234567890", 10.5, 19.9, 20, "否", "否", ""]],
    },
    "material": {
        "label": "原材料/物料资料",
        "version": "1.0",
        "stage": "master_data",
        "permission": "product:manage",
        "modes": ["both"],
        "dependencies": [],
        "notes": "与商品资料共用商品主数据，默认物料类型为原材料；SKU 唯一。",
        "fields": [
            _field("sku", "物料编码", required=True, aliases=["商品编码", "SKU", "编码"]),
            _field("name", "物料名称", required=True, aliases=["商品名称", "名称"]),
            _field("category", "物料分类", aliases=["分类", "类别"]),
            _field("unit", "计量单位", aliases=["单位", "基本单位"]),
            _field("spec", "规格型号", aliases=["规格", "型号"]),
            _field("barcode", "条码", aliases=["商品条码"]),
            _field("cost_price", "成本价", "float", aliases=["参考成本"]),
            _field("sale_price", "参考售价", "float", aliases=["售价"]),
            _field("safety_stock", "安全库存", "int"),
            _field("batch_managed", "批次管理", "bool"),
            _field("serial_managed", "序列号管理", "bool"),
            _field("remark", "备注"),
        ],
        "sample": [["M0001", "示例原材料", "五金", "个", "规格 B", "", 8.5, 12, 50, "否", "否", ""]],
    },
    "warehouse": {
        "label": "仓库资料",
        "version": "1.0",
        "stage": "master_data",
        "permission": "warehouse:manage",
        "modes": ["both"],
        "dependencies": [],
        "notes": "仓库编码唯一；首个仓库自动设为默认仓库。",
        "fields": [
            _field("code", "仓库编码", required=True, aliases=["仓库代码", "编码"]),
            _field("name", "仓库名称", required=True, aliases=["仓库", "名称"]),
            _field("address", "仓库地址", aliases=["地址"]),
            _field("manager", "负责人", aliases=["仓管员", "管理员"]),
            _field("is_default", "是否默认", "bool", aliases=["默认仓库"]),
            _field("is_active", "是否启用", "bool", aliases=["启用"]),
        ],
        "sample": [["MAIN", "主仓库", "上海市", "王五", "是", "是"]],
    },
    "location": {
        "label": "库区/库位资料",
        "version": "1.0",
        "stage": "master_data",
        "permission": "warehouse:manage",
        "modes": ["both"],
        "dependencies": ["warehouse"],
        "notes": "必须引用已存在的仓库编码或名称；同仓库下库位编码唯一。",
        "fields": [
            _field("warehouse_code", "仓库编码", aliases=["仓库", "仓库名称"]),
            _field("code", "库位编码", required=True, aliases=["库位代码", "编码"]),
            _field("name", "库位名称", aliases=["库位", "名称"]),
            _field("is_active", "是否启用", "bool"),
        ],
        "sample": [["MAIN", "A-01", "A 区 01 位", "是"]],
    },
    "bom": {
        "label": "BOM 清单",
        "version": "1.0",
        "stage": "master_data",
        "permission": "bom:manage",
        "modes": ["both"],
        "dependencies": ["product", "material"],
        "notes": "按父物料+版本分组；必须引用已存在的父子物料；校验循环引用与替代料；导入后为草稿 BOM，需走原有审核流程生效。",
        "fields": [
            _field("bom_no", "BOM 编号", aliases=["BOM号", "BOM编码", "编号"]),
            _field("parent_sku", "父物料编码", required=True, aliases=["父件编码", "成品编码", "父项编码", "母件编码"]),
            _field("parent_name", "父物料名称", aliases=["父件名称", "成品名称", "父项名称"]),
            _field("version", "版本", aliases=["BOM版本", "版本号"]),
            _field("base_qty", "基础数量", "float", aliases=["基准数量", "产出数量"]),
            _field("child_sku", "子物料编码", required=True, aliases=["子件编码", "物料编码", "子项编码"]),
            _field("child_name", "子物料名称", aliases=["子件名称", "物料名称", "子项名称"]),
            _field("quantity", "用量", "float", required=True, aliases=["单位用量", "数量"]),
            _field("unit", "单位", aliases=["子件单位", "计量单位"]),
            _field("loss_rate", "损耗率", "float", aliases=["损耗率(%)", "损耗百分比"], note="百分比，例如 2 表示 2%"),
            _field("substitute_sku", "替代料编码", aliases=["替代物料编码", "替代料"]),
            _field("substitute_ratio", "替代用量比例", "float", aliases=["替代比例"]),
            _field("remark", "备注"),
        ],
        "sample": [["BOM-001", "P0001", "示例成品", "V1.0", 1, "M0001", "示例原材料", 2, "个", 2, "", 1, ""]],
    },
    "opening_stock": {
        "label": "库存期初",
        "version": "1.0",
        "stage": "inventory_opening",
        "permission": "inventory:adjust",
        "modes": ["both"],
        "dependencies": ["product", "material", "warehouse", "location"],
        "notes": "必须走库存服务写入库存流水与余额；成本/批次缺失会明确提示，不编造；已存在库存的库位批次禁止重复增加。",
        "fields": [
            _field("warehouse_code", "仓库编码", aliases=["仓库", "仓库名称"]),
            _field("location_code", "库位编码", aliases=["库位", "库位名称"]),
            _field("sku", "商品编码", required=True, aliases=["SKU", "物料编码", "产品编码"]),
            _field("product_name", "商品名称", aliases=["物料名称", "名称"]),
            _field("batch_no", "批次号", aliases=["批次"]),
            _field("quantity", "库存数量", "int", required=True, aliases=["数量", "期初数量"]),
            _field("available_qty", "可用数量", "int", aliases=["可用库存"]),
            _field("frozen_qty", "冻结数量", "int", aliases=["冻结库存"]),
            _field("reserved_qty", "预留数量", "int", aliases=["预留库存"]),
            _field("unit_cost", "库存成本", "float", aliases=["单位成本", "成本单价"]),
            _field("amount", "库存金额", "float", aliases=["金额", "期初金额"]),
            _field("expiry_date", "有效期", "date", aliases=["到期日期"]),
            _field("status", "库存状态", aliases=["状态"], note="正常/冻结等"),
        ],
        "sample": [["MAIN", "A-01", "P0001", "示例成品", "B20260101", 100, 90, 5, 5, 10.5, 1050, "2027-01-01", "正常"]],
    },
    "sales_order": {
        "label": "历史销售订单（含明细）",
        "version": "1.0",
        "stage": "history",
        "permission": "sales:manage",
        "modes": ["archive", "connect"],
        "dependencies": ["customer", "product"],
        "notes": "历史档案模式仅保存查询档案，不扣库存、不生成凭证、不重走审批；业务衔接模式仅用于未完成订单并校验客户、商品、状态与剩余数量。",
        "fields": [
            _field("order_no", "销售单号", required=True, aliases=["订单号", "单据编号", "原单号"]),
            _field("customer_name", "客户名称", required=True, aliases=["客户", "客户全称"]),
            _field("order_date", "订单日期", "date", aliases=["单据日期", "下单日期"]),
            _field("status", "订单状态", aliases=["状态"], note="草稿/待审批/已确认/已完成/已取消"),
            _field("tax_rate", "税率", "float", aliases=["税率(%)"]),
            _field("discount_amount", "优惠金额", "float", aliases=["折扣金额"]),
            _field("remark", "备注"),
            _field("sku", "商品编码", required=True, aliases=["SKU", "物料编码", "产品编码"]),
            _field("product_name", "商品名称", aliases=["物料名称", "品名"]),
            _field("quantity", "数量", "int", required=True),
            _field("unit_price", "单价", "float", required=True, aliases=["销售单价"]),
            _field("delivered_qty", "已出库数量", "int", aliases=["已发货数量"]),
            _field("returned_qty", "已退货数量", "int"),
            _field("remaining_qty", "剩余数量", "int", aliases=["未完成数量"]),
        ],
        "sample": [["SO-H-001", "示例客户有限公司", "2025-12-01", "已完成", 13, 0, "历史迁移", "P0001", "示例成品", 10, 19.9, 10, 0, 0]],
    },
    "sales_order_item": {
        "label": "历史销售订单明细",
        "version": "1.0",
        "stage": "history",
        "permission": "sales:manage",
        "modes": ["archive", "connect"],
        "dependencies": ["sales_order", "product"],
        "notes": "用于向已导入或已存在的销售订单追加历史明细；校验原单存在、商品存在与数量。",
        "fields": [
            _field("order_no", "销售单号", required=True, aliases=["订单号", "原单号"]),
            _field("sku", "商品编码", required=True, aliases=["SKU", "物料编码"]),
            _field("product_name", "商品名称", aliases=["品名"]),
            _field("quantity", "数量", "int", required=True),
            _field("unit_price", "单价", "float", required=True),
            _field("delivered_qty", "已出库数量", "int"),
            _field("returned_qty", "已退货数量", "int"),
            _field("remaining_qty", "剩余数量", "int"),
        ],
        "sample": [["SO-H-001", "P0001", "示例成品", 10, 19.9, 10, 0, 0]],
    },
    "purchase_order": {
        "label": "历史采购订单（含明细）",
        "version": "1.0",
        "stage": "history",
        "permission": "purchase:manage",
        "modes": ["archive", "connect"],
        "dependencies": ["supplier", "material", "product"],
        "notes": "历史档案模式不触发入库/库存/财务；业务衔接模式用于未完成采购订单，校验供应商、商品、状态与剩余数量。",
        "fields": [
            _field("order_no", "采购单号", required=True, aliases=["订单号", "单据编号", "原单号"]),
            _field("supplier_name", "供应商名称", required=True, aliases=["供应商", "供应商全称"]),
            _field("order_date", "订单日期", "date", aliases=["单据日期"]),
            _field("status", "订单状态", aliases=["状态"], note="草稿/待审批/已下单/已入库/已取消"),
            _field("tax_rate", "税率", "float"),
            _field("remark", "备注"),
            _field("sku", "商品编码", required=True, aliases=["SKU", "物料编码"]),
            _field("product_name", "商品名称", aliases=["物料名称", "品名"]),
            _field("quantity", "数量", "int", required=True),
            _field("unit_price", "单价", "float", required=True, aliases=["采购单价"]),
            _field("received_qty", "已收货数量", "int", aliases=["已入库数量"]),
            _field("returned_qty", "已退货数量", "int"),
            _field("remaining_qty", "剩余数量", "int", aliases=["未完成数量"]),
        ],
        "sample": [["PO-H-001", "示例供应商有限公司", "2025-12-01", "已入库", 13, "历史迁移", "M0001", "示例原材料", 20, 8.5, 20, 0, 0]],
    },
    "purchase_order_item": {
        "label": "历史采购订单明细",
        "version": "1.0",
        "stage": "history",
        "permission": "purchase:manage",
        "modes": ["archive", "connect"],
        "dependencies": ["purchase_order", "material", "product"],
        "notes": "向已导入或已存在的采购订单追加历史明细。",
        "fields": [
            _field("order_no", "采购单号", required=True, aliases=["订单号", "原单号"]),
            _field("sku", "商品编码", required=True, aliases=["SKU", "物料编码"]),
            _field("product_name", "商品名称", aliases=["品名"]),
            _field("quantity", "数量", "int", required=True),
            _field("unit_price", "单价", "float", required=True),
            _field("received_qty", "已收货数量", "int"),
            _field("returned_qty", "已退货数量", "int"),
            _field("remaining_qty", "剩余数量", "int"),
        ],
        "sample": [["PO-H-001", "M0001", "示例原材料", 20, 8.5, 20, 0, 0]],
    },
    "production_order": {
        "label": "历史生产订单/工单",
        "version": "1.0",
        "stage": "history",
        "permission": "production:manage",
        "modes": ["archive", "connect"],
        "dependencies": ["product", "material", "warehouse", "bom"],
        "notes": "历史档案模式保存生产单、工单号、物料与领料/退料/完工数量，不重复记账；业务衔接模式创建未完工生产订单并校验 BOM 与仓库。",
        "fields": [
            _field("order_no", "生产单号", required=True, aliases=["工单号", "MO单号", "单据编号"]),
            _field("work_order_no", "工单号", aliases=["工单编号"]),
            _field("product_sku", "成品编码", required=True, aliases=["成品SKU", "产品编码", "物料编码"]),
            _field("product_name", "成品名称", aliases=["产品名称", "品名"]),
            _field("quantity", "生产数量", "int", required=True, aliases=["数量"]),
            _field("warehouse_code", "仓库编码", aliases=["仓库", "入库仓库"]),
            _field("status", "状态", aliases=["生产状态"], note="草稿/已下达/生产中/已完工/已取消"),
            _field("plan_start", "计划开始", "date"),
            _field("plan_end", "计划结束", "date"),
            _field("material_sku", "物料编码", aliases=["子件编码", "领料物料"]),
            _field("material_name", "物料名称"),
            _field("required_qty", "需求数量", "float", aliases=["用量"]),
            _field("issued_qty", "已领数量", "float", aliases=["领料数量"]),
            _field("returned_qty", "已退数量", "float", aliases=["退料数量"]),
            _field("completed_qty", "完工数量", "float", aliases=["已完工数量"]),
            _field("remark", "备注"),
        ],
        "sample": [["MO-H-001", "WO-H-001", "P0001", "示例成品", 10, "MAIN", "已完工", "2025-11-01", "2025-11-05", "M0001", "示例原材料", 20, 20, 0, 10, "历史生产档案"]],
    },
    "production_issue": {
        "label": "历史生产领料/退料/完工记录",
        "version": "1.0",
        "stage": "history",
        "permission": "production:manage",
        "modes": ["archive"],
        "dependencies": ["production_order", "product"],
        "notes": "仅历史档案模式：保存领料、退料、完工原始记录，不重复扣减或入库库存。",
        "fields": [
            _field("order_no", "生产单号", required=True, aliases=["工单号"]),
            _field("record_type", "记录类型", required=True, aliases=["类型"], note="领料/退料/完工"),
            _field("sku", "物料编码", aliases=["商品编码", "成品编码"]),
            _field("quantity", "数量", "float", required=True),
            _field("record_date", "发生日期", "date", aliases=["日期"]),
            _field("remark", "备注"),
        ],
        "sample": [["MO-H-001", "领料", "M0001", 20, "2025-11-02", "历史领料档案"]],
    },
    "opening_receivable": {
        "label": "应收账款期初",
        "version": "1.0",
        "stage": "finance_opening",
        "permission": "finance:manage",
        "modes": ["both"],
        "dependencies": ["customer"],
        "notes": "按客户写入 OpeningBalance 期初应收；覆盖不累加；需财务确认后生效。",
        "fields": [
            _field("customer_name", "客户名称", required=True, aliases=["客户", "客户全称"]),
            _field("amount", "期初应收金额", "float", required=True, aliases=["金额", "期初余额"]),
            _field("balance_date", "期初日期", "date", aliases=["日期", "应收日期"]),
            _field("remark", "备注"),
        ],
        "sample": [["示例客户有限公司", 12000, "2026-01-01", "期初应收"]],
    },
    "opening_payable": {
        "label": "应付账款期初",
        "version": "1.0",
        "stage": "finance_opening",
        "permission": "finance:manage",
        "modes": ["both"],
        "dependencies": ["supplier"],
        "notes": "按供应商写入 OpeningBalance 期初应付；覆盖不累加；需财务确认后生效。",
        "fields": [
            _field("supplier_name", "供应商名称", required=True, aliases=["供应商", "供应商全称"]),
            _field("amount", "期初应付金额", "float", required=True, aliases=["金额", "期初余额"]),
            _field("balance_date", "期初日期", "date", aliases=["日期", "应付日期"]),
            _field("remark", "备注"),
        ],
        "sample": [["示例供应商有限公司", 30000, "2026-01-01", "期初应付"]],
    },
    "account_opening": {
        "label": "会计科目期初余额",
        "version": "1.0",
        "stage": "finance_opening",
        "permission": "finance:manage",
        "modes": ["both"],
        "dependencies": [],
        "notes": "科目必须来自系统预置会计科目，不允许 AI 编造科目；整批借贷必须平衡；先导入为 draft，需财务权限确认后才生成正式期初凭证。",
        "fields": [
            _field("account_code", "科目编码", required=True, aliases=["科目代码", "会计科目编码"]),
            _field("account_name", "科目名称", aliases=["科目", "会计科目"]),
            _field("period", "期间", required=True, aliases=["会计期间", "余额期间"], note="YYYY-MM"),
            _field("debit", "借方期初", "float", aliases=["借方余额", "期初借方"]),
            _field("credit", "贷方期初", "float", aliases=["贷方余额", "期初贷方"]),
            _field("aux_type", "辅助核算类型", aliases=["辅助类型"], note="customer/supplier"),
            _field("aux_name", "辅助核算名称", aliases=["辅助核算", "往来单位"]),
            _field("remark", "备注"),
        ],
        "sample": [["1002", "银行存款", "2026-01", 50000, 0, "", "", "期初银行存款"], ["2001", "短期借款", "2026-01", 0, 50000, "", "", "期初借款"]],
    },
    "opening_advance_receipt": {
        "label": "预收款期初",
        "version": "1.0",
        "stage": "finance_opening",
        "permission": "finance:manage",
        "modes": ["both"],
        "dependencies": ["customer"],
        "notes": "预收款作为科目 2203 预收账款期初，保留客户辅助核算；需财务确认并生成期初凭证。",
        "fields": [
            _field("customer_name", "客户名称", required=True, aliases=["客户"]),
            _field("amount", "预收金额", "float", required=True, aliases=["金额"]),
            _field("period", "期间", required=True, aliases=["会计期间"], note="YYYY-MM"),
            _field("remark", "备注"),
        ],
        "sample": [["示例客户有限公司", 5000, "2026-01", "期初预收"]],
    },
    "opening_advance_payment": {
        "label": "预付款期初",
        "version": "1.0",
        "stage": "finance_opening",
        "permission": "finance:manage",
        "modes": ["both"],
        "dependencies": ["supplier"],
        "notes": "预付款作为科目 1123 预付账款期初，保留供应商辅助核算；需财务确认并生成期初凭证。",
        "fields": [
            _field("supplier_name", "供应商名称", required=True, aliases=["供应商"]),
            _field("amount", "预付金额", "float", required=True, aliases=["金额"]),
            _field("period", "期间", required=True, aliases=["会计期间"], note="YYYY-MM"),
            _field("remark", "备注"),
        ],
        "sample": [["示例供应商有限公司", 8000, "2026-01", "期初预付"]],
    },
}

TEMPLATE_ORDER = [
    "customer", "supplier", "product", "material", "warehouse", "location", "bom", "opening_stock",
    "sales_order", "sales_order_item", "purchase_order", "purchase_order_item", "production_order", "production_issue",
    "opening_receivable", "opening_payable", "account_opening", "opening_advance_receipt", "opening_advance_payment",
]


def get_template(import_type: str) -> Optional[dict]:
    return TEMPLATES.get(import_type)


def field_keys(import_type: str) -> List[str]:
    meta = get_template(import_type)
    return [field["key"] for field in meta["fields"]] if meta else []


def field_map(import_type: str) -> Dict[str, dict]:
    meta = get_template(import_type)
    return {field["key"]: field for field in meta["fields"]} if meta else {}


def required_fields(import_type: str) -> List[str]:
    meta = get_template(import_type)
    return [field["key"] for field in meta["fields"] if field.get("required")] if meta else []


def serialize_template(import_type: str) -> dict:
    meta = TEMPLATES[import_type]
    return {
        "import_type": import_type,
        "label": meta["label"],
        "version": meta["version"],
        "stage": meta["stage"],
        "permission": meta["permission"],
        "modes": meta["modes"],
        "dependencies": meta["dependencies"],
        "notes": meta["notes"],
        "fields": meta["fields"],
        "columns": [field["label"] for field in meta["fields"]],
        "sample": meta["sample"],
    }


def list_templates() -> List[dict]:
    return [serialize_template(key) for key in TEMPLATE_ORDER if key in TEMPLATES]


def build_template_bytes(import_type: str) -> bytes:
    meta = TEMPLATES[import_type]
    wb = Workbook()
    ws = wb.active
    ws.title = meta["label"][:31]
    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(color="FFFFFF", bold=True)
    for index, field in enumerate(meta["fields"], start=1):
        cell = ws.cell(row=1, column=index, value=field["label"])
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[get_column_letter(index)].width = max(14, min(28, len(field["label"]) * 2 + 6))
    for row_index, sample in enumerate(meta["sample"], start=2):
        for col_index, value in enumerate(sample, start=1):
            ws.cell(row=row_index, column=col_index, value=value)
    ws.freeze_panes = "A2"
    guide = wb.create_sheet("填写说明")
    guide.append(["字段", "是否必填", "类型", "说明", "可识别别名"])
    for field in meta["fields"]:
        guide.append([
            field["label"],
            "是" if field.get("required") else "否",
            field.get("type", "text"),
            field.get("note", ""),
            " / ".join(field.get("aliases", [])),
        ])
    guide.append([])
    guide.append(["模板说明", meta["notes"]])
    guide.append(["模板版本", meta["version"]])
    for index in range(1, 6):
        guide.column_dimensions[get_column_letter(index)].width = 22 if index != 4 else 46
    from io import BytesIO

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
