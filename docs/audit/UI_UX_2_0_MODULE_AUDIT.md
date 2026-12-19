# AI-ERP UI/UX 2.0 业务中心审计

- 基线：`main` / `9ae173e0315357947e45d1683887f46af9a13ee3`
- 依据：`frontend/src/router/routes.js`、`backend/app/nav.py`、业务中心视图、`frontend/src/api/index.js`、权限 store/指令，以及仓库中既有模块审计报告。
- 说明：下表是现有实现与 UI 入口的代码级盘点，不代表对每个角色、每个接口或每条业务状态路径均完成了运行时穷举。

| 业务中心 | 现有入口与能力 | API / 权限依据 | 发现、复用与本轮处理 |
|---|---|---|---|
| 经营管理中心 | 经营看板、我的工作台、经营驾驶舱、流程/报表/审批等独立页面 | `Dashboard.vue` 使用 dashboard/approval/AI API；`DecisionCenter.vue` 使用 decision API；页面权限在路由 `meta` 与各页内控制 | 日常概览与决策分析已有独立定位。ECharts 已复用。多 API 驾驶舱仍存在聚合加载耦合；本轮记录为待后续治理，未更改指标口径 |
| 销售中心 | `SalesCenter.vue`：销售报价、订单、出库、退货；旧路由重定向到对应 `tab` | `quote:view`、`sales:view`、`outbound:view`、`return:view`；`salesApi`、`returnsApi` 及单据识别 API | 各业务流程仍独立。保留销售订单上传/解析后人工确认与既有审批路径；批准不等于库存扣减。本轮未触碰销售履约 |
| 采购中心 | `PurchaseCenter.vue`：采购申请、询价、采购订单、入库结算明细 | `requisition:view`、`purchase:view`、`inbound:view`；采购/收货/结算 API | 申请、询价、下单、收货保持独立；复用既有详情、审批和表格能力。本轮不合并采购流程 |
| 客户与供应商中心 | `PartnerCenter.vue`：客户管理、供应商管理；另有主数据维护 | `customer:view`、`supplier:view`；客户/供应商 API | 导航重复入口已由中心页承接，旧 URL 兼容。AI 客户分析的客户画像另属 AI 标签，不取代主数据管理 |
| 库存中心 | `InventoryCenter.vue`：库存总览、库存明细、库存预警、批次追溯 | `inventory:view`；`inventoryApi`、批次追溯 API | 现有总览/明细/预警/批次职责清楚。统一库存指标口径与指标解释仍应以后端计算/说明为准，不在前端复制计算 |
| 仓储中心 | `WarehouseCenter.vue`：入库、调拨、调整、盘点、仓库与库位 | `inbound:view`、`transfer:view`、`inventory:view`、`stocktake:view`、`warehouse:manage` | 入库/出库/调拨/调整/盘点是不同状态机，分别保留；复用扫码与详情组件。本轮未改变库存事务/API |
| BOM 与工程中心 | `BomCenter.vue`：BOM 清单、BOM 工作台；版本和物料需求由关联生产页面提供 | `bom:view`；BOM/生产/库存读取 API | 复用现有 BOM 工作台及真实库存读取；禁止在前端模拟可用库存或重算业务库存。本轮不改 BOM 版本/用量业务规则 |
| 生产中心 | `ProductionCenter.vue` 与 `ProductionHub.vue` / `production-center/` 子页：生产订单、排程/协同、批次追溯、BOM 版本、成本与设备维护等 | 生产中心 API 与路由页面权限；相关生产服务/知识服务 | 现有生产图表和产能能力优先复用；避免虚构设备、产能、计划。工单/工序状态、计划/实际日期等扩展仍需按真实后端字段分阶段完善 |
| 质量中心 | `QualityCenter.vue`：IQC、IPQC、FQC、OQC；NCR/处置、CAPA、供应商质量及批次追溯相关能力 | `qualityApi`、产品 API；路由权限及页面操作权限 | 既有质量检验与不合格处置流程应保留，复用状态徽标/详情。未在本轮新增质量指标或伪造质量趋势 |
| 财务中心 | `FinanceCenter.vue`：财务分析、应收、应付、对账、发票、三单匹配、总账、税务、银行对账 | 路由逐页 `finance:view`、`payable:view`、`invoice:view`、`ledger:view` 等；多个 finance API | 财务子流程仍按权限分项呈现，不因标签分组删除能力；不修改金额、审批或记账状态机。主分支 CI 已有独立金额字段审计测试失败，属于本次代码之外的基线问题 |
| AI 智能中心 | `AiHub.vue` 的 AI 经营分析、助手、自动工作、模型、风险、自动化、文档导入；`AiCenter.vue` 内有客户、需求预测、供应商评分、AI 审计标签 | 页面和标签按 `ai:*`、`customer:view`、`purchase:view`、`audit:view` 等权限裁剪；`decisionApi`/`aiApi` | 原 `AiCenter.vue` 一次拉取全部标签并共享失败状态；本轮改为标签懒加载、成功缓存、独立模块错误/重试、同模块接口部分成功保留；用户/权限版本/数据范围变化时清理缓存并忽略旧请求结果 |
| 系统管理中心 | 权限/数据范围、用户角色、审计日志、配置、备份、自动化/数据交换等管理页面 | `user:manage`、`audit:view`、`system:manage` 等路由与操作权限；系统管理 API | 入口分散但权限和后台管理职责不同，不应仅为菜单简化而合并操作流程。保持后端授权和数据范围为权威来源 |

## 跨中心结论

- 一级导航整合和兼容重定向已在既有实现中完成；不要再造第二套工作空间容器。
- 共享组件实际可复用：`ProTable`、`StatusTag`、`DocDetailDrawer`、`WorkflowBoard`、`BusinessCenterTabs`、页面标签/导航与主题令牌。
- 多处页面仍使用局部 `el-table`/卡片而不是 `ProTable`；需按具体交互、服务端分页和单据流程评估，不应机械替换。
- 页面级 API 错误隔离并未全局统一；除本轮 AI 中心外，`DecisionCenter.vue` 等聚合页需后续独立改造与专项测试。
- 运行时差异（角色授权、异常 API、移动设备、50k 行性能、保存失败草稿）仍需真实 E2E/性能/视觉验收；当前仓库已有报告明确这些检查并非全部完成。

## 本轮边界

本轮只实现 AI 智能分析中心内部的加载隔离与失败恢复；不增加业务 API、图表、指标计算或新依赖，不改变任何后端状态机、角色权限、销售订单确认或库存写入路径。
