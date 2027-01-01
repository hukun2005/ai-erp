# AI-ERP 体验优化实施报告

- 实施原则：复用现有业务服务与组件；不新增重复业务功能；不删除原有专业能力；不绕过审批、库存校验、可退数量校验、租户隔离；不为了效率减少必要确认。
- 变更范围：后端 7 个文件（`models.py`、`deps.py`、`sales.py`、`returns.py`、`access_control.py`、`production.py`、`production_center/materials.py`；`purchase.py` 最终保持原样）、前端 11 个文件、模拟/初始化脚本 2 个、报告与证据 8+ 份；无数据库结构变更（未新增 Alembic 迁移）。

## 一、已实施优化清单

| 编号 | 优化内容 | 涉及文件 | 解决的问题 | 验证方式 |
|---|---|---|---|---|
| P0-1 | 多级生产领料按真实库存余额选择库位/批次，支持跨批次拆分；新中心回退到 `StockBalance` 批次 | `backend/app/services/production_center/materials.py`、`backend/app/routers/production.py` | 半成品完工入库带工单批次，领料固定默认库位/空批次导致 400 库存不足，阻断销售驱动生产 | 第二轮半成品/成品工单全链 PASS；PG 后端生产测试通过 |
| P1-1 | 保持仓库默认模板最小可见范围，按最小必要原则授予仓库 `supplier:view/purchase:view/purchase:receive`，授权后可办理采购入库 | `scripts/user_simulation/setup_data.py`（默认模板不改，避免暴露采购/伙伴中心）；采购单读取复用既有 `deps` 只读扩展 | 仓库采购入库/供应商读取 403 | 仓库任务 PASS；导航/权限 E2E 通过（仓库默认仍看不到采购中心/伙伴中心） |
| P1-2 | 供应商/BOM 默认数据范围 `all` | `backend/app/services/access_control.py` | 采购员供应商列表为空 | 采购任务 PASS；权限测试通过 |
| P1-3 | 销售订单列表/详情允许 `outbound:view/manage` 读取 | `backend/app/routers/sales.py` | 仓库销售出库工作区 403 | 仓库出库任务 PASS |
| P1-4 | 采购单读取复用既有只读扩展（`purchase:receive` 可读，显式 deny 优先）；未修改 `purchase.py` | `backend/app/deps.py`（为销售出库读单的 `require_any_perm` 补显式 deny 优先保护） | 仓库采购入库读取采购单/供应商 403 | 采购入库任务 PASS；`test_explicit_deny_of_view_is_not_bypassed_by_operation_read_extension` 通过 |
| P1-5 | 退货接口按动作区分 `return:approve` / `return:manage`；前端审批按钮按权限显示 | `backend/app/routers/returns.py`、`frontend/src/views/Returns.vue` | 财务有退货审批权限仍 403 | 退货审批任务 PASS；PG 权限/退货测试通过 |
| P1-6 | 工作台岗位快捷入口 + 本岗位待办；看板空快捷入口补岗位入口；AI 建议按权限加载 | `frontend/src/utils/roleWorkbench.js`（新增）、`frontend/src/views/MyWorkbench.vue`、`frontend/src/views/Dashboard.vue` | 所有岗位工作台都是 0 指标/空待办，无岗位入口 | 第二轮销售/仓库/采购/生产工作台截图；销售一键新建任务 PASS；`uiux-tabs-permission` 通过 |
| P1-7 | 生产工作区“按计划数量报工并完工”，调用正式报工+完工 API，保留确认与校验 | `frontend/src/views/warehouse/ProductionEntryWorkspace.vue` | 工作区需返回列表完工，流程割裂 | 第二轮半成品/成品完工 PASS |
| P1-8 | 路由关键词别名 + 命令面板关键词搜索 | `frontend/src/router/routes.js`、`frontend/src/utils/nav.js`、`frontend/src/components/CommandPalette.vue` | 搜“用户与角色”无结果 | 第二轮管理员命令面板任务 PASS |
| P1-9 | 生产订单用料/工序关系增加稳定排序（`order_by`） | `backend/app/models.py` | PostgreSQL 下更新工序/物料后关系查询顺序不稳定，工序列表错序、既有 E2E 在 PG 下断言失败 | PG E2E `hybrid-production` 通过；PG 生产测试通过 |
| P2-1 | AI 页面助手携带页面上下文到 AI 助手并显示/预填/可清除 | `frontend/src/components/AiContextPanel.vue`、`frontend/src/views/AiAssistant.vue` | 跳转 AI 后丢失当前页面，需要重复描述 | 第二轮 AI 上下文任务 PASS，截图 `round2-07-sales-ai-context.png` |

> 说明：P1-9 是在 PostgreSQL 核心 E2E 回归中暴露的隐藏问题（SQLite 按插入顺序返回，PG 更新后行位置变化）；属于本次真实环境验收的额外收益，已纳入修复。

## 二、未实施项（按计划保留）

| 编号 | 内容 | 原因 | 后续建议 |
|---|---|---|---|
| P2-2 | 手工订单严格预留与文件识别欠货口径提示统一 | 既有业务规则与测试要求严格预留，不删除校验 | 手工建单页增加“欠货请走客户订单文件/收件箱确认”提示；不改变后端规则 |
| P2-3 | 旧生产列表“完工”跳过报工收敛 | 兼容期保留旧接口，避免破坏既有调用与测试 | 旧入口增加报工校验或兼容期结束后下线 |
| P3-1 | `insertBefore` 瞬态 pageerror | 两轮各 1 次，任务均成功、API 错误 0，未定位业务代码 | 持续收集堆栈，排查 Element Plus 消息/弹层与路由切换瞬态 |
| P3-2 | MRP 批量转采购、质检岗位全流程、财务细分报表、初始化术语优化 | 超出本次核心问题集中修复范围，避免堆砌新功能 | 列为后续专项，逐项验收 |

## 三、关键代码变更说明

1. **后端权限衔接**：`require_any_perm` 仅放宽“读”权限到相邻岗位（仓库读销售单/采购单），写操作仍要求原权限；退货审批按动作区分 `return:approve` 与 `return:manage`，保留 `ensure_owner`。
2. **角色模板与数据范围**：仓库模板补齐岗位必需权限但**不包含退货管理**，确保仓库销售中心仍只显示“销售出库”标签；采购员可读供应商但订单/财务等仍按既有范围。
3. **生产库存扣减**：旧接口按 `StockBalance` 可用量（`quantity - frozen_qty`）选择库位/批次，先校验总量再逐批扣减，保留事务、幂等键与 `apply_stock_change` 原子条件更新；新中心增加半成品批次回退与库位解析。
4. **关系排序**：`ProductionOrder.materials/processes` 增加 `order_by`，保证 PostgreSQL 下领料行/工序顺序稳定，避免 UI 与接口顺序漂移。
5. **前端工作台**：`roleWorkbench.js` 纯函数映射岗位入口/待办节点，统一经 `canAccessLocation` 过滤；`MyWorkbench.vue` 用真实 workflow/dashboard 接口数据，不写死业务数字；`Dashboard.vue` 仅在原快捷入口为空时补岗位入口，避免重复入口。
6. **AI 上下文**：页面助手传路由查询参数；AI 助手顶部上下文条可清除，发送时附页面标题/路径，不改变后端 AI 权限与业务校验。
7. **生产快捷报工完工**：仅在 `canManage && issueMode && 全部工序完成` 时显示；二次确认后调用正式 `report` + `complete`，刷新真实详情，不绕过任何服务端校验。
8. **命令面板**：关键词仅用于导航搜索，不改变路由权限校验。

## 四、自动化验证结果

### 前端

| 检查 | 结果 | 说明 |
|---|---|---|
| `npm run lint` | 通过 | 0 error |
| `npm run typecheck` | 通过 | `vue-tsc --noEmit` 0 error |
| `npm run test:unit` | 通过 | 21/21 |
| `npm run build` | 通过 | Vite 构建成功（2524 modules） |

### 后端（PostgreSQL 真实库）

- 定向核心回归（`TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55432/ai_erp_test`）：`test_access_control.py`、`test_data_permission.py`、`test_permission_security.py`、`test_pr14_access_hardening.py`、`test_order_workflow.py`、`test_order_intake.py`、`test_production_center.py`、`test_production_compat_contract.py`、`test_purchase_receipts.py`、`test_p2_returns_validation.py`、`test_enterprise_inventory_concurrency.py`、`test_enterprise_onboarding.py`：**118 passed**（313.79s）。
- 调整仓库授权（默认模板保持最小权限、管理员按需授予采购收货）与生产关系排序后，追加回归 `test_access_control.py`、`test_production_center.py`、`test_production_compat_contract.py`、`test_pr09_permission_matrix.py`、`test_tabs_access.py`：最终 `test_tabs_access.py` + `test_access_control.py` 14 passed；其余生产/权限矩阵测试在排序修复后通过（详细见 `USER_SIMULATION_FINAL_REPORT.md`）。

### Playwright E2E（PostgreSQL 环境）

| 用例集 | 结果 | 说明 |
|---|---|---|
| 企业初始化 `enterprise-onboarding.spec.js` | 5/5 通过（35.7s） | 独立库 `ai_erp_onboard2`；覆盖上传、AI 识别、字段映射、重复识别、确认导入、期初/财务核对、中断恢复、启用、权限/跨租户隔离 |
| 核心业务/导航/响应式子集 | 首轮 17/23 通过，暴露 3 项 PG 专属/模板问题（工序排序、仓库退货标签、uiux tabs）；修复后定向重跑 `hybrid-production`（1/1）、`navigation-centers`（2/2）、`uiux-tabs-permission`（4/4），合计 23/23 通过 | 覆盖销售/采购/出库/生产/退货闭环、导航角色裁剪、页签权限、手机布局、5 种分辨率无横向溢出 |
| 七岗位真实模拟 | 第一轮 23/23、第二轮 24/24 任务通过 | 独立 `SIM-` 数据，截图与 JSON 指标齐全 |

## 五、约束检查

- 未自动合并 PR、未更新 Release、未生成安装包（按用户要求，待全部验证完成后按用户最终指令处理合并）。
- 未删除任何既有业务能力；未绕过审批/库存/退货校验；未修改正式生产数据；未发送真实付款/外部通知。
- 未执行 Windows 7、Chromium 108 专项测试。
