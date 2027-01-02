from __future__ import annotations
from typing import List, Optional

from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def now() -> datetime:
    return datetime.now()


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(String(200))
    full_name: Mapped[str] = mapped_column(String(50), default="")
    role: Mapped[str] = mapped_column(String(20), default="staff")  # admin / staff
    # 多租户与四级视图配置的归属键：部门/岗位用文本名，避免为本需求新建组织架构模块
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    department: Mapped[str] = mapped_column(String(60), default="", index=True)
    position: Mapped[str] = mapped_column(String(60), default="", index=True)
    phone: Mapped[Optional[str]] = mapped_column(
        String(30), unique=True, index=True, nullable=True, default=None
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # 权限版本：任何角色/授权变更都会 +1，前端据此判断是否需要重新拉取有效菜单
    perm_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class RoleTemplate(Base):
    """可编辑的角色模板：初始值来自代码内置角色，企业管理员可调整或新增。

    代码里的 ROLE_DEFINITIONS 只作为初始化来源与兜底，运行时的有效权限以本表为准，
    因此权限变更不需要改代码、也不需要用户退出重新登录。
    """

    __tablename__ = "role_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    role_key: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(60), default="")
    color: Mapped[str] = mapped_column(String(20), default="#6366f1")
    description: Mapped[str] = mapped_column(String(200), default="")
    permissions: Mapped[list] = mapped_column(JSON, default=list)
    data_scope: Mapped[str] = mapped_column(String(20), default="own")
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class UserRoleBinding(Base):
    """用户的附加角色：主角色仍存 users.role，多角色授权叠加到这里。"""

    __tablename__ = "user_role_bindings"
    __table_args__ = (UniqueConstraint("user_id", "role_key", name="uq_user_role_binding"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role_key: Mapped[str] = mapped_column(String(40), index=True)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class UserPermissionGrant(Base):
    """用户级授权/回收：用户级覆盖角色权限，可设置有效期（临时授权）。

    effect=allow 追加权限，effect=deny 强制收回权限（包括角色自带权限）；
    过期记录自动失效，不需要定时清理任务。
    """

    __tablename__ = "user_permission_grants"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    permission: Mapped[str] = mapped_column(String(60), index=True)
    effect: Mapped[str] = mapped_column(String(10), default="allow")  # allow / deny
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    reason: Mapped[str] = mapped_column(String(200), default="")
    granted_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class PermissionChangeLog(Base):
    """权限变更记录：角色模板、多角色与用户级授权的每次变更都留痕。"""

    __tablename__ = "permission_change_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(50), default="", index=True)
    target_type: Mapped[str] = mapped_column(String(20), default="user")  # user / role
    target: Mapped[str] = mapped_column(String(60), default="", index=True)
    change: Mapped[str] = mapped_column(String(200), default="")
    before_json: Mapped[str] = mapped_column(Text, default="")
    after_json: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    barcode: Mapped[str] = mapped_column(String(50), default="", index=True)  # 商品条码，扫码录单用
    name: Mapped[str] = mapped_column(String(100), index=True)
    category: Mapped[str] = mapped_column(String(50), default="默认分类", index=True)
    product_type: Mapped[str] = mapped_column(
        String(20), default="finished_good", index=True
    )  # raw_material 原料 / finished_good 成品
    unit: Mapped[str] = mapped_column(String(20), default="件")
    spec: Mapped[str] = mapped_column(String(100), default="")
    # 3.0 专业库存明细主数据：产品型号与客户料号（客户侧编码），未维护时为空
    model: Mapped[str] = mapped_column(String(100), default="", index=True)
    customer_item_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    cost_price: Mapped[float] = mapped_column(Float, default=0.0)
    avg_cost: Mapped[float] = mapped_column(Float, default=0.0)  # 移动加权平均成本，随入库自动重算
    sale_price: Mapped[float] = mapped_column(Float, default=0.0)
    stock_qty: Mapped[int] = mapped_column(Integer, default=0)
    safety_stock: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    batch_managed: Mapped[bool] = mapped_column(Boolean, default=False)  # 是否启用批次管理
    serial_managed: Mapped[bool] = mapped_column(Boolean, default=False)  # 是否启用序列号管理
    # 多计量单位：unit 为基本单位；采购/销售/生产可各用不同单位，换算走 UnitGroup
    unit_group_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("unit_groups.id"), nullable=True, default=None, index=True
    )
    purchase_unit: Mapped[str] = mapped_column(String(20), default="")
    sale_unit: Mapped[str] = mapped_column(String(20), default="")
    production_unit: Mapped[str] = mapped_column(String(20), default="")
    min_purchase_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 最小采购量（采购单位）
    lead_time_days: Mapped[int] = mapped_column(Integer, default=0)  # 采购提前期（天）
    default_supplier_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("suppliers.id"), nullable=True, default=None
    )
    image_path: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class UnitGroup(Base):
    """计量单位组：一个基本单位 + 若干换算单位（如 件 / 箱=12 件）。

    库存余额、BOM 用量、生产领料统一使用基本单位；采购/销售单据可录入交易单位，
    换算比例在单据行快照保存，后续调整换算率不影响历史单据。
    """

    __tablename__ = "unit_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    base_unit: Mapped[str] = mapped_column(String(20))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class UnitConversion(Base):
    """单位换算行：1 个 unit_name = factor 个基本单位。"""

    __tablename__ = "unit_conversions"
    __table_args__ = (UniqueConstraint("group_id", "unit_name", name="uq_unit_conversion"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("unit_groups.id"), index=True)
    unit_name: Mapped[str] = mapped_column(String(20))
    factor: Mapped[float] = mapped_column(Float, default=1.0)
    remark: Mapped[str] = mapped_column(String(200), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    group: Mapped[UnitGroup] = relationship()


class SystemSetting(Base):
    """系统级运行设置（单行）：成本核算方式等可运行时切换的全局开关。"""

    __tablename__ = "system_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    cost_method: Mapped[str] = mapped_column(String(20), default="moving_average")  # moving_average / fifo
    # OQC 出库质量控制策略：off（默认兼容旧行为）/ inspected（须已检验且非不合格）/ passed（须合格或授权放行）
    oqc_enforce_mode: Mapped[str] = mapped_column(String(20), default="off")
    # 采购超收策略：warn（默认，仅提示，兼容旧行为）/ block（超过订单未入数量直接拒绝）
    over_receipt_policy: Mapped[str] = mapped_column(String(20), default="warn")
    # IQC 来料待检库存策略：off（默认，待检不冻结，兼容旧行为）/ hold（待检数量冻结，检验放行后解冻）
    iqc_hold_mode: Mapped[str] = mapped_column(String(20), default="off")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class NameAlias(Base):
    """识别名称别名：单据上的叫法与系统主数据的对应关系。

    用户修正一次商品/供应商后记下来，下次同一张单据写法直接命中，不用反复手选。
    """

    __tablename__ = "name_aliases"
    __table_args__ = (UniqueConstraint("entity_type", "alias_key", name="uq_name_alias_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(20), index=True)  # product / supplier / customer
    entity_id: Mapped[int] = mapped_column(Integer, index=True)
    alias: Mapped[str] = mapped_column(String(200), default="")
    alias_key: Mapped[str] = mapped_column(String(200), index=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # ocr / manual
    hits: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class StockLog(Base):
    """库存变动流水：按仓库/库位记录出入库、盘点调整与业务单据变动。"""

    __tablename__ = "stock_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    location_id: Mapped[int] = mapped_column(Integer, default=0)
    batch_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    change_type: Mapped[str] = mapped_column(String(20), default="adjust")  # in/out/check
    biz_type: Mapped[str] = mapped_column(String(20), default="adjust")  # 手工出入库/采购入库/销售出库...
    ref_no: Mapped[str] = mapped_column(String(40), default="", index=True)  # 关联单号
    change_qty: Mapped[int] = mapped_column(Integer, default=0)
    stock_before: Mapped[int] = mapped_column(Integer, default=0)  # 该库位变动前数量
    stock_after: Mapped[int] = mapped_column(Integer, default=0)  # 该库位变动后数量
    reason: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)

    product: Mapped[Product] = relationship()


class Warehouse(Base):
    """仓库主数据。"""

    __tablename__ = "warehouses"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80), index=True)
    address: Mapped[str] = mapped_column(String(200), default="")
    manager: Mapped[str] = mapped_column(String(50), default="")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)  # 默认仓库：采购入库、销售扣减优先
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    locations: Mapped[List['StorageLocation']] = relationship(
        back_populates="warehouse", cascade="all, delete-orphan"
    )


class StorageLocation(Base):
    """库位：挂在仓库下的具体存放位置。"""

    __tablename__ = "storage_locations"
    __table_args__ = (UniqueConstraint("warehouse_id", "code", name="uq_location_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(80), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    warehouse: Mapped[Warehouse] = relationship(back_populates="locations")


class StockBalance(Base):
    """库存余额：商品 × 仓库 × 库位 × 批次维度的现存量。

    batch_no 为空表示不做批次管理的商品；启用了批次的商品入库时写入批次号与效期，
    出库按「先到期先出」（FEFO）选批次。
    """

    __tablename__ = "stock_balances"
    __table_args__ = (
        UniqueConstraint(
            "product_id", "warehouse_id", "location_id", "batch_no", name="uq_stock_balance"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("storage_locations.id"), index=True)
    batch_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    expiry_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None, index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    # 冻结数量：质检/客诉/待处理等不可动用部分，可用量 = quantity - frozen_qty
    frozen_qty: Mapped[int] = mapped_column(Integer, default=0)
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0)  # 批次成本层单价，FIFO 结转用
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    product: Mapped[Product] = relationship()
    warehouse: Mapped[Warehouse] = relationship()
    location: Mapped[StorageLocation] = relationship()


class StockReservation(Base):
    """销售订单的库存预留：确认订单即占用，发货后转为已消耗，取消订单释放。

    可用量 = 商品总库存 − 活跃预留，避免「先确认的单被后来的单抢走库存」。
    """

    __tablename__ = "stock_reservations"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    order_type: Mapped[str] = mapped_column(String(20), default="sales", index=True)
    order_id: Mapped[int] = mapped_column(Integer, index=True)
    order_no: Mapped[str] = mapped_column(String(40), default="", index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    # active=占用中 / consumed=已随发货消耗 / released=已释放
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), index=True)
    credit_code: Mapped[str] = mapped_column(String(30), default="", index=True)  # 统一社会信用代码
    contact: Mapped[str] = mapped_column(String(50), default="")
    phone: Mapped[str] = mapped_column(String(30), default="")
    email: Mapped[str] = mapped_column(String(100), default="")
    address: Mapped[str] = mapped_column(String(200), default="")
    level: Mapped[str] = mapped_column(String(2), default="C")  # A/B/C
    credit_limit: Mapped[float] = mapped_column(Float, default=0.0)
    remark: Mapped[str] = mapped_column(Text, default="")
    owner: Mapped[str] = mapped_column(String(50), default="", index=True)  # 负责的销售员，空=公海
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), index=True)
    credit_code: Mapped[str] = mapped_column(String(30), default="", index=True)  # 统一社会信用代码
    contact: Mapped[str] = mapped_column(String(50), default="")
    phone: Mapped[str] = mapped_column(String(30), default="")
    email: Mapped[str] = mapped_column(String(100), default="")
    address: Mapped[str] = mapped_column(String(200), default="")
    supply_category: Mapped[str] = mapped_column(String(50), default="")
    remark: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class OpeningBalance(Base):
    """期初往来余额：客户期初应收 / 供应商期初应付，系统上线时一次性带入。

    只存余额本身，不再造历史单据；账龄与对账单期初都读这张表，
    这样「上线前的欠款」不会凭空消失，也不必伪造订单。
    """

    __tablename__ = "opening_balances"
    __table_args__ = (UniqueConstraint("partner_type", "partner_id", name="uq_opening_balance"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    partner_type: Mapped[str] = mapped_column(String(20), index=True)  # customer / supplier
    partner_id: Mapped[int] = mapped_column(Integer, index=True)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    balance_date: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class SetupStepProgress(Base):
    """企业初始化向导的人工进度：只记录人工确认/跳过与备注。

    自动判定来自真实业务数据，不落库；老库由 create_all 建表，无需补列。
    """

    __tablename__ = "setup_step_progress"
    __table_args__ = (UniqueConstraint("tenant_id", "step_key", name="uq_setup_step"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    step_key: Mapped[str] = mapped_column(String(60), index=True)
    status: Mapped[str] = mapped_column(String(20), default="done")  # done / skipped / pending
    note: Mapped[str] = mapped_column(String(200), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class AuditLog(Base):
    """权限审计日志：记录关键操作、登录事件与越权访问。"""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), default="", index=True)
    role: Mapped[str] = mapped_column(String(20), default="", index=True)
    action: Mapped[str] = mapped_column(String(100), default="", index=True)  # 动作：登录/新建订单/越权访问...
    resource: Mapped[str] = mapped_column(String(100), default="")  # 资源对象，如 销售订单 SO...
    detail: Mapped[str] = mapped_column(Text, default="")
    result: Mapped[str] = mapped_column(String(20), default="success", index=True)  # success/denied/failed
    method: Mapped[str] = mapped_column(String(10), default="")
    path: Mapped[str] = mapped_column(String(200), default="")
    status_code: Mapped[int] = mapped_column(Integer, default=200)
    ip: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    # ---- 阶段二：经营审计中心扩展（老库由 ensure_schema 补列） ----
    module: Mapped[str] = mapped_column(String(30), default="", index=True)  # 业务模块
    action_type: Mapped[str] = mapped_column(String(20), default="", index=True)  # create/update/delete/approve/...
    doc_type: Mapped[str] = mapped_column(String(30), default="", index=True)
    doc_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    doc_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    before_json: Mapped[str] = mapped_column(Text, default="")
    after_json: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str] = mapped_column(String(300), default="")
    request_id: Mapped[str] = mapped_column(String(60), default="", index=True)
    # 哈希链：每条日志把上一条的 hash 纳入计算，篡改/删除任意一条都会断链
    prev_hash: Mapped[str] = mapped_column(String(64), default="")
    hash: Mapped[str] = mapped_column(String(64), default="", index=True)


class SalesOrder(Base):
    __tablename__ = "sales_orders"
    row_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    # draft/pending/confirmed/completed/cancelled；台账按状态+日期筛选，必须有索引
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    order_date: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    total_amount: Mapped[float] = mapped_column(Float, default=0.0)
    tax_rate: Mapped[float] = mapped_column(Float, default=0.0)  # 税率(%)，>0 时 total_amount 视为价税合计
    discount_amount: Mapped[float] = mapped_column(Float, default=0.0)
    remark: Mapped[str] = mapped_column(Text, default="")
    # 照片识别建单时留存原图与识别原文，便于事后核对
    photo_path: Mapped[str] = mapped_column(String(300), default="")
    photo_name: Mapped[str] = mapped_column(String(200), default="")
    photo_paths: Mapped[str] = mapped_column(Text, default="")  # JSON 数组，多页照片
    ocr_status: Mapped[str] = mapped_column(String(20), default="")
    ocr_raw: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    # 多级审批：应走几级、已完成几级；0 表示沿用单级流程
    approval_required: Mapped[int] = mapped_column(Integer, default=0)
    approval_approved: Mapped[int] = mapped_column(Integer, default=0)

    customer: Mapped[Customer] = relationship()
    items: Mapped[List['SalesOrderItem']] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )
    outbounds: Mapped[List['OutboundOrder']] = relationship(
        back_populates="sales_order", cascade="all, delete-orphan"
    )
    # 客户订单来源溯源：客户自己的订单号、收件箱记录与原文件指纹
    customer_order_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    source_intake_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    source_file_sha256: Mapped[str] = mapped_column(String(64), default="")


class SalesOrderItem(Base):
    __tablename__ = "sales_order_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)

    order: Mapped[SalesOrder] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()


class OutboundOrder(Base):
    """销售出库单：一张销售订单可拆多张，按实际发货分批发货。

    库存扣减发生在「出库确认」（status=shipped）；签收（signed）只做交付凭证，
    不重复动库存；取消已确认的出库单会把货退回默认库位并写流水。
    """

    # 工作空间草稿乐观锁版本列（与入库单/销售单/采购单/盘点单一致）
    row_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    __tablename__ = "outbound_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    outbound_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    sales_order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    location_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("storage_locations.id"), nullable=True, default=None
    )
    # draft=待发货 / shipped=已出库（库存已扣） / signed=已签收 / cancelled=已取消
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    logistics_company: Mapped[str] = mapped_column(String(60), default="")
    logistics_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    ship_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None, index=True)
    shipped_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    signed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    signed_by: Mapped[str] = mapped_column(String(50), default="")
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    total_quantity: Mapped[int] = mapped_column(Integer, default=0)
    total_amount: Mapped[float] = mapped_column(Float, default=0.0)
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    # 多级审批：配置了出库审批规则时，必须走「提交审批 → 审批通过」才出库
    approval_required: Mapped[int] = mapped_column(Integer, default=0)
    approval_approved: Mapped[int] = mapped_column(Integer, default=0)

    sales_order: Mapped[SalesOrder] = relationship(back_populates="outbounds")
    customer: Mapped[Customer] = relationship()
    warehouse: Mapped[Warehouse] = relationship()
    location: Mapped[Optional[StorageLocation]] = relationship()
    items: Mapped[List['OutboundItem']] = relationship(
        back_populates="outbound", cascade="all, delete-orphan"
    )


class OutboundItem(Base):
    __tablename__ = "outbound_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    outbound_id: Mapped[int] = mapped_column(ForeignKey("outbound_orders.id"), index=True)
    # 对应销售订单明细行：多次发货按行累计已发数量，避免超发
    order_item_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sales_order_items.id"), nullable=True, default=None, index=True
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0)  # 出库单位成本
    cost_amount: Mapped[float] = mapped_column(Float, default=0.0)  # 出库结转成本（COGS）
    remark: Mapped[str] = mapped_column(String(200), default="")

    outbound: Mapped[OutboundOrder] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    row_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft/ordered/received/cancelled
    order_date: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    total_amount: Mapped[float] = mapped_column(Float, default=0.0)
    tax_rate: Mapped[float] = mapped_column(Float, default=0.0)  # 税率(%)，>0 时 total_amount 视为价税合计
    remark: Mapped[str] = mapped_column(Text, default="")
    # 照片识别建单时留存原图与识别原文，便于事后核对
    photo_path: Mapped[str] = mapped_column(String(300), default="")
    photo_name: Mapped[str] = mapped_column(String(200), default="")
    photo_paths: Mapped[str] = mapped_column(Text, default="")  # JSON 数组，多页照片
    ocr_status: Mapped[str] = mapped_column(String(20), default="")
    ocr_raw: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    # 多级审批：应走几级、已完成几级；0 表示沿用单级流程
    approval_required: Mapped[int] = mapped_column(Integer, default=0)
    approval_approved: Mapped[int] = mapped_column(Integer, default=0)

    supplier: Mapped[Supplier] = relationship()
    items: Mapped[List['PurchaseOrderItem']] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )


class PurchaseOrderItem(Base):
    __tablename__ = "purchase_order_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)

    order: Mapped[PurchaseOrder] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()


class TransferOrder(Base):
    """多仓调拨单：草稿 → 发出（源仓扣减、进入在途）→ 到达确认（目标仓入库）/取消回滚。"""

    __tablename__ = "transfer_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    transfer_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    from_warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    to_warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    # draft/pending（待审批）/in_transit/completed/cancelled
    status: Mapped[str] = mapped_column(String(20), default="draft")
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    # 调拨审批：配置了调拨审批规则时，发出前必须逐级审批通过
    approval_required: Mapped[int] = mapped_column(Integer, default=0)
    approval_approved: Mapped[int] = mapped_column(Integer, default=0)

    from_warehouse: Mapped[Warehouse] = relationship(foreign_keys=[from_warehouse_id])
    to_warehouse: Mapped[Warehouse] = relationship(foreign_keys=[to_warehouse_id])
    items: Mapped[List['TransferItem']] = relationship(
        back_populates="transfer", cascade="all, delete-orphan"
    )


class TransferItem(Base):
    """调拨明细：按商品与源/目标库位记录数量。"""

    __tablename__ = "transfer_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    transfer_id: Mapped[int] = mapped_column(ForeignKey("transfer_orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    from_location_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    to_location_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)

    transfer: Mapped[TransferOrder] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()


class FeishuConfig(Base):
    """飞书机器人接入配置：管理员在「飞书通知」页面填写，保存即生效，无需改代码或重启服务。"""

    __tablename__ = "feishu_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    webhook_url: Mapped[str] = mapped_column(String(300), default="")
    secret: Mapped[str] = mapped_column(String(200), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class AlertRule(Base):
    """库存自动预警规则：库存跌破条件时自动推送飞书，冷却期内同一商品不重复提醒。"""

    __tablename__ = "alert_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    condition: Mapped[str] = mapped_column(String(20), default="below_safety")  # below_safety / out_of_stock
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=120)
    include_replenishment: Mapped[bool] = mapped_column(Boolean, default=True)
    expiry_enabled: Mapped[bool] = mapped_column(Boolean, default=True)  # 效期预警开关
    expiry_warning_days: Mapped[int] = mapped_column(Integer, default=30)  # 提前多少天预警
    last_triggered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class AlertState(Base):
    """自动预警去重状态：记录每个商品最近一次自动预警时间。"""

    __tablename__ = "alert_states"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    last_alert_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_stock_qty: Mapped[int] = mapped_column(Integer, default=0)


class AlertLog(Base):
    """库存预警历史：每次触发自动预警记录一条，供「预警记录」页查询回溯。"""

    __tablename__ = "alert_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    triggered_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    condition: Mapped[str] = mapped_column(String(20), default="below_safety", index=True)  # below_safety / out_of_stock
    scene: Mapped[str] = mapped_column(String(40), default="")  # 库存变动 / 定时库存巡检
    product_count: Mapped[int] = mapped_column(Integer, default=0)
    product_names: Mapped[str] = mapped_column(Text, default="")
    inbox_count: Mapped[int] = mapped_column(Integer, default=0)
    feishu_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    message: Mapped[str] = mapped_column(Text, default="")
    triggered_by: Mapped[str] = mapped_column(String(50), default="")


class Notification(Base):
    """站内消息：审批提交、审批超时、库存预警等统一收口到顶栏铃铛。

    与飞书通知并存互不影响：飞书走千人群推送，站内消息按用户维度落库，
    各自读取自己的未读列表即可。
    """

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    category: Mapped[str] = mapped_column(String(20), default="approval", index=True)  # approval / sla / stock
    title: Mapped[str] = mapped_column(String(120), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    ref_type: Mapped[str] = mapped_column(String(20), default="", index=True)  # 关联单据类型
    ref_id: Mapped[int] = mapped_column(Integer, default=0, index=True)  # 关联单据 id
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)

    user: Mapped[User] = relationship()


# ---------------- 应收与对账 ----------------
class Payment(Base):
    """收款单：一笔真实到账，可核销多张销售订单。

    有了收款单，应收才算得清（已确认订单金额 − 已核销金额）；
    没有它，对账单只能按订单一侧计账，对方一句「我早付了」就对不下去。
    """

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    payment_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    pay_date: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    method: Mapped[str] = mapped_column(String(20), default="银行转账")
    reference: Mapped[str] = mapped_column(String(60), default="", index=True)  # 银行流水号/回单号
    remark: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="posted", index=True)  # pending/posted/voided
    void_reason: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    # 多级审批：配置了收款审批规则时，先挂 pending，审批通过才转 posted 计入应收
    approval_required: Mapped[int] = mapped_column(Integer, default=0)
    approval_approved: Mapped[int] = mapped_column(Integer, default=0)

    customer: Mapped["Customer"] = relationship()
    allocations: Mapped[List['PaymentAllocation']] = relationship(
        back_populates="payment", cascade="all, delete-orphan"
    )


class PaymentAllocation(Base):
    """核销明细：一笔收款抵扣某张销售订单的金额。"""

    __tablename__ = "payment_allocations"
    __table_args__ = (UniqueConstraint("payment_id", "order_id", name="uq_allocation"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id"), index=True)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    payment: Mapped[Payment] = relationship(back_populates="allocations")
    order: Mapped["SalesOrder"] = relationship()


class StatementSnapshot(Base):
    """对账单快照：生成时冻结内容并记录哈希。

    之后订单或收款再变，已发出的版本也不会跟着变——这是「对完又变」的唯一解法。
    """

    __tablename__ = "statement_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    statement_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    period_start: Mapped[str] = mapped_column(String(10), index=True)  # yyyy-mm-dd
    period_end: Mapped[str] = mapped_column(String(10), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    opening_amount: Mapped[float] = mapped_column(Float, default=0.0)
    increase_amount: Mapped[float] = mapped_column(Float, default=0.0)
    decrease_amount: Mapped[float] = mapped_column(Float, default=0.0)
    closing_amount: Mapped[float] = mapped_column(Float, default=0.0)
    payload: Mapped[str] = mapped_column(Text, default="")  # 冻结的对账明细 JSON
    content_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    status: Mapped[str] = mapped_column(String(20), default="issued", index=True)  # issued/confirmed/disputed
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    customer: Mapped["Customer"] = relationship()


class ShareToken(Base):
    """对账单分享凭证：链接与口令分开下发，库里只存哈希。"""

    __tablename__ = "share_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    statement_id: Mapped[int] = mapped_column(ForeignKey("statement_snapshots.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), default="")
    phone: Mapped[str] = mapped_column(String(30), default="")
    expires_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    max_uses: Mapped[int] = mapped_column(Integer, default=20)
    used_count: Mapped[int] = mapped_column(Integer, default=0)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class DocumentEvent(Base):
    """单据行为留痕：查看、口令校验、确认、异议，逐条追加、不修改。"""

    __tablename__ = "document_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    statement_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("statement_snapshots.id"), index=True, nullable=True, default=None
    )
    event_type: Mapped[str] = mapped_column(String(20), default="view", index=True)  # view/confirm/dispute/deny
    phone: Mapped[str] = mapped_column(String(30), default="")
    code_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    ip: Mapped[str] = mapped_column(String(50), default="")
    user_agent: Mapped[str] = mapped_column(String(200), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class PhoneVerificationCode(Base):
    """注册/开户手机验证码：按「手机号 + 场景」维度一次性有效。

    与对账单的 VerificationCode 分开，避免同一张表里混入两种业务含义。
    """

    __tablename__ = "phone_verification_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(30), index=True)
    scene: Mapped[str] = mapped_column(String(20), default="register", index=True)
    code_hash: Mapped[str] = mapped_column(String(64), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    used: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class VerificationCode(Base):
    """短信验证码：只存哈希，带有效期、尝试上限与已用标记。

    与 ShareToken 的口令并存：配置了短信走短信，没配置走口令，流程不变。
    """

    __tablename__ = "verification_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    statement_id: Mapped[int] = mapped_column(ForeignKey("statement_snapshots.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), index=True)
    phone: Mapped[str] = mapped_column(String(30), default="")
    code_hash: Mapped[str] = mapped_column(String(64), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    used: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# ---------------- 订单审批 ----------------
class ApprovalSnapshot(Base):
    """审批版本快照：提交时冻结当时的流程配置与业务数据。

    之后管理员修改审批规则、商品价格或单据字段，都不会影响已经发起的审批：
    审批人看到的仍是提交那一刻的流程与金额，历史决策可以完整复现。
    """

    __tablename__ = "approval_snapshots"
    __table_args__ = (
        UniqueConstraint("order_type", "order_id", "version", name="uq_approval_snapshot"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_type: Mapped[str] = mapped_column(String(20), index=True)
    order_id: Mapped[int] = mapped_column(Integer, index=True)
    order_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    # in_flight / approved / rejected / superseded / voided
    status: Mapped[str] = mapped_column(String(20), default="in_flight", index=True)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    flow: Mapped[str] = mapped_column(Text, default="")  # JSON：各级规则、审批人、会签/或签
    business: Mapped[str] = mapped_column(Text, default="")  # JSON：单据业务数据快照
    reason: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)


class ApprovalLog(Base):
    """订单审批留痕：提交、通过、驳回逐条追加，不覆盖历史。

    订单本身只用 status 字段承载当前状态，审批人与意见都在这里查，
    这样不改动既有订单表结构，也能完整回答「谁在什么时候批的」。
    """

    __tablename__ = "approval_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_type: Mapped[str] = mapped_column(String(20), index=True)  # sales / purchase
    order_id: Mapped[int] = mapped_column(Integer, index=True)
    action: Mapped[str] = mapped_column(String(20), index=True)  # submit / approve / reject
    # 多级审批时记录这一次动作属于第几级；旧的单级流程为 0
    level: Mapped[int] = mapped_column(Integer, default=0)
    operator: Mapped[str] = mapped_column(String(50), default="")
    # 会签/委托时记录「实际代表谁」：本人审批为自己，代理人审批为委托的 principal
    principal: Mapped[str] = mapped_column(String(50), default="")
    role: Mapped[str] = mapped_column(String(20), default="")
    comment: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class ApprovalRule(Base):
    """审批规则：按单据类型 + 金额区间定义每一级审批需要的权限。

    同一金额区间可以有多条规则（level=1/2/3），命中几条就要走几级；
    没有任何规则命中时退回单级审批，保证老账套升级后行为不变。
    """

    __tablename__ = "approval_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    doc_type: Mapped[str] = mapped_column(String(20), index=True)  # sales / purchase
    name: Mapped[str] = mapped_column(String(60), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    min_amount: Mapped[float] = mapped_column(Float, default=0.0)  # 含下限
    max_amount: Mapped[Optional[float]] = mapped_column(Float, nullable=True, default=None)  # 不含上限
    level: Mapped[int] = mapped_column(Integer, default=1)
    # 该级需要的权限 key，例如 sales:approve / finance:manage / purchase:approve
    permission: Mapped[str] = mapped_column(String(50), default="")
    level_name: Mapped[str] = mapped_column(String(40), default="")
    # 会签/或签：mode=single 单人（默认）/ or 或签（任一）/ counter 会签（全部）
    mode: Mapped[str] = mapped_column(String(10), default="single")
    # 指定审批人用户名（逗号分隔），会签/或签时生效；为空则退回权限校验
    approvers: Mapped[str] = mapped_column(String(300), default="")
    # 条件分支（可选）：JSON 对象，如 {"credit_exceeded": true, "min_margin": 0.15, "customer_level": ["A","B"]}
    # 为空表示不附加条件，仅按金额区间匹配
    conditions: Mapped[str] = mapped_column(String(500), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class ApprovalDelegation(Base):
    """审批委托代理：delegator 把审批权委派给 delegatee（按单据类型）。"""

    __tablename__ = "approval_delegations"

    id: Mapped[int] = mapped_column(primary_key=True)
    doc_type: Mapped[str] = mapped_column(String(20), index=True)  # sales / purchase
    delegator: Mapped[str] = mapped_column(String(50), index=True)  # 委托人用户名
    delegatee: Mapped[str] = mapped_column(String(50), index=True)  # 代理人用户名
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class CreditPolicy(Base):
    """按客户等级配置信用管控策略；customer_level='*' 是全局默认。"""

    __tablename__ = "credit_policies"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_level: Mapped[str] = mapped_column(String(4), unique=True, index=True)  # A/B/C/*
    policy: Mapped[str] = mapped_column(String(10), default="warn")  # off/warn/block
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class CreditOverride(Base):
    """超额特批：单张订单在信用超额时申请放行，审批通过后该单可继续出库。"""

    __tablename__ = "credit_overrides"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_type: Mapped[str] = mapped_column(String(20), default="sales", index=True)
    order_id: Mapped[int] = mapped_column(Integer, index=True)
    customer_id: Mapped[int] = mapped_column(Integer, index=True)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    over_amount: Mapped[float] = mapped_column(Float, default=0.0)
    reason: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending/approved/rejected
    requested_by: Mapped[str] = mapped_column(String(50), default="")
    requested_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    decided_by: Mapped[str] = mapped_column(String(50), default="")
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    comment: Mapped[str] = mapped_column(String(300), default="")


# ---------------- 销售 / 采购退货 ----------------
class SalesReturn(Base):
    """销售退货单：草稿 → 确认（回补库存并冲减应收）→ 取消可回滚。"""

    __tablename__ = "sales_returns"

    id: Mapped[int] = mapped_column(primary_key=True)
    return_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    warehouse_id: Mapped[Optional[int]] = mapped_column(ForeignKey("warehouses.id"), nullable=True, default=None)
    location_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft/confirmed/cancelled
    total_amount: Mapped[float] = mapped_column(Float, default=0.0)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    # 多级审批
    approval_required: Mapped[int] = mapped_column(Integer, default=0)
    approval_approved: Mapped[int] = mapped_column(Integer, default=0)

    order: Mapped["SalesOrder"] = relationship()
    customer: Mapped["Customer"] = relationship()
    warehouse: Mapped["Warehouse"] = relationship()
    items: Mapped[List['SalesReturnItem']] = relationship(
        back_populates="ret", cascade="all, delete-orphan"
    )


class SalesReturnItem(Base):
    __tablename__ = "sales_return_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    return_id: Mapped[int] = mapped_column(ForeignKey("sales_returns.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    # 退货成本：确认退货时按原销售出库结转成本回冲，历史退货无此字段时为 0
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0)
    cost_amount: Mapped[float] = mapped_column(Float, default=0.0)

    ret: Mapped[SalesReturn] = relationship(back_populates="items")
    product: Mapped["Product"] = relationship()


class PurchaseReturn(Base):
    """采购退货单：草稿 → 确认（扣减库存并冲减应付）→ 取消可回滚。"""

    __tablename__ = "purchase_returns"

    id: Mapped[int] = mapped_column(primary_key=True)
    return_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    warehouse_id: Mapped[Optional[int]] = mapped_column(ForeignKey("warehouses.id"), nullable=True, default=None)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft/confirmed/cancelled
    total_amount: Mapped[float] = mapped_column(Float, default=0.0)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    # 多级审批
    approval_required: Mapped[int] = mapped_column(Integer, default=0)
    approval_approved: Mapped[int] = mapped_column(Integer, default=0)

    order: Mapped["PurchaseOrder"] = relationship()
    supplier: Mapped["Supplier"] = relationship()
    warehouse: Mapped["Warehouse"] = relationship()
    items: Mapped[List['PurchaseReturnItem']] = relationship(
        back_populates="ret", cascade="all, delete-orphan"
    )


class PurchaseReturnItem(Base):
    __tablename__ = "purchase_return_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    return_id: Mapped[int] = mapped_column(ForeignKey("purchase_returns.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)

    ret: Mapped[PurchaseReturn] = relationship(back_populates="items")
    product: Mapped["Product"] = relationship()


# ---------------- 应付与供应商对账 ----------------
class SupplierPayment(Base):
    """付款单：一笔真实付款，可核销多张采购入库单，应付才算得清。"""

    __tablename__ = "supplier_payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    payment_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    pay_date: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    method: Mapped[str] = mapped_column(String(20), default="银行转账")
    reference: Mapped[str] = mapped_column(String(60), default="", index=True)
    remark: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="posted", index=True)  # pending/posted/voided
    void_reason: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    # 多级审批：配置了付款审批规则时，先挂 pending，审批通过才转 posted 计入应付
    approval_required: Mapped[int] = mapped_column(Integer, default=0)
    approval_approved: Mapped[int] = mapped_column(Integer, default=0)

    supplier: Mapped["Supplier"] = relationship()
    allocations: Mapped[List['SupplierPaymentAllocation']] = relationship(
        back_populates="payment", cascade="all, delete-orphan"
    )


class SupplierPaymentAllocation(Base):
    __tablename__ = "supplier_payment_allocations"
    __table_args__ = (UniqueConstraint("payment_id", "order_id", name="uq_supplier_allocation"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("supplier_payments.id"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    payment: Mapped[SupplierPayment] = relationship(back_populates="allocations")
    order: Mapped["PurchaseOrder"] = relationship()


class SupplierStatement(Base):
    """供应商对账单快照：生成即冻结，本期采购、退货、付款与期末应付都写死在 payload。"""

    __tablename__ = "supplier_statements"

    id: Mapped[int] = mapped_column(primary_key=True)
    statement_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    period_start: Mapped[str] = mapped_column(String(10), index=True)
    period_end: Mapped[str] = mapped_column(String(10), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    opening_amount: Mapped[float] = mapped_column(Float, default=0.0)
    increase_amount: Mapped[float] = mapped_column(Float, default=0.0)
    decrease_amount: Mapped[float] = mapped_column(Float, default=0.0)
    closing_amount: Mapped[float] = mapped_column(Float, default=0.0)
    payload: Mapped[str] = mapped_column(Text, default="")
    content_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    supplier: Mapped["Supplier"] = relationship()


# ---------------- 库存盘点 ----------------
class StocktakeOrder(Base):
    """盘点单：建单时冻结账面数量，录入实盘后一次性生成差异调整。"""

    __tablename__ = "stocktake_orders"
    row_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    id: Mapped[int] = mapped_column(primary_key=True)
    stocktake_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft/pending/completed/cancelled
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    # 差异审批：提交后由第二个人复核，通过才真正调整库存
    submitted_by: Mapped[str] = mapped_column(String(50), default="")
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    approved_by: Mapped[str] = mapped_column(String(50), default="")
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    approve_comment: Mapped[str] = mapped_column(String(300), default="")
    # 多级审批：配置了盘点审批规则时，差异复核走通用审批（支持会签/委托）
    approval_required: Mapped[int] = mapped_column(Integer, default=0)
    approval_approved: Mapped[int] = mapped_column(Integer, default=0)

    warehouse: Mapped["Warehouse"] = relationship()
    items: Mapped[List['StocktakeItem']] = relationship(
        back_populates="stocktake", cascade="all, delete-orphan"
    )


class StocktakeItem(Base):
    __tablename__ = "stocktake_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    stocktake_id: Mapped[int] = mapped_column(ForeignKey("stocktake_orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("storage_locations.id"), index=True)
    book_qty: Mapped[int] = mapped_column(Integer, default=0)
    actual_qty: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    diff_qty: Mapped[int] = mapped_column(Integer, default=0)

    stocktake: Mapped[StocktakeOrder] = relationship(back_populates="items")
    product: Mapped["Product"] = relationship()
    location: Mapped["StorageLocation"] = relationship()


# ---------------- 单据模板 ----------------
class DocumentTemplate(Base):
    """可配置的单据版式：抬头、Logo、可见列、条款、签字栏与纸张。

    同一 doc_type 可有多套模板，is_default 决定打印时使用哪一套；
    配置整体存 JSON，前端新增字段无需改表结构。
    """

    __tablename__ = "document_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    doc_type: Mapped[str] = mapped_column(String(30), index=True)
    name: Mapped[str] = mapped_column(String(60), default="")
    title: Mapped[str] = mapped_column(String(60), default="")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    # 客户上传的 Word 初始格式（.docx）；有该文件时打印直接套用，未上传则用系统内置版式
    word_file: Mapped[str] = mapped_column(String(200), default="")
    word_filename: Mapped[str] = mapped_column(String(200), default="")
    # 智能单据中心：模板原始文件、解析结果、版本与适用范围
    source_format: Mapped[str] = mapped_column(String(10), default="")  # docx/xlsx/pdf/image/config
    source_file: Mapped[str] = mapped_column(String(300), default="")
    source_filename: Mapped[str] = mapped_column(String(200), default="")
    file_hash: Mapped[str] = mapped_column(String(64), default="")
    template_version: Mapped[int] = mapped_column(Integer, default=1)
    scope_type: Mapped[str] = mapped_column(String(20), default="global", index=True)  # global/customer/supplier/warehouse/org
    scope_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    layout: Mapped[dict] = mapped_column(JSON, default=dict)
    analysis: Mapped[dict] = mapped_column(JSON, default=dict)
    usage_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


# ---------------- 入库单 ----------------
class InboundOrder(Base):
    """入库单：草稿 → 确认入库；可由照片识别生成，照片与原始识别结果一并留存。"""

    __tablename__ = "inbound_orders"
    row_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    id: Mapped[int] = mapped_column(primary_key=True)
    inbound_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    purchase_order_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("purchase_orders.id"), nullable=True, default=None, index=True
    )
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    location_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("storage_locations.id"), nullable=True, default=None
    )
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft/confirmed/cancelled
    receipt_date: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    total_amount: Mapped[float] = mapped_column(Float, default=0.0)
    remark: Mapped[str] = mapped_column(Text, default="")
    photo_path: Mapped[str] = mapped_column(String(300), default="")
    photo_name: Mapped[str] = mapped_column(String(200), default="")
    photo_paths: Mapped[str] = mapped_column(Text, default="")  # JSON 数组，多页照片
    ocr_status: Mapped[str] = mapped_column(String(20), default="")  # recognized / manual / failed
    ocr_raw: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)

    supplier: Mapped["Supplier"] = relationship()
    warehouse: Mapped["Warehouse"] = relationship()
    location: Mapped["StorageLocation"] = relationship()
    purchase_order: Mapped["PurchaseOrder"] = relationship()
    items: Mapped[List['InboundItem']] = relationship(
        back_populates="inbound", cascade="all, delete-orphan"
    )


class InboundItem(Base):
    __tablename__ = "inbound_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    inbound_id: Mapped[int] = mapped_column(ForeignKey("inbound_orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    # quantity 始终是基本单位数量；transaction_qty/unit/unit_factor 是交易单位快照
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    transaction_qty: Mapped[float] = mapped_column(Float, default=0.0)
    unit: Mapped[str] = mapped_column(String(20), default="")
    unit_factor: Mapped[float] = mapped_column(Float, default=1.0)
    unit_price: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    # 进项税率（百分数，例如 13 表示 13%）；0 表示未填，不影响金额与应付口径
    tax_rate: Mapped[float] = mapped_column(Float, default=0.0)
    batch_no: Mapped[str] = mapped_column(String(60), default="")
    production_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    expiry_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    remark: Mapped[str] = mapped_column(String(200), default="")

    inbound: Mapped[InboundOrder] = relationship(back_populates="items")
    product: Mapped["Product"] = relationship()


# ---------------- 自动化规则 ----------------
class AutomationRule(Base):
    """自动化规则：把「什么条件下做什么」写成可配置规则，由调度器定期求值。

    动作只允许生成草稿采购单或推送通知，绝不确认订单、审批或改动库存，
    这样即使规则配错，最多多出几张草稿或几条消息，不会动到账实。
    """

    __tablename__ = "automation_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    trigger_type: Mapped[str] = mapped_column(String(30), default="", index=True)
    trigger_config: Mapped[dict] = mapped_column(JSON, default=dict)
    action_type: Mapped[str] = mapped_column(String(30), default="", index=True)
    action_config: Mapped[dict] = mapped_column(JSON, default=dict)
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=240)
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    last_status: Mapped[str] = mapped_column(String(20), default="")
    run_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class AutomationRun(Base):
    """规则执行记录：每次真实执行留一条，失败原因与命中对象都写在这里。"""

    __tablename__ = "automation_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("automation_rules.id"), index=True)
    rule_name: Mapped[str] = mapped_column(String(80), default="")
    status: Mapped[str] = mapped_column(String(20), default="", index=True)  # success/skipped/failed
    summary: Mapped[str] = mapped_column(String(200), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


# ---------------- 生产制造：BOM / 生产订单 / 领料 / 工序 / 费用 ----------------
class BillOfMaterials(Base):
    """物料清单（BOM）：一个成品按 base_qty 产出所需的标准用料。"""

    __tablename__ = "boms"

    id: Mapped[int] = mapped_column(primary_key=True)
    bom_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    name: Mapped[str] = mapped_column(String(100), default="")
    version: Mapped[str] = mapped_column(String(20), default="V1.0")
    base_qty: Mapped[float] = mapped_column(Float, default=1.0)  # 标准产出数量
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active/inactive
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    # ---- 2.2 BOM 单据主表字段：老库由 ensure_schema 增量补列 ----
    bom_type: Mapped[str] = mapped_column(String(20), default="standard", index=True)  # standard/assembly/customer
    bom_group: Mapped[str] = mapped_column(String(50), default="", index=True)  # BOM 分类，企业自定义
    customer_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("customers.id"), nullable=True, default=None, index=True
    )  # 客户专用 BOM，可空
    order_no: Mapped[str] = mapped_column(String(40), default="")  # 关联销售订单号（文本留痕，不建强引用）
    effective_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    expiry_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    yield_rate: Mapped[float] = mapped_column(Float, default=100.0)  # 成品率（%）
    level_count: Mapped[int] = mapped_column(Integer, default=1)  # 多级展开层数（保存时计算）
    material_cost: Mapped[float] = mapped_column(Float, default=0.0)
    labor_cost: Mapped[float] = mapped_column(Float, default=0.0)
    energy_cost: Mapped[float] = mapped_column(Float, default=0.0)
    manufacturing_cost: Mapped[float] = mapped_column(Float, default=0.0)
    total_cost: Mapped[float] = mapped_column(Float, default=0.0)
    # 成本来源：cost_price / moving_average / purchase / manual / none；未计算时为 none
    cost_source: Mapped[str] = mapped_column(String(20), default="none")
    cost_calculated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, nullable=True, default=None
    )
    # 审核状态：draft 草稿 / pending 待审核 / approved 已审核 / rejected 已驳回 / obsolete 已停用
    audit_status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    auditor: Mapped[str] = mapped_column(String(50), default="")
    audited_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    # 版本链：修改已审核 BOM 时新增一行，指向被替代的旧版本，旧版本不删除
    previous_bom_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("boms.id"), nullable=True, default=None, index=True
    )
    change_reason: Mapped[str] = mapped_column(String(300), default="")

    product: Mapped["Product"] = relationship()
    customer: Mapped[Optional["Customer"]] = relationship()
    items: Mapped[List['BomItem']] = relationship(
        back_populates="bom", cascade="all, delete-orphan"
    )


class BomItem(Base):
    """BOM 用料明细：base_qty 个成品需要多少子件。"""

    __tablename__ = "bom_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    bom_id: Mapped[int] = mapped_column(ForeignKey("boms.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[float] = mapped_column(Float, default=1.0)
    remark: Mapped[str] = mapped_column(String(200), default="")
    # ---- 2.2 BOM 子件明细字段 ----
    seq: Mapped[int] = mapped_column(Integer, default=0)  # 行号
    unit: Mapped[str] = mapped_column(String(20), default="")  # 子件单位快照
    loss_rate: Mapped[float] = mapped_column(Float, default=0.0)  # 损耗率（0.02 = 2%）
    usage_ratio: Mapped[float] = mapped_column(Float, default=1.0)  # 用量比例
    is_customer_supplied: Mapped[bool] = mapped_column(Boolean, default=False)  # 客供料
    customer_product_code: Mapped[str] = mapped_column(String(60), default="")
    customer_product_name: Mapped[str] = mapped_column(String(100), default="")
    customer_product_spec: Mapped[str] = mapped_column(String(100), default="")
    process_name: Mapped[str] = mapped_column(String(60), default="")  # 所属工序/工艺
    unit_price: Mapped[float] = mapped_column(Float, default=0.0)  # 0 表示按成本来源实时取价
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    tax_rate: Mapped[float] = mapped_column(Float, default=0.0)  # 税率（%）
    tax_price: Mapped[float] = mapped_column(Float, default=0.0)
    tax_amount: Mapped[float] = mapped_column(Float, default=0.0)
    work_amount: Mapped[float] = mapped_column(Float, default=0.0)  # 加工金额
    # 子件默认领料仓库/库位：生产领料与备料按此推荐，不改变库存余额口径
    default_warehouse_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("warehouses.id"), nullable=True, default=None, index=True
    )
    default_location_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("storage_locations.id"), nullable=True, default=None
    )

    bom: Mapped["BillOfMaterials"] = relationship(back_populates="items")
    product: Mapped["Product"] = relationship()
    substitutes: Mapped[List['BomItemSubstitute']] = relationship(
        back_populates="item", cascade="all, delete-orphan"
    )


class BomItemSubstitute(Base):
    """BOM 子件替代料：主料不足时按优先级用替代料覆盖，不改变主料标准用量。

    usage_ratio 表示「1 个主料需要用多少个替代料顶替」，默认 1:1；
    priority 越小越优先使用。替代料只参与需求测算与建议，不会自动改库存。
    """

    __tablename__ = "bom_item_substitutes"
    __table_args__ = (
        UniqueConstraint("bom_item_id", "product_id", name="uq_bom_item_substitute"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    bom_item_id: Mapped[int] = mapped_column(ForeignKey("bom_items.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    usage_ratio: Mapped[float] = mapped_column(Float, default=1.0)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    remark: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    item: Mapped["BomItem"] = relationship(back_populates="substitutes")
    product: Mapped["Product"] = relationship()


class ProductionOrder(Base):
    """生产订单：下达时按 BOM 展开用料，领料扣料、完工入库成品。"""

    __tablename__ = "production_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    bom_id: Mapped[Optional[int]] = mapped_column(ForeignKey("boms.id"), nullable=True, default=None)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    # draft=草稿 / released=已下达（用料已展开） / in_progress=生产中 / completed=已完工 / cancelled=已取消
    source_order_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sales_orders.id"), nullable=True, default=None, index=True
    )
    plan_start: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    plan_end: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    total_cost: Mapped[float] = mapped_column(Float, default=0.0)
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    released_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    # ---- 生产协同中心扩展（排程 / 策略 / 执行结果），老库由 ensure_schema 补列 ----
    line_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_lines.id"), nullable=True, default=None, index=True
    )
    strategy: Mapped[str] = mapped_column(String(20), default="mto")  # mto/mts/hybrid
    priority: Mapped[int] = mapped_column(Integer, default=5)  # 1-10，10 最紧急
    source_type: Mapped[str] = mapped_column(String(20), default="manual")  # manual/sales/stock/urgent
    source_no: Mapped[str] = mapped_column(String(40), default="")
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    frozen: Mapped[bool] = mapped_column(Boolean, default=False)  # 计划冻结：不参与自动重排
    bom_version: Mapped[str] = mapped_column(String(20), default="")  # 下达时固化的 BOM 版本
    # 2.2：下达瞬间固化的 BOM 明细快照（JSON），后续 BOM 改版不影响历史工单用料
    bom_snapshot: Mapped[str] = mapped_column(Text, default="")
    plan_version: Mapped[int] = mapped_column(Integer, default=0)  # 最近一次排程版本
    reported_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 累计实际投产数量
    good_qty: Mapped[float] = mapped_column(Float, default=0.0)
    defect_qty: Mapped[float] = mapped_column(Float, default=0.0)
    rework_qty: Mapped[float] = mapped_column(Float, default=0.0)
    scrap_qty: Mapped[float] = mapped_column(Float, default=0.0)
    material_cost: Mapped[float] = mapped_column(Float, default=0.0)  # 材料成本（消耗口径）
    ai_reason: Mapped[str] = mapped_column(String(300), default="")  # 排程 / 调整原因留痕

    product: Mapped["Product"] = relationship(foreign_keys=[product_id])
    bom: Mapped[Optional["BillOfMaterials"]] = relationship()
    warehouse: Mapped["Warehouse"] = relationship()
    line: Mapped[Optional["ProductionLine"]] = relationship()
    materials: Mapped[List['ProductionMaterial']] = relationship(
        back_populates="production", cascade="all, delete-orphan", order_by="ProductionMaterial.id"
    )
    processes: Mapped[List['ProductionProcess']] = relationship(
        back_populates="production", cascade="all, delete-orphan", order_by="ProductionProcess.seq"
    )
    expenses: Mapped[List['ProductionExpense']] = relationship(
        back_populates="production", cascade="all, delete-orphan"
    )


class ProductionMaterial(Base):
    """生产用料需求：required_qty 为 BOM 展开的需求量，issued_qty 为已领料量。"""

    __tablename__ = "production_materials"
    __table_args__ = (UniqueConstraint("production_id", "product_id", name="uq_production_material"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    required_qty: Mapped[float] = mapped_column(Float, default=0.0)
    issued_qty: Mapped[float] = mapped_column(Float, default=0.0)
    warehouse_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("warehouses.id"), nullable=True, default=None
    )  # 领料仓，取消生产时按此仓退回
    # ---- 生产协同中心扩展：各项数量以材料台账流水为准，这里是便于列表展示的汇总 ----
    allocated_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 已预留
    overissue_issued_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 超领实际发料
    consumed_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 已确认实际消耗
    damaged_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 已确认损坏
    scrapped_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 已确认报废
    returned_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 已退料

    production: Mapped["ProductionOrder"] = relationship(back_populates="materials")
    product: Mapped["Product"] = relationship()
    warehouse: Mapped[Optional["Warehouse"]] = relationship()


class ProductionProcess(Base):
    """工序节点：下达时按默认工艺生成，完成后可扫码报工。"""

    __tablename__ = "production_processes"

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    name: Mapped[str] = mapped_column(String(50), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending/completed
    operator: Mapped[str] = mapped_column(String(50), default="")
    scanned_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    remark: Mapped[str] = mapped_column(String(200), default="")

    production: Mapped["ProductionOrder"] = relationship(back_populates="processes")


class ProductionExpense(Base):
    """生产费用：人工、制造费用等，完工时与材料成本一起归集到生产订单。"""

    __tablename__ = "production_expenses"

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    category: Mapped[str] = mapped_column(String(20), default="制造费用")
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    remark: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    production: Mapped["ProductionOrder"] = relationship(back_populates="expenses")


class ProductionIssueRequest(Base):
    """生产领料幂等记录：同一工单 + 同一幂等键只真正扣减一次库存。

    幂等键由调用方传入（请求体 idempotency_key 或 Idempotency-Key 头）；
    payload_hash 用于识别「同一幂等键但内容不同」的冲突提交。
    """

    __tablename__ = "production_issue_requests"
    __table_args__ = (
        UniqueConstraint("production_id", "idempotency_key", name="uq_production_issue_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(120), index=True)
    payload_hash: Mapped[str] = mapped_column(String(64), default="")
    warehouse_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("warehouses.id"), nullable=True, default=None
    )
    items_json: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


# ---------------- 销售报价 ----------------
class Quotation(Base):
    """销售报价单：报价经客户确认后可直接转成销售订单草稿。"""

    __tablename__ = "quotations"

    id: Mapped[int] = mapped_column(primary_key=True)
    quote_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    # draft=草稿 / sent=已发送 / accepted=客户确认 / rejected=已失效 / converted=已转订单
    valid_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    total_amount: Mapped[float] = mapped_column(Float, default=0.0)
    discount_amount: Mapped[float] = mapped_column(Float, default=0.0)
    converted_order_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sales_orders.id"), nullable=True, default=None
    )
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    customer: Mapped["Customer"] = relationship()
    items: Mapped[List['QuotationItem']] = relationship(
        back_populates="quotation", cascade="all, delete-orphan"
    )


class QuotationItem(Base):
    __tablename__ = "quotation_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    quotation_id: Mapped[int] = mapped_column(ForeignKey("quotations.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)

    quotation: Mapped["Quotation"] = relationship(back_populates="items")
    product: Mapped["Product"] = relationship()


# ---------------- 采购申请 ----------------
class PurchaseRequisition(Base):
    """采购申请单：需求部门先提申请，审批通过后转成采购订单，避免口头采购。"""

    __tablename__ = "purchase_requisitions"

    id: Mapped[int] = mapped_column(primary_key=True)
    req_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    # draft=草稿 / pending=待审批 / approved=已批准 / rejected=已驳回 / converted=已转采购单 / cancelled=已取消
    needed_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    remark: Mapped[str] = mapped_column(Text, default="")
    approved_by: Mapped[str] = mapped_column(String(50), default="")
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    # 多级审批：应走几级、已完成几级；0 表示沿用单级流程
    approval_required: Mapped[int] = mapped_column(Integer, default=0)
    approval_approved: Mapped[int] = mapped_column(Integer, default=0)
    converted_order_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("purchase_orders.id"), nullable=True, default=None
    )
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    items: Mapped[List['PurchaseRequisitionItem']] = relationship(
        back_populates="requisition", cascade="all, delete-orphan"
    )


class PurchaseRequisitionItem(Base):
    __tablename__ = "purchase_requisition_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    requisition_id: Mapped[int] = mapped_column(ForeignKey("purchase_requisitions.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    est_price: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    remark: Mapped[str] = mapped_column(String(200), default="")

    requisition: Mapped["PurchaseRequisition"] = relationship(back_populates="items")
    product: Mapped["Product"] = relationship()


# ---------------- 库存调整单据（盘盈入库 / 盘亏出库 / 成本调整） ----------------
class ApprovalSla(Base):
    """审批超时规则：待审批超过 remind_hours 小时提醒，超过 escalate_hours 小时升级到上级。"""

    __tablename__ = "approval_slas"

    id: Mapped[int] = mapped_column(primary_key=True)
    doc_type: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    remind_hours: Mapped[int] = mapped_column(Integer, default=24)  # N：到时提醒审批人
    escalate_hours: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)  # M：到时升级上级，空=不升级
    enabled: Mapped[int] = mapped_column(Integer, default=1)
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class StockAdjustment(Base):
    """库存调整单：盘盈、盘亏走数量，成本调整只改单位成本不动数量。"""

    __tablename__ = "stock_adjustments"

    id: Mapped[int] = mapped_column(primary_key=True)
    adjust_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    adjust_type: Mapped[str] = mapped_column(String(20), default="gain", index=True)  # gain/loss/cost
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft/posted/cancelled
    total_amount: Mapped[float] = mapped_column(Float, default=0.0)
    reason: Mapped[str] = mapped_column(Text, default="")
    # 来源追溯：盘点生成的调整单记录盘点单号，避免重复生成
    source_type: Mapped[str] = mapped_column(String(20), default="", index=True)
    source_no: Mapped[str] = mapped_column(String(40), default="", index=True)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)

    warehouse: Mapped["Warehouse"] = relationship()
    items: Mapped[List['StockAdjustmentItem']] = relationship(
        back_populates="adjustment", cascade="all, delete-orphan"
    )


class StockAdjustmentItem(Base):
    __tablename__ = "stock_adjustment_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    adjustment_id: Mapped[int] = mapped_column(ForeignKey("stock_adjustments.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=0)  # 盘盈/盘亏数量
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0)  # 成本调整时为调整后的单位成本
    amount: Mapped[float] = mapped_column(Float, default=0.0)  # 金额影响

    adjustment: Mapped["StockAdjustment"] = relationship(back_populates="items")
    product: Mapped["Product"] = relationship()


# ---------------- 采购询价 ----------------
class PurchaseInquiry(Base):
    """采购询价单：一个需求商品对应多家供应商报价，选定报价后转采购订单。"""

    __tablename__ = "purchase_inquiries"

    id: Mapped[int] = mapped_column(primary_key=True)
    inquiry_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    # draft=草稿 / open=询价中 / closed=已截止 / converted=已转采购订单
    deadline: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    remark: Mapped[str] = mapped_column(Text, default="")
    converted_order_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("purchase_orders.id"), nullable=True, default=None
    )
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    product: Mapped["Product"] = relationship()
    quotes: Mapped[List['PurchaseInquiryQuote']] = relationship(
        back_populates="inquiry", cascade="all, delete-orphan"
    )


class PurchaseInquiryQuote(Base):
    __tablename__ = "purchase_inquiry_quotes"
    __table_args__ = (UniqueConstraint("inquiry_id", "supplier_id", name="uq_inquiry_supplier"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    inquiry_id: Mapped[int] = mapped_column(ForeignKey("purchase_inquiries.id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    unit_price: Mapped[float] = mapped_column(Float, default=0.0)
    remark: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    inquiry: Mapped["PurchaseInquiry"] = relationship(back_populates="quotes")
    supplier: Mapped["Supplier"] = relationship()


# ---------------- 发票管理 ----------------
class Invoice(Base):
    """发票台账：销项（开给客户）与进项（供应商开入）统一登记，含进项认证标记。"""

    __tablename__ = "invoices"

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_no: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    direction: Mapped[str] = mapped_column(String(20), default="sales", index=True)  # sales 销项 / purchase 进项
    partner_name: Mapped[str] = mapped_column(String(100), default="", index=True)  # 客户或供应商名称
    order_no: Mapped[str] = mapped_column(String(40), default="", index=True)  # 关联单据号
    amount: Mapped[float] = mapped_column(Float, default=0.0)  # 不含税金额
    tax_rate: Mapped[float] = mapped_column(Float, default=0.0)  # 税率(%)
    tax_amount: Mapped[float] = mapped_column(Float, default=0.0)  # 税额
    total_amount: Mapped[float] = mapped_column(Float, default=0.0)  # 价税合计
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending/issued/voided
    certified: Mapped[bool] = mapped_column(Boolean, default=False)  # 进项已认证
    certified_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)  # 已审核
    reviewed_by: Mapped[str] = mapped_column(String(50), default="")
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    issue_date: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class PrintJob(Base):
    """打印记录：谁在什么时候按哪个模板打了哪张单，便于补打与审计。"""

    __tablename__ = "print_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), default="single", index=True)  # single/batch/calibration
    doc_type: Mapped[str] = mapped_column(String(30), default="", index=True)
    doc_ids: Mapped[str] = mapped_column(String(300), default="")  # 逗号分隔，批量时多条
    doc_nos: Mapped[str] = mapped_column(String(600), default="")
    template_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    copies: Mapped[int] = mapped_column(Integer, default=1)
    watermark: Mapped[str] = mapped_column(String(50), default="")
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    operator: Mapped[str] = mapped_column(String(50), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


# ---------------- 智能单据中心：模板版本 / 字段映射 / 生成 / 识别 ----------------
class DocumentTemplateVersion(Base):
    """模板版本快照：模板修改或重新解析时追加版本，历史生成单据始终引用旧版本。"""

    __tablename__ = "document_template_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("document_templates.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    source_format: Mapped[str] = mapped_column(String(10), default="")
    source_file: Mapped[str] = mapped_column(String(300), default="")
    layout: Mapped[dict] = mapped_column(JSON, default=dict)
    analysis: Mapped[dict] = mapped_column(JSON, default=dict)
    mappings: Mapped[list] = mapped_column(JSON, default=list)
    note: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class DocumentFieldMapping(Base):
    """模板字段 → ERP 数据源映射；一条记录对应一个可填充字段。"""

    __tablename__ = "document_field_mappings"

    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("document_templates.id"), index=True)
    template_version: Mapped[int] = mapped_column(Integer, default=1)
    source_field: Mapped[str] = mapped_column(String(120), default="")  # ERP 数据路径，如 partner.name
    target_field: Mapped[str] = mapped_column(String(120), default="")  # 模板字段/锚点 id
    label: Mapped[str] = mapped_column(String(100), default="")
    field_type: Mapped[str] = mapped_column(String(20), default="text")  # text/money/number/date/items
    transform_rule: Mapped[str] = mapped_column(String(40), default="")
    required: Mapped[bool] = mapped_column(Boolean, default=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    mapping_status: Mapped[str] = mapped_column(String(20), default="unmapped", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class GeneratedDocument(Base):
    """已生成单据：冻结生成时的业务数据快照，模板升级不影响历史文件。"""

    __tablename__ = "generated_documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    doc_type: Mapped[str] = mapped_column(String(30), default="", index=True)
    business_record_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    business_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    template_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    template_version: Mapped[int] = mapped_column(Integer, default=0)
    source_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    snapshot_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    output_format: Mapped[str] = mapped_column(String(10), default="pdf", index=True)
    output_file: Mapped[str] = mapped_column(String(300), default="")
    output_filename: Mapped[str] = mapped_column(String(200), default="")
    file_hash: Mapped[str] = mapped_column(String(64), default="")
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    generation_status: Mapped[str] = mapped_column(String(20), default="generated", index=True)  # generated/failed
    error_message: Mapped[str] = mapped_column(Text, default="")
    idempotency_key: Mapped[str] = mapped_column(String(80), default="", index=True)
    created_by: Mapped[str] = mapped_column(String(50), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class DocumentRecognition(Base):
    """图片/扫描件识别记录：保留原始文本、置信度、匹配结果与错误，不直接生成正式单据。"""

    __tablename__ = "document_recognitions"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_file: Mapped[str] = mapped_column(String(300), default="")
    source_filename: Mapped[str] = mapped_column(String(200), default="")
    media_type: Mapped[str] = mapped_column(String(20), default="")
    doc_type: Mapped[str] = mapped_column(String(30), default="", index=True)
    raw_text: Mapped[str] = mapped_column(Text, default="")
    extracted: Mapped[dict] = mapped_column(JSON, default=dict)
    confidence: Mapped[dict] = mapped_column(JSON, default=dict)
    matching: Mapped[dict] = mapped_column(JSON, default=dict)
    engine: Mapped[str] = mapped_column(String(30), default="")
    recognition_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending/succeeded/partial/failed/unsupported
    error_details: Mapped[str] = mapped_column(Text, default="")
    matched_type: Mapped[str] = mapped_column(String(30), default="")
    matched_record_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    created_by: Mapped[str] = mapped_column(String(50), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class DocumentPrintRecord(Base):
    """单据打印记录：记录生成文件、打印机、纸张、份数与结果，支持补打审计。"""

    __tablename__ = "document_print_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    generated_document_id: Mapped[int] = mapped_column(
        ForeignKey("generated_documents.id"), index=True
    )
    printer_name: Mapped[str] = mapped_column(String(120), default="")
    paper_size: Mapped[str] = mapped_column(String(30), default="A4")
    orientation: Mapped[str] = mapped_column(String(10), default="portrait")
    print_copies: Mapped[int] = mapped_column(Integer, default=1)
    print_status: Mapped[str] = mapped_column(String(20), default="submitted", index=True)  # submitted/success/failed/exported
    mode: Mapped[str] = mapped_column(String(20), default="browser")  # browser/electron/export
    detail: Mapped[str] = mapped_column(Text, default="")
    operator_id: Mapped[str] = mapped_column(String(50), default="", index=True)
    printed_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


# ---------------- 总账：会计科目 / 记账凭证 ----------------
class Account(Base):
    """会计科目（中国小企业会计准则），code 为科目编码，一级科目唯一。"""

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # 1001 / 1002 ...
    name: Mapped[str] = mapped_column(String(60), index=True)
    category: Mapped[str] = mapped_column(String(20), default="资产")  # 资产/负债/所有者权益/成本/损益
    direction: Mapped[str] = mapped_column(String(4), default="dr")  # dr 借方 / cr 贷方（正常余额方向）
    parent_code: Mapped[str] = mapped_column(String(20), default="", index=True)  # 上级科目，一级为 ""
    level: Mapped[int] = mapped_column(Integer, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Voucher(Base):
    """记账凭证：复式记账，借贷必相等。status: draft 草稿 / posted 已记账 / voided 作废。"""

    __tablename__ = "vouchers"

    id: Mapped[int] = mapped_column(primary_key=True)
    voucher_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    period: Mapped[str] = mapped_column(String(7), index=True)  # 2026-11
    voucher_date: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    summary: Mapped[str] = mapped_column(String(200), default="")
    total_debit: Mapped[float] = mapped_column(Float, default=0.0)
    total_credit: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="posted", index=True)
    source_type: Mapped[str] = mapped_column(String(30), default="manual", index=True)  # manual/sales/payment/purchase/supplier_payment
    source_no: Mapped[str] = mapped_column(String(60), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class VoucherLine(Base):
    """凭证分录：每个科目一行，借贷单边金额。account_code/name 冗余保存，便于报表直接聚合。"""

    __tablename__ = "voucher_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    voucher_id: Mapped[int] = mapped_column(Integer, index=True)
    account_code: Mapped[str] = mapped_column(String(20), default="", index=True)
    account_name: Mapped[str] = mapped_column(String(60), default="")
    summary: Mapped[str] = mapped_column(String(200), default="")
    debit: Mapped[float] = mapped_column(Float, default=0.0)
    credit: Mapped[float] = mapped_column(Float, default=0.0)
    partner_name: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# ---------------- 期末结账 / 会计期间 ----------------
class AccountPeriod(Base):
    """会计期间：period=YYYY-MM，status=open/closed。

    期间关闭后禁止再改该期间的凭证（记账、作废、自动生成），
    并生成一张「结转损益」凭证把损益类科目余额转入本年利润；反结账时冲回。
    """

    __tablename__ = "account_periods"

    id: Mapped[int] = mapped_column(primary_key=True)
    period: Mapped[str] = mapped_column(String(7), unique=True, index=True)  # 2026-11
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)  # open/closed
    carry_voucher_no: Mapped[str] = mapped_column(String(40), default="")  # 结转损益凭证号，反结账时冲回
    closed_by: Mapped[str] = mapped_column(String(50), default="")
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    reopened_by: Mapped[str] = mapped_column(String(50), default="")
    reopened_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)


# ---------------- 银行流水对账 ----------------
class BankStatement(Base):
    """银行流水行：从网银导出文件导入，逐条登记并尝试与应收/应付核销。"""

    __tablename__ = "bank_statements"

    id: Mapped[int] = mapped_column(primary_key=True)
    bank_account: Mapped[str] = mapped_column(String(60), default="", index=True)
    # 唯一流水标识：银行流水号 + 交易日期 + 金额，避免重复导入
    ref_no: Mapped[str] = mapped_column(String(60), default="", index=True)  # 银行流水号/凭证号
    trans_date: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    direction: Mapped[str] = mapped_column(String(10), default="in", index=True)  # in 流入 / out 流出
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    counterparty: Mapped[str] = mapped_column(String(100), default="", index=True)  # 对方户名
    summary: Mapped[str] = mapped_column(String(200), default="")  # 摘要/备注
    status: Mapped[str] = mapped_column(String(20), default="unmatched", index=True)  # unmatched/matched/ignored
    # 匹配结果：unmatched=未匹配 / matched=已生成收付款核销 / ignored=已忽略（费用、手续费等）
    matched_type: Mapped[str] = mapped_column(String(20), default="")  # receipt 收款 / payment 付款
    matched_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)  # 生成的收/付款单 id
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class BankStatementMatch(Base):
    """银行流水对账建议：一条流水给出一组核销候选，用户确认后落库生成收/付款单。"""

    __tablename__ = "bank_statement_matches"

    id: Mapped[int] = mapped_column(primary_key=True)
    statement_id: Mapped[int] = mapped_column(ForeignKey("bank_statements.id"), index=True)
    partner_type: Mapped[str] = mapped_column(String(10), default="customer")  # customer / supplier
    partner_id: Mapped[int] = mapped_column(Integer, index=True)
    partner_name: Mapped[str] = mapped_column(String(100), default="")
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    confidence: Mapped[str] = mapped_column(String(10), default="low")  # high/medium/low
    strategy: Mapped[str] = mapped_column(String(20), default="")
    allocations: Mapped[str] = mapped_column(Text, default="")  # JSON 数组：核销建议明细
    status: Mapped[str] = mapped_column(String(20), default="suggested", index=True)  # suggested/applied/dismissed
    applied_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# ---------------- AI 经营决策 2.0 ----------------
class DecisionRecord(Base):
    """AI 经营建议与执行效果：从「提出」到「采纳/执行/复盘」的完整闭环。

    AI 只能写建议，不能直接改业务数据；采纳与执行由人确认，系统只负责记录
    预期效果与实际效果，用于持续评估建议有效性。
    """

    __tablename__ = "decision_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    category: Mapped[str] = mapped_column(String(20), default="operation", index=True)
    # cashflow / purchase / inventory / customer / supplier / risk / report
    level: Mapped[str] = mapped_column(String(10), default="info", index=True)  # info/warning/danger
    summary: Mapped[str] = mapped_column(Text, default="")
    suggestion: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)  # 数据依据与计算口径
    expected_effect: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="suggested", index=True)
    # suggested / accepted / rejected / executed / verified
    result: Mapped[str] = mapped_column(Text, default="")
    actual_effect: Mapped[Optional[float]] = mapped_column(Float, nullable=True, default=None)
    cost: Mapped[float] = mapped_column(Float, default=0.0)
    accuracy: Mapped[Optional[float]] = mapped_column(Float, nullable=True, default=None)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    accepted_by: Mapped[str] = mapped_column(String(50), default="")
    accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    executed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class AiActionLog(Base):
    """AI 操作审计：记录谁、用什么模型、调用了什么、访问了哪些数据。

    action_level 对应安全分级：L1 只读分析自动执行，L2 只生成草稿，
    L3 高风险操作必须人工审批。idempotency_key 用于阻断重复执行。
    """

    __tablename__ = "ai_action_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), default="", index=True)
    role: Mapped[str] = mapped_column(String(20), default="", index=True)
    model: Mapped[str] = mapped_column(String(100), default="")
    action_level: Mapped[str] = mapped_column(String(4), default="L1", index=True)
    action_type: Mapped[str] = mapped_column(String(50), default="", index=True)
    tool_name: Mapped[str] = mapped_column(String(50), default="")
    idempotency_key: Mapped[str] = mapped_column(String(120), default="", index=True)
    data_scope: Mapped[str] = mapped_column(String(30), default="")
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    before_data: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True, default=None)
    after_data: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True, default=None)
    approval_required: Mapped[bool] = mapped_column(Boolean, default=False)
    approval_status: Mapped[str] = mapped_column(String(20), default="not_required", index=True)
    status: Mapped[str] = mapped_column(String(20), default="success", index=True)  # success/failed/duplicated
    result: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class PredictionSnapshot(Base):
    """预测留痕：保存模型版本、预测区间与预测值，之后与真实值对比算准确率。

    没有留痕就无法证明预测有效，也无法在下一次预测时校正偏差。
    """

    __tablename__ = "prediction_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), default="demand", index=True)
    # demand / sales / cashflow
    target_type: Mapped[str] = mapped_column(String(20), default="product", index=True)
    target_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    model: Mapped[str] = mapped_column(String(40), default="")
    # 预测时的数据范围：空=全部数据；非空=仅该用户名负责的数据，读取时按此隔离
    owner: Mapped[str] = mapped_column(String(50), default="", index=True)
    horizon_days: Mapped[int] = mapped_column(Integer, default=30)
    period_start: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    period_end: Mapped[datetime] = mapped_column(DateTime, default=now)
    predicted: Mapped[float] = mapped_column(Float, default=0.0)
    actual: Mapped[Optional[float]] = mapped_column(Float, nullable=True, default=None)
    error: Mapped[Optional[float]] = mapped_column(Float, nullable=True, default=None)
    data_days: Mapped[int] = mapped_column(Integer, default=0)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    # 预测明细（JSON）：现金流分层金额、情景假设等，便于事后复盘而不用重算
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


# ================= 智能生产协同中心 =================
class ProductionSetting(Base):
    """生产协同全局参数（单行）：风险阈值、冻结窗口、默认班次等可运行配置。"""

    __tablename__ = "production_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    auto_approve_overissue: Mapped[bool] = mapped_column(Boolean, default=False)
    low_risk_qty: Mapped[float] = mapped_column(Float, default=10.0)  # 低风险数量上限
    medium_risk_ratio: Mapped[float] = mapped_column(Float, default=5.0)  # 超 BOM 比例(%)上限
    high_risk_amount: Mapped[float] = mapped_column(Float, default=500.0)  # 高风险金额阈值
    freeze_days: Mapped[int] = mapped_column(Integer, default=1)  # 计划冻结窗口（天）
    shift_hours: Mapped[float] = mapped_column(Float, default=8.0)  # 默认每班工时
    shift_start_hour: Mapped[int] = mapped_column(Integer, default=8)
    loss_rate_default: Mapped[float] = mapped_column(Float, default=0.02)  # 默认工艺损耗率
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class ProductionPolicy(Base):
    """产品级生产策略：MTO / MTS / 混合、库存参数、批量与提前期。"""

    __tablename__ = "production_policies"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), unique=True, index=True)
    strategy: Mapped[str] = mapped_column(String(20), default="mto")  # mto/mts/hybrid
    allow_early: Mapped[bool] = mapped_column(Boolean, default=True)
    safety_stock: Mapped[float] = mapped_column(Float, default=0.0)
    min_stock: Mapped[float] = mapped_column(Float, default=0.0)
    max_stock: Mapped[float] = mapped_column(Float, default=0.0)
    reorder_point: Mapped[float] = mapped_column(Float, default=0.0)
    target_stock: Mapped[float] = mapped_column(Float, default=0.0)
    min_batch: Mapped[float] = mapped_column(Float, default=0.0)
    max_batch: Mapped[float] = mapped_column(Float, default=0.0)
    lead_days: Mapped[int] = mapped_column(Integer, default=0)
    default_line_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_lines.id"), nullable=True, default=None
    )
    remark: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    product: Mapped["Product"] = relationship()
    default_line: Mapped[Optional["ProductionLine"]] = relationship()


class ProductionLine(Base):
    """生产线档案：产能、班次、换线、维护与状态。"""

    __tablename__ = "production_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80), index=True)
    workshop: Mapped[str] = mapped_column(String(60), default="")
    # normal / scheduled / maintenance / fault / paused / pending_resume
    status: Mapped[str] = mapped_column(String(20), default="normal", index=True)
    shift_hours: Mapped[float] = mapped_column(Float, default=8.0)  # 每班可用工时
    shifts: Mapped[int] = mapped_column(Integer, default=1)  # 每天班次
    speed: Mapped[float] = mapped_column(Float, default=0.0)  # 标准产能（件/小时），0=未配置
    efficiency: Mapped[float] = mapped_column(Float, default=1.0)  # 综合效率系数
    changeover_minutes: Mapped[int] = mapped_column(Integer, default=30)
    cleaning_minutes: Mapped[int] = mapped_column(Integer, default=0)
    allow_overtime: Mapped[bool] = mapped_column(Boolean, default=False)
    manager: Mapped[str] = mapped_column(String(50), default="")
    remark: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    capabilities: Mapped[List["ProductionLineCapability"]] = relationship(
        back_populates="line", cascade="all, delete-orphan"
    )
    maintenances: Mapped[List["ProductionLineMaintenance"]] = relationship(
        back_populates="line", cascade="all, delete-orphan"
    )


class ProductionLineCapability(Base):
    """产品 × 生产线适配关系：多对多，含优先级、速度、效率和换线时间。"""

    __tablename__ = "production_line_capabilities"
    __table_args__ = (UniqueConstraint("line_id", "product_id", name="uq_line_product"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("production_lines.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    priority: Mapped[int] = mapped_column(Integer, default=1)  # 1 最优先
    speed: Mapped[float] = mapped_column(Float, default=0.0)  # 0=沿用产线速度
    efficiency: Mapped[float] = mapped_column(Float, default=1.0)
    changeover_minutes: Mapped[int] = mapped_column(Integer, default=0)  # 0=沿用产线
    allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    restriction: Mapped[str] = mapped_column(String(200), default="")

    line: Mapped["ProductionLine"] = relationship(back_populates="capabilities")
    product: Mapped["Product"] = relationship()


class ProductionLineMaintenance(Base):
    """产线维护 / 换线 / 停机占用时间段，排程时跳过。"""

    __tablename__ = "production_line_maintenances"

    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("production_lines.id"), index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    end_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    kind: Mapped[str] = mapped_column(String(20), default="maintenance")  # maintenance/changeover/downtime
    reason: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    line: Mapped["ProductionLine"] = relationship(back_populates="maintenances")


class ProductionPlanVersion(Base):
    """生产计划版本：每次排程 / 重排的快照，可回溯。"""

    __tablename__ = "production_plan_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=1, index=True)
    source: Mapped[str] = mapped_column(String(20), default="auto")  # auto/manual/urgent/reschedule
    reason: Mapped[str] = mapped_column(String(300), default="")
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    items: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class ProductionMaterialAllocation(Base):
    """全局物料分配账本：同一批库存只能分配给一个工单，防止重复占用。"""

    __tablename__ = "production_material_allocations"

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    material_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_materials.id"), nullable=True, default=None, index=True
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    warehouse_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("warehouses.id"), nullable=True, default=None
    )
    location_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("storage_locations.id"), nullable=True, default=None
    )
    batch_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    quantity: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="reserved", index=True)
    # reserved=预留 / locked=锁定（已备料待领）/ consumed=已领用 / released=已释放
    demand_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    note: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    production: Mapped["ProductionOrder"] = relationship()
    product: Mapped["Product"] = relationship()


class ProductionMaterialLedger(Base):
    """工单材料统一台账：领料、超领、消耗、损坏、报废、退料逐笔记录，不可直接改写总量。"""

    __tablename__ = "production_material_ledger"

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    material_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_materials.id"), nullable=True, default=None, index=True
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    # 替代料领用时记录被替代的主料商品 ID，便于成本差异与追溯下钻
    substitute_for_product_id: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True, default=None, index=True
    )
    batch_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    warehouse_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    location_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    # issue=正常领料 / overissue_issue=超领发料 / consumption=实际消耗 / damage=损坏
    # / scrap=报废 / return=退料 / adjust=调整
    event_type: Mapped[str] = mapped_column(String(24), index=True)
    quantity: Mapped[float] = mapped_column(Float, default=0.0)  # 该笔业务数量（正数）
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(20), default="normal")  # normal/overissue
    ref_type: Mapped[str] = mapped_column(String(20), default="")  # overissue/damage/return/report
    ref_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    ref_no: Mapped[str] = mapped_column(String(40), default="")
    idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(100), unique=True, nullable=True, default=None
    )
    remark: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)

    product: Mapped["Product"] = relationship()


class ProductionOverissue(Base):
    """生产超领单：产线申请 → 审批 → 仓库发料 → 退料，数量分阶段记录，申请不等于发料。"""

    __tablename__ = "production_overissues"

    id: Mapped[int] = mapped_column(primary_key=True)
    overissue_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    material_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_materials.id"), nullable=True, default=None
    )
    batch_no: Mapped[str] = mapped_column(String(60), default="")
    warehouse_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("warehouses.id"), nullable=True, default=None
    )
    location_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("storage_locations.id"), nullable=True, default=None
    )
    source_issue_no: Mapped[str] = mapped_column(String(40), default="")  # 原领料单号
    original_issue_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 原始领料数量
    used_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 已使用数量
    remaining_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 线边剩余
    damage_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 损坏数量
    apply_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 申请数量
    approved_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 批准数量
    issued_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 实际发料数量
    returned_qty: Mapped[float] = mapped_column(Float, default=0.0)  # 已退料数量
    reason_code: Mapped[str] = mapped_column(String(30), default="other", index=True)
    reason_text: Mapped[str] = mapped_column(Text, default="")
    urgency: Mapped[str] = mapped_column(String(10), default="normal")  # normal/urgent
    affect_production: Mapped[bool] = mapped_column(Boolean, default=True)
    attachment_path: Mapped[str] = mapped_column(String(300), default="")
    risk_level: Mapped[str] = mapped_column(String(10), default="low", index=True)  # low/medium/high
    risk_reason: Mapped[str] = mapped_column(String(300), default="")
    auto_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    # draft / submitted / warehouse_review / approved / rejected / partial_issued / issued
    # / partial_returned / completed / cancelled
    status: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    submitted_by: Mapped[str] = mapped_column(String(50), default="")
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    reviewed_by: Mapped[str] = mapped_column(String(50), default="")
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    approved_by: Mapped[str] = mapped_column(String(50), default="")
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    reject_reason: Mapped[str] = mapped_column(String(300), default="")
    idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(100), unique=True, nullable=True, default=None
    )
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    production: Mapped["ProductionOrder"] = relationship()
    product: Mapped["Product"] = relationship()


class ProductionDamageRecord(Base):
    """原料损坏记录：区分产线损坏与仓库损坏，仓库损坏才走库存扣减。"""

    __tablename__ = "production_damage_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    overissue_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_overissues.id"), nullable=True, default=None
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    batch_no: Mapped[str] = mapped_column(String(60), default="")
    quantity: Mapped[float] = mapped_column(Float, default=0.0)
    location: Mapped[str] = mapped_column(String(10), default="line")  # line=产线 / warehouse=仓库
    warehouse_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("warehouses.id"), nullable=True, default=None
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    found_by: Mapped[str] = mapped_column(String(50), default="")
    reason_code: Mapped[str] = mapped_column(String(30), default="other", index=True)
    reason_text: Mapped[str] = mapped_column(Text, default="")
    photo_path: Mapped[str] = mapped_column(String(300), default="")
    quality_result: Mapped[str] = mapped_column(String(200), default="")
    responsibility: Mapped[str] = mapped_column(String(50), default="")
    reworkable: Mapped[bool] = mapped_column(Boolean, default=False)
    scrap_qty: Mapped[float] = mapped_column(Float, default=0.0)
    # pending / quality_check / reworkable / isolated / confirmed_scrap / handled
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    production: Mapped["ProductionOrder"] = relationship()
    product: Mapped["Product"] = relationship()


class ProductionReturnRecord(Base):
    """生产退料单：支持超领退料与正常领料退料，按质量状态决定是否恢复可用库存。"""

    __tablename__ = "production_return_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    return_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    overissue_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_overissues.id"), nullable=True, default=None, index=True
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    batch_no: Mapped[str] = mapped_column(String(60), default="")
    warehouse_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("warehouses.id"), nullable=True, default=None
    )
    location_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("storage_locations.id"), nullable=True, default=None
    )
    quantity: Mapped[float] = mapped_column(Float, default=0.0)
    quality: Mapped[str] = mapped_column(String(12), default="qualified")  # qualified/pending/rejected
    reason: Mapped[str] = mapped_column(String(300), default="")
    source: Mapped[str] = mapped_column(String(12), default="overissue")  # overissue/normal
    stock_entered: Mapped[bool] = mapped_column(Boolean, default=False)  # 是否已恢复库存
    returned_by: Mapped[str] = mapped_column(String(50), default="")
    returned_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(100), unique=True, nullable=True, default=None
    )
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    production: Mapped["ProductionOrder"] = relationship()
    product: Mapped["Product"] = relationship()


class ProductionReport(Base):
    """生产报工：分批/多班次报工，良品、不良品、返工、报废与投入数量必须平衡。"""

    __tablename__ = "production_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    line_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_lines.id"), nullable=True, default=None
    )
    shift: Mapped[str] = mapped_column(String(20), default="")
    input_qty: Mapped[float] = mapped_column(Float, default=0.0)
    good_qty: Mapped[float] = mapped_column(Float, default=0.0)
    defect_qty: Mapped[float] = mapped_column(Float, default=0.0)
    rework_qty: Mapped[float] = mapped_column(Float, default=0.0)
    scrap_qty: Mapped[float] = mapped_column(Float, default=0.0)
    loss_qty: Mapped[float] = mapped_column(Float, default=0.0)
    operator: Mapped[str] = mapped_column(String(50), default="")
    reported_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    remark: Mapped[str] = mapped_column(String(300), default="")
    idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(100), unique=True, nullable=True, default=None
    )
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    production: Mapped["ProductionOrder"] = relationship()


class ProductionStepReport(Base):
    """工序级执行记录：工艺路线的每一道工序独立派工、报工、质检与转序。

    状态机：pending → started ⇄ paused → reported → inspected → transferred。
    返工/报废数量单独累计，转序前必须让「不合格数量 = 返工 + 报废」，避免不良品直接流入下道工序。
    """

    __tablename__ = "production_step_reports"
    __table_args__ = (
        UniqueConstraint("production_id", "seq", name="uq_step_report_order_seq"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    route_version_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_route_versions.id"), nullable=True, default=None, index=True
    )
    route_version_no: Mapped[str] = mapped_column(String(20), default="")
    seq: Mapped[int] = mapped_column(Integer, default=1)
    step_name: Mapped[str] = mapped_column(String(80), default="")
    equipment_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_equipments.id"), nullable=True, default=None, index=True
    )
    operator: Mapped[str] = mapped_column(String(50), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    planned_qty: Mapped[int] = mapped_column(Integer, default=0)
    reported_qty: Mapped[int] = mapped_column(Integer, default=0)
    qualified_qty: Mapped[int] = mapped_column(Integer, default=0)
    unqualified_qty: Mapped[int] = mapped_column(Integer, default=0)
    rework_qty: Mapped[int] = mapped_column(Integer, default=0)
    scrap_qty: Mapped[int] = mapped_column(Integer, default=0)
    std_hours: Mapped[float] = mapped_column(Float, default=0.0)
    actual_hours: Mapped[float] = mapped_column(Float, default=0.0)
    inspection_result: Mapped[str] = mapped_column(String(20), default="")  # pass/fail/waived
    inspected_by: Mapped[str] = mapped_column(String(50), default="")
    pause_reason: Mapped[str] = mapped_column(String(200), default="")
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    inspected_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    transferred_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    remark: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class ProductionFinishedReceipt(Base):
    """生产入库记录：完工时良品入正常库存，不良品/返工品单独登记不入可售库存。"""

    __tablename__ = "production_finished_receipts"

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    location_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    batch_no: Mapped[str] = mapped_column(String(60), default="")
    good_qty: Mapped[float] = mapped_column(Float, default=0.0)
    defect_qty: Mapped[float] = mapped_column(Float, default=0.0)
    rework_qty: Mapped[float] = mapped_column(Float, default=0.0)
    scrap_qty: Mapped[float] = mapped_column(Float, default=0.0)
    stock_note: Mapped[str] = mapped_column(String(300), default="")
    received_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(100), unique=True, nullable=True, default=None
    )
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    production: Mapped["ProductionOrder"] = relationship()
    product: Mapped["Product"] = relationship()


class ProductionException(Base):
    """生产异常：缺料、超领异常、不良率、产线冲突等，未处理不会自动消失。"""

    __tablename__ = "production_exceptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_orders.id"), nullable=True, default=None, index=True
    )
    line_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_lines.id"), nullable=True, default=None, index=True
    )
    exception_type: Mapped[str] = mapped_column(String(30), index=True)
    level: Mapped[str] = mapped_column(String(10), default="medium", index=True)  # low/medium/high
    title: Mapped[str] = mapped_column(String(120), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    suggestion: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open/processing/resolved/ignored
    auto_handled: Mapped[bool] = mapped_column(Boolean, default=False)
    fingerprint: Mapped[str] = mapped_column(String(120), index=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    resolved_by: Mapped[str] = mapped_column(String(50), default="")
    resolve_note: Mapped[str] = mapped_column(String(300), default="")

    production: Mapped[Optional["ProductionOrder"]] = relationship()


class ProductionChangeRequest(Base):
    """计划 / 风险变更审批请求：重大变更必须负责人审批，AI 不能绕过。"""

    __tablename__ = "production_change_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    change_type: Mapped[str] = mapped_column(String(30), index=True)
    # plan_adjust / urgent_insert / cancel_work_order / line_fault / overissue_high
    production_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_orders.id"), nullable=True, default=None, index=True
    )
    plan_version_from: Mapped[int] = mapped_column(Integer, default=0)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    reason: Mapped[str] = mapped_column(Text, default="")
    risk_level: Mapped[str] = mapped_column(String(10), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending/approved/rejected
    requested_by: Mapped[str] = mapped_column(String(50), default="")
    requested_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    decided_by: Mapped[str] = mapped_column(String(50), default="")
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    comment: Mapped[str] = mapped_column(String(300), default="")

    production: Mapped[Optional["ProductionOrder"]] = relationship()


class ProductionAiDecision(Base):
    """AI 生产决策留痕：自动执行与审批判断都可回溯原因和依据。"""

    __tablename__ = "production_ai_decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    decision_type: Mapped[str] = mapped_column(String(40), index=True)
    production_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_orders.id"), nullable=True, default=None, index=True
    )
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    risk_level: Mapped[str] = mapped_column(String(10), default="low")
    auto_executed: Mapped[bool] = mapped_column(Boolean, default=False)
    approval_required: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str] = mapped_column(Text, default="")
    operator: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


# ================= 全生命周期追溯：原料 / 成品批次 =================
class ProductionBatch(Base):
    """统一批次档案：原料批次与成品批次共用一张表，通过 kind 区分。

    批次数量来自真实入库 / 领料 / 消耗 / 出库流水，禁止由 AI 估算写入。
    """

    __tablename__ = "production_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_no: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(20), default="material", index=True)  # material/finished
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    supplier_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("suppliers.id"), nullable=True, default=None, index=True
    )
    supplier_batch_no: Mapped[str] = mapped_column(String(60), default="")
    purchase_order_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("purchase_orders.id"), nullable=True, default=None, index=True
    )
    inbound_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("inbound_orders.id"), nullable=True, default=None, index=True
    )
    production_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_orders.id"), nullable=True, default=None, index=True
    )
    sales_order_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sales_orders.id"), nullable=True, default=None, index=True
    )
    warehouse_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("warehouses.id"), nullable=True, default=None, index=True
    )
    location_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("storage_locations.id"), nullable=True, default=None
    )
    quantity_in: Mapped[float] = mapped_column(Float, default=0.0)
    quantity_remaining: Mapped[float] = mapped_column(Float, default=0.0)
    quantity_consumed: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="qualified", index=True)
    # qualified=合格在库 / consumed=已消耗 / shipped=已发货 / hold=待检 / frozen=冻结
    source_type: Mapped[str] = mapped_column(String(20), default="purchase")  # purchase/production/manual
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0)
    produced_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    expire_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    data_complete: Mapped[bool] = mapped_column(Boolean, default=True)  # 历史数据缺失时显式标记
    note: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)

    product: Mapped["Product"] = relationship()
    supplier: Mapped[Optional["Supplier"]] = relationship()
    production: Mapped[Optional["ProductionOrder"]] = relationship()


class ProductionBatchMovement(Base):
    """批次流转流水：入库、领料、超领、消耗、退料、损坏、成品入库、销售出库逐笔登记。"""

    __tablename__ = "production_batch_movements"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("production_batches.id"), index=True)
    movement_type: Mapped[str] = mapped_column(String(30), index=True)
    # purchase_in/issue/overissue_issue/consumption/damage/scrap/return/finished_in/sales_out
    quantity: Mapped[float] = mapped_column(Float, default=0.0)
    production_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_orders.id"), nullable=True, default=None, index=True
    )
    material_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_materials.id"), nullable=True, default=None
    )
    warehouse_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    location_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    ref_type: Mapped[str] = mapped_column(String(30), default="")
    ref_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    ref_no: Mapped[str] = mapped_column(String(60), default="")
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(100), unique=True, nullable=True, default=None
    )
    remark: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)

    batch: Mapped["ProductionBatch"] = relationship()


class ProductionBatchTraceLink(Base):
    """原料批次 → 生产工单 → 成品批次 的追溯关系，只由真实业务流水生成。"""

    __tablename__ = "production_batch_trace_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    parent_batch_id: Mapped[int] = mapped_column(ForeignKey("production_batches.id"), index=True)
    child_batch_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_batches.id"), nullable=True, default=None, index=True
    )
    production_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_orders.id"), nullable=True, default=None, index=True
    )
    relation: Mapped[str] = mapped_column(String(20), default="consume")
    quantity: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


# ================= BOM / 工艺版本管理 =================
class ProductionBomVersion(Base):
    """BOM 版本：草稿→审批中→已批准→已生效→已停用，历史版本永不覆盖。"""

    __tablename__ = "production_bom_versions"
    __table_args__ = (UniqueConstraint("product_id", "version_no", name="uq_bom_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    version_no: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    # draft/approving/approved/effective/obsolete
    effective_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    change_reason: Mapped[str] = mapped_column(String(300), default="")
    base_qty: Mapped[float] = mapped_column(Float, default=1.0)
    items: Mapped[list] = mapped_column(JSON, default=list)
    # [{product_id, quantity, loss_rate, substitutes:[...], note}]
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    approved_by: Mapped[str] = mapped_column(String(50), default="")
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    product: Mapped["Product"] = relationship()


class ProductionRouteVersion(Base):
    """工艺路线版本：工序顺序、设备、标准工时、产能、换线时间与损耗规则。"""

    __tablename__ = "production_route_versions"
    __table_args__ = (UniqueConstraint("product_id", "version_no", name="uq_route_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    version_no: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    effective_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    change_reason: Mapped[str] = mapped_column(String(300), default="")
    steps: Mapped[list] = mapped_column(JSON, default=list)
    # [{seq, name, equipment_id, line_ids:[], std_hours, std_capacity, changeover_minutes, params, depends_on}]
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    approved_by: Mapped[str] = mapped_column(String(50), default="")
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    product: Mapped["Product"] = relationship()


class ProductionOrderVersionLock(Base):
    """工单版本快照：下达时锁定 BOM 与工艺版本，之后正式版本升级不影响本工单。"""

    __tablename__ = "production_order_version_locks"

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(
        ForeignKey("production_orders.id"), unique=True, index=True
    )
    bom_version_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_bom_versions.id"), nullable=True, default=None
    )
    route_version_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_route_versions.id"), nullable=True, default=None
    )
    bom_version_no: Mapped[str] = mapped_column(String(20), default="")
    route_version_no: Mapped[str] = mapped_column(String(20), default="")
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    locked_by: Mapped[str] = mapped_column(String(50), default="")
    locked_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


# ================= 设备与维护 =================
class ProductionEquipment(Base):
    """设备档案：所属产线、产能、状态、维护周期与运行成本。"""

    __tablename__ = "production_equipments"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80), index=True)
    line_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_lines.id"), nullable=True, default=None, index=True
    )
    category: Mapped[str] = mapped_column(String(40), default="")
    capacity_per_hour: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="idle", index=True)
    # running/idle/maintenance/fault/offline
    commissioned_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    maintenance_cycle_days: Mapped[int] = mapped_column(Integer, default=0)
    hour_cost: Mapped[float] = mapped_column(Float, default=0.0)
    data_source: Mapped[str] = mapped_column(String(20), default="manual")  # manual/interface
    remark: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    line: Mapped[Optional["ProductionLine"]] = relationship()


class ProductionEquipmentRun(Base):
    """设备运行记录：人工登记或设备接口采集，没有接口时不伪造实时数据。"""

    __tablename__ = "production_equipment_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("production_equipments.id"), index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    end_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    run_hours: Mapped[float] = mapped_column(Float, default=0.0)
    output_qty: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual/interface
    status: Mapped[str] = mapped_column(String(20), default="running")  # running/stopped/fault
    note: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ProductionEquipmentFault(Base):
    """设备故障记录：停机时长与维修成本计入工单/产线分析。"""

    __tablename__ = "production_equipment_faults"

    id: Mapped[int] = mapped_column(primary_key=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("production_equipments.id"), index=True)
    line_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_lines.id"), nullable=True, default=None, index=True
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    fault_type: Mapped[str] = mapped_column(String(40), default="")
    reason: Mapped[str] = mapped_column(String(300), default="")
    downtime_minutes: Mapped[float] = mapped_column(Float, default=0.0)
    repair_cost: Mapped[float] = mapped_column(Float, default=0.0)
    production_impact: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open/resolved
    reported_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)

    equipment: Mapped["ProductionEquipment"] = relationship()


class ProductionMaintenancePlan(Base):
    """维护计划：定期保养 / 预防性维护，按周期生成任务。"""

    __tablename__ = "production_maintenance_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("production_equipments.id"), index=True)
    line_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_lines.id"), nullable=True, default=None
    )
    kind: Mapped[str] = mapped_column(String(20), default="periodic")  # periodic/preventive
    cycle_days: Mapped[int] = mapped_column(Integer, default=30)
    next_due_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    standard_minutes: Mapped[int] = mapped_column(Integer, default=60)
    material_note: Mapped[str] = mapped_column(String(300), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ProductionMaintenanceTask(Base):
    """维修 / 保养任务：例行低风险可自动排，重大维修与停机需审批。"""

    __tablename__ = "production_maintenance_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("production_equipments.id"), index=True)
    line_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_lines.id"), nullable=True, default=None, index=True
    )
    plan_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_maintenance_plans.id"), nullable=True, default=None
    )
    kind: Mapped[str] = mapped_column(String(20), default="periodic")  # periodic/preventive/repair
    status: Mapped[str] = mapped_column(String(20), default="planned", index=True)
    # planned/assigned/in_progress/done/cancelled
    risk_level: Mapped[str] = mapped_column(String(10), default="low")  # low/medium/high
    approval_status: Mapped[str] = mapped_column(String(20), default="not_required")
    planned_start: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    planned_end: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    assignee: Mapped[str] = mapped_column(String(50), default="")
    actual_start: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    actual_end: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    material_cost: Mapped[float] = mapped_column(Float, default=0.0)
    labor_cost: Mapped[float] = mapped_column(Float, default=0.0)
    total_cost: Mapped[float] = mapped_column(Float, default=0.0)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    equipment: Mapped["ProductionEquipment"] = relationship()


# ================= 班次与交接班 =================
class ProductionShift(Base):
    """班次定义：交接班报告按班次窗口汇总真实业务数据。"""

    __tablename__ = "production_shifts"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(40), default="")
    start_hour: Mapped[int] = mapped_column(Integer, default=8)
    end_hour: Mapped[int] = mapped_column(Integer, default=20)
    line_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_lines.id"), nullable=True, default=None
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ProductionShiftHandover(Base):
    """交接班报告：汇总数字全部来自正式业务流水，重复生成返回既有报告。"""

    __tablename__ = "production_shift_handovers"

    id: Mapped[int] = mapped_column(primary_key=True)
    handover_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    shift_code: Mapped[str] = mapped_column(String(20), default="", index=True)
    line_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_lines.id"), nullable=True, default=None, index=True
    )
    shift_date: Mapped[str] = mapped_column(String(10), default="", index=True)
    window_start: Mapped[datetime] = mapped_column(DateTime, index=True)
    window_end: Mapped[datetime] = mapped_column(DateTime, index=True)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    tasks: Mapped[list] = mapped_column(JSON, default=list)
    exceptions: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="generated", index=True)
    auto_generated: Mapped[bool] = mapped_column(Boolean, default=True)
    generated_by: Mapped[str] = mapped_column(String(50), default="")
    confirmed_by: Mapped[str] = mapped_column(String(50), default="")
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


# ================= 实际成本与订单利润 =================
class ProductionCostItem(Base):
    """工单成本明细：人工、设备、维修、能源、返工等企业配置成本，材料成本由台账汇总。"""

    __tablename__ = "production_cost_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    category: Mapped[str] = mapped_column(String(30), index=True)
    # labor/equipment/repair/energy/rework/other
    quantity: Mapped[float] = mapped_column(Float, default=0.0)
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(30), default="manual")
    ref_no: Mapped[str] = mapped_column(String(60), default="")
    remark: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class ProductionCostSettlement(Base):
    """工单成本结算：区分预估与最终核算，不能把暂估成本当最终成本。"""

    __tablename__ = "production_cost_settlements"

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(
        ForeignKey("production_orders.id"), unique=True, index=True
    )
    material_cost: Mapped[float] = mapped_column(Float, default=0.0)
    overissue_cost: Mapped[float] = mapped_column(Float, default=0.0)
    damage_cost: Mapped[float] = mapped_column(Float, default=0.0)
    returned_value: Mapped[float] = mapped_column(Float, default=0.0)
    labor_cost: Mapped[float] = mapped_column(Float, default=0.0)
    equipment_cost: Mapped[float] = mapped_column(Float, default=0.0)
    repair_cost: Mapped[float] = mapped_column(Float, default=0.0)
    energy_cost: Mapped[float] = mapped_column(Float, default=0.0)
    rework_cost: Mapped[float] = mapped_column(Float, default=0.0)
    other_cost: Mapped[float] = mapped_column(Float, default=0.0)
    total_cost: Mapped[float] = mapped_column(Float, default=0.0)
    output_qty: Mapped[float] = mapped_column(Float, default=0.0)
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="estimated", index=True)
    # estimated=暂估 / final=最终核算
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    settled_by: Mapped[str] = mapped_column(String(50), default="")
    settled_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class ProductionSalesProfit(Base):
    """销售订单利润：收入 − 实际生产成本 − 费用，未结算时明确标记暂估。"""

    __tablename__ = "production_sales_profit"

    id: Mapped[int] = mapped_column(primary_key=True)
    sales_order_id: Mapped[int] = mapped_column(
        ForeignKey("sales_orders.id"), unique=True, index=True
    )
    revenue: Mapped[float] = mapped_column(Float, default=0.0)
    cost: Mapped[float] = mapped_column(Float, default=0.0)
    expense: Mapped[float] = mapped_column(Float, default=0.0)
    profit: Mapped[float] = mapped_column(Float, default=0.0)
    margin: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="estimated", index=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    calculated_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ProductionAutomationRun(Base):
    """AI 自动化执行记录：任务类型、幂等键、风险等级、执行结果全部留痕。"""

    __tablename__ = "production_automation_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_type: Mapped[str] = mapped_column(String(40), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="success", index=True)
    # success/failed/skipped
    risk_level: Mapped[str] = mapped_column(String(10), default="low")
    auto_executed: Mapped[bool] = mapped_column(Boolean, default=False)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


# ---------------- 智能文档导入 ----------------
class DocumentImportTask(Base):
    """一次「文件 × 目标模块」导入任务。

    一个文件可能同时包含客户、商品、库存等多个业务类型，识别后会按模块拆成
    多条任务（共用 batch_no 与文件 SHA256），这样每个模块都能独立预览、校验、
    提交、取消与重试，不会因为其中一类数据失败而影响其他任务。
    """

    __tablename__ = "document_import_tasks"
    __table_args__ = (
        # 数据库级并发幂等保护：同一租户同一文件只允许一个主任务持有锁键（NULL 不参与唯一约束）
        Index("ux_document_import_tasks_dedup_lock", "dedup_lock_key", unique=True),
        # 业务提交幂等锁：同一业务指纹/内容指纹只允许一个任务写入正式业务记录
        Index("ux_document_import_tasks_commit_key", "commit_key", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    batch_no: Mapped[str] = mapped_column(String(40), default="", index=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    username: Mapped[str] = mapped_column(String(50), default="", index=True)
    role: Mapped[str] = mapped_column(String(20), default="")
    filename: Mapped[str] = mapped_column(String(200), default="")
    stored_path: Mapped[str] = mapped_column(String(300), default="")
    file_sha256: Mapped[str] = mapped_column(String(64), default="", index=True)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    file_type: Mapped[str] = mapped_column(String(10), default="")  # docx/doc/xlsx/xls/csv
    # 来源位置：Excel 的工作表名、Word 的表格序号或正文
    source_label: Mapped[str] = mapped_column(String(120), default="")
    module: Mapped[str] = mapped_column(String(30), default="", index=True)
    module_label: Mapped[str] = mapped_column(String(30), default="")
    status: Mapped[str] = mapped_column(String(20), default="UPLOADED", index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    detection_source: Mapped[str] = mapped_column(String(20), default="rule")  # rule/ai/manual
    row_total: Mapped[int] = mapped_column(Integer, default=0)
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    mapping_json: Mapped[str] = mapped_column(Text, default="[]")
    options_json: Mapped[str] = mapped_column(Text, default="{}")
    result_json: Mapped[str] = mapped_column(Text, default="{}")
    error_message: Mapped[str] = mapped_column(Text, default="")
    duplicate_of: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    # ---- 智能重复单据识别 7.0：文件级 / 内容级 / 业务级指纹与判定证据 ----
    content_fingerprint: Mapped[str] = mapped_column(String(64), default="", index=True)
    content_fp_version: Mapped[str] = mapped_column(String(10), default="")
    content_kind: Mapped[str] = mapped_column(String(20), default="")
    extract_method: Mapped[str] = mapped_column(String(20), default="")
    extract_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    fingerprint_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    fingerprint_summary: Mapped[str] = mapped_column(Text, default="{}")
    business_fingerprint: Mapped[str] = mapped_column(String(64), default="", index=True)
    business_fp_version: Mapped[str] = mapped_column(String(10), default="")
    business_key: Mapped[str] = mapped_column(String(160), default="", index=True)
    business_summary_json: Mapped[str] = mapped_column(Text, default="{}")
    dedup_state: Mapped[str] = mapped_column(String(20), default="", index=True)
    dedup_decision_json: Mapped[str] = mapped_column(Text, default="{}")
    # 主任务文件锁键（tenant:sha256），显式允许重复导入的任务与同批次重复任务为 NULL
    dedup_lock_key: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, default=None)
    # 业务提交幂等锁键（tenant:business_fingerprint），写入成功后持有
    commit_key: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)

    rows: Mapped[List["DocumentImportRow"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )


class DocumentImportRow(Base):
    """导入预览行：原始值、映射值、清洗值、匹配结果、校验问题全部留痕。

    行数据是预览与追溯的唯一来源，提交时按行导入，失败行单独记录原因，
    不允许为了「看起来成功」而丢弃原始值。
    """

    __tablename__ = "document_import_rows"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("document_import_tasks.id"), index=True)
    row_no: Mapped[int] = mapped_column(Integer, default=0)
    source_location: Mapped[str] = mapped_column(String(120), default="")
    raw_json: Mapped[str] = mapped_column(Text, default="{}")
    mapped_json: Mapped[str] = mapped_column(Text, default="{}")
    normalized_json: Mapped[str] = mapped_column(Text, default="{}")
    match_json: Mapped[str] = mapped_column(Text, default="{}")
    issues_json: Mapped[str] = mapped_column(Text, default="[]")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    # pending / ready / warning / error / excluded / imported / skipped / failed
    entity_type: Mapped[str] = mapped_column(String(30), default="")
    entity_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    entity_no: Mapped[str] = mapped_column(String(60), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    excluded: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    task: Mapped[DocumentImportTask] = relationship(back_populates="rows")


class DocumentImportMappingRule(Base):
    """字段映射学习：记录经过提交验证的「原始表头 → ERP 字段」规则。

    只把真实导入成功的映射沉淀为规则；AI 猜测仅作为任务内建议，未验证前不得
    变成全局标准。按模块 + 模板结构区分，避免 A 客户模板的规则污染 B 模板。
    """

    __tablename__ = "document_import_mapping_rules"
    __table_args__ = (
        UniqueConstraint(
            "module", "source_key", "template_signature", name="uq_doc_mapping_rule"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    module: Mapped[str] = mapped_column(String(30), index=True)
    source_key: Mapped[str] = mapped_column(String(120), index=True)
    target_field: Mapped[str] = mapped_column(String(60), default="")
    template_signature: Mapped[str] = mapped_column(String(64), default="", index=True)
    source: Mapped[str] = mapped_column(String(20), default="rule")  # rule/ai/user
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    fail_count: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    verified_by: Mapped[str] = mapped_column(String(50), default="")
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class DocumentImportTemplate(Base):
    """智能单据导入模板记忆：同一往来单位 + 文件格式 + 表格结构复用已确认的识别方案。

    模板保存列映射、表头行、明细起止位置、表尾元数据位置与转换规则；
    结构变化时不会强行套用，交由人工确认后升级版本。
    """

    __tablename__ = "document_import_templates"
    __table_args__ = (
        UniqueConstraint(
            "module", "file_type", "partner_key", "structure_key", name="uq_doc_import_template"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    module: Mapped[str] = mapped_column(String(30), index=True)
    file_type: Mapped[str] = mapped_column(String(10), default="")
    partner_key: Mapped[str] = mapped_column(String(120), default="", index=True)
    partner_name: Mapped[str] = mapped_column(String(120), default="")
    structure_key: Mapped[str] = mapped_column(String(64), default="", index=True)
    template_signature: Mapped[str] = mapped_column(String(64), default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    columns_json: Mapped[str] = mapped_column(Text, default="[]")
    layout_json: Mapped[str] = mapped_column(Text, default="{}")
    conversions_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active/disabled
    source: Mapped[str] = mapped_column(String(20), default="user")
    use_count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class DocumentProductAlias(Base):
    """外部商品叫法/编码与 ERP 商品的确认对应关系。

    支持供应商独立别名（supplier_id 非 0）、多个外部名称指向同一商品、
    人工纠正、停用规则与冲突检测；只有人工确认或导入成功后才写入，
    不凭名称相似度自动合并商品。
    """

    __tablename__ = "document_product_aliases"
    __table_args__ = (
        UniqueConstraint(
            "supplier_key", "alias_type", "alias_key", name="uq_doc_product_alias"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(Integer, default=0, index=True)  # 0=全局
    supplier_key: Mapped[str] = mapped_column(String(120), default="global", index=True)
    supplier_name: Mapped[str] = mapped_column(String(120), default="", index=True)
    alias_type: Mapped[str] = mapped_column(String(20), default="name")  # name / supplier_code / barcode
    alias: Mapped[str] = mapped_column(String(200), default="")
    alias_key: Mapped[str] = mapped_column(String(200), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active/disabled
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual/import
    hit_count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


# ================= 企业生产知识自主学习 / 能力建模 / 日期预测 =================
class ProductionKnowledgeSample(Base):
    """生产知识样本：工单完成后固化的真实生产记录，是产能模型唯一学习来源。

    只收录能追溯到正式报工与开工/完工时间的工单；未完成、重复报工、时间异常、
    缺少关键关联的工单标记为无效样本，单独留存但不参与建模。
    """

    __tablename__ = "production_knowledge_samples"
    __table_args__ = (UniqueConstraint("production_id", name="uq_knowledge_sample_order"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(ForeignKey("production_orders.id"), index=True)
    order_no: Mapped[str] = mapped_column(String(40), default="", index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    line_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("production_lines.id"), nullable=True, default=None, index=True
    )
    bom_version: Mapped[str] = mapped_column(String(20), default="")
    route_version: Mapped[str] = mapped_column(String(20), default="")
    shift_code: Mapped[str] = mapped_column(String(20), default="")
    # historical=历史工单 / trial=试生产 / manual=人工补录
    sample_kind: Mapped[str] = mapped_column(String(20), default="historical", index=True)
    # erp=真实业务记录 / manual=人工配置 / equipment=设备采集 / ai_estimate=AI 估算
    source_type: Mapped[str] = mapped_column(String(20), default="erp")
    people_count: Mapped[float] = mapped_column(Float, default=0.0)  # 0=数据缺失，不猜测
    good_qty: Mapped[float] = mapped_column(Float, default=0.0)
    defect_qty: Mapped[float] = mapped_column(Float, default=0.0)
    input_qty: Mapped[float] = mapped_column(Float, default=0.0)
    start_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    end_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    elapsed_hours: Mapped[float] = mapped_column(Float, default=0.0)  # 结束-开始
    downtime_hours: Mapped[float] = mapped_column(Float, default=0.0)  # 已确认停机
    setup_hours: Mapped[float] = mapped_column(Float, default=0.0)  # 换线/准备
    wait_material_hours: Mapped[float] = mapped_column(Float, default=0.0)  # 等待物料
    effective_hours: Mapped[float] = mapped_column(Float, default=0.0)  # 有效运行
    speed_per_hour: Mapped[float] = mapped_column(Float, default=0.0)
    unit_minutes: Mapped[float] = mapped_column(Float, default=0.0)
    plan_qty: Mapped[float] = mapped_column(Float, default=0.0)
    plan_hours: Mapped[float] = mapped_column(Float, default=0.0)
    valid: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    invalid_reason: Mapped[str] = mapped_column(String(200), default="")
    quality_score: Mapped[float] = mapped_column(Float, default=1.0)  # 数据完整度
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    collected_by: Mapped[str] = mapped_column(String(50), default="")
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    product: Mapped["Product"] = relationship()
    production: Mapped["ProductionOrder"] = relationship()


class ProductionCapacityModel(Base):
    """生产能力模型：产品 × 生产线 × BOM 版本 × 工艺版本 × 班次 独立一条记录。

    模型只保存「学习结论」，每条结论都带样本数、可信度、来源类型和适用范围；
    产能不足或条件变化时降级为 low / insufficient，而不是继续沿用旧产能。
    """

    __tablename__ = "production_capacity_models"
    __table_args__ = (
        UniqueConstraint(
            "product_id",
            "line_id",
            "bom_version",
            "route_version",
            "shift_code",
            "people_bucket",
            name="uq_capacity_model_key",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("production_lines.id"), index=True)
    bom_version: Mapped[str] = mapped_column(String(20), default="")
    route_version: Mapped[str] = mapped_column(String(20), default="")
    shift_code: Mapped[str] = mapped_column(String(20), default="")
    people_bucket: Mapped[int] = mapped_column(Integer, default=0)  # 0=人数未知
    speed_per_hour: Mapped[float] = mapped_column(Float, default=0.0)
    unit_minutes: Mapped[float] = mapped_column(Float, default=0.0)
    setup_minutes: Mapped[float] = mapped_column(Float, default=0.0)
    downtime_ratio: Mapped[float] = mapped_column(Float, default=0.0)
    range_low: Mapped[float] = mapped_column(Float, default=0.0)
    range_high: Mapped[float] = mapped_column(Float, default=0.0)
    sample_count: Mapped[int] = mapped_column(Integer, default=0)
    valid_sample_count: Mapped[int] = mapped_column(Integer, default=0)
    latest_sample_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, nullable=True, default=None
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    confidence_level: Mapped[str] = mapped_column(String(20), default="unknown")
    # real=真实生产数据 / configured=企业配置 / estimate=AI 估算 / assumption=未验证假设
    source_type: Mapped[str] = mapped_column(String(20), default="real")
    status: Mapped[str] = mapped_column(String(20), default="insufficient", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    factors: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(String(300), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    product: Mapped["Product"] = relationship()
    line: Mapped["ProductionLine"] = relationship()


class ProductionCapacityModelVersion(Base):
    """能力模型版本：每次学习/回滚生成快照，历史模型永不覆盖。"""

    __tablename__ = "production_capacity_model_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("production_capacity_models.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    change_reason: Mapped[str] = mapped_column(String(300), default="")
    sample_ids: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    # active=当前生效 / superseded=已被新版本替代 / rolled_back=已回滚
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)

    model: Mapped["ProductionCapacityModel"] = relationship()


class ProductionLearningLog(Base):
    """学习记录：采集、建模、反馈、回滚全过程留痕；幂等键保证重复执行不重复建模。"""

    __tablename__ = "production_learning_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    log_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    learning_type: Mapped[str] = mapped_column(String(30), index=True)
    # collect / train / feedback / rollback / reject_sample
    scope: Mapped[str] = mapped_column(String(120), default="")
    product_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    line_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    samples_used: Mapped[int] = mapped_column(Integer, default=0)
    samples_rejected: Mapped[int] = mapped_column(Integer, default=0)
    models_touched: Mapped[int] = mapped_column(Integer, default=0)
    updates: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="success", index=True)
    reason: Mapped[str] = mapped_column(String(300), default="")
    idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(120), unique=True, nullable=True, default=None
    )
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class ProductionStaffingConfig(Base):
    """人员与班次配置：岗位人数、人工工时成本与实测产出；没有数据时留空不编造。"""

    __tablename__ = "production_staffing_configs"
    __table_args__ = (
        UniqueConstraint("line_id", "shift_code", "people_count", name="uq_staffing_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("production_lines.id"), index=True)
    shift_code: Mapped[str] = mapped_column(String(20), default="")
    people_count: Mapped[int] = mapped_column(Integer, default=0)
    roles: Mapped[list] = mapped_column(JSON, default=list)
    labor_hour_cost: Mapped[float] = mapped_column(Float, default=0.0)
    overtime_multiplier: Mapped[float] = mapped_column(Float, default=1.5)
    measured_speed_per_hour: Mapped[float] = mapped_column(Float, default=0.0)
    sample_count: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual/learned
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    note: Mapped[str] = mapped_column(String(200), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    line: Mapped["ProductionLine"] = relationship()


class ProductionWorkCalendar(Base):
    """工作日历：工作日 / 休息日 / 节假日；日期预测与排程必须跳过非工作日。"""

    __tablename__ = "production_work_calendars"

    id: Mapped[int] = mapped_column(primary_key=True)
    calendar_date: Mapped[str] = mapped_column(String(10), unique=True, index=True)
    is_workday: Mapped[bool] = mapped_column(Boolean, default=True)
    shift_codes: Mapped[list] = mapped_column(JSON, default=list)
    note: Mapped[str] = mapped_column(String(200), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class ProductionSimulationScenario(Base):
    """生产计划模拟方案：只读推演，永不直接改工单、库存、采购或财务数据。"""

    __tablename__ = "production_simulation_scenarios"

    id: Mapped[int] = mapped_column(primary_key=True)
    scenario_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    scenario_type: Mapped[str] = mapped_column(String(40), index=True)
    title: Mapped[str] = mapped_column(String(120), default="")
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    baseline: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    comparison: Mapped[list] = mapped_column(JSON, default=list)
    confidence: Mapped[str] = mapped_column(String(20), default="unknown")
    status: Mapped[str] = mapped_column(String(20), default="simulated", index=True)
    # simulated=仅模拟 / applied=已由人工按方案执行 / discarded=已放弃
    applied_plan_version: Mapped[int] = mapped_column(Integer, default=0)
    applied_by: Mapped[str] = mapped_column(String(50), default="")
    note: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)



# ==================== AI 模型接入中心 ====================
# 设计原则：平台不提供共享 Key、不承担调用费用。每个企业用自己的 Key，
# 凭证加密落库，模型能力通过真实探测写入能力表，任务路由只认「已验证」的能力。


class AiProviderConfig(Base):
    """模型服务商接入配置（一个服务商 = 一套 Base URL + 一枚 API Key）。

    provider_key 对应内置目录（openai / deepseek / qwen / glm / kimi / minimax /
    gemini / anthropic / groq / openrouter ...），自定义服务商用 custom:* 前缀。
    adapter 决定请求/响应/工具调用的转换方式，业务层不直接依赖任何厂商协议。
    """

    __tablename__ = "ai_provider_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    provider_key: Mapped[str] = mapped_column(String(60), default="custom", index=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    adapter: Mapped[str] = mapped_column(String(30), default="openai_compatible")
    base_url: Mapped[str] = mapped_column(String(300), default="")
    api_key_encrypted: Mapped[str] = mapped_column(Text, default="")
    api_key_hint: Mapped[str] = mapped_column(String(20), default="")
    api_key_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    extra_headers: Mapped[dict] = mapped_column(JSON, default=dict)
    is_custom: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class AiModelConfig(Base):
    """一个具体模型配置：provider + Model ID + 主力/备用角色 + 费用信息。

    默认最多启用两条（主力 + 备用）。fee_status 只表示「费用状态」，不是账单：
    FREE_VERIFIED 必须来自真实探测结果，UNKNOWN 不允许在零费用策略下调用。
    """

    __tablename__ = "ai_model_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("ai_provider_configs.id"), index=True)
    model_id: Mapped[str] = mapped_column(String(120), default="")
    display_name: Mapped[str] = mapped_column(String(120), default="")
    role: Mapped[str] = mapped_column(String(10), default="primary", index=True)  # primary / backup
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    fee_status: Mapped[str] = mapped_column(String(20), default="UNKNOWN", index=True)
    # FREE_VERIFIED / PAID / UNKNOWN / NOT_AVAILABLE
    fee_note: Mapped[str] = mapped_column(String(200), default="")
    price_currency: Mapped[str] = mapped_column(String(8), default="CNY")
    input_price_per_1k: Mapped[float] = mapped_column(Float, default=0.0)
    output_price_per_1k: Mapped[float] = mapped_column(Float, default=0.0)
    price_source: Mapped[str] = mapped_column(String(20), default="unknown")
    # provider / estimate / user / unknown
    context_window: Mapped[int] = mapped_column(Integer, default=0)
    max_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    max_output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    timeout_seconds: Mapped[float] = mapped_column(Float, default=45.0)
    last_test_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    last_test_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    last_error: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class AiModelCapability(Base):
    """能力探测结果：SUPPORTED / UNSUPPORTED / UNKNOWN / FAILED，一条能力一行。

    只记录真实探测到的结论；没有探测过就是 UNKNOWN，绝不因为「能聊天」就推断
    支持图片或工具调用。
    """

    __tablename__ = "ai_model_capabilities"
    __table_args__ = (
        UniqueConstraint("model_config_id", "capability", name="uq_ai_model_capability"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    model_config_id: Mapped[int] = mapped_column(ForeignKey("ai_model_configs.id"), index=True)
    capability: Mapped[str] = mapped_column(String(30), index=True)
    status: Mapped[str] = mapped_column(String(20), default="UNKNOWN", index=True)
    detail: Mapped[str] = mapped_column(String(300), default="")
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    tested_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)


class AiModelHealthCheck(Base):
    """连接健康检查流水：每次测试连接/探测能力留一条，用于判断故障趋势。"""

    __tablename__ = "ai_model_health_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    model_config_id: Mapped[int] = mapped_column(ForeignKey("ai_model_configs.id"), index=True)
    ok: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    status_code: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    error_kind: Mapped[str] = mapped_column(String(30), default="")
    message: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class AiTaskRoute(Base):
    """AI 任务路由规则：每种 AI 任务需要什么能力、能不能调工具、能否切换备用模型。"""

    __tablename__ = "ai_task_routes"
    __table_args__ = (UniqueConstraint("task_key", name="uq_ai_task_route_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    task_key: Mapped[str] = mapped_column(String(60), index=True)
    label: Mapped[str] = mapped_column(String(80), default="")
    description: Mapped[str] = mapped_column(String(300), default="")
    required_capability: Mapped[str] = mapped_column(String(30), default="text")
    allow_tools: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_fallback: Mapped[bool] = mapped_column(Boolean, default=True)
    timeout_seconds: Mapped[float] = mapped_column(Float, default=45.0)
    daily_cost_limit: Mapped[float] = mapped_column(Float, default=0.0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class AiBudgetPolicy(Base):
    """费用与用量预算（全局单行）：默认「费用不明确即停止」，不自动充值、不自动转付费。"""

    __tablename__ = "ai_budget_policies"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", unique=True)
    daily_call_limit: Mapped[int] = mapped_column(Integer, default=0)
    monthly_call_limit: Mapped[int] = mapped_column(Integer, default=0)
    daily_cost_limit: Mapped[float] = mapped_column(Float, default=0.0)
    monthly_cost_limit: Mapped[float] = mapped_column(Float, default=0.0)
    max_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    max_output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    allow_paid: Mapped[bool] = mapped_column(Boolean, default=True)
    require_free_only: Mapped[bool] = mapped_column(Boolean, default=False)
    fallback_mode: Mapped[str] = mapped_column(String(20), default="service_only")
    # never=禁止自动切换 / service_only=仅服务故障切换 / budget=预算范围内也允许
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class AiUsageRecord(Base):
    """每次模型调用的流水：谁、用什么任务、哪个模型、多少 token、多少钱、是否切换。"""

    __tablename__ = "ai_usage_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[str] = mapped_column(String(40), default="", index=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    task_key: Mapped[str] = mapped_column(String(60), default="", index=True)
    username: Mapped[str] = mapped_column(String(50), default="", index=True)
    role: Mapped[str] = mapped_column(String(20), default="")
    provider_key: Mapped[str] = mapped_column(String(60), default="")
    model_id: Mapped[str] = mapped_column(String(120), default="", index=True)
    model_config_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    backup_used: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="success", index=True)
    # success / failed / blocked
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[float] = mapped_column(Float, default=0.0)
    cost_source: Mapped[str] = mapped_column(String(20), default="unknown")
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    error_kind: Mapped[str] = mapped_column(String(30), default="", index=True)
    error_message: Mapped[str] = mapped_column(String(300), default="")
    fallback_from: Mapped[str] = mapped_column(String(120), default="")
    tools_used: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class AiFallbackEvent(Base):
    """主备切换事件：无论允许还是拒绝都留痕，回答「为什么切/为什么不切」。"""

    __tablename__ = "ai_fallback_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[str] = mapped_column(String(40), default="", index=True)
    task_key: Mapped[str] = mapped_column(String(60), default="", index=True)
    from_model: Mapped[str] = mapped_column(String(120), default="")
    to_model: Mapped[str] = mapped_column(String(120), default="")
    allowed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    category: Mapped[str] = mapped_column(String(20), default="service", index=True)
    # service / cost / capability / auth / policy
    reason: Mapped[str] = mapped_column(String(60), default="")
    detail: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


# ================= AI 自动工作中心：持久化任务执行引擎 =================
# 任务状态机、步骤、事件、尝试、Outbox 与指标。任务必须落库而不是只存在
# asyncio 循环里，否则进程重启后「订单已创建、后续工作流丢失」无法补救。
class AutonomousTask(Base):
    """一条自动化任务：状态、租约、幂等键与业务关联。

    idempotency_key 唯一：同一业务事实（如某张销售订单的后续工作流）只能入队一次，
    重复调用返回既有任务而不是新建，避免重复建单/重复扣库存。
    """

    __tablename__ = "autonomous_tasks"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_autonomous_task_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    task_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    task_type: Mapped[str] = mapped_column(String(60), default="", index=True)
    title: Mapped[str] = mapped_column(String(160), default="")
    # CREATED / QUEUED / RUNNING / WAITING_CONFIRMATION / WAITING_APPROVAL /
    # RETRYING / COMPLETED / FAILED / CANCELLED / BLOCKED
    status: Mapped[str] = mapped_column(String(24), default="CREATED", index=True)
    priority: Mapped[int] = mapped_column(Integer, default=50, index=True)
    automation_level: Mapped[str] = mapped_column(String(4), default="L2", index=True)
    requires_confirmation: Mapped[bool] = mapped_column(Boolean, default=False)
    biz_type: Mapped[str] = mapped_column(String(30), default="", index=True)
    biz_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    biz_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, default=None)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    result_json: Mapped[str] = mapped_column(Text, default="{}")
    current_step: Mapped[str] = mapped_column(String(60), default="")
    step_total: Mapped[int] = mapped_column(Integer, default=0)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    next_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None, index=True)
    lease_owner: Mapped[str] = mapped_column(String(60), default="", index=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None, index=True)
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    error_kind: Mapped[str] = mapped_column(String(40), default="")
    error_message: Mapped[str] = mapped_column(Text, default="")
    owner: Mapped[str] = mapped_column(String(50), default="", index=True)
    created_by: Mapped[str] = mapped_column(String(50), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)

    steps: Mapped[List["AutonomousTaskStep"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="AutonomousTaskStep.seq"
    )
    events: Mapped[List["AutonomousTaskEvent"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="AutonomousTaskEvent.id"
    )


class AutonomousTaskStep(Base):
    """任务步骤：展示「当前执行到哪、哪些完成、哪些失败、重试了几次」。"""

    __tablename__ = "autonomous_task_steps"
    __table_args__ = (UniqueConstraint("task_id", "step_key", name="uq_autonomous_step_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("autonomous_tasks.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    step_key: Mapped[str] = mapped_column(String(60), default="")
    title: Mapped[str] = mapped_column(String(120), default="")
    # PENDING / RUNNING / COMPLETED / FAILED / SKIPPED / WAITING
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    input_json: Mapped[str] = mapped_column(Text, default="{}")
    output_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    task: Mapped[AutonomousTask] = relationship(back_populates="steps")


class AutonomousTaskEvent(Base):
    """任务事件流水：创建、领取、心跳、重试、取消、接管、完成都留痕。"""

    __tablename__ = "autonomous_task_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("autonomous_tasks.id"), index=True)
    event: Mapped[str] = mapped_column(String(40), default="", index=True)
    level: Mapped[str] = mapped_column(String(10), default="info")
    message: Mapped[str] = mapped_column(String(500), default="")
    data_json: Mapped[str] = mapped_column(Text, default="{}")
    actor: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)

    task: Mapped[AutonomousTask] = relationship(back_populates="events")


class AutonomousTaskAttempt(Base):
    """单次执行尝试：失败后按错误类型判断能否重试，保留耗时便于定位。"""

    __tablename__ = "autonomous_task_attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("autonomous_tasks.id"), index=True)
    step_key: Mapped[str] = mapped_column(String(60), default="")
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="")
    error_kind: Mapped[str] = mapped_column(String(40), default="")
    error_message: Mapped[str] = mapped_column(Text, default="")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class AutonomousOutbox(Base):
    """事务性 Outbox：业务提交的同时写入事件，投递失败可重试，不依赖进程内存。

    event_key 唯一即可保证「同一业务事实只投递一次」；投递动作本身必须幂等。
    """

    __tablename__ = "autonomous_outbox"
    __table_args__ = (UniqueConstraint("event_key", name="uq_autonomous_outbox_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    event_key: Mapped[str] = mapped_column(String(160), default="", index=True)
    topic: Mapped[str] = mapped_column(String(60), default="", index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None, index=True)
    last_error: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    dispatched_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)


class AutonomousTaskMetric(Base):
    """按日指标快照：自动完成率、失败率、节省工时，供工作总览展示趋势。"""

    __tablename__ = "autonomous_task_metrics"
    __table_args__ = (UniqueConstraint("tenant_id", "stat_date", name="uq_autonomous_metric_day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    stat_date: Mapped[str] = mapped_column(String(10), default="", index=True)
    created_count: Mapped[int] = mapped_column(Integer, default=0)
    completed_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    manual_count: Mapped[int] = mapped_column(Integer, default=0)
    saved_minutes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


# ================= 客户销售订单智能收件箱 =================
class OrderIntakeFile(Base):
    """上传的客户订单原件：文件指纹、类型判定与处理状态。

    原件先落库再解析，解析失败也能在收件箱里重试；原始文件名随机化存储，
    数据库只留展示名与 SHA256，避免路径穿越与重复上传。
    """

    __tablename__ = "sales_order_intake_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    file_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    username: Mapped[str] = mapped_column(String(50), default="", index=True)
    role: Mapped[str] = mapped_column(String(20), default="")
    filename: Mapped[str] = mapped_column(String(200), default="")
    stored_path: Mapped[str] = mapped_column(String(300), default="")
    file_sha256: Mapped[str] = mapped_column(String(64), default="", index=True)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    file_type: Mapped[str] = mapped_column(String(10), default="")
    source_channel: Mapped[str] = mapped_column(String(30), default="upload")
    customer_hint: Mapped[str] = mapped_column(String(100), default="")
    remark: Mapped[str] = mapped_column(String(300), default="")
    # UPLOADED / PARSING / PARSED / FAILED / UNSUPPORTED
    status: Mapped[str] = mapped_column(String(20), default="UPLOADED", index=True)
    doc_kind: Mapped[str] = mapped_column(String(30), default="unknown", index=True)
    doc_kind_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    doc_kind_source: Mapped[str] = mapped_column(String(20), default="rule")
    duplicate_of: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    intake_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OrderIntake(Base):
    """待确认订单：AI 识别与校验的结果，未确认前不属于正式销售订单。

    未确认记录不占用库存、不扣库存、不计收入；只有销售人员确认后才调用正式
    销售业务服务创建订单。修改会递增版本并留快照，取消/拒绝都不删除历史。
    """

    __tablename__ = "sales_order_intakes"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    intake_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    file_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sales_order_intake_files.id"), nullable=True, default=None, index=True
    )
    username: Mapped[str] = mapped_column(String(50), default="", index=True)
    role: Mapped[str] = mapped_column(String(20), default="")
    # WAITING_CONFIRMATION / CONFIRMED / REJECTED / CANCELLED / BLOCKED
    status: Mapped[str] = mapped_column(String(24), default="WAITING_CONFIRMATION", index=True)
    doc_kind: Mapped[str] = mapped_column(String(30), default="unknown", index=True)
    doc_kind_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    doc_kind_source: Mapped[str] = mapped_column(String(20), default="rule")
    customer_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    customer_name_raw: Mapped[str] = mapped_column(String(120), default="")
    customer_match_json: Mapped[str] = mapped_column(Text, default="{}")
    customer_order_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    order_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    delivery_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    tax_rate: Mapped[float] = mapped_column(Float, default=0.0)
    remark: Mapped[str] = mapped_column(Text, default="")
    issues_json: Mapped[str] = mapped_column(Text, default="[]")
    extraction_json: Mapped[str] = mapped_column(Text, default="{}")
    risk_level: Mapped[str] = mapped_column(String(10), default="low", index=True)
    risk_json: Mapped[str] = mapped_column(Text, default="{}")
    version: Mapped[int] = mapped_column(Integer, default=1)
    previous_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    sales_order_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    sales_order_no: Mapped[str] = mapped_column(String(40), default="")
    confirmed_by: Mapped[str] = mapped_column(String(50), default="")
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    rejected_by: Mapped[str] = mapped_column(String(50), default="")
    rejected_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    reject_reason: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    fields: Mapped[List["OrderIntakeField"]] = relationship(
        back_populates="intake", cascade="all, delete-orphan", order_by="OrderIntakeField.id"
    )
    versions: Mapped[List["OrderIntakeVersion"]] = relationship(
        back_populates="intake", cascade="all, delete-orphan", order_by="OrderIntakeVersion.version"
    )


class OrderIntakeField(Base):
    """识别字段六要素：原始值、AI 值、来源位置、置信度、人工修改、最终值。"""

    __tablename__ = "sales_order_intake_fields"

    id: Mapped[int] = mapped_column(primary_key=True)
    intake_id: Mapped[int] = mapped_column(ForeignKey("sales_order_intakes.id"), index=True)
    scope: Mapped[str] = mapped_column(String(10), default="header", index=True)  # header / item
    item_index: Mapped[int] = mapped_column(Integer, default=0, index=True)
    field: Mapped[str] = mapped_column(String(60), default="", index=True)
    label: Mapped[str] = mapped_column(String(60), default="")
    raw_value: Mapped[str] = mapped_column(String(300), default="")
    ai_value: Mapped[str] = mapped_column(String(300), default="")
    final_value: Mapped[str] = mapped_column(String(300), default="")
    source_ref: Mapped[str] = mapped_column(String(120), default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    edited_by: Mapped[str] = mapped_column(String(50), default="")
    edited_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    intake: Mapped[OrderIntake] = relationship(back_populates="fields")


class OrderIntakeVersion(Base):
    """待确认订单版本快照：修改识别结果、重新识别都留一份可对比的历史。"""

    __tablename__ = "sales_order_intake_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    intake_id: Mapped[int] = mapped_column(ForeignKey("sales_order_intakes.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    change_reason: Mapped[str] = mapped_column(String(200), default="")
    changed_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    intake: Mapped[OrderIntake] = relationship(back_populates="versions")


class CustomerProductMapping(Base):
    """客户商品编码 → ERP 商品映射：只由已确认订单或人工维护产生。

    未确认的 AI 猜测只存在于待确认订单里，不写入本表；回滚用 status + version 表达，
    历史记录不删除，便于追溯是谁在什么时候改过映射。
    """

    __tablename__ = "sales_order_product_mappings"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    customer_id: Mapped[int] = mapped_column(Integer, index=True)
    source_code: Mapped[str] = mapped_column(String(80), default="", index=True)
    source_name: Mapped[str] = mapped_column(String(120), default="")
    source_spec: Mapped[str] = mapped_column(String(120), default="")
    source_unit: Mapped[str] = mapped_column(String(20), default="")
    product_id: Mapped[int] = mapped_column(Integer, index=True)
    unit_factor: Mapped[float] = mapped_column(Float, default=1.0)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source: Mapped[str] = mapped_column(String(20), default="confirmed")  # confirmed/manual
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    previous_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    intake_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class AutonomousRepair(Base):
    """异常自纠记录：修复前后快照 + 规则 + 结果，禁止无痕修改。

    只允许低风险动作（重试任务、重新校验识别结果、恢复等待任务），
    任何涉及正式单据金额/库存/审批的修改都不在自动修复范围内。
    """

    __tablename__ = "autonomous_repairs"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    task_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    intake_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    anomaly_type: Mapped[str] = mapped_column(String(40), default="", index=True)
    action: Mapped[str] = mapped_column(String(40), default="")
    rule: Mapped[str] = mapped_column(String(60), default="manual")  # manual / auto_retry / auto_revalidate
    risk: Mapped[str] = mapped_column(String(10), default="low")
    before_json: Mapped[str] = mapped_column(Text, default="{}")
    after_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(20), default="applied", index=True)
    result: Mapped[str] = mapped_column(Text, default="")
    actor: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class BusinessFieldDefinition(Base):
    """业务字段注册表：只有登记在这里的字段才允许出现在页面、打印与导出里。

    代码内目录是唯一事实来源，启动时幂等同步；管理员可以改标签、说明和启用状态，
    但不能凭空新增一个数据库里不存在的字段，避免前端/接口直接暴露任意列。
    """

    __tablename__ = "business_field_definitions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "module_key", "field_key", name="uq_business_field"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    module_key: Mapped[str] = mapped_column(String(40), index=True)
    business_object: Mapped[str] = mapped_column(String(60), default="")
    field_key: Mapped[str] = mapped_column(String(80), index=True)
    label: Mapped[str] = mapped_column(String(60), default="")
    field_type: Mapped[str] = mapped_column(String(20), default="text")
    group_key: Mapped[str] = mapped_column(String(40), default="basic")
    group_label: Mapped[str] = mapped_column(String(60), default="基础信息")
    source: Mapped[str] = mapped_column(String(80), default="")
    description: Mapped[str] = mapped_column(String(300), default="")
    scope: Mapped[str] = mapped_column(String(10), default="header", index=True)  # header / item
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    sensitive_group: Mapped[str] = mapped_column(String(20), default="")
    listable: Mapped[bool] = mapped_column(Boolean, default=True)
    detailable: Mapped[bool] = mapped_column(Boolean, default=True)
    printable: Mapped[bool] = mapped_column(Boolean, default=True)
    exportable: Mapped[bool] = mapped_column(Boolean, default=True)
    filterable: Mapped[bool] = mapped_column(Boolean, default=False)
    sortable: Mapped[bool] = mapped_column(Boolean, default=False)
    searchable: Mapped[bool] = mapped_column(Boolean, default=False)
    aggregatable: Mapped[bool] = mapped_column(Boolean, default=False)
    editable: Mapped[bool] = mapped_column(Boolean, default=False)
    is_custom_field: Mapped[bool] = mapped_column(Boolean, default=False)
    is_required: Mapped[bool] = mapped_column(Boolean, default=False)
    permission_code: Mapped[str] = mapped_column(String(60), default="")
    # available=可直接使用；pending=数据源暂缺（待接入），不会返回任何数据
    status: Mapped[str] = mapped_column(String(20), default="available", index=True)
    unavailable_reason: Mapped[str] = mapped_column(String(200), default="")
    format: Mapped[str] = mapped_column(String(20), default="text")
    enum_options: Mapped[list] = mapped_column(JSON, default=list)
    default_width: Mapped[int] = mapped_column(Integer, default=140)
    align: Mapped[str] = mapped_column(String(10), default="left")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    registry_version: Mapped[int] = mapped_column(BigInteger, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class BusinessFieldPermission(Base):
    """字段六维权限：查看/修改/打印/导出/筛选/排序。

    角色级与用户级各可配置一条；用户级只能在角色级基础上收紧（求交集），
    敏感字段还要先通过系统基线，防止「企业配置放开成本字段」变成越权。
    """

    __tablename__ = "business_field_permissions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "module_key", "field_key", "subject_type", "subject",
            name="uq_business_field_permission",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    module_key: Mapped[str] = mapped_column(String(40), default="", index=True)
    field_key: Mapped[str] = mapped_column(String(80), default="", index=True)
    subject_type: Mapped[str] = mapped_column(String(10), default="role", index=True)  # role / user
    subject: Mapped[str] = mapped_column(String(50), default="", index=True)
    can_view: Mapped[bool] = mapped_column(Boolean, default=True)
    can_edit: Mapped[bool] = mapped_column(Boolean, default=False)
    can_print: Mapped[bool] = mapped_column(Boolean, default=True)
    can_export: Mapped[bool] = mapped_column(Boolean, default=True)
    can_filter: Mapped[bool] = mapped_column(Boolean, default=True)
    can_sort: Mapped[bool] = mapped_column(Boolean, default=True)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class DataScopeRule(Base):
    """数据范围规则：按「角色或用户 × 资源」配置可见数据边界。

    scope_type 支持 all（全企业）/own（本人负责）/department（本部门）/
    warehouse（指定仓库）/customer（指定客户）/supplier（指定供应商）。
    用户级配置覆盖角色级配置；所有过滤都在后端 SQL 层执行，前端隐藏不构成安全边界。
    """

    __tablename__ = "data_scope_rules"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "subject_type", "subject", "resource",
            name="uq_data_scope_rule",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    subject_type: Mapped[str] = mapped_column(String(10), default="role", index=True)  # role / user
    subject: Mapped[str] = mapped_column(String(50), default="", index=True)
    resource: Mapped[str] = mapped_column(String(20), default="", index=True)
    scope_type: Mapped[str] = mapped_column(String(20), default="all", index=True)
    warehouse_ids: Mapped[str] = mapped_column(String(300), default="")
    customer_ids: Mapped[str] = mapped_column(String(300), default="")
    supplier_ids: Mapped[str] = mapped_column(String(300), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class DataScopeChangeLog(Base):
    """数据范围变更历史：记录操作人、时间、原因与变更前后内容。"""

    __tablename__ = "data_scope_change_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    subject_type: Mapped[str] = mapped_column(String(10), default="")
    subject: Mapped[str] = mapped_column(String(50), default="", index=True)
    resource: Mapped[str] = mapped_column(String(20), default="", index=True)
    before: Mapped[str] = mapped_column(Text, default="")
    after: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str] = mapped_column(String(200), default="")
    operator: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class BusinessFieldRegistryVersion(Base):
    """字段注册表版本：同步、启停、权限变更都留痕，便于回溯。"""

    __tablename__ = "business_field_registry_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    # 字段权限变更使用毫秒时间戳作为版本号（约 1.8e12），超出 PostgreSQL INTEGER 上限，使用 BIGINT
    version: Mapped[int] = mapped_column(BigInteger, default=1)
    action: Mapped[str] = mapped_column(String(30), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    operator: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class BusinessFieldAlias(Base):
    """字段显示名称（四级）：同一个 field_key 可以按企业/部门/岗位/个人显示不同名称。

    只影响展示文案，不改变字段编码、来源、权限与接口语义；敏感字段改名后仍按
    原字段判权，改名不能成为越权通道。
    """

    __tablename__ = "business_field_aliases"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "module_key", "field_key", "level_type", "level_key",
            name="uq_business_field_alias",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    module_key: Mapped[str] = mapped_column(String(40), index=True)
    field_key: Mapped[str] = mapped_column(String(80), index=True)
    level_type: Mapped[str] = mapped_column(String(20), default="personal", index=True)
    level_key: Mapped[str] = mapped_column(String(60), default="", index=True)
    alias: Mapped[str] = mapped_column(String(60), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class BusinessTagDefinition(Base):
    """业务标签定义：系统标准标签（rule_json 描述真实计算规则）与企业自定义标签。

    系统标签只描述「从真实业务数据算出来的状态」，不能被普通员工改规则；
    企业标签是纯展示标记，勾选它不会改变任何业务表的状态字段。
    """

    __tablename__ = "business_tag_definitions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "module_key", "tag_key", name="uq_business_tag"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    module_key: Mapped[str] = mapped_column(String(40), default="", index=True)
    tag_key: Mapped[str] = mapped_column(String(60), default="", index=True)
    name: Mapped[str] = mapped_column(String(40), default="")
    color: Mapped[str] = mapped_column(String(20), default="")
    kind: Mapped[str] = mapped_column(String(10), default="custom", index=True)  # system / custom
    rule_json: Mapped[dict] = mapped_column(JSON, default=dict)
    description: Mapped[str] = mapped_column(String(200), default="")
    shared: Mapped[bool] = mapped_column(Boolean, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class BusinessTagAssignment(Base):
    """标签分配：企业自定义标签挂在具体单据上，一条记录一个标签（可多条）。"""

    __tablename__ = "business_tag_assignments"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "module_key", "biz_id", "tag_key", name="uq_business_tag_assignment"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    module_key: Mapped[str] = mapped_column(String(40), index=True)
    biz_id: Mapped[int] = mapped_column(Integer, index=True)
    tag_key: Mapped[str] = mapped_column(String(60), index=True)
    assigned_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class BusinessViewConfig(Base):
    """业务视图配置：企业/部门/岗位/个人四级共用一张表，按 level_type 区分。

    columns_json 只存字段 key 与宽度，具体字段元数据从注册表读；这样字段改名
    或停用不会把配置写死。层级之间按「低层打底 + 高层合并」生效。
    """

    __tablename__ = "business_view_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    module_key: Mapped[str] = mapped_column(String(40), index=True)
    level_type: Mapped[str] = mapped_column(String(20), default="personal", index=True)
    level_key: Mapped[str] = mapped_column(String(60), default="", index=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    columns_json: Mapped[dict] = mapped_column(JSON, default=dict)
    detail_json: Mapped[dict] = mapped_column(JSON, default=dict)
    filters_json: Mapped[dict] = mapped_column(JSON, default=dict)
    sorts_json: Mapped[list] = mapped_column(JSON, default=list)
    locked_fields_json: Mapped[list] = mapped_column(JSON, default=list)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_shared: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class BusinessViewVersion(Base):
    """视图版本快照：每次保存前留一份，支持查看与恢复历史配置。"""

    __tablename__ = "business_view_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    view_id: Mapped[int] = mapped_column(Integer, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict)
    change_reason: Mapped[str] = mapped_column(String(200), default="")
    changed_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class BusinessPrintTemplate(Base):
    """打印模板：与页面视图完全独立，决定「打印哪些字段、怎么排版」。"""

    __tablename__ = "business_print_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    module_key: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    level_type: Mapped[str] = mapped_column(String(20), default="personal", index=True)
    level_key: Mapped[str] = mapped_column(String(60), default="", index=True)
    fields_json: Mapped[dict] = mapped_column(JSON, default=dict)
    layout_json: Mapped[dict] = mapped_column(JSON, default=dict)
    options_json: Mapped[dict] = mapped_column(JSON, default=dict)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class BusinessPrintTemplateVersion(Base):
    """打印模板版本：修改/恢复都写新版本，历史打印记录能对上当时的模板。"""

    __tablename__ = "business_print_template_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    template_id: Mapped[int] = mapped_column(Integer, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict)
    change_reason: Mapped[str] = mapped_column(String(200), default="")
    changed_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class BusinessPrintHistory(Base):
    """打印历史：记录实际打印的字段、模板版本、操作人与数据哈希，便于追溯。"""

    __tablename__ = "business_print_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    module_key: Mapped[str] = mapped_column(String(40), index=True)
    biz_id: Mapped[int] = mapped_column(Integer, index=True)
    biz_no: Mapped[str] = mapped_column(String(60), default="")
    biz_version: Mapped[str] = mapped_column(String(40), default="")
    template_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    template_version: Mapped[int] = mapped_column(Integer, default=0)
    template_name: Mapped[str] = mapped_column(String(80), default="")
    fields_json: Mapped[list] = mapped_column(JSON, default=list)
    operator: Mapped[str] = mapped_column(String(50), default="")
    data_hash: Mapped[str] = mapped_column(String(64), default="")
    is_draft: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class BusinessPrintSnapshot(Base):
    """打印快照：把当次打印的字段值与展示文本冻结下来，业务数据变化不影响归档。"""

    __tablename__ = "business_print_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    history_id: Mapped[int] = mapped_column(Integer, index=True)
    snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class CustomerOrderKnowledge(Base):
    """客户订单知识：单位换算、交货要求、单据习惯等，按客户隔离。

    只由「已确认订单」或人工维护产生；每次修改生成新版本，回滚只是把旧版本
    重新启用，历史记录永远保留，便于追溯客户习惯是什么时候变的。
    """

    __tablename__ = "customer_order_knowledge"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    customer_id: Mapped[int] = mapped_column(Integer, index=True)
    # unit_conversion / delivery_requirement / remark_template / doc_habit
    kind: Mapped[str] = mapped_column(String(30), default="", index=True)
    key: Mapped[str] = mapped_column(String(80), default="", index=True)
    value: Mapped[str] = mapped_column(String(300), default="")
    unit_from: Mapped[str] = mapped_column(String(20), default="")
    unit_to: Mapped[str] = mapped_column(String(20), default="")
    factor: Mapped[float] = mapped_column(Float, default=1.0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active/rolled_back
    source: Mapped[str] = mapped_column(String(20), default="confirmed")  # confirmed/manual
    intake_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    previous_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

# ---------------- 阶段二：统一单据关联 ----------------
class DocumentLink(Base):
    """统一单据关联：任意两张业务单据之间的有向关系。

    设计原则：
    - 一条记录只表达「来源 → 目标」的一次业务动作，部分收货/部分发货按多条记录累计；
    - line_id 用 0 表示整单级关联，避免 SQLite 唯一约束对 NULL 失效导致重复关联；
    - 只允许撤销（status=reversed），不允许物理删除，保证历史可追溯。
    """

    __tablename__ = "document_links"
    __table_args__ = (
        UniqueConstraint(
            "source_type",
            "source_id",
            "source_line_id",
            "target_type",
            "target_id",
            "target_line_id",
            "relation_type",
            name="uq_document_link",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_type: Mapped[str] = mapped_column(String(30), index=True)
    source_id: Mapped[int] = mapped_column(Integer, index=True)
    source_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    source_line_id: Mapped[int] = mapped_column(Integer, default=0)
    target_type: Mapped[str] = mapped_column(String(30), index=True)
    target_id: Mapped[int] = mapped_column(Integer, index=True)
    target_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    target_line_id: Mapped[int] = mapped_column(Integer, default=0)
    relation_type: Mapped[str] = mapped_column(String(30), default="related", index=True)
    quantity: Mapped[float] = mapped_column(Float, default=0.0)
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active/reversed
    remark: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    reversed_by: Mapped[str] = mapped_column(String(50), default="")
    reversed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    reverse_reason: Mapped[str] = mapped_column(String(300), default="")

# ---------------- 阶段二：数据一致性中心 ----------------
class ConsistencyCheck(Base):
    """一次一致性检测运行记录：谁在什么范围检查了多少数据、发现多少异常。"""

    __tablename__ = "consistency_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    scope_type: Mapped[str] = mapped_column(String(20), default="all", index=True)  # all/module/document
    scope_key: Mapped[str] = mapped_column(String(60), default="", index=True)
    status: Mapped[str] = mapped_column(String(20), default="running", index=True)  # queued/running/completed/failed/cancelled
    # 异步任务进度：progress 为 0-100，modules_done 记录已完成模块数
    progress: Mapped[int] = mapped_column(Integer, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    checked_count: Mapped[int] = mapped_column(Integer, default=0)
    issue_count: Mapped[int] = mapped_column(Integer, default=0)
    high_count: Mapped[int] = mapped_column(Integer, default=0)
    medium_count: Mapped[int] = mapped_column(Integer, default=0)
    low_count: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    triggered_by: Mapped[str] = mapped_column(String(50), default="")
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    error_message: Mapped[str] = mapped_column(String(500), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)


class ConsistencyIssue(Base):
    """一致性异常：检测只登记不修改，处理必须人工确认并留痕。

    同一业务问题用 fingerprint 去重：重复检测只更新最近发现时间与次数，
    已解决/已忽略的问题不会因为再次检测被自动重置，避免异常列表反复跳变。
    """

    __tablename__ = "consistency_issues"
    __table_args__ = (UniqueConstraint("fingerprint", name="uq_consistency_fingerprint"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_no: Mapped[str] = mapped_column(String(40), default="", index=True)
    issue_type: Mapped[str] = mapped_column(String(40), default="", index=True)
    module: Mapped[str] = mapped_column(String(20), default="", index=True)  # inventory/purchase/production/finance/document
    severity: Mapped[str] = mapped_column(String(10), default="medium", index=True)  # high/medium/low
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    doc_type: Mapped[str] = mapped_column(String(30), default="", index=True)
    doc_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    doc_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    product_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    product_sku: Mapped[str] = mapped_column(String(50), default="")
    summary: Mapped[str] = mapped_column(String(300), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    expected_value: Mapped[str] = mapped_column(String(120), default="")
    actual_value: Mapped[str] = mapped_column(String(120), default="")
    risk_amount: Mapped[float] = mapped_column(Float, default=0.0)
    suggestion: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending/processing/resolved/ignored
    handler: Mapped[str] = mapped_column(String(50), default="")
    handled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    resolution: Mapped[str] = mapped_column(Text, default="")
    ignore_reason: Mapped[str] = mapped_column(String(300), default="")
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    last_check_id: Mapped[int] = mapped_column(Integer, default=0, index=True)

# ---------------- 阶段三：企业质量管理 QMS ----------------
class QualityStandard(Base):
    """检验标准库：按检验类型 + 物料（0 表示通用）维护，版本只追加不覆盖。

    历史检验单保存 standard_id / standard_version 与检验项目快照，标准升版后
    仍能还原当时依据的判定准则。
    """

    __tablename__ = "quality_standards"
    __table_args__ = (
        UniqueConstraint("standard_no", "version", name="uq_quality_standard_version"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    standard_no: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    kind: Mapped[str] = mapped_column(String(10), default="iqc", index=True)  # iqc/ipqc/fqc/oqc
    product_id: Mapped[int] = mapped_column(Integer, default=0, index=True)  # 0=通用标准
    category: Mapped[str] = mapped_column(String(50), default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active/archived
    inspection_mode: Mapped[str] = mapped_column(String(10), default="sample")
    aql: Mapped[float] = mapped_column(Float, default=0.0)
    sample_level: Mapped[str] = mapped_column(String(20), default="")
    items: Mapped[str] = mapped_column(Text, default="")  # JSON：[{item_name, standard, method, defect_type}]
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)


class QualityInspection(Base):
    """质量检验单：IQC 来料 / IPQC 过程 / FQC 成品 / OQC 出货统一建模。

    检验只记录事实，不直接改库存；不合格数量由 NCR 隔离/处理，
    放行与冻结通过库存冻结数量体现，保证「质检不绕过库存」。
    """

    __tablename__ = "quality_inspections"

    id: Mapped[int] = mapped_column(primary_key=True)
    inspection_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(10), default="iqc", index=True)  # iqc/ipqc/fqc/oqc
    source_type: Mapped[str] = mapped_column(String(20), default="", index=True)  # inbound/production_order/outbound/manual
    source_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    source_no: Mapped[str] = mapped_column(String(40), default="", index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    batch_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    supplier_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    customer_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    warehouse_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    location_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    process_name: Mapped[str] = mapped_column(String(60), default="")
    equipment_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    inspection_mode: Mapped[str] = mapped_column(String(10), default="sample")  # full/sample/exempt
    received_qty: Mapped[float] = mapped_column(Float, default=0.0)
    sample_qty: Mapped[float] = mapped_column(Float, default=0.0)
    qualified_qty: Mapped[float] = mapped_column(Float, default=0.0)
    unqualified_qty: Mapped[float] = mapped_column(Float, default=0.0)
    standard: Mapped[str] = mapped_column(String(200), default="")
    # 检验标准快照：记录当时采用的检验标准与版本，标准改版不回溯历史检验记录
    standard_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    standard_version: Mapped[int] = mapped_column(Integer, default=0)
    aql: Mapped[float] = mapped_column(Float, default=0.0)
    sample_level: Mapped[str] = mapped_column(String(20), default="")
    # pending/pass/fail/partial；release_status 控制这批货能不能用
    result: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    release_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending/released/held/rejected/waived
    inspector: Mapped[str] = mapped_column(String(50), default="")
    inspected_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None, index=True)
    exempt_reason: Mapped[str] = mapped_column(String(300), default="")
    # 本检验单持有的待检冻结数量：hold 模式下入库自动按批次冻结，
    # 登记结果/授权放行/取消入库时按此数量精确解冻，保证冻结不泄漏、不误伤其他单据
    hold_qty: Mapped[int] = mapped_column(Integer, default=0)
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    items: Mapped[List['QualityInspectionItem']] = relationship(
        cascade="all, delete-orphan", order_by="QualityInspectionItem.seq"
    )


class QualityInspectionItem(Base):
    __tablename__ = "quality_inspection_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    inspection_id: Mapped[int] = mapped_column(ForeignKey("quality_inspections.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    item_name: Mapped[str] = mapped_column(String(80), default="")
    standard: Mapped[str] = mapped_column(String(200), default="")
    method: Mapped[str] = mapped_column(String(60), default="")
    sample_qty: Mapped[float] = mapped_column(Float, default=0.0)
    qualified_qty: Mapped[float] = mapped_column(Float, default=0.0)
    unqualified_qty: Mapped[float] = mapped_column(Float, default=0.0)
    result: Mapped[str] = mapped_column(String(10), default="pending")  # pass/fail/pending
    defect_type: Mapped[str] = mapped_column(String(60), default="")
    remark: Mapped[str] = mapped_column(String(200), default="")


class NonConformanceReport(Base):
    """不合格品报告 NCR：数量必须能对上「处理数量 + 剩余数量」，禁止重复处理同一数量。"""

    __tablename__ = "non_conformance_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    ncr_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    inspection_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    source_type: Mapped[str] = mapped_column(String(20), default="", index=True)
    source_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    source_no: Mapped[str] = mapped_column(String(40), default="", index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    batch_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    warehouse_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    location_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    qty: Mapped[float] = mapped_column(Float, default=0.0)
    processed_qty: Mapped[float] = mapped_column(Float, default=0.0)
    remaining_qty: Mapped[float] = mapped_column(Float, default=0.0)
    reason: Mapped[str] = mapped_column(Text, default="")
    analysis: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open/processing/closed/void
    isolation_status: Mapped[str] = mapped_column(String(20), default="none", index=True)  # none/frozen/released
    owner: Mapped[str] = mapped_column(String(50), default="")
    decided_by: Mapped[str] = mapped_column(String(50), default="")
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class NcrDisposition(Base):
    """NCR 处理明细：返工/返修/让步/报废/退货逐条登记，累计不能超过 NCR 数量。"""

    __tablename__ = "ncr_dispositions"

    id: Mapped[int] = mapped_column(primary_key=True)
    ncr_id: Mapped[int] = mapped_column(ForeignKey("non_conformance_reports.id"), index=True)
    method: Mapped[str] = mapped_column(String(20), default="rework", index=True)
    qty: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="executed", index=True)
    approved_by: Mapped[str] = mapped_column(String(50), default="")
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    executed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    remark: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class CapaRecord(Base):
    """CAPA 纠正与预防措施：关闭必须填写效果验证，且需要质量审批权限。"""

    __tablename__ = "capa_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    capa_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    source_type: Mapped[str] = mapped_column(String(20), default="", index=True)
    source_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    ncr_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    problem: Mapped[str] = mapped_column(Text, default="")
    product_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    batch_no: Mapped[str] = mapped_column(String(60), default="")
    supplier_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    containment: Mapped[str] = mapped_column(Text, default="")
    root_cause: Mapped[str] = mapped_column(Text, default="")
    corrective: Mapped[str] = mapped_column(Text, default="")
    preventive: Mapped[str] = mapped_column(Text, default="")
    owner_dept: Mapped[str] = mapped_column(String(60), default="")
    owner: Mapped[str] = mapped_column(String(50), default="")
    due_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    verification: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open/analyzing/implementing/verifying/closed
    closed_by: Mapped[str] = mapped_column(String(50), default="")
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

class ApiClient(Base):
    """开放 API 客户端：只保存密钥哈希，明文仅在创建/轮换时返回一次。"""

    __tablename__ = "api_clients"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    key_prefix: Mapped[str] = mapped_column(String(20), default="", index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    scopes: Mapped[str] = mapped_column(String(200), default="stock:read")  # 逗号分隔
    rate_limit_per_min: Mapped[int] = mapped_column(Integer, default=60)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    # ---- 11.1 API 管理中心：有效期 / IP 白名单 / 调用统计（老库由 ensure_schema 补列）----
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    ip_allowlist: Mapped[str] = mapped_column(String(300), default="")  # 逗号分隔，空=不限制
    call_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)


class ApiRateLimitCounter(Base):
    """开放 API 共享限流计数器（按密钥哈希 + 分钟窗口）。

    使用数据库唯一主键 + 原子 UPSERT 自增，多进程/多实例共享同一数据库时
    限流仍然准确；旧库由 ensure_schema 的 create_all 自动补建。
    """

    __tablename__ = "api_rate_limit_counters"

    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    window_start: Mapped[int] = mapped_column(Integer, primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)


class ApiIdempotencyKey(Base):
    """开放 API 写入幂等：同一客户端 + 同一幂等键只执行一次，返回首次结果。"""

    __tablename__ = "api_idempotency_keys"
    __table_args__ = (
        UniqueConstraint("client_id", "idempotency_key", name="uq_api_idempotency"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("api_clients.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(120), index=True)
    method: Mapped[str] = mapped_column(String(10), default="POST")
    path: Mapped[str] = mapped_column(String(200), default="")
    status_code: Mapped[int] = mapped_column(Integer, default=200)
    response_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class WebhookEndpoint(Base):
    """Webhook 订阅端：按事件订阅，密钥用于 HMAC 签名。"""

    __tablename__ = "webhook_endpoints"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    url: Mapped[str] = mapped_column(String(300))
    secret: Mapped[str] = mapped_column(String(120), default="")
    events: Mapped[str] = mapped_column(String(500), default="")  # 逗号分隔，* 表示全部
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    last_success_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class WavePickTask(Base):
    """波次拣货任务：把多张待发货出库单合并成一次拣货作业。

    状态机：picking（拣货中）→ picked（拣货完成）→ verified（复核完成）→ posted（已出库）；
    任意未出库状态可 cancelled。只有 posted 才真正扣减库存，且走统一库存服务，
    因此重复提交不会重复扣减。
    """

    __tablename__ = "wave_pick_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    wave_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="picking", index=True)
    strategy: Mapped[str] = mapped_column(String(10), default="fefo")  # fefo / fifo / manual
    source: Mapped[str] = mapped_column(String(20), default="outbound")  # outbound / manual
    total_lines: Mapped[int] = mapped_column(Integer, default=0)
    total_qty: Mapped[int] = mapped_column(Integer, default=0)
    picked_qty: Mapped[int] = mapped_column(Integer, default=0)
    verified_by: Mapped[str] = mapped_column(String(50), default="")
    posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    remark: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    lines: Mapped[List['WavePickLine']] = relationship(
        cascade="all, delete-orphan", order_by="WavePickLine.id"
    )
    warehouse: Mapped[Warehouse] = relationship()


class WavePickLine(Base):
    """波次拣货明细：一个商品 + 一个指定批次一条，记录计划量、已拣量与已出库量。"""

    __tablename__ = "wave_pick_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    wave_id: Mapped[int] = mapped_column(ForeignKey("wave_pick_tasks.id"), index=True)
    outbound_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("outbound_orders.id"), nullable=True, default=None, index=True
    )
    outbound_item_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("outbound_items.id"), nullable=True, default=None
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("storage_locations.id"), index=True)
    batch_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    expiry_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    picked_qty: Mapped[int] = mapped_column(Integer, default=0)
    posted_qty: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending/picked/posted
    remark: Mapped[str] = mapped_column(String(200), default="")

    product: Mapped[Product] = relationship()
    location: Mapped[StorageLocation] = relationship()


class WebhookDelivery(Base):
    """Webhook 投递记录：失败按指数退避重试，超过上限进入死信（status=dead）。"""

    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        # 同一订阅端同一业务去重键只允许一条投递；空 dedupe_key 不参与唯一约束
        Index(
            "ux_webhook_deliveries_dedupe",
            "endpoint_id",
            "dedupe_key",
            unique=True,
            sqlite_where=text("dedupe_key <> ''"),
            postgresql_where=text("dedupe_key <> ''"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    endpoint_id: Mapped[int] = mapped_column(ForeignKey("webhook_endpoints.id"), index=True)
    event: Mapped[str] = mapped_column(String(60), index=True)
    dedupe_key: Mapped[str] = mapped_column(String(160), default="", index=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    response_code: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)


class PrintTemplateUpload(Base):
    """企业原有单据模板上传：保存原文件、解析出的字段标签与字段映射结果。

    只存模板文件与映射，不改写业务数据；应用映射生成的打印模板仍走
    BusinessPrintTemplate，字段必须已注册且当前用户有打印权限。
    """

    __tablename__ = "print_template_uploads"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    module_key: Mapped[str] = mapped_column(String(40), default="", index=True)
    filename: Mapped[str] = mapped_column(String(200), default="")
    ext: Mapped[str] = mapped_column(String(10), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    stored_path: Mapped[str] = mapped_column(String(300), default="")
    source_type: Mapped[str] = mapped_column(String(20), default="text")  # text / image
    parsed_labels: Mapped[list] = mapped_column(JSON, default=list)
    mapping: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="parsed", index=True)  # parsed/mapped/applied
    template_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    note: Mapped[str] = mapped_column(String(300), default="")
    uploaded_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


# ---------------- 企业初始化与数据迁移中心 ----------------
class EnterpriseOnboarding(Base):
    """企业初始化主记录：按租户保存企业资料、状态机与启用结果。"""

    __tablename__ = "enterprise_onboarding"
    __table_args__ = (UniqueConstraint("tenant_id", name="uq_enterprise_onboarding_tenant"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    status: Mapped[str] = mapped_column(String(30), default="NOT_STARTED", index=True)
    # NOT_STARTED / IN_PROGRESS / WAITING_REVIEW / READY / ACTIVE / FAILED / ROLLBACK_PENDING
    company_name: Mapped[str] = mapped_column(String(120), default="")
    company_short_name: Mapped[str] = mapped_column(String(60), default="")
    credit_code: Mapped[str] = mapped_column(String(40), default="")
    address: Mapped[str] = mapped_column(String(200), default="")
    contact: Mapped[str] = mapped_column(String(60), default="")
    contact_phone: Mapped[str] = mapped_column(String(40), default="")
    currency: Mapped[str] = mapped_column(String(10), default="CNY")
    timezone: Mapped[str] = mapped_column(String(40), default="Asia/Shanghai")
    tax_rate: Mapped[float] = mapped_column(Float, default=13.0)
    fiscal_year_start: Mapped[str] = mapped_column(String(5), default="01-01")
    skipped_steps_json: Mapped[str] = mapped_column(Text, default="[]")
    last_reason: Mapped[str] = mapped_column(String(300), default="")
    started_by: Mapped[str] = mapped_column(String(50), default="")
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    activated_by: Mapped[str] = mapped_column(String(50), default="")
    activated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    updated_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OnboardingStatusLog(Base):
    """初始化状态变更记录：操作人、时间、原因与前后状态全部留痕。"""

    __tablename__ = "onboarding_status_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    from_status: Mapped[str] = mapped_column(String(30), default="")
    to_status: Mapped[str] = mapped_column(String(30), default="")
    operator: Mapped[str] = mapped_column(String(50), default="")
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class MigrationBatch(Base):
    """数据迁移批次：文件指纹、类型、模式、进度、结果与回滚信息。"""

    __tablename__ = "migration_batches"
    __table_args__ = (
        UniqueConstraint("batch_no", name="uq_migration_batch_no"),
        Index("ux_migration_batch_request", "tenant_id", "request_key", unique=True,
              sqlite_where=text("request_key IS NOT NULL AND request_key <> ''"),
              postgresql_where=text("request_key IS NOT NULL AND request_key <> ''")),
        Index("ux_migration_batch_dedup", "tenant_id", "dedup_lock_key", unique=True,
              sqlite_where=text("dedup_lock_key IS NOT NULL AND dedup_lock_key <> ''"),
              postgresql_where=text("dedup_lock_key IS NOT NULL AND dedup_lock_key <> ''")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    batch_no: Mapped[str] = mapped_column(String(40), default="", index=True)
    group_no: Mapped[str] = mapped_column(String(40), default="", index=True)
    operator: Mapped[str] = mapped_column(String(50), default="")
    role: Mapped[str] = mapped_column(String(30), default="")
    filename: Mapped[str] = mapped_column(String(200), default="")
    stored_path: Mapped[str] = mapped_column(String(300), default="")
    file_sha256: Mapped[str] = mapped_column(String(64), default="", index=True)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    file_type: Mapped[str] = mapped_column(String(10), default="")
    import_type: Mapped[str] = mapped_column(String(40), default="", index=True)
    data_mode: Mapped[str] = mapped_column(String(20), default="archive", index=True)  # archive / connect
    status: Mapped[str] = mapped_column(String(30), default="UPLOADED", index=True)
    # UPLOADED / PREVIEWED / IMPORTING / PAUSED / COMPLETED / PARTIAL / FAILED / CANCELLED / DUPLICATE / ROLLED_BACK / ROLLBACK_PENDING
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    processed_rows: Mapped[int] = mapped_column(Integer, default=0)
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    sheet_name: Mapped[str] = mapped_column(String(80), default="")
    headers_json: Mapped[str] = mapped_column(Text, default="[]")
    mapping_json: Mapped[str] = mapped_column(Text, default="{}")
    options_json: Mapped[str] = mapped_column(Text, default="{}")
    summary_json: Mapped[str] = mapped_column(Text, default="{}")
    error_message: Mapped[str] = mapped_column(Text, default="")
    request_key: Mapped[str] = mapped_column(String(120), default="")
    dedup_lock_key: Mapped[str] = mapped_column(String(120), default="")
    duplicate_of: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    rolled_back_by: Mapped[str] = mapped_column(String(50), default="")
    rolled_back_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    rollback_reason: Mapped[str] = mapped_column(String(300), default="")


class MigrationBatchRow(Base):
    """迁移批次逐行结果：成功/失败/跳过、错误原因与原始数据，用于失败重试与报告。"""

    __tablename__ = "migration_batch_rows"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("migration_batches.id"), index=True)
    row_no: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # success/failed/skipped/pending
    message: Mapped[str] = mapped_column(Text, default="")
    entity_type: Mapped[str] = mapped_column(String(40), default="")
    entity_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    data_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class MigrationMappingProfile(Base):
    """租户级字段映射方案：人工确认后的映射可复用并保留版本。"""

    __tablename__ = "migration_mapping_profiles"
    __table_args__ = (UniqueConstraint("tenant_id", "import_type", "name", name="uq_migration_mapping_profile"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    import_type: Mapped[str] = mapped_column(String(40), default="", index=True)
    name: Mapped[str] = mapped_column(String(80), default="默认方案")
    version: Mapped[int] = mapped_column(Integer, default=1)
    mapping_json: Mapped[str] = mapped_column(Text, default="{}")
    created_by: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OpeningAccountBalance(Base):
    """科目期初余额：先以 draft 导入核对，财务确认后才生成正式期初凭证。"""

    __tablename__ = "opening_account_balances"
    __table_args__ = (UniqueConstraint("tenant_id", "account_code", "period", name="uq_opening_account"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    account_code: Mapped[str] = mapped_column(String(20), default="", index=True)
    account_name: Mapped[str] = mapped_column(String(80), default="")
    period: Mapped[str] = mapped_column(String(7), default="", index=True)
    debit: Mapped[float] = mapped_column(Float, default=0.0)
    credit: Mapped[float] = mapped_column(Float, default=0.0)
    aux_type: Mapped[str] = mapped_column(String(20), default="")  # customer/supplier
    aux_name: Mapped[str] = mapped_column(String(100), default="")
    batch_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None, index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft/confirmed/rolled_back
    voucher_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    confirmed_by: Mapped[str] = mapped_column(String(50), default="")
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class MigrationArchiveRecord(Base):
    """历史档案记录：保存原始单号、日期与完整数据，明确标识为迁移历史，不重放业务动作。"""

    __tablename__ = "migration_archive_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), default="default", index=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("migration_batches.id"), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), default="", index=True)
    entity_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    doc_no: Mapped[str] = mapped_column(String(60), default="", index=True)
    doc_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


# 复合索引声明（质量提升 10.0）：与 database.COMPOSITE_INDEXES、SQLite 启动补齐及
# Alembic 迁移 9f1c2d3e4a5b 共用同一份清单。在此注册进 SQLAlchemy 元数据后，
# Alembic autogenerate/check 才能识别这些索引，不会把它们误判为待删除索引。
from .database import COMPOSITE_INDEXES as _COMPOSITE_INDEXES  # noqa: E402

for _index_table_name, _index_columns in _COMPOSITE_INDEXES:
    _index_table = Base.metadata.tables.get(_index_table_name)
    if _index_table is None:
        continue
    _index_name = "ix_%s_%s" % (_index_table_name, "_".join(_index_columns))
    if _index_name not in {index.name for index in _index_table.indexes}:
        Index(_index_name, *[_index_table.c[column] for column in _index_columns])
