# AI-ERP 全局体验优化方案（按 P0 / P1 / P2 / P3）

- 目标：在不删除现有业务能力、不绕过审批与数据校验、不堆砌新功能的前提下，让普通企业员工经简单培训后能自然完成岗位工作。
- 原则：优先复用现有业务服务；优先统一重复交互；优先缩短操作路径；优先消除重复录入；优先打通现有业务流程；保留完整专业能力与必要信息。
- 状态：本计划基于第一轮模拟问题清单制定，第二轮开始前完成 P0/P1 与 P2-1 修复；P2-2/P2-3/P3 作为后续项记录。

## P0：数据安全和业务正确性

### P0-1 多级生产领料按真实库位/批次扣减

- 现状：半成品完工入库带工单批次与真实库位，旧生产领料固定默认库位/空批次，预览显示可用 20 但领料 400“A-01 现存 0”，阻断销售驱动生产链。
- 方案：
  1. 新生产中心 `materials.issue()`：未指定批次时先按原材料批次 FIFO 选择；无原材料批次时回退到 `StockBalance` 可用量选择批次与库位；指定批次但未指定库位时按库存余额解析库位。
  2. 旧兼容接口 `/api/production-orders/{id}/issue`：按 `StockBalance` 可用余额选择真实库位/批次，支持跨批次拆分扣减；库存不足时先校验总量再扣减，保留事务与幂等键。
  3. 不改变预留/冻结/并发条件更新逻辑，不绕过库存校验。
- 验收：两级 BOM 半成品→成品工单领料、报工、完工、生产驱动出库全链通过；库存流水与余额一致。
- 状态：已修复（`backend/app/services/production_center/materials.py`、`backend/app/routers/production.py`）。

## P1：严重影响员工日常工作

### P1-1 仓库采购收货操作权限按需授权

- 问题：默认仓库角色模板保持最小可见范围（既有导航/E2E 约束：仓库不能直接看到采购中心与伙伴中心），但实际采购收货岗位需要 `purchase:receive` 及读取采购单/供应商的权限，否则 403。
- 方案：保持默认模板不扩大（避免破坏角色裁剪），由企业管理员按最小必要原则给仓库岗位授予 `supplier:view`、`purchase:view`、`purchase:receive`；`scripts/user_simulation/setup_data.py` 通过正式管理员 API 完成授权，验证授权后仓库可办理采购入库。
- 状态：已按最小必要授权解决（`scripts/user_simulation/setup_data.py`；`access_control.py` 默认模板保持原样；采购单读取复用既有 `deps` 只读扩展，未改 `purchase.py`，显式 deny 优先仍生效）。

### P1-2 采购员供应商数据范围

- 方案：`RESOURCE_DEFAULT_SCOPE` 增加 `supplier: all`、`bom: all`；不改变销售/采购订单等自有资源范围。
- 状态：已修复（`backend/app/services/access_control.py`）。

### P1-3 仓库读取销售订单权限

- 方案：`sales.py` 列表/详情权限改为 `require_any_perm("sales:view","outbound:view","outbound:manage")`，仓库出库工作区可读取待出库销售订单，但写操作仍需出库权限。
- 状态：已修复（`backend/app/routers/sales.py`）。

### P1-4 采购收货读取采购单/供应商权限

- 方案：复用既有 `deps` 的只读扩展（`purchase:receive` 可读取 `purchase:view` 采购单，显式 deny 优先），仓库在获得 `purchase:receive` 与 `supplier:view` 授权后可读取采购单与供应商；不放宽采购写接口，不绕过显式 deny。
- 状态：已通过授权与既有只读扩展解决（未修改 `purchase.py`；`deps.py` 为销售出库读单补充显式 deny 优先保护）。

### P1-5 退货审批权限匹配

- 方案：`returns.py` 状态接口允许 `return:manage` 或 `return:approve`；`approve/reject` 要求 `return:approve`，其他动作要求 `return:manage` 且保留 `ensure_owner`；前端 `Returns.vue` 通过/驳回按钮按 `return:approve` 显示。
- 状态：已修复（`backend/app/routers/returns.py`、`frontend/src/views/Returns.vue`）。

### P1-6 工作台岗位快捷入口与本岗位待办

- 方案：
  1. 新增 `frontend/src/utils/roleWorkbench.js`，定义销售、采购、仓库、生产、财务、经营者、管理员、质检等角色的快捷入口与待办节点映射，并用 `canAccessLocation` 过滤无权限入口。
  2. `MyWorkbench.vue` 加载 `workflowApi.overview()` 与 `dashboardApi.summary()`，展示“{{ roleName }}快捷工作”和“本岗位待办”，点击直达对应业务中心/节点；AI 建议仅在具备 `ai:view` 等权限时加载，避免 403。
  3. `Dashboard.vue` 在原有快捷入口为空（仅 AI）时追加本岗位前 2 个业务入口；保留销售原有“新建销售订单/问 AI 一句”以满足既有 E2E 断言。
- 状态：已修复（`frontend/src/utils/roleWorkbench.js`、`MyWorkbench.vue`、`Dashboard.vue`）。

### P1-7 生产工作区“按计划数量报工并完工”

- 方案：`ProductionEntryWorkspace.vue` 在工序全部完成时显示“按计划数量报工并完工”，二次确认后调用正式 `productionCenterApi.report`（good_qty=计划数量）+ `productionCenterApi.complete`，刷新详情并提示“已按计划数量报工并完工入库”；不删除报工/质检/入库校验，仍写真实流水与成本。
- 状态：已修复（`frontend/src/views/warehouse/ProductionEntryWorkspace.vue`）。

### P1-8 命令面板支持内页签/别名搜索

- 方案：路由 `meta.keywords` 为工作台、决策、BOM、仓储、财务、系统、初始化、生产、采购、销售、审批等增加别名（如“用户与角色”“权限”“盘点”“收款”等）；`nav.js` 透传 `keywords`；`CommandPalette.vue` 匹配名称/路径/关键词。
- 状态：已修复（`frontend/src/router/routes.js`、`frontend/src/utils/nav.js`、`frontend/src/components/CommandPalette.vue`）。

### P1-9 生产订单用料/工序关系稳定排序（PostgreSQL 回归新增）

- 问题：`ProductionOrder.materials/processes` 关系未声明 `order_by`，PostgreSQL 下更新工序后行顺序变化，接口返回顺序错乱并导致既有 E2E 断言失败。
- 方案：模型关系增加 `order_by=ProductionMaterial.id` 与 `order_by=ProductionProcess.seq`，保证跨数据库顺序稳定，不改变业务数据。
- 状态：已修复（`backend/app/models.py`）。

## P2：体验和效率问题

### P2-1 AI 页面助手携带当前页面上下文（已修复）

- 方案：`AiContextPanel.vue` 点击“AI 助手”携带 `tab=assistant&context&title&path`；`AiAssistant.vue` 显示当前业务上下文条、按模块预填提示词、可清除上下文；发送时在消息前附加“【当前页面：标题（路径）】”，让 AI 引用当前页面对象；低风险查询仍遵守当前用户权限。
- 状态：已修复（`frontend/src/components/AiContextPanel.vue`、`frontend/src/views/AiAssistant.vue`）。

### P2-2 手工订单严格预留与文件识别欠货口径提示（未修复，保留规则）

- 方案建议：保留手工订单严格预留校验（既有测试要求），在手工建单页库存不足错误提示中增加“如需欠货接单，请上传客户订单文件并在识别收件箱确认（将标记欠货并驱动 MRP/采购）”的引导；或在订单草稿页提供“转欠货确认”入口，但必须经过正式确认与权限校验。
- 状态：未实施；第二轮仅验证规则未破坏，记录为后续产品规则统一项。

### P2-3 旧生产列表“完工”绕过报工收敛（未修复，兼容保留）

- 方案建议：兼容期内保留旧接口，但旧列表“完工”前增加报工完成校验或提示；待旧工作区完全迁移到生产协同中心后下线旧入口。
- 状态：未实施；记录为剩余风险，不因优化破坏既有兼容与测试。

## P3：长期优化

### P3-1 前端 `insertBefore` 瞬态 pageerror 稳定性治理

- 现象：两轮模拟各 1 次 `NotFoundError: Failed to execute 'insertBefore' on 'Node'`，任务全部成功、API 错误 0。
- 建议：后续在 CI 收集 pageerror 堆栈，排查 Element Plus 消息/弹层与路由切换瞬态；本次不盲目改动组件库调用。

### P3-2 低频流程与深度报表体验

- MRP 缺料建议 → 采购申请/采购订单草稿批量转换；
- 质检员岗位全流程模拟与质检任务工作台；
- 财务费用/现金流/税务/银行对账报表可读性与钻取；
- 初始化中心财务确认术语解释与帮助提示；
- 移动端/小屏工作台信息密度与触控适配。

### P3-3 其他长期项

- 个性化工作区（用户自定义快捷入口排序）；
- 更多业务单据关联钻取（从指标直达明细并保留筛选）；
- 高级可视化与异常解释增强。

## 实施顺序与约束检查

1. 先修 P0-1（阻断业务正确性）→ 再修 P1 权限/工作台/生产/搜索 → 再修 P2-1 AI 上下文 → 跑第二轮模拟验证。
2. 所有修复均复用现有 API/服务/组件；未新增重复业务功能；未删除任何原有能力；未绕过审批、库存校验、退货可退数量校验与租户隔离。
3. 未自动合并 PR、未更新 Release、未生成安装包；等待用户批准后合并。
