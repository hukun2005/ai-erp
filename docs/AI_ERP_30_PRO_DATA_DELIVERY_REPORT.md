# AI-ERP 3.0 专业级数据展示与业务工作台：交付报告

- 交付分支：`feat/30-pro-data`（从 `origin/main` `efe3a92` 新建）
- 交付 PR：[#41](https://github.com/hukun2005/ai-erp/pull/41)（OPEN，不自动合并）
- 关联文档：[AI_ERP_30_PRO_DATA_GAP_REPORT.md](./AI_ERP_30_PRO_DATA_GAP_REPORT.md)（PR-A 审计与差距报告，含六页评分与 24 字段来源矩阵）
- 未合并依赖：#36 单据关联、#37 一致性/审计、#38 QMS、#39 字段权限、#40 前端工作台文档仍为 OPEN；本分支未 import 任何未合并模块，未改动上述分支。

## 一、交付内容与 PR 划分

| 编号 | 内容 | 落地位置 |
| --- | --- | --- |
| PR-A | 六类页面现状审计、逐页评分、字段来源矩阵、缺口 A–I | `docs/AI_ERP_30_PRO_DATA_GAP_REPORT.md` |
| PR-B | 专业数据后端：库存行级明细、采购结算、流程总览、BOM 主从、基础资料 360、商品/BOM 子件字段补齐、字段目录登记 | `backend/app/services/pro_data.py`、`backend/app/routers/pro_data.py`、`backend/app/models.py`、`backend/app/schemas.py`、`backend/app/database.py`、`backend/app/routers/bom.py`、`backend/app/services/field_registry/catalog.py`、`backend/tests/test_pro_data.py` |
| PR-C | 统一专业表格 `ProTable` 与五个页面（页面 1/2/3+4/5/6） | `frontend/src/components/ProTable.vue`、`frontend/src/views/Pro*.vue`、`frontend/src/views/MasterDataCenter.vue`、`frontend/src/api/index.js`、`frontend/src/router/routes.js` |
| PR-D | 本交付报告 | `docs/AI_ERP_30_PRO_DATA_DELIVERY_REPORT.md` |

> 说明：四个阶段在同一分支上按顺序提交，PR #41 汇总展示；未创建多分支堆叠，避免与 #36–#40 的分支互相依赖。

## 二、六类页面改造前后对照

评分 1–5（5 = 达到参考截图水平），改造前评分来自 PR-A 审计。

| 页面 | 改造前 | 改造后 | 关键变化 |
| --- | --- | --- | --- |
| 1 业务流程总览 | 字段 4 / 联动 4 / 汇总 3 | 字段 5 / 联动 5 / 汇总 5 | 原只有节点计数；现在 8 节点均有 待处理/待审核/执行中/已完成/异常 五类真实计数、最近 5 条业务记录、异常口径文本，点击节点按真实筛选条件跳转单据列表（不再是一张静态流程图片） |
| 2 专业库存明细 | 字段 2 / 结构 2 / 汇总 2 | 字段 4.5 / 结构 5 / 汇总 5 | 由「商品级列表」升级为「商品 × 仓库 × 库位 × 批次」行级明细；可用 = 实际 − 预留 − 冻结 由后端计算；待入库/在途独立成列并标注商品级口径；物料/数量/批次可直接下钻 |
| 3 BOM 主从表 | 结构 2 / 字段 3 | 结构 5 / 字段 4.5 | 主表选中即联动子件表；子件含单位用量、损耗率、实际需求、单价金额、默认仓库/库位、库存、工序；支持多级展开、版本对比、影响分析 |
| 4 BOM 编辑工作台 | 结构 2 / 操作 4 | 结构 5 / 操作 5 | 顶部成品信息、中部子件明细（增删/上下移/改用量/改损耗/默认仓库库位/工序）、右侧成本汇总与引用工单；保存草稿/提交审核/审核通过/版本发布全部走既有 BOM 接口；历史工单引用保留 BOM 快照 |
| 5 采购入库及结算明细 | 字段 3 / 结构 2 / 汇总 2 | 字段 5 / 结构 4.5 / 汇总 5 | 入库行 + 订单级 采购量/累计入库/剩余未交/发票/应付/已付/未付/结算状态；已付款来自 posted 付款单核销；点击金额打开发票与付款核销追溯抽屉 |
| 6 企业基础资料中心 | 结构 1 / 联动 2 | 结构 5 / 联动 5 | 左侧真实分类树（物料/产品/客户/供应商/仓库/库位/单位；设备分类明确标注不支持），右侧主数据服务端分页；商品 360 含采购/销售/库存/生产属性、BOM 关系、供应商关系、客户料号、库存分布、历史流水、成本与批号策略 |

## 三、统一专业表格能力（`ProTable.vue`）

| 要求 | 实现 |
| --- | --- |
| 紧凑 / 标准 / 宽松 | 三档密度，选择结果本地记忆 |
| 列宽 / 列序 / 显隐 | 列设置抽屉：宽度输入、上移下移、显示勾选 |
| 固定列 | 列设置内选择左固定/右固定（物料代码、仓库等默认左固定） |
| 多字段排序 | 列头点击为快速排序；列设置可叠加多字段（最多 5 个），后端 `sort_by=field:dir,field2:dir` 服务端执行 |
| 多条件筛选 / 日期范围 / 快速搜索 | 各页面顶部工具栏（仓库、物料组、批次、状态、供应商、入库状态、结算状态、日期范围、关键字） |
| 分页 | 服务端分页，20/50/100/200 可选 |
| 批量选择 / 批量操作 | 组件提供选中态与批量操作插槽（库存页已接「批量冻结」，必须填写原因） |
| 导出当前筛选 | 服务端 openpyxl 导出，沿用与列表相同的筛选、排序与成本字段权限 |
| 合计行 / 汇总 | 表格下方汇总条；行级金额直接相加，订单级金额按订单去重（见各页 summary） |
| 分组汇总 | **未实现分组折叠**；通过物料组别/仓库/供应商字段排序 + 合计行替代，列入未完成项 |
| 自定义视图 / 用户个人默认视图 | 列设置读写动态视图中心 `/api/view-config/effective` 与 `/api/view-config/views`（有个人视图则更新版本），未新建第二套配置 |
| 空 / 加载 / 错误状态 | 加载遮罩、`el-empty` 空态、错误告警 + 重试按钮 |
| 权限字段显示 | 成本/金额字段按 `can_view_cost` / `payable:view` 脱敏，接口返回 `None` + `cost_masked`，前端显示「无权限」而非 0 |
| 大数据量 | 全链路服务端分页/排序/筛选，单次导出上限 1 万行；未做压测（见未完成项） |

## 四、字段来源说明（逐页）

### 页面 2 库存明细

| 字段 | 来源 |
| --- | --- |
| 仓库 / 仓库名称 / 库位 | `stock_balances.warehouse_id → warehouses`、`location_id → storage_locations` |
| 物料组别 / 代码 / 名称 / 规格 / 基本单位 | `products.category / sku / name / spec / unit` |
| 产品型号 / 客户料号 | `products.model`、`products.customer_item_no`（本次新增主数据列，未维护显示「未维护」） |
| 批次号 / 效期 | `stock_balances.batch_no`、`expiry_date` |
| 实际库存 / 冻结 | `stock_balances.quantity`、`frozen_qty` |
| 已预留 | `stock_reservations` 活跃预留，商品级按库存行数量分摊，`reserved_scope=allocated` |
| 可用数量 | 后端计算：实际 − 预留 − 冻结 |
| 待入库 / 在途 | 未完成采购订单可入库量、调拨在途；商品级口径，标注 `product_scope=product`，不并入实际库存、不参与行合计 |
| 库存单价 / 金额 | `stock_balances.unit_cost → products.avg_cost → cost_price`；金额 = 数量 × 单价；无 `can_view_cost` 时置空 |
| 最近入库 / 出库 | `stock_logs` 最近 in/out |
| 设备编号 / 序列号 | **无来源，不展示**（`field_notes` 说明） |

### 页面 5 采购入库结算

| 字段 | 来源 |
| --- | --- |
| 供应商 / 采购订单号 / 收货单号 | `suppliers.name`、`purchase_orders.order_no`、`inbound_orders.inbound_no` |
| 采购数量 | `purchase_order_items.quantity`（同订单同物料汇总） |
| 已入库数量 / 本次入库 / 剩余未交 | 已确认入库累计（与 `purchasing.receipt_summary` 同口径）、`inbound_items.quantity`、采购量 − 累计 |
| 采购单位 / 基本单位 | `inbound_items.unit`（含换算快照）、`products.unit` |
| 单价 / 税率 / 单据金额 | `inbound_items.unit_price`、`purchase_orders.tax_rate`、`inbound_items.amount` |
| 已开票金额 | `invoices`（`direction=purchase`，按订单号汇总，排除作废） |
| 应付金额 | 订单金额 − 已确认采购退货（订单级） |
| 已付款金额 | `supplier_payment_allocations` + posted 付款单（真实核销，不用订单金额倒推） |
| 未付款金额 / 结算状态 / 开票状态 | 后端计算（应付 − 已付）；状态含 未付款/部分付款/已结清/无需结算 |
| 应付日期 | 采购订单日期（模型无账期字段，`field_notes` 说明） |

### 页面 3/4 BOM

| 字段 | 来源 |
| --- | --- |
| BOM 编号 / 版本 / 类型 / 状态 / 生效失效 | `boms.bom_no / version / bom_type / audit_status / effective_date / expiry_date` |
| 成品编码 / 名称 / 型号 | `products.sku / name / model` |
| 根 BOM | `boms.previous_bom_id` 为空 |
| 子件行号 / 用量 / 损耗率 / 单价 / 金额 / 工序 | `bom_items.seq / quantity / loss_rate / unit_price / amount / process_name` |
| 实际需求数量 | 后端按 用量 × (1+损耗率) × 用量比例 计算 |
| 默认仓库 / 库位 | 本次新增 `bom_items.default_warehouse_id / default_location_id`（含归属校验、老库迁移） |
| 子件库存 | `stock_balances` 按子件汇总 |
| 材料成本 / 成本汇总 | `boms.material_cost` 与子件金额；人工/制造/合计取 BOM 成本字段 |
| 替代料 / 公司组织 | **无来源，不展示**（`unsupported_fields` 说明） |

### 页面 1 流程总览 与 页面 6 基础资料

- 流程总览：所有数字为各单据表的 `count`，异常按显式规则（如「已确认销售订单超 15 天未出库」「已下单超 7 天未收货」「缺货 + 30 天内到期批次」）计算，规则文本随接口返回。
- 基础资料：分类树按 `products.category/product_type`、`customers.level`、`suppliers.supply_category`、仓库/库位/单位组真实计数；商品 360 的库存分布合计与 `stock_attrs.actual_qty` 一致（测试断言）。

## 五、自动化测试结果

### 后端（`cd backend; .venv\Scripts\python.exe -m pytest ...`）

- `tests/test_pro_data.py`：**7 passed**（约 94s，含并发占用），覆盖：
  1. 可用量 = 实际 5 − 预留 2 − 冻结 1 = 2；待入库/在途不进入实际库存；无库存行不伪造 0 行记录。
  2. 多字段排序 `actual_qty:desc,frozen_qty:asc` 生效；服务端分页 total/pages 正确。
  3. 采购结算：两次收货累计 7、剩余 3；应付 385、已付 100（真实核销）、未付 285、部分付款、部分开票；汇总按订单去重；结算状态筛选生效；导出返回 xlsx。
  4. 流程总览：8 节点 key 顺序、采购草稿计数、最近记录单号、销售执行中计数、异常口径文本。
  5. BOM 主从：子件默认仓库 MAIN/A-01、实际需求 2.1、材料成本 80.85、工序、unsupported_fields；版本对比变更数量 2 → 3、成本差异 > 0。
  6. 基础资料：分类树含 product_category、设备分类 supported=false；商品列表成本可见；销售角色成本脱敏为 `None`；商品 360 库存分布合计 = 实际库存；成本价 100。
  7. 权限：销售角色访问库存明细/采购结算 403；管理员导出 200 且为 xlsx。
- 关联回归：`test_bom_management.py`、`test_dynamic_view.py`、`test_dynamic_field_center.py`、`test_py38_compat.py`、`test_workflow_overview.py` 共 **31 passed**。
- 全量回归（CI「后端测试」作业）：**447 passed, 4 warnings in 430s**（commit `be45c44`，本次仅前端改动在其后）。
- 本地全量回归：逐条执行至 64%（约 294 条）全部通过，无失败；因耗时过长手动终止，最终以 CI 全量结果为准。

### 前端

- `cd frontend; npm run build`：**通过**（22.1s），新增 chunk：`ProTable`、`ProWorkflowOverview`、`ProInventory`、`ProPurchaseSettlement`、`ProBom`、`MasterDataCenter`。

## 六、PR 与 CI 状态

- PR：[#41](https://github.com/hukun2005/ai-erp/pull/41)，base `main`，状态 OPEN，未合并，未 force push。
- CI 结果（run [49101329551](https://github.com/hukun2005/ai-erp/actions/runs/49101329551)，commit `be45c44`）：
  - 后端测试：**success**（447 passed）。
  - 前端构建：**success**。
  - 前端构建（Win7 / Chromium 108）：**success**。
  - 桌面端双运行环境配置检查：**success**。
  - 后端测试（Python 3.8 / Win7 兼容关键路径）：在 run 49101329551 中被新提交触发的后续运行取消（cancelled）；在最终 run 49102394332 中该作业一直处于 `pending`（排队等 Windows 运行器），其「Python 3.8 兼容静态检查」步骤在取消前的 run 中已通过。
- 最新提交 `a9cb006`（仅前端 ProTable 排序字段结构修正）触发的 run [49102394332](https://github.com/hukun2005/ai-erp/actions/runs/49102394332)：后端测试、前端构建、Win7 构建、桌面端检查均 **pass**；Python 3.8 关键路径作业仍在排队。

## 七、未完成项与已知限制

1. **设备编号、序列号台账、替代料、公司/组织、账期**：数据库中无对应模型，未编造。接口以 `field_notes` / `unsupported_fields` 标注，页面不出现假列；后续需先补主数据模型。
2. **分组汇总（折叠分组）**：本次提供合计行与按维度排序，未实现分组折叠；需求 15 未完全达成。
3. **列宽拖拽**：通过列设置输入宽度的方式调整，未实现表头拖拽拉伸。
4. **大数据量性能测试**：接口为服务端分页与白名单排序，导出上限 1 万行；尚未在 10 万级数据下实测响应时间，未提供压测报告。
5. **页面真实截图**：需要同时运行前后端（SQLite 演示数据 + `uvicorn` + `npm run dev`）才能生成；本次未附截图，不以静态图或设计稿冒充真实页面。复现步骤：`cd backend; .venv\Scripts\python.exe -m uvicorn app.main:app --port 8000`，`cd frontend; npm run dev`，登录后访问「业务流程总览 / 库存明细 / 入库结算明细 / BOM 工作台 / 基础资料中心」。
6. **生产工单 BOM 快照**：沿用既有 `production_orders.bom_version` 与 BOM 版本链，本阶段未改动快照机制；BOM 编辑不会回写历史工单。
7. **采购「价格差异/数量差异」**：接口以 `price_diff`、`qty_diff` 返回（本次入库价 − 订单价、累计入库 − 采购量），尚未接入独立的差异审批流程。

## 八、后续建议

1. 先合并 #36（单据关联），再用统一关联模型替换本阶段「按订单号/订单 ID 关联」的追溯查询，使发票、付款、库存流水共用一条链路。
2. 补设备主数据与序列号台账后，库存明细可启用「设备编号 / 序列号」两列。
3. 为库存行预留分摊提供可选策略（FIFO/指定批次），并在批次维度展示真实预留来源。
4. 增加分组汇总（按仓库/物料组折叠）与列宽拖拽，补齐表格需求的最后两项。
5. 用 10 万行库存与 5 万行入库明细做接口压测，固化性能基线。
