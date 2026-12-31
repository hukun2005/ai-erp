"""企业迁移各业务类型的真实导入器。

原则：
- 主数据/库存/财务尽量复用既有业务服务与模型，不直接篡改汇总数；
- 历史档案模式只保存档案与可查询历史，不重放库存/财务/审批；
- 业务衔接模式只创建未完成单据，不重复执行历史动作；
- 所有写入都在批次事务/保存点内，失败行记录原因，可重试与回滚。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import (
    Account,
    BillOfMaterials,
    BomItem,
    BomItemSubstitute,
    Customer,
    MigrationArchiveRecord,
    MigrationBatch,
    OpeningAccountBalance,
    OpeningBalance,
    Product,
    ProductionMaterial,
    ProductionOrder,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesOrder,
    SalesOrderItem,
    StockBalance,
    StockReservation,
    StorageLocation,
    Supplier,
    UnitConversion,
    User,
    Warehouse,
)
from .. import gl as gl_service
from .. import stock as stock_service
from . import templates

ARCHIVE_PREFIX = "[迁移历史档案] "


@dataclass
class ImportContext:
    db: Session
    batch: MigrationBatch
    user: User
    tenant_id: str
    options: dict = field(default_factory=dict)
    created: List[dict] = field(default_factory=list)
    lookup_cache: dict = field(default_factory=dict)

    def remember(self, entity_type: str, entity_id: Optional[int], label: str, extra: Optional[dict] = None):
        item = {"entity_type": entity_type, "entity_id": entity_id, "label": label}
        if extra:
            item.update(extra)
        self.created.append(item)


def _s(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _float(value, field_name: str, default: Optional[float] = None) -> Optional[float]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} 不是有效数字：{value}") from exc


def _int(value, field_name: str, default: Optional[int] = None) -> Optional[int]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    number = _float(value, field_name)
    if number is None:
        return default
    if abs(number - round(number)) > 1e-6:
        raise ValueError(f"{field_name} 必须为整数：{value}")
    return int(round(number))


def _date(value, field_name: str) -> Optional[datetime]:
    text = _s(value)
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    raise ValueError(f"{field_name} 日期格式无法识别：{value}（请使用 YYYY-MM-DD）")


def _bool(value, default: bool = False) -> bool:
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "y", "是", "启用", "有")


def _required(values: dict, keys: List[str]) -> None:
    labels = {f["key"]: f["label"] for f in templates.field_map(values.get("__import_type__", ""))}
    missing = [key for key in keys if not _s(values.get(key))]
    if missing:
        raise ValueError("缺少必填项：" + "、".join(labels.get(k, k) for k in missing))


def _check_required(values: dict, import_type: str) -> None:
    missing = [key for key in templates.required_fields(import_type) if not _s(values.get(key))]
    if missing:
        labels = templates.field_map(import_type)
        raise ValueError("缺少必填项：" + "、".join(labels[k]["label"] for k in missing))


def _find_customer(db: Session, name: str) -> Optional[Customer]:
    return db.scalar(select(Customer).where(Customer.name == name))


def _find_supplier(db: Session, name: str) -> Optional[Supplier]:
    return db.scalar(select(Supplier).where(Supplier.name == name))


def _find_product(db: Session, sku: str = "", name: str = "") -> Optional[Product]:
    if sku:
        product = db.scalar(select(Product).where(Product.sku == sku))
        if product:
            return product
    if name:
        return db.scalar(select(Product).where(Product.name == name))
    return None


def _find_warehouse(db: Session, code_or_name: str = "") -> Optional[Warehouse]:
    text = _s(code_or_name)
    if not text:
        return None
    return db.scalar(select(Warehouse).where((Warehouse.code == text) | (Warehouse.name == text)))


def _find_location(db: Session, warehouse_id: int, code_or_name: str = "") -> Optional[StorageLocation]:
    text = _s(code_or_name)
    if not text:
        return None
    return db.scalar(
        select(StorageLocation).where(
            StorageLocation.warehouse_id == warehouse_id,
            (StorageLocation.code == text) | (StorageLocation.name == text),
        )
    )


def _convert_unit(db: Session, product: Product, unit: str, quantity: float) -> Tuple[float, str]:
    unit = _s(unit) or product.unit or ""
    if not unit or unit == product.unit:
        return quantity, ""
    if not product.unit_group_id:
        raise ValueError(f"商品 {product.sku} 单位「{unit}」与基本单位「{product.unit}」不一致，且未配置单位换算组")
    conversion = db.scalar(
        select(UnitConversion).where(
            UnitConversion.group_id == product.unit_group_id,
            UnitConversion.unit_name == unit,
            UnitConversion.is_active == True,  # noqa: E712
        )
    )
    if not conversion or float(conversion.factor or 0) <= 0:
        raise ValueError(f"商品 {product.sku} 单位「{unit}」缺少有效单位换算，无法换算为「{product.unit}」")
    return round(quantity * float(conversion.factor), 6), unit


def _result(row_no: int, status: str, message: str = "", entity_type: str = "", entity_id: Optional[int] = None, data: Optional[dict] = None) -> dict:
    return {
        "row_no": row_no,
        "status": status,
        "message": message,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "data": data or {},
    }


def _cache(ctx: ImportContext, key: str, loader):
    if key not in ctx.lookup_cache:
        ctx.lookup_cache[key] = loader()
    return ctx.lookup_cache[key]


# ---------------- 基础资料 ----------------
def import_customer(ctx: ImportContext, row_no: int, values: dict) -> dict:
    _check_required(values, "customer")
    name = _s(values.get("name"))
    db = ctx.db
    # 所有字段先校验再写库，保证无逐行保存点时失败行不会留下半成品数据
    credit_limit = _float(values.get("credit_limit"), "信用额度", 0) or 0
    amount = _float(values.get("opening_receivable"), "期初应收")
    balance_date = None
    if amount is not None and amount > 0:
        balance_date = _date(values.get("opening_receivable_date"), "期初应收日期") or datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    cache = _cache(ctx, "customers", lambda: {row[0]: row[1] for row in db.query(Customer.name, Customer.id).all()})
    if name in cache:
        return _result(row_no, "skipped", f"客户「{name}」已存在，已跳过", "customer", cache[name], {"name": name})
    customer = Customer(
        name=name,
        credit_code=_s(values.get("credit_code")),
        contact=_s(values.get("contact")),
        phone=_s(values.get("phone")),
        email=_s(values.get("email")),
        address=_s(values.get("address")),
        level=_s(values.get("level")) or "B",
        credit_limit=credit_limit,
        remark=_s(values.get("remark")),
        owner=ctx.user.username,
    )
    db.add(customer)
    db.flush()
    cache[name] = customer.id
    ctx.remember("customer", customer.id, f"客户 {name}")
    message = ""
    if amount is not None and amount > 0:
        existing_opening = db.scalar(
            select(OpeningBalance).where(OpeningBalance.partner_type == "customer", OpeningBalance.partner_id == customer.id)
        )
        if existing_opening:
            existing_opening.amount = round(amount, 2)
            existing_opening.balance_date = balance_date
            existing_opening.remark = "客户期初应收"
            existing_opening.updated_at = datetime.now()
        else:
            db.add(OpeningBalance(partner_type="customer", partner_id=customer.id, amount=round(amount, 2), balance_date=balance_date, remark="客户期初应收", created_by=ctx.user.username))
        message = f"已写入期初应收 {amount:g}"
    return _result(row_no, "success", message, "customer", customer.id, {"name": name})


def import_supplier(ctx: ImportContext, row_no: int, values: dict) -> dict:
    _check_required(values, "supplier")
    name = _s(values.get("name"))
    db = ctx.db
    amount = _float(values.get("opening_payable"), "期初应付")
    balance_date = None
    if amount is not None and amount > 0:
        balance_date = _date(values.get("opening_payable_date"), "期初应付日期") or datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    cache = _cache(ctx, "suppliers", lambda: {row[0]: row[1] for row in db.query(Supplier.name, Supplier.id).all()})
    if name in cache:
        return _result(row_no, "skipped", f"供应商「{name}」已存在，已跳过", "supplier", cache[name], {"name": name})
    supplier = Supplier(
        name=name,
        credit_code=_s(values.get("credit_code")),
        contact=_s(values.get("contact")),
        phone=_s(values.get("phone")),
        email=_s(values.get("email")),
        address=_s(values.get("address")),
        supply_category=_s(values.get("supply_category")),
        remark=_s(values.get("remark")),
    )
    db.add(supplier)
    db.flush()
    cache[name] = supplier.id
    ctx.remember("supplier", supplier.id, f"供应商 {name}")
    message = ""
    if amount is not None and amount > 0:
        existing_opening = db.scalar(
            select(OpeningBalance).where(OpeningBalance.partner_type == "supplier", OpeningBalance.partner_id == supplier.id)
        )
        if existing_opening:
            existing_opening.amount = round(amount, 2)
            existing_opening.balance_date = balance_date
            existing_opening.remark = "供应商期初应付"
            existing_opening.updated_at = datetime.now()
        else:
            db.add(OpeningBalance(partner_type="supplier", partner_id=supplier.id, amount=round(amount, 2), balance_date=balance_date, remark="供应商期初应付", created_by=ctx.user.username))
        message = f"已写入期初应付 {amount:g}"
    return _result(row_no, "success", message, "supplier", supplier.id, {"name": name})


def _import_product(ctx: ImportContext, row_no: int, values: dict, default_type: str = "finished_good") -> dict:
    import_type = "material" if default_type == "raw_material" else "product"
    _check_required(values, import_type)
    sku = _s(values.get("sku"))
    name = _s(values.get("name"))
    db = ctx.db
    cache = _cache(ctx, "products", lambda: {row[0]: row[1] for row in db.query(Product.sku, Product.id).all()})
    if sku in cache:
        return _result(row_no, "skipped", f"商品编码「{sku}」已存在，已跳过", "product", cache[sku], {"sku": sku})
    type_text = _s(values.get("product_type"))
    type_map = {"成品": "finished_good", "半成品": "semi_finished", "原材料": "raw_material", "物料": "raw_material", "finished_good": "finished_good", "raw_material": "raw_material", "semi_finished": "semi_finished"}
    product_type = type_map.get(type_text, default_type)
    if type_text and type_text not in type_map:
        raise ValueError(f"物料类型无法识别：{type_text}（支持 成品/原材料/半成品）")
    product = Product(
        sku=sku,
        name=name,
        category=_s(values.get("category")) or "默认分类",
        product_type=product_type,
        unit=_s(values.get("unit")) or "件",
        spec=_s(values.get("spec")),
        barcode=_s(values.get("barcode")),
        cost_price=_float(values.get("cost_price"), "成本价", 0) or 0,
        sale_price=_float(values.get("sale_price"), "销售价", 0) or 0,
        safety_stock=_int(values.get("safety_stock"), "安全库存", 0) or 0,
        batch_managed=_bool(values.get("batch_managed")),
        serial_managed=_bool(values.get("serial_managed")),
        is_active=True,
    )
    db.add(product)
    db.flush()
    cache[sku] = product.id
    ctx.remember("product", product.id, f"商品 {sku} {name}")
    return _result(row_no, "success", "", "product", product.id, {"sku": sku, "name": name})


def import_product(ctx: ImportContext, row_no: int, values: dict) -> dict:
    return _import_product(ctx, row_no, values, "finished_good")


def import_material(ctx: ImportContext, row_no: int, values: dict) -> dict:
    return _import_product(ctx, row_no, values, "raw_material")


def import_warehouse(ctx: ImportContext, row_no: int, values: dict) -> dict:
    _check_required(values, "warehouse")
    code = _s(values.get("code"))
    name = _s(values.get("name"))
    db = ctx.db
    address = _s(values.get("address"))
    manager = _s(values.get("manager"))
    is_active = _bool(values.get("is_active"), True)
    requested_default = _bool(values.get("is_default"), False)
    cache = _cache(ctx, "warehouse_keys", lambda: {
        key: row_id
        for row in db.query(Warehouse.code, Warehouse.name, Warehouse.id).all()
        for key in (row[0], row[1])
        if key
    })
    existing_id = cache.get(code) or cache.get(name)
    if existing_id:
        return _result(row_no, "skipped", f"仓库「{code}」已存在，已跳过", "warehouse", existing_id, {"code": code})
    has_any = _cache(ctx, "warehouse_has_any", lambda: db.query(Warehouse).count() > 0)
    warehouse = Warehouse(
        code=code,
        name=name,
        address=address,
        manager=manager,
        is_default=requested_default or not has_any,
        is_active=is_active,
    )
    if warehouse.is_default:
        db.query(Warehouse).update({Warehouse.is_default: False})
    db.add(warehouse)
    db.flush()
    cache[code] = warehouse.id
    if name:
        cache[name] = warehouse.id
    ctx.lookup_cache["warehouse_has_any"] = True
    ctx.remember("warehouse", warehouse.id, f"仓库 {code}")
    return _result(row_no, "success", "", "warehouse", warehouse.id, {"code": code})


def import_location(ctx: ImportContext, row_no: int, values: dict) -> dict:
    _check_required(values, "location")
    db = ctx.db
    code = _s(values.get("code"))
    wh_text = _s(values.get("warehouse_code"))
    if not wh_text:
        raise ValueError("缺少仓库编码")
    warehouse = _find_warehouse(db, wh_text)
    if not warehouse:
        raise ValueError(f"仓库「{wh_text}」不存在，请先导入仓库资料")
    existing = _find_location(db, warehouse.id, code)
    if existing:
        return _result(row_no, "skipped", f"库位「{code}」已存在，已跳过", "location", existing.id, {"code": code})
    location = StorageLocation(
        warehouse_id=warehouse.id,
        code=code,
        name=_s(values.get("name")) or code,
        is_active=_bool(values.get("is_active"), True),
    )
    db.add(location)
    db.flush()
    ctx.remember("location", location.id, f"库位 {warehouse.code}/{code}")
    return _result(row_no, "success", "", "location", location.id, {"warehouse_id": warehouse.id, "code": code})


# ---------------- BOM ----------------
def import_bom(ctx: ImportContext, rows: List[Tuple[int, dict]]) -> List[dict]:
    db = ctx.db
    results: Dict[int, dict] = {}
    groups: Dict[str, List[Tuple[int, dict]]] = {}
    for row_no, values in rows:
        key = _s(values.get("bom_no")) or f"{_s(values.get('parent_sku'))}::{_s(values.get('version')) or 'V1'}"
        groups.setdefault(key, []).append((row_no, values))

    # 构建全局 BOM 图用于循环检测：已有 BOM + 本批新 BOM
    graph: Dict[int, set] = {}
    for bom in db.scalars(select(BillOfMaterials)).all():
        for item in bom.items:
            graph.setdefault(bom.product_id, set()).add(item.product_id)

    pending_groups = []
    for key, group in groups.items():
        try:
            parent_sku = _s(group[0][1].get("parent_sku"))
            if not parent_sku:
                raise ValueError("缺少父物料编码")
            parent = db.scalar(select(Product).where(Product.sku == parent_sku))
            if not parent:
                raise ValueError(f"父物料「{parent_sku}」不存在，请先导入商品/物料资料")
            bom_no = _s(group[0][1].get("bom_no")) or f"BOM-{parent_sku}-{_s(group[0][1].get('version')) or 'V1'}"
            version = _s(group[0][1].get("version")) or "V1"
            existing_bom = db.scalar(select(BillOfMaterials).where(BillOfMaterials.bom_no == bom_no))
            if existing_bom:
                for row_no, _ in group:
                    results[row_no] = _result(row_no, "skipped", f"BOM「{bom_no}」已存在，已跳过", "bom", existing_bom.id)
                continue
            items = []
            for row_no, values in group:
                child_sku = _s(values.get("child_sku"))
                if not child_sku:
                    raise ValueError("缺少子物料编码")
                child = db.scalar(select(Product).where(Product.sku == child_sku))
                if not child:
                    raise ValueError(f"子物料「{child_sku}」不存在，请先导入商品/物料资料")
                if child.id == parent.id:
                    raise ValueError(f"BOM 循环引用：物料「{parent_sku}」不能引用自身")
                qty = _float(values.get("quantity"), "用量")
                if qty is None or qty <= 0:
                    raise ValueError("用量必须大于 0")
                qty, _unit = _convert_unit(db, child, _s(values.get("unit")), qty)
                loss = _float(values.get("loss_rate"), "损耗率", 0) or 0
                if loss < 0 or loss >= 100:
                    raise ValueError(f"损耗率必须在 0 到 100 之间：{loss}")
                substitute = None
                sub_sku = _s(values.get("substitute_sku"))
                if sub_sku:
                    sub_product = db.scalar(select(Product).where(Product.sku == sub_sku))
                    if not sub_product:
                        raise ValueError(f"替代料「{sub_sku}」不存在")
                    ratio = _float(values.get("substitute_ratio"), "替代用量比例", 1) or 1
                    if ratio <= 0:
                        raise ValueError("替代用量比例必须大于 0")
                    substitute = (sub_product, ratio)
                items.append({
                    "row_no": row_no,
                    "child": child,
                    "quantity": round(qty, 6),
                    "unit": child.unit or _s(values.get("unit")),
                    "loss_rate": round(loss / 100, 6),
                    "remark": _s(values.get("remark")),
                    "substitute": substitute,
                })
            base_qty = _float(group[0][1].get("base_qty"), "基础数量", 1) or 1
            if base_qty <= 0:
                raise ValueError("基础数量必须大于 0")
            pending_groups.append((key, group, parent, bom_no, version, base_qty, items))
        except ValueError as exc:
            for row_no, _ in group:
                results[row_no] = _result(row_no, "failed", str(exc))

    # 将本批候选加入图做循环检测
    for _key, _group, parent, _bom_no, _version, _base_qty, items in pending_groups:
        edges = graph.setdefault(parent.id, set())
        for item in items:
            edges.add(item["child"].id)

    def has_cycle(start_id: int) -> bool:
        visited = set()
        stack = [(start_id, {start_id})]
        while stack:
            node, path = stack.pop()
            for nxt in graph.get(node, set()):
                if nxt in path:
                    return True
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append((nxt, path | {nxt}))
        return False

    for key, group, parent, bom_no, version, base_qty, items in pending_groups:
        if has_cycle(parent.id):
            for row_no, _ in group:
                results[row_no] = _result(row_no, "failed", f"BOM「{bom_no}」存在循环引用，已拒绝导入")
            continue
        try:
            bom = BillOfMaterials(
                bom_no=bom_no,
                product_id=parent.id,
                name=f"{parent.name} BOM",
                version=version,
                base_qty=base_qty,
                status="draft",
                audit_status="draft",
                bom_type="standard",
                remark="企业初始化 BOM 导入（草稿，需审核）",
                created_by=ctx.user.username,
            )
            db.add(bom)
            db.flush()
            for seq, item in enumerate(items, start=1):
                bom_item = BomItem(
                    bom_id=bom.id,
                    product_id=item["child"].id,
                    quantity=item["quantity"],
                    remark=item["remark"],
                    seq=seq,
                    unit=item["unit"],
                    loss_rate=item["loss_rate"],
                )
                db.add(bom_item)
                db.flush()
                if item["substitute"]:
                    sub_product, ratio = item["substitute"]
                    db.add(BomItemSubstitute(bom_item_id=bom_item.id, product_id=sub_product.id, usage_ratio=ratio, priority=1, is_active=True))
            ctx.remember("bom", bom.id, f"BOM {bom_no}")
            for item in items:
                results[item["row_no"]] = _result(item["row_no"], "success", "BOM 已创建为草稿，需审核后生效", "bom", bom.id, {"bom_no": bom_no})
        except Exception as exc:  # noqa: BLE001
            for row_no, _ in group:
                results[row_no] = _result(row_no, "failed", f"BOM 导入失败：{exc}")
    return [results[row_no] for row_no, _ in rows]


# ---------------- 库存期初 ----------------
def import_opening_stock(ctx: ImportContext, row_no: int, values: dict) -> dict:
    _check_required(values, "opening_stock")
    db = ctx.db
    sku = _s(values.get("sku"))
    product = _find_product(db, sku, _s(values.get("product_name")))
    if not product:
        raise ValueError(f"商品/物料「{sku}」不存在，请先导入商品资料")
    quantity = _int(values.get("quantity"), "库存数量")
    if quantity is None or quantity < 0:
        raise ValueError("库存数量不能为负数")
    if quantity == 0:
        raise ValueError("库存数量必须大于 0")
    wh_text = _s(values.get("warehouse_code"))
    if wh_text:
        warehouse = _find_warehouse(db, wh_text)
        if not warehouse:
            raise ValueError(f"仓库「{wh_text}」不存在，请先导入仓库资料")
    else:
        try:
            warehouse = stock_service.default_warehouse(db)
        except HTTPException as exc:
            raise ValueError(str(exc.detail)) from exc
    loc_text = _s(values.get("location_code"))
    if loc_text:
        location = _find_location(db, warehouse.id, loc_text)
        if not location:
            raise ValueError(f"库位「{loc_text}」在仓库「{warehouse.code}」下不存在，请先导入库位资料")
    else:
        try:
            location = stock_service.default_location(db, warehouse)
        except HTTPException as exc:
            raise ValueError(str(exc.detail)) from exc
    batch_no = _s(values.get("batch_no"))
    if product.batch_managed and not batch_no:
        raise ValueError(f"商品「{product.sku}」启用批次管理，必须提供批次号，系统不会编造批次")
    frozen = _int(values.get("frozen_qty"), "冻结数量", 0) or 0
    reserved = _int(values.get("reserved_qty"), "预留数量", 0) or 0
    if frozen < 0 or reserved < 0:
        raise ValueError("冻结/预留数量不能为负数")
    if frozen + reserved > quantity:
        raise ValueError(f"冻结 {frozen} + 预留 {reserved} 超过库存数量 {quantity}")
    available_input = _int(values.get("available_qty"), "可用数量")
    expected_available = quantity - frozen - reserved
    if available_input is not None and available_input != expected_available:
        raise ValueError(f"可用数量 {available_input} 与 库存数量-冻结-预留={expected_available} 不一致")
    unit_cost = _float(values.get("unit_cost"), "库存成本")
    amount = _float(values.get("amount"), "库存金额")
    if unit_cost is None:
        if amount is not None and quantity > 0:
            unit_cost = round(amount / quantity, 4)
        else:
            raise ValueError("缺少库存成本与库存金额，系统不会编造历史成本")
    if unit_cost < 0:
        raise ValueError("库存成本不能为负数")
    if amount is not None and abs(round(quantity * unit_cost, 2) - round(amount, 2)) > 0.05:
        raise ValueError(f"库存金额 {amount} 与 数量×成本={round(quantity * unit_cost, 2)} 不一致")
    expiry_date = _date(values.get("expiry_date"), "有效期")
    existing_balance = db.scalar(
        select(StockBalance).where(
            StockBalance.product_id == product.id,
            StockBalance.warehouse_id == warehouse.id,
            StockBalance.location_id == location.id,
            StockBalance.batch_no == batch_no,
        )
    )
    if existing_balance and existing_balance.quantity > 0:
        raise ValueError(f"商品「{product.sku}」在 {warehouse.code}/{location.code} 批次「{batch_no or '无'}」已有库存 {existing_balance.quantity}，禁止重复导入期初库存")
    try:
        stock_service.apply_stock_change(
            db,
            product,
            "in",
            quantity,
            warehouse_id=warehouse.id,
            location_id=location.id,
            batch_no=batch_no,
            expiry_date=expiry_date,
            reason=f"企业初始化期初库存导入，批次 {ctx.batch.batch_no}",
            biz_type="期初库存",
            ref_no=ctx.batch.batch_no,
            username=ctx.user.username,
            unit_cost=unit_cost,
        )
    except HTTPException as exc:
        raise ValueError(str(exc.detail)) from exc
    balance = db.scalar(
        select(StockBalance).where(
            StockBalance.product_id == product.id,
            StockBalance.warehouse_id == warehouse.id,
            StockBalance.location_id == location.id,
            StockBalance.batch_no == batch_no,
        )
    )
    if balance and frozen:
        balance.frozen_qty = int(balance.frozen_qty or 0) + frozen
    reservation = None
    if reserved:
        reservation = StockReservation(
            product_id=product.id,
            order_type="opening",
            order_id=ctx.batch.id,
            order_no=ctx.batch.batch_no,
            quantity=reserved,
            status="active",
            created_by=ctx.user.username,
        )
        db.add(reservation)
        db.flush()
    ctx.remember("opening_stock", product.id, f"期初库存 {product.sku} {quantity}", {
        "warehouse_id": warehouse.id,
        "location_id": location.id,
        "batch_no": batch_no,
        "quantity": quantity,
        "frozen_qty": frozen,
        "reserved_qty": reserved,
        "reservation_id": reservation.id if reservation else None,
        "unit_cost": unit_cost,
    })
    return _result(row_no, "success", f"已通过库存服务入库并生成流水，数量 {quantity}", "opening_stock", product.id, {
        "product_id": product.id,
        "warehouse_id": warehouse.id,
        "location_id": location.id,
        "batch_no": batch_no,
        "quantity": quantity,
        "frozen_qty": frozen,
        "reserved_qty": reserved,
        "reservation_id": reservation.id if reservation else None,
    })


# ---------------- 历史业务 ----------------
SALES_STATUS_MAP = {"草稿": "draft", "待审批": "pending", "待审核": "pending", "已确认": "confirmed", "已完成": "completed", "已取消": "cancelled", "draft": "draft", "pending": "pending", "confirmed": "confirmed", "completed": "completed", "cancelled": "cancelled"}
PURCHASE_STATUS_MAP = {"草稿": "draft", "待审批": "pending", "已下单": "ordered", "已入库": "received", "已取消": "cancelled", "draft": "draft", "pending": "pending", "ordered": "ordered", "received": "received", "cancelled": "cancelled"}
PRODUCTION_STATUS_MAP = {"草稿": "draft", "已下达": "released", "生产中": "in_progress", "已完工": "completed", "已取消": "cancelled", "draft": "draft", "released": "released", "in_progress": "in_progress", "completed": "completed", "cancelled": "cancelled"}


def _archive_record(ctx: ImportContext, entity_type: str, entity_id: Optional[int], doc_no: str, doc_date: Optional[datetime], payload: dict) -> None:
    ctx.db.add(MigrationArchiveRecord(
        tenant_id=ctx.tenant_id,
        batch_id=ctx.batch.id,
        entity_type=entity_type,
        entity_id=entity_id,
        doc_no=doc_no[:60],
        doc_date=doc_date,
        payload_json=json.dumps(payload, ensure_ascii=False, default=str),
    ))


def _import_sales_order(ctx: ImportContext, rows: List[Tuple[int, dict]]) -> List[dict]:
    db = ctx.db
    results: Dict[int, dict] = {}
    groups: Dict[str, List[Tuple[int, dict]]] = {}
    for row_no, values in rows:
        key = _s(values.get("order_no"))
        groups.setdefault(key, []).append((row_no, values))
    for order_no, group in groups.items():
        try:
            if not order_no:
                raise ValueError("缺少销售单号")
            first = group[0][1]
            customer_name = _s(first.get("customer_name"))
            if not customer_name:
                raise ValueError("缺少客户名称")
            customer = _find_customer(db, customer_name)
            if not customer:
                raise ValueError(f"客户「{customer_name}」不存在，请先导入客户资料")
            existing = db.scalar(select(SalesOrder).where(SalesOrder.order_no == order_no))
            if existing:
                for row_no, _ in group:
                    results[row_no] = _result(row_no, "skipped", f"销售单号「{order_no}」已存在，已跳过", "sales_order", existing.id)
                continue
            raw_status = _s(first.get("status")) or "已完成"
            status = SALES_STATUS_MAP.get(raw_status)
            if not status:
                raise ValueError(f"销售订单状态无法识别：{raw_status}")
            mode = ctx.batch.data_mode
            if mode == "connect" and status not in ("draft", "pending", "confirmed"):
                raise ValueError("业务衔接模式仅支持未完成的销售订单（草稿/待审批/已确认）")
            order_date = _date(first.get("order_date"), "订单日期") or datetime.now()
            tax_rate = _float(first.get("tax_rate"), "税率", 0) or 0
            discount = _float(first.get("discount_amount"), "优惠金额", 0) or 0
            items = []
            total = 0.0
            archive_items = []
            for row_no, values in group:
                sku = _s(values.get("sku"))
                if not sku:
                    raise ValueError("缺少商品编码")
                product = _find_product(db, sku, _s(values.get("product_name")))
                if not product:
                    raise ValueError(f"商品「{sku}」不存在，请先导入商品资料")
                qty = _int(values.get("quantity"), "数量")
                if qty is None or qty <= 0:
                    raise ValueError("销售数量必须大于 0")
                price = _float(values.get("unit_price"), "单价")
                if price is None or price < 0:
                    raise ValueError("销售单价不能为负数")
                delivered = _int(values.get("delivered_qty"), "已出库数量", 0) or 0
                returned = _int(values.get("returned_qty"), "已退货数量", 0) or 0
                remaining = _int(values.get("remaining_qty"), "剩余数量")
                if delivered < 0 or returned < 0:
                    raise ValueError("已出库/已退货数量不能为负数")
                if delivered + returned > qty:
                    raise ValueError(f"商品 {sku} 已出库 {delivered} + 已退货 {returned} 超过订单数量 {qty}")
                computed_remaining = qty - delivered - returned
                if remaining is not None and remaining != computed_remaining:
                    raise ValueError(f"商品 {sku} 剩余数量 {remaining} 与 数量-已出库-已退货={computed_remaining} 不一致")
                if mode == "connect" and computed_remaining <= 0:
                    raise ValueError(f"商品 {sku} 已无剩余数量，请使用历史档案模式")
                order_qty = computed_remaining if mode == "connect" else qty
                amount = round(order_qty * price, 2)
                total += amount
                items.append({"product": product, "quantity": order_qty, "unit_price": price, "amount": amount})
                archive_items.append({"row_no": row_no, "sku": sku, "quantity": qty, "unit_price": price, "delivered_qty": delivered, "returned_qty": returned, "remaining_qty": computed_remaining})
            remark = _s(first.get("remark"))
            if mode == "archive":
                remark = ARCHIVE_PREFIX + remark
            order = SalesOrder(
                order_no=order_no,
                customer_id=customer.id,
                status=status,
                order_date=order_date,
                total_amount=round(total, 2),
                tax_rate=tax_rate,
                discount_amount=discount,
                remark=remark,
                created_by=ctx.user.username,
                approval_required=0,
                approval_approved=1 if status in ("confirmed", "completed") else 0,
                ocr_status="migrated_archive" if mode == "archive" else "migrated_connect",
                source_file_sha256=ctx.batch.file_sha256,
            )
            db.add(order)
            db.flush()
            for item in items:
                db.add(SalesOrderItem(order_id=order.id, product_id=item["product"].id, quantity=item["quantity"], unit_price=item["unit_price"], amount=item["amount"]))
            _archive_record(ctx, "sales_order", order.id, order_no, order_date, {"mode": mode, "status": status, "customer": customer_name, "items": archive_items, "source_batch": ctx.batch.batch_no})
            ctx.remember("sales_order", order.id, f"销售订单 {order_no}", {"mode": mode, "order_no": order_no})
            for row_no, _ in group:
                results[row_no] = _result(row_no, "success", "历史档案" if mode == "archive" else "业务衔接草稿/未完成订单", "sales_order", order.id, {"order_no": order_no})
        except Exception as exc:  # noqa: BLE001
            for row_no, _ in group:
                results[row_no] = _result(row_no, "failed", str(exc))
    return [results[row_no] for row_no, _ in rows]


def import_sales_order(ctx: ImportContext, rows: List[Tuple[int, dict]]) -> List[dict]:
    return _import_sales_order(ctx, rows)


def import_sales_order_item(ctx: ImportContext, rows: List[Tuple[int, dict]]) -> List[dict]:
    db = ctx.db
    results = []
    for row_no, values in rows:
        try:
            _check_required(values, "sales_order_item")
            order_no = _s(values.get("order_no"))
            order = db.scalar(select(SalesOrder).where(SalesOrder.order_no == order_no))
            if not order:
                raise ValueError(f"销售订单「{order_no}」不存在，请先导入销售订单")
            sku = _s(values.get("sku"))
            product = _find_product(db, sku, _s(values.get("product_name")))
            if not product:
                raise ValueError(f"商品「{sku}」不存在")
            qty = _int(values.get("quantity"), "数量")
            price = _float(values.get("unit_price"), "单价")
            if qty is None or qty <= 0 or price is None or price < 0:
                raise ValueError("明细数量必须大于 0，单价不能为负数")
            duplicate = db.scalar(select(SalesOrderItem).where(SalesOrderItem.order_id == order.id, SalesOrderItem.product_id == product.id, SalesOrderItem.quantity == qty, SalesOrderItem.unit_price == price))
            if duplicate:
                results.append(_result(row_no, "skipped", "明细已存在，已跳过", "sales_order", order.id, {"order_no": order_no}))
                continue
            amount = round(qty * price, 2)
            item = SalesOrderItem(order_id=order.id, product_id=product.id, quantity=qty, unit_price=price, amount=amount)
            db.add(item)
            db.flush()
            order.total_amount = round(float(order.total_amount or 0) + amount, 2)
            _archive_record(ctx, "sales_order_item", order.id, order_no, order.order_date, {"sku": sku, "quantity": qty, "unit_price": price, "source_batch": ctx.batch.batch_no})
            results.append(_result(row_no, "success", "", "sales_order_item", order.id, {"order_no": order_no, "item_id": item.id, "amount": amount}))
        except Exception as exc:  # noqa: BLE001
            results.append(_result(row_no, "failed", str(exc)))
    return results


def import_purchase_order(ctx: ImportContext, rows: List[Tuple[int, dict]]) -> List[dict]:
    db = ctx.db
    results: Dict[int, dict] = {}
    groups: Dict[str, List[Tuple[int, dict]]] = {}
    for row_no, values in rows:
        groups.setdefault(_s(values.get("order_no")), []).append((row_no, values))
    for order_no, group in groups.items():
        try:
            if not order_no:
                raise ValueError("缺少采购单号")
            first = group[0][1]
            supplier_name = _s(first.get("supplier_name"))
            if not supplier_name:
                raise ValueError("缺少供应商名称")
            supplier = _find_supplier(db, supplier_name)
            if not supplier:
                raise ValueError(f"供应商「{supplier_name}」不存在，请先导入供应商资料")
            existing = db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == order_no))
            if existing:
                for row_no, _ in group:
                    results[row_no] = _result(row_no, "skipped", f"采购单号「{order_no}」已存在，已跳过", "purchase_order", existing.id)
                continue
            raw_status = _s(first.get("status")) or "已入库"
            status = PURCHASE_STATUS_MAP.get(raw_status)
            if not status:
                raise ValueError(f"采购订单状态无法识别：{raw_status}")
            mode = ctx.batch.data_mode
            if mode == "connect" and status not in ("draft", "pending", "ordered"):
                raise ValueError("业务衔接模式仅支持未完成的采购订单（草稿/待审批/已下单）")
            order_date = _date(first.get("order_date"), "订单日期") or datetime.now()
            tax_rate = _float(first.get("tax_rate"), "税率", 0) or 0
            items = []
            total = 0.0
            archive_items = []
            for row_no, values in group:
                sku = _s(values.get("sku"))
                product = _find_product(db, sku, _s(values.get("product_name")))
                if not product:
                    raise ValueError(f"商品/物料「{sku}」不存在，请先导入商品资料")
                qty = _int(values.get("quantity"), "数量")
                price = _float(values.get("unit_price"), "单价")
                if qty is None or qty <= 0 or price is None or price < 0:
                    raise ValueError("采购数量必须大于 0，单价不能为负数")
                received = _int(values.get("received_qty"), "已收货数量", 0) or 0
                returned = _int(values.get("returned_qty"), "已退货数量", 0) or 0
                remaining = _int(values.get("remaining_qty"), "剩余数量")
                if received < 0 or returned < 0 or received + returned > qty:
                    raise ValueError(f"商品 {sku} 已收货/已退货数量不合法")
                computed_remaining = qty - received - returned
                if remaining is not None and remaining != computed_remaining:
                    raise ValueError(f"商品 {sku} 剩余数量 {remaining} 与 数量-已收货-已退货={computed_remaining} 不一致")
                if mode == "connect" and computed_remaining <= 0:
                    raise ValueError(f"商品 {sku} 已无剩余数量，请使用历史档案模式")
                order_qty = computed_remaining if mode == "connect" else qty
                amount = round(order_qty * price, 2)
                total += amount
                items.append({"product": product, "quantity": order_qty, "unit_price": price, "amount": amount})
                archive_items.append({"row_no": row_no, "sku": sku, "quantity": qty, "unit_price": price, "received_qty": received, "returned_qty": returned, "remaining_qty": computed_remaining})
            remark = _s(first.get("remark"))
            if mode == "archive":
                remark = ARCHIVE_PREFIX + remark
            order = PurchaseOrder(
                order_no=order_no,
                supplier_id=supplier.id,
                status=status,
                order_date=order_date,
                total_amount=round(total, 2),
                tax_rate=tax_rate,
                remark=remark,
                created_by=ctx.user.username,
                approval_required=0,
                approval_approved=1 if status in ("ordered", "received") else 0,
                ocr_status="migrated_archive" if mode == "archive" else "migrated_connect",
            )
            db.add(order)
            db.flush()
            for item in items:
                db.add(PurchaseOrderItem(order_id=order.id, product_id=item["product"].id, quantity=item["quantity"], unit_price=item["unit_price"], amount=item["amount"]))
            _archive_record(ctx, "purchase_order", order.id, order_no, order_date, {"mode": mode, "status": status, "supplier": supplier_name, "items": archive_items, "source_batch": ctx.batch.batch_no})
            ctx.remember("purchase_order", order.id, f"采购订单 {order_no}", {"mode": mode, "order_no": order_no})
            for row_no, _ in group:
                results[row_no] = _result(row_no, "success", "历史档案" if mode == "archive" else "业务衔接未完成订单", "purchase_order", order.id, {"order_no": order_no})
        except Exception as exc:  # noqa: BLE001
            for row_no, _ in group:
                results[row_no] = _result(row_no, "failed", str(exc))
    return [results[row_no] for row_no, _ in rows]


def import_purchase_order_item(ctx: ImportContext, rows: List[Tuple[int, dict]]) -> List[dict]:
    db = ctx.db
    results = []
    for row_no, values in rows:
        try:
            _check_required(values, "purchase_order_item")
            order_no = _s(values.get("order_no"))
            order = db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == order_no))
            if not order:
                raise ValueError(f"采购订单「{order_no}」不存在，请先导入采购订单")
            sku = _s(values.get("sku"))
            product = _find_product(db, sku, _s(values.get("product_name")))
            if not product:
                raise ValueError(f"商品/物料「{sku}」不存在")
            qty = _int(values.get("quantity"), "数量")
            price = _float(values.get("unit_price"), "单价")
            if qty is None or qty <= 0 or price is None or price < 0:
                raise ValueError("明细数量必须大于 0，单价不能为负数")
            duplicate = db.scalar(select(PurchaseOrderItem).where(PurchaseOrderItem.order_id == order.id, PurchaseOrderItem.product_id == product.id, PurchaseOrderItem.quantity == qty, PurchaseOrderItem.unit_price == price))
            if duplicate:
                results.append(_result(row_no, "skipped", "明细已存在，已跳过", "purchase_order", order.id, {"order_no": order_no}))
                continue
            amount = round(qty * price, 2)
            item = PurchaseOrderItem(order_id=order.id, product_id=product.id, quantity=qty, unit_price=price, amount=amount)
            db.add(item)
            db.flush()
            order.total_amount = round(float(order.total_amount or 0) + amount, 2)
            _archive_record(ctx, "purchase_order_item", order.id, order_no, order.order_date, {"sku": sku, "quantity": qty, "unit_price": price, "source_batch": ctx.batch.batch_no})
            results.append(_result(row_no, "success", "", "purchase_order_item", order.id, {"order_no": order_no, "item_id": item.id, "amount": amount}))
        except Exception as exc:  # noqa: BLE001
            results.append(_result(row_no, "failed", str(exc)))
    return results


def import_production_order(ctx: ImportContext, rows: List[Tuple[int, dict]]) -> List[dict]:
    db = ctx.db
    results: Dict[int, dict] = {}
    groups: Dict[str, List[Tuple[int, dict]]] = {}
    for row_no, values in rows:
        groups.setdefault(_s(values.get("order_no")), []).append((row_no, values))
    for order_no, group in groups.items():
        try:
            if not order_no:
                raise ValueError("缺少生产单号")
            first = group[0][1]
            sku = _s(first.get("product_sku"))
            product = _find_product(db, sku, _s(first.get("product_name")))
            if not product:
                raise ValueError(f"成品「{sku}」不存在，请先导入商品资料")
            existing = db.scalar(select(ProductionOrder).where(ProductionOrder.order_no == order_no))
            if existing:
                for row_no, _ in group:
                    results[row_no] = _result(row_no, "skipped", f"生产单号「{order_no}」已存在，已跳过", "production_order", existing.id)
                continue
            qty = _int(first.get("quantity"), "生产数量")
            if qty is None or qty <= 0:
                raise ValueError("生产数量必须大于 0")
            wh_text = _s(first.get("warehouse_code"))
            warehouse = _find_warehouse(db, wh_text) if wh_text else stock_service.default_warehouse(db)
            if not warehouse:
                raise ValueError(f"仓库「{wh_text}」不存在")
            raw_status = _s(first.get("status")) or "已完工"
            status = PRODUCTION_STATUS_MAP.get(raw_status)
            if not status:
                raise ValueError(f"生产状态无法识别：{raw_status}")
            mode = ctx.batch.data_mode
            if mode == "connect" and status not in ("draft", "released", "in_progress"):
                raise ValueError("业务衔接模式仅支持未完成的生产订单")
            bom = db.scalar(select(BillOfMaterials).where(BillOfMaterials.product_id == product.id, BillOfMaterials.status == "active").order_by(BillOfMaterials.id.desc()))
            if mode == "connect" and status in ("released", "in_progress") and not bom:
                raise ValueError(f"成品「{product.sku}」没有已生效 BOM，无法创建已下达/生产中的生产订单")
            order = ProductionOrder(
                order_no=order_no,
                product_id=product.id,
                bom_id=bom.id if bom else None,
                quantity=qty,
                warehouse_id=warehouse.id,
                status=status,
                plan_start=_date(first.get("plan_start"), "计划开始"),
                plan_end=_date(first.get("plan_end"), "计划结束"),
                remark=(ARCHIVE_PREFIX if mode == "archive" else "") + _s(first.get("remark")),
                created_by=ctx.user.username,
                source_type="migration",
                source_no=ctx.batch.batch_no,
            )
            db.add(order)
            db.flush()
            archive_materials = []
            for row_no, values in group:
                m_sku = _s(values.get("material_sku"))
                if not m_sku:
                    continue
                material = db.scalar(select(Product).where(Product.sku == m_sku))
                if not material:
                    raise ValueError(f"物料「{m_sku}」不存在，请先导入物料资料")
                required_qty = _float(values.get("required_qty"), "需求数量", 0) or 0
                issued_qty = _float(values.get("issued_qty"), "已领数量", 0) or 0
                returned_qty = _float(values.get("returned_qty"), "已退数量", 0) or 0
                if required_qty < 0 or issued_qty < 0 or returned_qty < 0:
                    raise ValueError("物料数量不能为负数")
                db.add(ProductionMaterial(production_id=order.id, product_id=material.id, required_qty=required_qty, issued_qty=issued_qty, returned_qty=returned_qty, warehouse_id=warehouse.id))
                archive_materials.append({"sku": m_sku, "required_qty": required_qty, "issued_qty": issued_qty, "returned_qty": returned_qty})
            _archive_record(ctx, "production_order", order.id, order_no, order.plan_start, {
                "mode": mode, "status": status, "work_order_no": _s(first.get("work_order_no")),
                "product_sku": sku, "quantity": qty, "materials": archive_materials,
                "completed_qty": _float(first.get("completed_qty"), "完工数量", 0) or 0,
                "source_batch": ctx.batch.batch_no,
            })
            ctx.remember("production_order", order.id, f"生产订单 {order_no}", {"mode": mode, "order_no": order_no})
            for row_no, _ in group:
                results[row_no] = _result(row_no, "success", "历史生产档案" if mode == "archive" else "未完成生产订单", "production_order", order.id, {"order_no": order_no})
        except Exception as exc:  # noqa: BLE001
            for row_no, _ in group:
                results[row_no] = _result(row_no, "failed", str(exc))
    return [results[row_no] for row_no, _ in rows]


def import_production_issue(ctx: ImportContext, rows: List[Tuple[int, dict]]) -> List[dict]:
    db = ctx.db
    results = []
    if ctx.batch.data_mode != "archive":
        return [_result(row_no, "failed", "生产领料/退料/完工历史记录仅支持历史档案模式") for row_no, _ in rows]
    for row_no, values in rows:
        try:
            _check_required(values, "production_issue")
            order_no = _s(values.get("order_no"))
            order = db.scalar(select(ProductionOrder).where(ProductionOrder.order_no == order_no))
            if not order:
                archived = db.scalar(select(MigrationArchiveRecord).where(MigrationArchiveRecord.tenant_id == ctx.tenant_id, MigrationArchiveRecord.entity_type == "production_order", MigrationArchiveRecord.doc_no == order_no))
                if not archived:
                    raise ValueError(f"生产单「{order_no}」不存在，请先导入生产订单")
            record_type = _s(values.get("record_type"))
            if record_type not in ("领料", "退料", "完工"):
                raise ValueError("记录类型仅支持 领料/退料/完工")
            qty = _float(values.get("quantity"), "数量")
            if qty is None or qty <= 0:
                raise ValueError("数量必须大于 0")
            _archive_record(ctx, "production_issue", order.id if order else None, order_no, _date(values.get("record_date"), "发生日期"), {
                "record_type": record_type, "sku": _s(values.get("sku")), "quantity": qty,
                "remark": _s(values.get("remark")), "source_batch": ctx.batch.batch_no,
            })
            results.append(_result(row_no, "success", "历史生产记录已归档（不重复记账）", "production_issue", order.id if order else None, {"order_no": order_no}))
        except Exception as exc:  # noqa: BLE001
            results.append(_result(row_no, "failed", str(exc)))
    return results


# ---------------- 财务期初 ----------------
def _upsert_opening_balance(ctx: ImportContext, partner_type: str, partner_id: int, amount: float, balance_date: datetime, remark: str) -> Tuple[OpeningBalance, Optional[dict]]:
    db = ctx.db
    existing = db.scalar(select(OpeningBalance).where(OpeningBalance.partner_type == partner_type, OpeningBalance.partner_id == partner_id))
    if existing:
        previous = {"amount": existing.amount, "balance_date": existing.balance_date.isoformat() if existing.balance_date else None, "remark": existing.remark}
        existing.amount = round(amount, 2)
        existing.balance_date = balance_date
        existing.remark = remark
        existing.updated_at = datetime.now()
        return existing, previous
    row = OpeningBalance(partner_type=partner_type, partner_id=partner_id, amount=round(amount, 2), balance_date=balance_date, remark=remark, created_by=ctx.user.username)
    db.add(row)
    db.flush()
    return row, None


def import_opening_receivable(ctx: ImportContext, row_no: int, values: dict) -> dict:
    _check_required(values, "opening_receivable")
    name = _s(values.get("customer_name"))
    customer = _find_customer(ctx.db, name)
    if not customer:
        raise ValueError(f"客户「{name}」不存在，请先导入客户资料")
    amount = _float(values.get("amount"), "期初应收金额")
    if amount is None or amount < 0:
        raise ValueError("期初应收金额不能为负数")
    balance_date = _date(values.get("balance_date"), "期初日期") or datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    row, previous = _upsert_opening_balance(ctx, "customer", customer.id, amount, balance_date, _s(values.get("remark")) or "期初应收")
    ctx.remember("opening_receivable", row.id, f"期初应收 {name}", {"previous": previous})
    return _result(row_no, "success", "", "opening_receivable", row.id, {"previous": previous})


def import_opening_payable(ctx: ImportContext, row_no: int, values: dict) -> dict:
    _check_required(values, "opening_payable")
    name = _s(values.get("supplier_name"))
    supplier = _find_supplier(ctx.db, name)
    if not supplier:
        raise ValueError(f"供应商「{name}」不存在，请先导入供应商资料")
    amount = _float(values.get("amount"), "期初应付金额")
    if amount is None or amount < 0:
        raise ValueError("期初应付金额不能为负数")
    balance_date = _date(values.get("balance_date"), "期初日期") or datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    row, previous = _upsert_opening_balance(ctx, "supplier", supplier.id, amount, balance_date, _s(values.get("remark")) or "期初应付")
    ctx.remember("opening_payable", row.id, f"期初应付 {name}", {"previous": previous})
    return _result(row_no, "success", "", "opening_payable", row.id, {"previous": previous})


def _validate_period(text: str) -> str:
    import re

    if not re.fullmatch(r"\d{4}-\d{2}", text or ""):
        raise ValueError(f"期间格式应为 YYYY-MM：{text}")
    month = int(text.split("-")[1])
    if month < 1 or month > 12:
        raise ValueError(f"期间月份不合法：{text}")
    return text


def import_account_opening(ctx: ImportContext, rows: List[Tuple[int, dict]]) -> List[dict]:
    db = ctx.db
    results = []
    if not db.query(Account).count():
        gl_service.seed_accounts(db)
    prepared = []
    total_debit = 0.0
    total_credit = 0.0
    for row_no, values in rows:
        try:
            _check_required(values, "account_opening")
            code = _s(values.get("account_code"))
            account = db.scalar(select(Account).where(Account.code == code))
            if not account:
                raise ValueError(f"会计科目「{code}」不存在，系统不会编造科目")
            period = _validate_period(_s(values.get("period")))
            debit = _float(values.get("debit"), "借方期初", 0) or 0
            credit = _float(values.get("credit"), "贷方期初", 0) or 0
            if debit < 0 or credit < 0 or (debit <= 0 and credit <= 0):
                raise ValueError("借方/贷方期初不能为负数，且至少一项大于 0")
            aux_type = _s(values.get("aux_type"))
            aux_name = _s(values.get("aux_name"))
            if aux_type not in ("", "customer", "supplier"):
                raise ValueError("辅助核算类型仅支持 customer/supplier")
            if aux_type == "customer" and aux_name and not _find_customer(db, aux_name):
                raise ValueError(f"辅助核算客户「{aux_name}」不存在")
            if aux_type == "supplier" and aux_name and not _find_supplier(db, aux_name):
                raise ValueError(f"辅助核算供应商「{aux_name}」不存在")
            total_debit += debit
            total_credit += credit
            prepared.append((row_no, code, account, period, round(debit, 2), round(credit, 2), aux_type, aux_name, _s(values.get("remark"))))
        except ValueError as exc:
            results.append(_result(row_no, "failed", str(exc)))
    if prepared and abs(round(total_debit - total_credit, 2)) > 0.005:
        message = f"借贷不平衡：借方合计 {round(total_debit, 2)}，贷方合计 {round(total_credit, 2)}"
        return [_result(row_no, "failed", message) for row_no, _ in rows]
    for row_no, code, account, period, debit, credit, aux_type, aux_name, remark in prepared:
        try:
            existing = db.scalar(select(OpeningAccountBalance).where(OpeningAccountBalance.tenant_id == ctx.tenant_id, OpeningAccountBalance.account_code == code, OpeningAccountBalance.period == period))
            if existing and existing.status == "confirmed":
                raise ValueError(f"科目 {code} 期间 {period} 期初已确认，禁止覆盖")
            if existing:
                existing.account_name = account.name
                existing.debit = debit
                existing.credit = credit
                existing.aux_type = aux_type
                existing.aux_name = aux_name
                existing.batch_id = ctx.batch.id
                existing.status = "draft"
            else:
                db.add(OpeningAccountBalance(
                    tenant_id=ctx.tenant_id,
                    account_code=code,
                    account_name=account.name,
                    period=period,
                    debit=debit,
                    credit=credit,
                    aux_type=aux_type,
                    aux_name=aux_name,
                    batch_id=ctx.batch.id,
                    status="draft",
                ))
            results.append(_result(row_no, "success", "期初余额草稿，待财务确认后生成凭证", "opening_account", None, {"account_code": code, "period": period}))
        except ValueError as exc:
            results.append(_result(row_no, "failed", str(exc)))
    order = {row_no: idx for idx, (row_no, _) in enumerate(rows)}
    results.sort(key=lambda item: order.get(item["row_no"], 0))
    return results


def _import_advance(ctx: ImportContext, rows: List[Tuple[int, dict]], kind: str) -> List[dict]:
    db = ctx.db
    results = []
    for row_no, values in rows:
        try:
            _check_required(values, kind)
            if kind == "opening_advance_receipt":
                partner_name = _s(values.get("customer_name"))
                if not _find_customer(db, partner_name):
                    raise ValueError(f"客户「{partner_name}」不存在，请先导入客户资料")
                account_code = "2203"
                aux_type = "customer"
                debit, credit = 0.0, _float(values.get("amount"), "预收金额") or 0
            else:
                partner_name = _s(values.get("supplier_name"))
                if not _find_supplier(db, partner_name):
                    raise ValueError(f"供应商「{partner_name}」不存在，请先导入供应商资料")
                account_code = "1123"
                aux_type = "supplier"
                debit, credit = _float(values.get("amount"), "预付金额") or 0, 0.0
            if debit <= 0 and credit <= 0:
                raise ValueError("金额必须大于 0")
            period = _validate_period(_s(values.get("period")))
            account = db.scalar(select(Account).where(Account.code == account_code))
            if not account:
                raise ValueError(f"系统缺少预置科目 {account_code}")
            existing = db.scalar(select(OpeningAccountBalance).where(OpeningAccountBalance.tenant_id == ctx.tenant_id, OpeningAccountBalance.account_code == account_code, OpeningAccountBalance.period == period, OpeningAccountBalance.aux_name == partner_name))
            if existing and existing.status == "confirmed":
                raise ValueError("该往来单位期初已确认，禁止覆盖")
            if existing:
                existing.debit = round(debit, 2)
                existing.credit = round(credit, 2)
                existing.batch_id = ctx.batch.id
            else:
                db.add(OpeningAccountBalance(
                    tenant_id=ctx.tenant_id,
                    account_code=account_code,
                    account_name=account.name,
                    period=period,
                    debit=round(debit, 2),
                    credit=round(credit, 2),
                    aux_type=aux_type,
                    aux_name=partner_name,
                    batch_id=ctx.batch.id,
                    status="draft",
                ))
            results.append(_result(row_no, "success", "期初往来草稿，需与科目期初一并财务确认", "opening_account", None, {"account_code": account_code, "period": period}))
        except Exception as exc:  # noqa: BLE001
            results.append(_result(row_no, "failed", str(exc)))
    return results


def import_opening_advance_receipt(ctx: ImportContext, rows: List[Tuple[int, dict]]) -> List[dict]:
    return _import_advance(ctx, rows, "opening_advance_receipt")


def import_opening_advance_payment(ctx: ImportContext, rows: List[Tuple[int, dict]]) -> List[dict]:
    return _import_advance(ctx, rows, "opening_advance_payment")


# ---------------- 调度 ----------------
ROW_IMPORTERS = {
    "customer": import_customer,
    "supplier": import_supplier,
    "product": import_product,
    "material": import_material,
    "warehouse": import_warehouse,
    "location": import_location,
    "opening_stock": import_opening_stock,
    "opening_receivable": import_opening_receivable,
    "opening_payable": import_opening_payable,
}

GROUP_IMPORTERS = {
    "bom": import_bom,
    "sales_order": import_sales_order,
    "sales_order_item": import_sales_order_item,
    "purchase_order": import_purchase_order,
    "purchase_order_item": import_purchase_order_item,
    "production_order": import_production_order,
    "production_issue": import_production_issue,
    "account_opening": import_account_opening,
    "opening_advance_receipt": import_opening_advance_receipt,
    "opening_advance_payment": import_opening_advance_payment,
}


# 高频主数据行导入先完成字段校验再写库，可使用批量事务避免逐行 SQLite 保存点提交开销；
# 其余涉及多表业务动作的行类型仍保留逐行保存点，确保失败行隔离。
SIMPLE_ROW_IMPORTERS = {"customer", "supplier", "product", "material", "warehouse"}


def run_import(ctx: ImportContext, import_type: str, rows: List[Tuple[int, dict]]) -> List[dict]:
    """执行一个批次的导入；rows 为 [(row_no, mapped_values)]。"""
    if import_type in GROUP_IMPORTERS:
        return GROUP_IMPORTERS[import_type](ctx, rows)
    importer = ROW_IMPORTERS.get(import_type)
    if not importer:
        raise ValueError(f"暂不支持导入类型：{import_type}")
    results = []
    fast_path = import_type in SIMPLE_ROW_IMPORTERS
    for row_no, values in rows:
        if fast_path:
            try:
                results.append(importer(ctx, row_no, values))
            except ValueError as exc:
                results.append(_result(row_no, "failed", str(exc)))
            continue
        try:
            with ctx.db.begin_nested():
                result = importer(ctx, row_no, values)
            results.append(result)
        except Exception as exc:  # noqa: BLE001
            results.append(_result(row_no, "failed", str(exc)))
    return results
