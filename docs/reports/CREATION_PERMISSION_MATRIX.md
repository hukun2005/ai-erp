# 统一业务创建中心 · 创建权限矩阵（后端实际计算）

> 本文件由 `python -m app.services.creation_center --write` 生成；数据来自 `services/creation_center.py::ACTIONS`、`services/doc_import/registry.py::MODULES`、`services/access_control.py::DEFAULT_ROLE_TEMPLATES` 与真实 `effective_permissions()` 计算，不是手写权限。角色模板可在系统中被管理员修改，本表是初始角色的快照。

## 1. 口径

- **最终有效权限** = 主角色与附加角色的模板权限并集 + 用户级 allow（未过期）− 用户级 deny；存在 deny 时通配角色也会被枚举扣减，用户级 deny 优先。
- **页面访问**：该动作现有创建表单所在业务页面/标签所需权限（`accessPermissions` 全部满足）。
- **手动创建**：`manual_allowed` = 页面可访问 且 已具备后端创建接口权限（`manualPermission`） 且 `manualSupported=True`（现有业务页面监听 `?new=1` 并打开原表单）。
- **智能导入**：`import_allowed` = `doc_import.registry` 标记 `supported=True` 且 具备模块声明的 `permission` 且 具备 `document:view` + `document:import`；`inbound` 是否支持以该 registry 实时值为准。
- **审批 / 过账**：分别展示现有审批权限键（如 `sales:approve`、`transfer:approve`、`stocktake:approve`、`return:approve`）与过账/确认权限键（如 `inbound:manage` 确认入库、`inventory:adjust` 调整过账）；`—` 表示该业务当前没有该环节或无此权限。
- 手动创建与审批/过账相互独立：拥有创建权限不会自动获得审批或过账权限。入库单当前没有独立审批环节，确认入库由 `inbound:manage` 控制（现有入库 API 语义，未新增权限键）。

## 2. 动作定义（业务类型 × 页面/手动/导入/审批/过账）

| 业务类型（key） | 分组 | 页面访问权限 | 手动新建权限 | 现有 new=1 | 智能导入模块 | 导入支持(实时) | 导入权限 | 审批权限 | 过账/确认权限 | 草稿 | 需审批 | 需确认 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 销售订单 `sales_order` | 销售 | `sales:view` | `sales:manage` | ✅ | `sales_order`（销售管理） | ✅ | `sales:manage` | `sales:approve` | `sales:approve` | ✅ | ✅ | ✅ |
| 销售报价 `quotation` | 销售 | `quote:view` | `quote:manage` | ✅ | `quotation`（报价管理） | ✅ | `quote:manage` | — | — | ✅ | — | — |
| 销售退货 `sales_return` | 销售 | `return:view`、`sales:view` | `return:manage` | ✅ | `return`（退货管理）·暂不支持 | ❌ | `return:manage` | `return:approve` | `return:manage` | ✅ | ✅ | ✅ |
| 采购订单 `purchase_order` | 采购 | `purchase:view` | `purchase:manage` | ✅ | `purchase_order`（采购管理） | ✅ | `purchase:manage` | `purchase:approve` | `purchase:receive` | ✅ | ✅ | ✅ |
| 采购退货 `purchase_return` | 采购 | `return:view`、`purchase:view` | `return:manage` | ✅ | `return`（退货管理）·暂不支持 | ❌ | `return:manage` | `return:approve` | `return:manage` | ✅ | ✅ | ✅ |
| 采购申请 `requisition` | 采购 | `requisition:view` | `requisition:manage` | ✅ | — | — | — | `requisition:approve` | — | ✅ | ✅ | — |
| 采购询价 `inquiry` | 采购 | `purchase:view` | `purchase:manage` | ✅ | — | — | — | — | — | ✅ | — | — |
| 入库单 `inbound` | 仓储 | `inbound:view` | `inbound:manage` | ✅ | `inbound`（入库单） | ✅ | `inbound:manage` | — | `inbound:manage` | ✅ | — | ✅ |
| 销售出库单 `outbound` | 仓储 | `outbound:view` | `outbound:manage` | ✅ | `outbound`（仓库管理（出库单））·暂不支持 | ❌ | `outbound:manage` | `outbound:approve` | `outbound:manage` | ✅ | ✅ | ✅ |
| 库存调拨 `transfer` | 仓储 | `transfer:view` | `transfer:manage` | ✅ | — | — | — | `transfer:approve` | `transfer:manage` | ✅ | ✅ | ✅ |
| 库存盘点 `stocktake` | 库存 | `stocktake:view` | `stocktake:manage` | ✅ | — | — | — | `stocktake:approve` | `stocktake:manage` | ✅ | ✅ | ✅ |
| 库存调整单 `stock_adjustment` | 库存 | `inventory:view` | `inventory:adjust` | ✅ | — | — | — | — | `inventory:adjust` | ✅ | — | ✅ |
| 库存期初 / 库存导入 `inventory_import` | 库存 | `inventory:view` | — | ❌ 未接入 | `inventory`（库存管理） | ✅ | `inventory:adjust` | — | — | — | — | — |
| 生产订单 `production_order` | 生产 | `production:view` | `production:manage` | ✅ | — | — | — | — | `production:manage` | ✅ | — | ✅ |
| BOM 物料清单 `bom` | 生产 | `bom:view` | `bom:manage` | ✅ | `bom`（生产管理（BOM）） | ✅ | `bom:manage` | `bom:manage` | — | ✅ | ✅ | — |
| 商品档案 `product` | 基础资料 | `product:view` | `product:manage` | ✅ | `product`（商品管理） | ✅ | `product:manage` | — | — | — | — | — |
| 客户档案 `customer` | 基础资料 | `customer:view` | `customer:manage` | ✅ | `customer`（客户管理） | ✅ | `customer:manage` | — | — | — | — | — |
| 供应商档案 `supplier` | 基础资料 | `supplier:view` | `supplier:manage` | ✅ | `supplier`（供应商管理） | ✅ | `supplier:manage` | — | — | — | — | — |
| 发票登记 `invoice` | 其他 | `invoice:view` | `invoice:manage` | ✅ | — | — | — | — | — | ✅ | — | — |
| 收款登记 `receivable_payment` | 其他 | `finance:view` | `finance:manage` | ❌ 未接入 | — | — | — | `payable:approve` | `finance:manage` | — | ✅ | ✅ |
| 付款登记 `payable_payment` | 其他 | `payable:view` | `payable:manage` | ✅ | — | — | — | `payable:approve` | `payable:manage` | — | ✅ | ✅ |
| 手工凭证 `voucher` | 其他 | `ledger:view` | `ledger:manage` | ✅ | — | — | — | — | `ledger:manage` | ✅ | — | — |

## 3. 账号场景概览（实际 effective_permissions 计算）

| 账号场景 | 角色来源 | 有效权限数 | 可手动创建（当前可点开表单） | 可智能导入 | 可审批（按权限键） | 可过账/确认 | 无任何创建动作 |
|---|---|---|---|---|---|---|---|
| 管理员 admin | admin | 1 | 销售订单、销售报价、销售退货、采购订单、采购退货、采购申请、采购询价、入库单、销售出库单、库存调拨、库存盘点、库存调整单、生产订单、BOM 物料清单、商品档案、客户档案、供应商档案、发票登记、付款登记、手工凭证 | 销售订单、销售报价、采购订单、入库单、库存期初 / 库存导入、BOM 物料清单、商品档案、客户档案、供应商档案 | `bom:manage`、`outbound:approve`、`payable:approve`、`purchase:approve`、`requisition:approve`、`return:approve`、`sales:approve`、`stocktake:approve`、`transfer:approve` | `finance:manage`、`inbound:manage`、`inventory:adjust`、`ledger:manage`、`outbound:manage`、`payable:manage`、`production:manage`、`purchase:receive`、`return:manage`、`sales:approve`、`stocktake:manage`、`transfer:manage` | 否 |
| 企业负责人 owner | owner | 1 | 销售订单、销售报价、销售退货、采购订单、采购退货、采购申请、采购询价、入库单、销售出库单、库存调拨、库存盘点、库存调整单、生产订单、BOM 物料清单、商品档案、客户档案、供应商档案、发票登记、付款登记、手工凭证 | 销售订单、销售报价、采购订单、入库单、库存期初 / 库存导入、BOM 物料清单、商品档案、客户档案、供应商档案 | `bom:manage`、`outbound:approve`、`payable:approve`、`purchase:approve`、`requisition:approve`、`return:approve`、`sales:approve`、`stocktake:approve`、`transfer:approve` | `finance:manage`、`inbound:manage`、`inventory:adjust`、`ledger:manage`、`outbound:manage`、`payable:manage`、`production:manage`、`purchase:receive`、`return:manage`、`sales:approve`、`stocktake:manage`、`transfer:manage` | 否 |
| 销售经理 sales_manager | sales_manager | 33 | 销售订单、销售报价、销售退货、客户档案 | 销售订单、销售报价、客户档案 | `outbound:approve`、`sales:approve` | `return:manage`、`sales:approve` | 否 |
| 销售 sales | sales | 28 | 销售订单、销售报价、销售退货、客户档案 | 销售订单、销售报价、客户档案 | — | `return:manage` | 否 |
| 采购经理 purchase_manager | purchase_manager | 33 | 采购订单、采购退货、采购申请、采购询价、供应商档案 | 采购订单、供应商档案 | `purchase:approve`、`requisition:approve` | `return:manage` | 否 |
| 采购 purchaser | purchaser | 32 | 采购订单、采购退货、采购申请、采购询价、供应商档案 | 采购订单、供应商档案 | `requisition:approve` | `return:manage` | 否 |
| 仓库管理员 warehouse_manager | warehouse_manager | 38 | 采购退货、入库单、销售出库单、库存调拨、库存盘点、库存调整单、生产订单 | 入库单、库存期初 / 库存导入 | `stocktake:approve` | `inbound:manage`、`inventory:adjust`、`outbound:manage`、`production:manage`、`purchase:receive`、`return:manage`、`stocktake:manage`、`transfer:manage` | 否 |
| 仓库操作员 warehouse | warehouse | 17 | 入库单、销售出库单、库存调拨、库存盘点 | — | — | `inbound:manage`、`outbound:manage`、`stocktake:manage`、`transfer:manage` | 否 |
| 生产经理 production_manager | production_manager | 18 | 生产订单、BOM 物料清单 | — | `bom:manage` | `production:manage` | 否 |
| 生产人员 production_staff | production_staff | 9 | 生产订单 | — | — | `production:manage` | 否 |
| 质量经理 quality_manager | quality_manager | 15 | — | — | — | — | 是（隐藏顶栏新建入口） |
| 质检人员 quality | quality | 13 | — | — | — | — | 是（隐藏顶栏新建入口） |
| 财务经理 finance_manager | finance_manager | 49 | 发票登记、付款登记、手工凭证 | — | `outbound:approve`、`payable:approve`、`purchase:approve`、`requisition:approve`、`return:approve`、`sales:approve`、`stocktake:approve`、`transfer:approve` | `finance:manage`、`ledger:manage`、`payable:manage`、`sales:approve` | 否 |
| 财务 finance | finance | 49 | 发票登记、付款登记、手工凭证 | — | `outbound:approve`、`payable:approve`、`purchase:approve`、`requisition:approve`、`return:approve`、`sales:approve`、`stocktake:approve`、`transfer:approve` | `finance:manage`、`ledger:manage`、`payable:manage`、`sales:approve` | 否 |
| 普通员工 staff | staff | 6 | — | — | — | — | 是（隐藏顶栏新建入口） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | quality + warehouse | 24 | 入库单、销售出库单、库存调拨、库存盘点 | — | — | `inbound:manage`、`outbound:manage`、`stocktake:manage`、`transfer:manage` | 否 |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | staff | 9 | 销售订单 | 销售订单 | — | — | 否 |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | sales | 27 | 销售报价、销售退货、客户档案 | 销售报价、客户档案 | — | `return:manage` | 否 |

## 4. 业务类型 × 账号明细（页面访问 / 手动创建 / 智能导入 / 审批 / 过账）

| 账号场景 | 业务类型 | 页面访问 | 手动创建 | 智能导入 | 审批 | 过账/确认 | 说明 |
|---|---|---|---|---|---|---|---|
| 管理员 admin | 销售订单 | ✅ | ✅ | ✅ | ✅ `sales:approve` | ✅ `sales:approve` | — |
| 管理员 admin | 销售报价 | ✅ | ✅ | ✅ | — | — | — |
| 管理员 admin | 销售退货 | ✅ | ✅ | 暂不支持 | ✅ `return:approve` | ✅ `return:manage` | 导入：退货必须关联原订单行并冲减应收/应付，需在退货管理页确认后录入 |
| 管理员 admin | 采购订单 | ✅ | ✅ | ✅ | ✅ `purchase:approve` | ✅ `purchase:receive` | — |
| 管理员 admin | 采购退货 | ✅ | ✅ | 暂不支持 | ✅ `return:approve` | ✅ `return:manage` | 导入：退货必须关联原订单行并冲减应收/应付，需在退货管理页确认后录入 |
| 管理员 admin | 采购申请 | ✅ | ✅ | 无通道 | ✅ `requisition:approve` | — | 导入：该业务暂无智能文档导入通道 |
| 管理员 admin | 采购询价 | ✅ | ✅ | 无通道 | — | — | 导入：该业务暂无智能文档导入通道 |
| 管理员 admin | 入库单 | ✅ | ✅ | ✅ | — | ✅ `inbound:manage` | — |
| 管理员 admin | 销售出库单 | ✅ | ✅ | 暂不支持 | ✅ `outbound:approve` | ✅ `outbound:manage` | 导入：出库单必须关联销售订单并校验库存，首期请使用销售出库页面建单 |
| 管理员 admin | 库存调拨 | ✅ | ✅ | 无通道 | ✅ `transfer:approve` | ✅ `transfer:manage` | 导入：该业务暂无智能文档导入通道 |
| 管理员 admin | 库存盘点 | ✅ | ✅ | 无通道 | ✅ `stocktake:approve` | ✅ `stocktake:manage` | 导入：该业务暂无智能文档导入通道 |
| 管理员 admin | 库存调整单 | ✅ | ✅ | 无通道 | — | ✅ `inventory:adjust` | 导入：该业务暂无智能文档导入通道 |
| 管理员 admin | 库存期初 / 库存导入 | ✅ | 未接入 | ✅ | — | — | 手动：现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 管理员 admin | 生产订单 | ✅ | ✅ | 无通道 | — | ✅ `production:manage` | 导入：该业务暂无智能文档导入通道 |
| 管理员 admin | BOM 物料清单 | ✅ | ✅ | ✅ | ✅ `bom:manage` | — | — |
| 管理员 admin | 商品档案 | ✅ | ✅ | ✅ | — | — | — |
| 管理员 admin | 客户档案 | ✅ | ✅ | ✅ | — | — | — |
| 管理员 admin | 供应商档案 | ✅ | ✅ | ✅ | — | — | — |
| 管理员 admin | 发票登记 | ✅ | ✅ | 无通道 | — | — | 导入：该业务暂无智能文档导入通道 |
| 管理员 admin | 收款登记 | ✅ | 未接入 | 无通道 | ✅ `payable:approve` | ✅ `finance:manage` | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 管理员 admin | 付款登记 | ✅ | ✅ | 无通道 | ✅ `payable:approve` | ✅ `payable:manage` | 导入：该业务暂无智能文档导入通道 |
| 管理员 admin | 手工凭证 | ✅ | ✅ | 无通道 | — | ✅ `ledger:manage` | 导入：该业务暂无智能文档导入通道 |
| 企业负责人 owner | 销售订单 | ✅ | ✅ | ✅ | ✅ `sales:approve` | ✅ `sales:approve` | — |
| 企业负责人 owner | 销售报价 | ✅ | ✅ | ✅ | — | — | — |
| 企业负责人 owner | 销售退货 | ✅ | ✅ | 暂不支持 | ✅ `return:approve` | ✅ `return:manage` | 导入：退货必须关联原订单行并冲减应收/应付，需在退货管理页确认后录入 |
| 企业负责人 owner | 采购订单 | ✅ | ✅ | ✅ | ✅ `purchase:approve` | ✅ `purchase:receive` | — |
| 企业负责人 owner | 采购退货 | ✅ | ✅ | 暂不支持 | ✅ `return:approve` | ✅ `return:manage` | 导入：退货必须关联原订单行并冲减应收/应付，需在退货管理页确认后录入 |
| 企业负责人 owner | 采购申请 | ✅ | ✅ | 无通道 | ✅ `requisition:approve` | — | 导入：该业务暂无智能文档导入通道 |
| 企业负责人 owner | 采购询价 | ✅ | ✅ | 无通道 | — | — | 导入：该业务暂无智能文档导入通道 |
| 企业负责人 owner | 入库单 | ✅ | ✅ | ✅ | — | ✅ `inbound:manage` | — |
| 企业负责人 owner | 销售出库单 | ✅ | ✅ | 暂不支持 | ✅ `outbound:approve` | ✅ `outbound:manage` | 导入：出库单必须关联销售订单并校验库存，首期请使用销售出库页面建单 |
| 企业负责人 owner | 库存调拨 | ✅ | ✅ | 无通道 | ✅ `transfer:approve` | ✅ `transfer:manage` | 导入：该业务暂无智能文档导入通道 |
| 企业负责人 owner | 库存盘点 | ✅ | ✅ | 无通道 | ✅ `stocktake:approve` | ✅ `stocktake:manage` | 导入：该业务暂无智能文档导入通道 |
| 企业负责人 owner | 库存调整单 | ✅ | ✅ | 无通道 | — | ✅ `inventory:adjust` | 导入：该业务暂无智能文档导入通道 |
| 企业负责人 owner | 库存期初 / 库存导入 | ✅ | 未接入 | ✅ | — | — | 手动：现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 企业负责人 owner | 生产订单 | ✅ | ✅ | 无通道 | — | ✅ `production:manage` | 导入：该业务暂无智能文档导入通道 |
| 企业负责人 owner | BOM 物料清单 | ✅ | ✅ | ✅ | ✅ `bom:manage` | — | — |
| 企业负责人 owner | 商品档案 | ✅ | ✅ | ✅ | — | — | — |
| 企业负责人 owner | 客户档案 | ✅ | ✅ | ✅ | — | — | — |
| 企业负责人 owner | 供应商档案 | ✅ | ✅ | ✅ | — | — | — |
| 企业负责人 owner | 发票登记 | ✅ | ✅ | 无通道 | — | — | 导入：该业务暂无智能文档导入通道 |
| 企业负责人 owner | 收款登记 | ✅ | 未接入 | 无通道 | ✅ `payable:approve` | ✅ `finance:manage` | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 企业负责人 owner | 付款登记 | ✅ | ✅ | 无通道 | ✅ `payable:approve` | ✅ `payable:manage` | 导入：该业务暂无智能文档导入通道 |
| 企业负责人 owner | 手工凭证 | ✅ | ✅ | 无通道 | — | ✅ `ledger:manage` | 导入：该业务暂无智能文档导入通道 |
| 销售经理 sales_manager | 销售订单 | ✅ | ✅ | ✅ | ✅ `sales:approve` | ✅ `sales:approve` | — |
| 销售经理 sales_manager | 销售报价 | ✅ | ✅ | ✅ | — | — | — |
| 销售经理 sales_manager | 销售退货 | ✅ | ✅ | 暂不支持 | — | ✅ `return:manage` | 导入：退货必须关联原订单行并冲减应收/应付，需在退货管理页确认后录入 |
| 销售经理 sales_manager | 采购订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 销售经理 sales_manager | 采购退货 | — | — | 暂不支持 | — | ✅ `return:manage` | 当前账号无目标业务页面访问权限（purchase:view） |
| 销售经理 sales_manager | 采购申请 | — | — | 无通道 | — | — | 当前账号无「提交采购申请」操作权限（requisition:manage）；当前账号无目标业务页面访问权限（requisition:view） |
| 销售经理 sales_manager | 采购询价 | — | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 销售经理 sales_manager | 入库单 | — | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage）；当前账号无目标业务页面访问权限（inbound:view） |
| 销售经理 sales_manager | 销售出库单 | ✅ | — | 暂不支持 | ✅ `outbound:approve` | — | 当前账号无「出库作业」操作权限（outbound:manage） |
| 销售经理 sales_manager | 库存调拨 | ✅ | — | 无通道 | — | — | 当前账号无「调拨作业」操作权限（transfer:manage） |
| 销售经理 sales_manager | 库存盘点 | — | — | 无通道 | — | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 销售经理 sales_manager | 库存调整单 | ✅ | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust） |
| 销售经理 sales_manager | 库存期初 / 库存导入 | ✅ | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 销售经理 sales_manager | 生产订单 | ✅ | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage） |
| 销售经理 sales_manager | BOM 物料清单 | ✅ | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage） |
| 销售经理 sales_manager | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 销售经理 sales_manager | 客户档案 | ✅ | ✅ | ✅ | — | — | — |
| 销售经理 sales_manager | 供应商档案 | — | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage）；当前账号无目标业务页面访问权限（supplier:view） |
| 销售经理 sales_manager | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 销售经理 sales_manager | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 销售经理 sales_manager | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 销售经理 sales_manager | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 销售 sales | 销售订单 | ✅ | ✅ | ✅ | — | — | — |
| 销售 sales | 销售报价 | ✅ | ✅ | ✅ | — | — | — |
| 销售 sales | 销售退货 | ✅ | ✅ | 暂不支持 | — | ✅ `return:manage` | 导入：退货必须关联原订单行并冲减应收/应付，需在退货管理页确认后录入 |
| 销售 sales | 采购订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 销售 sales | 采购退货 | — | — | 暂不支持 | — | ✅ `return:manage` | 当前账号无目标业务页面访问权限（purchase:view） |
| 销售 sales | 采购申请 | — | — | 无通道 | — | — | 当前账号无「提交采购申请」操作权限（requisition:manage）；当前账号无目标业务页面访问权限（requisition:view） |
| 销售 sales | 采购询价 | — | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 销售 sales | 入库单 | — | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage）；当前账号无目标业务页面访问权限（inbound:view） |
| 销售 sales | 销售出库单 | ✅ | — | 暂不支持 | — | — | 当前账号无「出库作业」操作权限（outbound:manage） |
| 销售 sales | 库存调拨 | ✅ | — | 无通道 | — | — | 当前账号无「调拨作业」操作权限（transfer:manage） |
| 销售 sales | 库存盘点 | — | — | 无通道 | — | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 销售 sales | 库存调整单 | — | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust）；当前账号无目标业务页面访问权限（inventory:view） |
| 销售 sales | 库存期初 / 库存导入 | — | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 销售 sales | 生产订单 | ✅ | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage） |
| 销售 sales | BOM 物料清单 | ✅ | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage） |
| 销售 sales | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 销售 sales | 客户档案 | ✅ | ✅ | ✅ | — | — | — |
| 销售 sales | 供应商档案 | — | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage）；当前账号无目标业务页面访问权限（supplier:view） |
| 销售 sales | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 销售 sales | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 销售 sales | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 销售 sales | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 采购经理 purchase_manager | 销售订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改销售订单」操作权限（sales:manage）；当前账号无目标业务页面访问权限（sales:view） |
| 采购经理 purchase_manager | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 采购经理 purchase_manager | 销售退货 | — | — | 暂不支持 | — | ✅ `return:manage` | 当前账号无目标业务页面访问权限（sales:view） |
| 采购经理 purchase_manager | 采购订单 | ✅ | ✅ | ✅ | ✅ `purchase:approve` | — | — |
| 采购经理 purchase_manager | 采购退货 | ✅ | ✅ | 暂不支持 | — | ✅ `return:manage` | 导入：退货必须关联原订单行并冲减应收/应付，需在退货管理页确认后录入 |
| 采购经理 purchase_manager | 采购申请 | ✅ | ✅ | 无通道 | ✅ `requisition:approve` | — | 导入：该业务暂无智能文档导入通道 |
| 采购经理 purchase_manager | 采购询价 | ✅ | ✅ | 无通道 | — | — | 导入：该业务暂无智能文档导入通道 |
| 采购经理 purchase_manager | 入库单 | ✅ | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage） |
| 采购经理 purchase_manager | 销售出库单 | ✅ | — | 暂不支持 | — | — | 当前账号无「出库作业」操作权限（outbound:manage） |
| 采购经理 purchase_manager | 库存调拨 | ✅ | — | 无通道 | — | — | 当前账号无「调拨作业」操作权限（transfer:manage） |
| 采购经理 purchase_manager | 库存盘点 | — | — | 无通道 | — | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 采购经理 purchase_manager | 库存调整单 | — | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust）；当前账号无目标业务页面访问权限（inventory:view） |
| 采购经理 purchase_manager | 库存期初 / 库存导入 | — | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 采购经理 purchase_manager | 生产订单 | ✅ | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage） |
| 采购经理 purchase_manager | BOM 物料清单 | ✅ | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage） |
| 采购经理 purchase_manager | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 采购经理 purchase_manager | 客户档案 | — | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage）；当前账号无目标业务页面访问权限（customer:view） |
| 采购经理 purchase_manager | 供应商档案 | ✅ | ✅ | ✅ | — | — | — |
| 采购经理 purchase_manager | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 采购经理 purchase_manager | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 采购经理 purchase_manager | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 采购经理 purchase_manager | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 采购 purchaser | 销售订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改销售订单」操作权限（sales:manage）；当前账号无目标业务页面访问权限（sales:view） |
| 采购 purchaser | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 采购 purchaser | 销售退货 | — | — | 暂不支持 | — | ✅ `return:manage` | 当前账号无目标业务页面访问权限（sales:view） |
| 采购 purchaser | 采购订单 | ✅ | ✅ | ✅ | — | — | — |
| 采购 purchaser | 采购退货 | ✅ | ✅ | 暂不支持 | — | ✅ `return:manage` | 导入：退货必须关联原订单行并冲减应收/应付，需在退货管理页确认后录入 |
| 采购 purchaser | 采购申请 | ✅ | ✅ | 无通道 | ✅ `requisition:approve` | — | 导入：该业务暂无智能文档导入通道 |
| 采购 purchaser | 采购询价 | ✅ | ✅ | 无通道 | — | — | 导入：该业务暂无智能文档导入通道 |
| 采购 purchaser | 入库单 | ✅ | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage） |
| 采购 purchaser | 销售出库单 | ✅ | — | 暂不支持 | — | — | 当前账号无「出库作业」操作权限（outbound:manage） |
| 采购 purchaser | 库存调拨 | ✅ | — | 无通道 | — | — | 当前账号无「调拨作业」操作权限（transfer:manage） |
| 采购 purchaser | 库存盘点 | — | — | 无通道 | — | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 采购 purchaser | 库存调整单 | — | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust）；当前账号无目标业务页面访问权限（inventory:view） |
| 采购 purchaser | 库存期初 / 库存导入 | — | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 采购 purchaser | 生产订单 | ✅ | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage） |
| 采购 purchaser | BOM 物料清单 | ✅ | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage） |
| 采购 purchaser | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 采购 purchaser | 客户档案 | — | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage）；当前账号无目标业务页面访问权限（customer:view） |
| 采购 purchaser | 供应商档案 | ✅ | ✅ | ✅ | — | — | — |
| 采购 purchaser | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 采购 purchaser | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 采购 purchaser | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 采购 purchaser | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 仓库管理员 warehouse_manager | 销售订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改销售订单」操作权限（sales:manage）；当前账号无目标业务页面访问权限（sales:view） |
| 仓库管理员 warehouse_manager | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 仓库管理员 warehouse_manager | 销售退货 | — | — | 暂不支持 | — | ✅ `return:manage` | 当前账号无目标业务页面访问权限（sales:view） |
| 仓库管理员 warehouse_manager | 采购订单 | ✅ | — | 无权限 | — | ✅ `purchase:receive` | 当前账号无「新建/修改采购订单」操作权限（purchase:manage） |
| 仓库管理员 warehouse_manager | 采购退货 | ✅ | ✅ | 暂不支持 | — | ✅ `return:manage` | 导入：退货必须关联原订单行并冲减应收/应付，需在退货管理页确认后录入 |
| 仓库管理员 warehouse_manager | 采购申请 | — | — | 无通道 | — | — | 当前账号无「提交采购申请」操作权限（requisition:manage）；当前账号无目标业务页面访问权限（requisition:view） |
| 仓库管理员 warehouse_manager | 采购询价 | ✅ | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage） |
| 仓库管理员 warehouse_manager | 入库单 | ✅ | ✅ | ✅ | — | ✅ `inbound:manage` | — |
| 仓库管理员 warehouse_manager | 销售出库单 | ✅ | ✅ | 暂不支持 | — | ✅ `outbound:manage` | 导入：出库单必须关联销售订单并校验库存，首期请使用销售出库页面建单 |
| 仓库管理员 warehouse_manager | 库存调拨 | ✅ | ✅ | 无通道 | — | ✅ `transfer:manage` | 导入：该业务暂无智能文档导入通道 |
| 仓库管理员 warehouse_manager | 库存盘点 | ✅ | ✅ | 无通道 | ✅ `stocktake:approve` | ✅ `stocktake:manage` | 导入：该业务暂无智能文档导入通道 |
| 仓库管理员 warehouse_manager | 库存调整单 | ✅ | ✅ | 无通道 | — | ✅ `inventory:adjust` | 导入：该业务暂无智能文档导入通道 |
| 仓库管理员 warehouse_manager | 库存期初 / 库存导入 | ✅ | 未接入 | ✅ | — | — | 手动：现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 仓库管理员 warehouse_manager | 生产订单 | ✅ | ✅ | 无通道 | — | ✅ `production:manage` | 导入：该业务暂无智能文档导入通道 |
| 仓库管理员 warehouse_manager | BOM 物料清单 | ✅ | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage） |
| 仓库管理员 warehouse_manager | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 仓库管理员 warehouse_manager | 客户档案 | — | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage）；当前账号无目标业务页面访问权限（customer:view） |
| 仓库管理员 warehouse_manager | 供应商档案 | — | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage）；当前账号无目标业务页面访问权限（supplier:view） |
| 仓库管理员 warehouse_manager | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 仓库管理员 warehouse_manager | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 仓库管理员 warehouse_manager | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 仓库管理员 warehouse_manager | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 仓库操作员 warehouse | 销售订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改销售订单」操作权限（sales:manage）；当前账号无目标业务页面访问权限（sales:view） |
| 仓库操作员 warehouse | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 仓库操作员 warehouse | 销售退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view、sales:view） |
| 仓库操作员 warehouse | 采购订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 仓库操作员 warehouse | 采购退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view、purchase:view） |
| 仓库操作员 warehouse | 采购申请 | — | — | 无通道 | — | — | 当前账号无「提交采购申请」操作权限（requisition:manage）；当前账号无目标业务页面访问权限（requisition:view） |
| 仓库操作员 warehouse | 采购询价 | — | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 仓库操作员 warehouse | 入库单 | ✅ | ✅ | 无权限 | — | ✅ `inbound:manage` | 导入：当前账号无智能文档导入权限（document:import） |
| 仓库操作员 warehouse | 销售出库单 | ✅ | ✅ | 暂不支持 | — | ✅ `outbound:manage` | 导入：当前账号无智能文档导入权限（document:import） |
| 仓库操作员 warehouse | 库存调拨 | ✅ | ✅ | 无通道 | — | ✅ `transfer:manage` | 导入：该业务暂无智能文档导入通道 |
| 仓库操作员 warehouse | 库存盘点 | ✅ | ✅ | 无通道 | — | ✅ `stocktake:manage` | 导入：该业务暂无智能文档导入通道 |
| 仓库操作员 warehouse | 库存调整单 | ✅ | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust） |
| 仓库操作员 warehouse | 库存期初 / 库存导入 | ✅ | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 仓库操作员 warehouse | 生产订单 | ✅ | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage） |
| 仓库操作员 warehouse | BOM 物料清单 | ✅ | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage） |
| 仓库操作员 warehouse | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 仓库操作员 warehouse | 客户档案 | — | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage）；当前账号无目标业务页面访问权限（customer:view） |
| 仓库操作员 warehouse | 供应商档案 | — | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage）；当前账号无目标业务页面访问权限（supplier:view） |
| 仓库操作员 warehouse | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 仓库操作员 warehouse | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 仓库操作员 warehouse | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 仓库操作员 warehouse | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 生产经理 production_manager | 销售订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改销售订单」操作权限（sales:manage）；当前账号无目标业务页面访问权限（sales:view） |
| 生产经理 production_manager | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 生产经理 production_manager | 销售退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view、sales:view） |
| 生产经理 production_manager | 采购订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 生产经理 production_manager | 采购退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view、purchase:view） |
| 生产经理 production_manager | 采购申请 | — | — | 无通道 | — | — | 当前账号无「提交采购申请」操作权限（requisition:manage）；当前账号无目标业务页面访问权限（requisition:view） |
| 生产经理 production_manager | 采购询价 | — | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 生产经理 production_manager | 入库单 | — | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage）；当前账号无目标业务页面访问权限（inbound:view） |
| 生产经理 production_manager | 销售出库单 | — | — | 暂不支持 | — | — | 当前账号无「出库作业」操作权限（outbound:manage）；当前账号无目标业务页面访问权限（outbound:view） |
| 生产经理 production_manager | 库存调拨 | — | — | 无通道 | — | — | 当前账号无「调拨作业」操作权限（transfer:manage）；当前账号无目标业务页面访问权限（transfer:view） |
| 生产经理 production_manager | 库存盘点 | — | — | 无通道 | — | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 生产经理 production_manager | 库存调整单 | ✅ | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust） |
| 生产经理 production_manager | 库存期初 / 库存导入 | ✅ | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 生产经理 production_manager | 生产订单 | ✅ | ✅ | 无通道 | — | ✅ `production:manage` | 导入：该业务暂无智能文档导入通道 |
| 生产经理 production_manager | BOM 物料清单 | ✅ | ✅ | 无权限 | ✅ `bom:manage` | — | 导入：当前账号无智能文档导入权限（document:import） |
| 生产经理 production_manager | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 生产经理 production_manager | 客户档案 | — | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage）；当前账号无目标业务页面访问权限（customer:view） |
| 生产经理 production_manager | 供应商档案 | — | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage）；当前账号无目标业务页面访问权限（supplier:view） |
| 生产经理 production_manager | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 生产经理 production_manager | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 生产经理 production_manager | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 生产经理 production_manager | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 生产人员 production_staff | 销售订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改销售订单」操作权限（sales:manage）；当前账号无目标业务页面访问权限（sales:view） |
| 生产人员 production_staff | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 生产人员 production_staff | 销售退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view、sales:view） |
| 生产人员 production_staff | 采购订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 生产人员 production_staff | 采购退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view、purchase:view） |
| 生产人员 production_staff | 采购申请 | — | — | 无通道 | — | — | 当前账号无「提交采购申请」操作权限（requisition:manage）；当前账号无目标业务页面访问权限（requisition:view） |
| 生产人员 production_staff | 采购询价 | — | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 生产人员 production_staff | 入库单 | — | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage）；当前账号无目标业务页面访问权限（inbound:view） |
| 生产人员 production_staff | 销售出库单 | — | — | 暂不支持 | — | — | 当前账号无「出库作业」操作权限（outbound:manage）；当前账号无目标业务页面访问权限（outbound:view） |
| 生产人员 production_staff | 库存调拨 | — | — | 无通道 | — | — | 当前账号无「调拨作业」操作权限（transfer:manage）；当前账号无目标业务页面访问权限（transfer:view） |
| 生产人员 production_staff | 库存盘点 | — | — | 无通道 | — | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 生产人员 production_staff | 库存调整单 | ✅ | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust） |
| 生产人员 production_staff | 库存期初 / 库存导入 | ✅ | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 生产人员 production_staff | 生产订单 | ✅ | ✅ | 无通道 | — | ✅ `production:manage` | 导入：该业务暂无智能文档导入通道 |
| 生产人员 production_staff | BOM 物料清单 | ✅ | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage） |
| 生产人员 production_staff | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 生产人员 production_staff | 客户档案 | — | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage）；当前账号无目标业务页面访问权限（customer:view） |
| 生产人员 production_staff | 供应商档案 | — | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage）；当前账号无目标业务页面访问权限（supplier:view） |
| 生产人员 production_staff | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 生产人员 production_staff | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 生产人员 production_staff | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 生产人员 production_staff | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 质量经理 quality_manager | 销售订单 | ✅ | — | 无权限 | — | — | 当前账号无「新建/修改销售订单」操作权限（sales:manage） |
| 质量经理 quality_manager | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 质量经理 quality_manager | 销售退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view） |
| 质量经理 quality_manager | 采购订单 | ✅ | — | 无权限 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage） |
| 质量经理 quality_manager | 采购退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view） |
| 质量经理 quality_manager | 采购申请 | — | — | 无通道 | — | — | 当前账号无「提交采购申请」操作权限（requisition:manage）；当前账号无目标业务页面访问权限（requisition:view） |
| 质量经理 quality_manager | 采购询价 | ✅ | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage） |
| 质量经理 quality_manager | 入库单 | — | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage）；当前账号无目标业务页面访问权限（inbound:view） |
| 质量经理 quality_manager | 销售出库单 | — | — | 暂不支持 | — | — | 当前账号无「出库作业」操作权限（outbound:manage）；当前账号无目标业务页面访问权限（outbound:view） |
| 质量经理 quality_manager | 库存调拨 | — | — | 无通道 | — | — | 当前账号无「调拨作业」操作权限（transfer:manage）；当前账号无目标业务页面访问权限（transfer:view） |
| 质量经理 quality_manager | 库存盘点 | — | — | 无通道 | — | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 质量经理 quality_manager | 库存调整单 | ✅ | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust） |
| 质量经理 quality_manager | 库存期初 / 库存导入 | ✅ | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 质量经理 quality_manager | 生产订单 | ✅ | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage） |
| 质量经理 quality_manager | BOM 物料清单 | — | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage）；当前账号无目标业务页面访问权限（bom:view） |
| 质量经理 quality_manager | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 质量经理 quality_manager | 客户档案 | — | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage）；当前账号无目标业务页面访问权限（customer:view） |
| 质量经理 quality_manager | 供应商档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage） |
| 质量经理 quality_manager | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 质量经理 quality_manager | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 质量经理 quality_manager | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 质量经理 quality_manager | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 质检人员 quality | 销售订单 | ✅ | — | 无权限 | — | — | 当前账号无「新建/修改销售订单」操作权限（sales:manage） |
| 质检人员 quality | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 质检人员 quality | 销售退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view） |
| 质检人员 quality | 采购订单 | ✅ | — | 无权限 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage） |
| 质检人员 quality | 采购退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view） |
| 质检人员 quality | 采购申请 | — | — | 无通道 | — | — | 当前账号无「提交采购申请」操作权限（requisition:manage）；当前账号无目标业务页面访问权限（requisition:view） |
| 质检人员 quality | 采购询价 | ✅ | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage） |
| 质检人员 quality | 入库单 | — | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage）；当前账号无目标业务页面访问权限（inbound:view） |
| 质检人员 quality | 销售出库单 | — | — | 暂不支持 | — | — | 当前账号无「出库作业」操作权限（outbound:manage）；当前账号无目标业务页面访问权限（outbound:view） |
| 质检人员 quality | 库存调拨 | — | — | 无通道 | — | — | 当前账号无「调拨作业」操作权限（transfer:manage）；当前账号无目标业务页面访问权限（transfer:view） |
| 质检人员 quality | 库存盘点 | — | — | 无通道 | — | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 质检人员 quality | 库存调整单 | ✅ | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust） |
| 质检人员 quality | 库存期初 / 库存导入 | ✅ | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 质检人员 quality | 生产订单 | ✅ | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage） |
| 质检人员 quality | BOM 物料清单 | — | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage）；当前账号无目标业务页面访问权限（bom:view） |
| 质检人员 quality | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 质检人员 quality | 客户档案 | — | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage）；当前账号无目标业务页面访问权限（customer:view） |
| 质检人员 quality | 供应商档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage） |
| 质检人员 quality | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 质检人员 quality | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 质检人员 quality | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 质检人员 quality | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 财务经理 finance_manager | 销售订单 | ✅ | — | 无权限 | ✅ `sales:approve` | ✅ `sales:approve` | 当前账号无「新建/修改销售订单」操作权限（sales:manage） |
| 财务经理 finance_manager | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 财务经理 finance_manager | 销售退货 | ✅ | — | 暂不支持 | ✅ `return:approve` | — | 当前账号无「处理退货」操作权限（return:manage） |
| 财务经理 finance_manager | 采购订单 | ✅ | — | 无权限 | ✅ `purchase:approve` | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage） |
| 财务经理 finance_manager | 采购退货 | ✅ | — | 暂不支持 | ✅ `return:approve` | — | 当前账号无「处理退货」操作权限（return:manage） |
| 财务经理 finance_manager | 采购申请 | ✅ | — | 无通道 | ✅ `requisition:approve` | — | 当前账号无「提交采购申请」操作权限（requisition:manage） |
| 财务经理 finance_manager | 采购询价 | ✅ | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage） |
| 财务经理 finance_manager | 入库单 | ✅ | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage） |
| 财务经理 finance_manager | 销售出库单 | ✅ | — | 暂不支持 | ✅ `outbound:approve` | — | 当前账号无「出库作业」操作权限（outbound:manage） |
| 财务经理 finance_manager | 库存调拨 | ✅ | — | 无通道 | ✅ `transfer:approve` | — | 当前账号无「调拨作业」操作权限（transfer:manage） |
| 财务经理 finance_manager | 库存盘点 | — | — | 无通道 | ✅ `stocktake:approve` | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 财务经理 finance_manager | 库存调整单 | — | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust）；当前账号无目标业务页面访问权限（inventory:view） |
| 财务经理 finance_manager | 库存期初 / 库存导入 | — | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 财务经理 finance_manager | 生产订单 | ✅ | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage） |
| 财务经理 finance_manager | BOM 物料清单 | ✅ | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage） |
| 财务经理 finance_manager | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 财务经理 finance_manager | 客户档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage） |
| 财务经理 finance_manager | 供应商档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage） |
| 财务经理 finance_manager | 发票登记 | ✅ | ✅ | 无通道 | — | — | 导入：该业务暂无智能文档导入通道 |
| 财务经理 finance_manager | 收款登记 | ✅ | 未接入 | 无通道 | ✅ `payable:approve` | ✅ `finance:manage` | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 财务经理 finance_manager | 付款登记 | ✅ | ✅ | 无通道 | ✅ `payable:approve` | ✅ `payable:manage` | 导入：该业务暂无智能文档导入通道 |
| 财务经理 finance_manager | 手工凭证 | ✅ | ✅ | 无通道 | — | ✅ `ledger:manage` | 导入：该业务暂无智能文档导入通道 |
| 财务 finance | 销售订单 | ✅ | — | 无权限 | ✅ `sales:approve` | ✅ `sales:approve` | 当前账号无「新建/修改销售订单」操作权限（sales:manage） |
| 财务 finance | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 财务 finance | 销售退货 | ✅ | — | 暂不支持 | ✅ `return:approve` | — | 当前账号无「处理退货」操作权限（return:manage） |
| 财务 finance | 采购订单 | ✅ | — | 无权限 | ✅ `purchase:approve` | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage） |
| 财务 finance | 采购退货 | ✅ | — | 暂不支持 | ✅ `return:approve` | — | 当前账号无「处理退货」操作权限（return:manage） |
| 财务 finance | 采购申请 | ✅ | — | 无通道 | ✅ `requisition:approve` | — | 当前账号无「提交采购申请」操作权限（requisition:manage） |
| 财务 finance | 采购询价 | ✅ | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage） |
| 财务 finance | 入库单 | ✅ | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage） |
| 财务 finance | 销售出库单 | ✅ | — | 暂不支持 | ✅ `outbound:approve` | — | 当前账号无「出库作业」操作权限（outbound:manage） |
| 财务 finance | 库存调拨 | ✅ | — | 无通道 | ✅ `transfer:approve` | — | 当前账号无「调拨作业」操作权限（transfer:manage） |
| 财务 finance | 库存盘点 | — | — | 无通道 | ✅ `stocktake:approve` | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 财务 finance | 库存调整单 | — | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust）；当前账号无目标业务页面访问权限（inventory:view） |
| 财务 finance | 库存期初 / 库存导入 | — | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 财务 finance | 生产订单 | ✅ | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage） |
| 财务 finance | BOM 物料清单 | ✅ | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage） |
| 财务 finance | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 财务 finance | 客户档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage） |
| 财务 finance | 供应商档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage） |
| 财务 finance | 发票登记 | ✅ | ✅ | 无通道 | — | — | 导入：该业务暂无智能文档导入通道 |
| 财务 finance | 收款登记 | ✅ | 未接入 | 无通道 | ✅ `payable:approve` | ✅ `finance:manage` | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 财务 finance | 付款登记 | ✅ | ✅ | 无通道 | ✅ `payable:approve` | ✅ `payable:manage` | 导入：该业务暂无智能文档导入通道 |
| 财务 finance | 手工凭证 | ✅ | ✅ | 无通道 | — | ✅ `ledger:manage` | 导入：该业务暂无智能文档导入通道 |
| 普通员工 staff | 销售订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改销售订单」操作权限（sales:manage）；当前账号无目标业务页面访问权限（sales:view） |
| 普通员工 staff | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 普通员工 staff | 销售退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view、sales:view） |
| 普通员工 staff | 采购订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 普通员工 staff | 采购退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view、purchase:view） |
| 普通员工 staff | 采购申请 | — | — | 无通道 | — | — | 当前账号无「提交采购申请」操作权限（requisition:manage）；当前账号无目标业务页面访问权限（requisition:view） |
| 普通员工 staff | 采购询价 | — | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 普通员工 staff | 入库单 | — | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage）；当前账号无目标业务页面访问权限（inbound:view） |
| 普通员工 staff | 销售出库单 | — | — | 暂不支持 | — | — | 当前账号无「出库作业」操作权限（outbound:manage）；当前账号无目标业务页面访问权限（outbound:view） |
| 普通员工 staff | 库存调拨 | — | — | 无通道 | — | — | 当前账号无「调拨作业」操作权限（transfer:manage）；当前账号无目标业务页面访问权限（transfer:view） |
| 普通员工 staff | 库存盘点 | — | — | 无通道 | — | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 普通员工 staff | 库存调整单 | ✅ | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust） |
| 普通员工 staff | 库存期初 / 库存导入 | ✅ | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 普通员工 staff | 生产订单 | — | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage）；当前账号无目标业务页面访问权限（production:view） |
| 普通员工 staff | BOM 物料清单 | — | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage）；当前账号无目标业务页面访问权限（bom:view） |
| 普通员工 staff | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 普通员工 staff | 客户档案 | — | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage）；当前账号无目标业务页面访问权限（customer:view） |
| 普通员工 staff | 供应商档案 | — | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage）；当前账号无目标业务页面访问权限（supplier:view） |
| 普通员工 staff | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 普通员工 staff | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 普通员工 staff | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 普通员工 staff | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 销售订单 | ✅ | — | 无权限 | — | — | 当前账号无「新建/修改销售订单」操作权限（sales:manage） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 销售退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 采购订单 | ✅ | — | 无权限 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 采购退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 采购申请 | — | — | 无通道 | — | — | 当前账号无「提交采购申请」操作权限（requisition:manage）；当前账号无目标业务页面访问权限（requisition:view） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 采购询价 | ✅ | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 入库单 | ✅ | ✅ | 无权限 | — | ✅ `inbound:manage` | 导入：当前账号无智能文档导入权限（document:import） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 销售出库单 | ✅ | ✅ | 暂不支持 | — | ✅ `outbound:manage` | 导入：当前账号无智能文档导入权限（document:import） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 库存调拨 | ✅ | ✅ | 无通道 | — | ✅ `transfer:manage` | 导入：该业务暂无智能文档导入通道 |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 库存盘点 | ✅ | ✅ | 无通道 | — | ✅ `stocktake:manage` | 导入：该业务暂无智能文档导入通道 |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 库存调整单 | ✅ | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 库存期初 / 库存导入 | ✅ | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 生产订单 | ✅ | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | BOM 物料清单 | ✅ | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 客户档案 | — | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage）；当前账号无目标业务页面访问权限（customer:view） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 供应商档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 多角色：质检人员 quality + 仓库操作员 warehouse | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 销售订单 | ✅ | ✅ | ✅ | — | — | — |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 销售报价 | — | — | 无权限 | — | — | 当前账号无「维护报价」操作权限（quote:manage）；当前账号无目标业务页面访问权限（quote:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 销售退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 采购订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 采购退货 | — | — | 暂不支持 | — | — | 当前账号无「处理退货」操作权限（return:manage）；当前账号无目标业务页面访问权限（return:view、purchase:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 采购申请 | — | — | 无通道 | — | — | 当前账号无「提交采购申请」操作权限（requisition:manage）；当前账号无目标业务页面访问权限（requisition:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 采购询价 | — | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 入库单 | — | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage）；当前账号无目标业务页面访问权限（inbound:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 销售出库单 | — | — | 暂不支持 | — | — | 当前账号无「出库作业」操作权限（outbound:manage）；当前账号无目标业务页面访问权限（outbound:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 库存调拨 | — | — | 无通道 | — | — | 当前账号无「调拨作业」操作权限（transfer:manage）；当前账号无目标业务页面访问权限（transfer:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 库存盘点 | — | — | 无通道 | — | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 库存调整单 | ✅ | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 库存期初 / 库存导入 | ✅ | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 生产订单 | — | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage）；当前账号无目标业务页面访问权限（production:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | BOM 物料清单 | — | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage）；当前账号无目标业务页面访问权限（bom:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 客户档案 | — | — | 无权限 | — | — | 当前账号无「维护客户」操作权限（customer:manage）；当前账号无目标业务页面访问权限（customer:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 供应商档案 | — | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage）；当前账号无目标业务页面访问权限（supplier:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 用户级 grant：普通员工 + allow sales:view / sales:manage / document:import | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 销售订单 | ✅ | — | 无权限 | — | — | 当前账号无「新建/修改销售订单」操作权限（sales:manage） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 销售报价 | ✅ | ✅ | ✅ | — | — | — |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 销售退货 | ✅ | ✅ | 暂不支持 | — | ✅ `return:manage` | 导入：退货必须关联原订单行并冲减应收/应付，需在退货管理页确认后录入 |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 采购订单 | — | — | 无权限 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 采购退货 | — | — | 暂不支持 | — | ✅ `return:manage` | 当前账号无目标业务页面访问权限（purchase:view） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 采购申请 | — | — | 无通道 | — | — | 当前账号无「提交采购申请」操作权限（requisition:manage）；当前账号无目标业务页面访问权限（requisition:view） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 采购询价 | — | — | 无通道 | — | — | 当前账号无「新建/修改采购订单」操作权限（purchase:manage）；当前账号无目标业务页面访问权限（purchase:view） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 入库单 | — | — | 无权限 | — | — | 当前账号无「入库作业」操作权限（inbound:manage）；当前账号无目标业务页面访问权限（inbound:view） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 销售出库单 | ✅ | — | 暂不支持 | — | — | 当前账号无「出库作业」操作权限（outbound:manage） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 库存调拨 | ✅ | — | 无通道 | — | — | 当前账号无「调拨作业」操作权限（transfer:manage） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 库存盘点 | — | — | 无通道 | — | — | 当前账号无「盘点作业」操作权限（stocktake:manage）；当前账号无目标业务页面访问权限（stocktake:view） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 库存调整单 | — | — | 无通道 | — | — | 当前账号无「库存调整/冻结」操作权限（inventory:adjust）；当前账号无目标业务页面访问权限（inventory:view） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 库存期初 / 库存导入 | — | 未接入 | 无权限 | — | — | 现有业务页面尚未监听 ?new=1 快捷新建，请在对应业务页面点击新建；该动作的手动入口接入点见报告 |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 生产订单 | ✅ | — | 无通道 | — | — | 当前账号无「生产执行（领料/报工/完工）」操作权限（production:manage） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | BOM 物料清单 | ✅ | — | 无权限 | — | — | 当前账号无「维护/审核 BOM」操作权限（bom:manage） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 商品档案 | ✅ | — | 无权限 | — | — | 当前账号无「维护商品」操作权限（product:manage） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 客户档案 | ✅ | ✅ | ✅ | — | — | — |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 供应商档案 | — | — | 无权限 | — | — | 当前账号无「维护供应商」操作权限（supplier:manage）；当前账号无目标业务页面访问权限（supplier:view） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 发票登记 | — | — | 无通道 | — | — | 当前账号无「维护发票」操作权限（invoice:manage）；当前账号无目标业务页面访问权限（invoice:view） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 收款登记 | — | 未接入 | 无通道 | — | — | 登记收款需从应收列表的客户行进入（现有弹窗没有独立客户选择器），尚未接入 ?new=1；请到财务中心「应收与对账」按客户登记 |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 付款登记 | — | — | 无通道 | — | — | 当前账号无「付款处理」操作权限（payable:manage）；当前账号无目标业务页面访问权限（payable:view） |
| 用户级 deny：销售 + deny sales:manage / inbound:manage | 手工凭证 | — | — | 无通道 | — | — | 当前账号无「总账处理」操作权限（ledger:manage）；当前账号无目标业务页面访问权限（ledger:view） |

## 5. 审计备注

- 当前 `manualSupported=False` 的动作（报价、退货、询价、出库、调拨、盘点、调整、生产订单、BOM、供应商、发票、收付款、凭证）是现有业务页面尚未监听 `?new=1`；其上表「手动创建」一律 `未接入`，创建中心不会显示一个点击后只落到列表页的假「新建」入口。导入通道（报价/BOM/供应商/库存）仍可单独使用。
- 被用户级 deny 的权限即使角色模板授予也不会出现在创建中心；过期 allow 不生效。
