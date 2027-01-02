# AI-ERP 真实企业使用体验专项 11.0 — 最终报告

- 分支：`feature/real-enterprise-ux-audit-11`
- PR：https://github.com/hukun2005/ai-erp/pull/126 （`AI-ERP: Real Enterprise Usage Experience 11.0`）
- 基线：最新 `main`（已合并 10.0 系列 #121/#122/#124/#125，另 #123 为 PG 索引注册专项，本分支未依赖其改动）
- 最终状态：**READY WITH RESTRICTIONS**

---

## 1. 关键指标

| 指标 | 数值 |
|---|---:|
| 审计页面总数（后端导航页面） | 28（12 个导航分组；前端路由 path 75 条、命名路由 112 个、懒加载视图 38 个；业务中心页签合计 65 个） |
| 实际访问页面数量（本轮真实浏览器访问） | 22（经营看板、我的工作台、待办审批、销售中心/采购中心/仓储中心/库存中心/生产中心/质量管理/财务管理/BOM 中心/伙伴中心/AI 中心/系统中心、创建中心弹窗、登录页、应收与对账等；其余详情页/兼容页由既有 48 个 E2E 规格覆盖） |
| 实际模拟岗位数量 | 8（管理员、销售、采购、仓库、生产、财务、经营者、质检） |
| 成功完成的业务任务 | 24 项（覆盖 8 岗位核心任务 + 全链路 10 项一致性核对） |
| 未完成的业务任务 | 1 项（本地 SQLite 并发下「权限收回归一」用例在 URL 归一时被后端锁等待阻塞；CI 通过；非功能缺失） |
| 发现问题总数 | 17 |
| P0 / P1 / P2 | 1 / 8 / 8 |
| 已修复问题 | 8（P0 1 项 + P1 7 项） |
| 尚未修复问题 | 9（P1 1 项环境/并发限制 + P2 8 项保留优化） |
| 自动化测试结果 | 新增 `real-usage-11.spec.js` 6 passed；既有导航/创建中心/UIUX3 本地回归通过（个别用例受本机 SQLite 锁等待阻塞，CI 验证）；后端一致性/并发/幂等/财务/质量 28 passed；权限/创建中心/权限矩阵 19 passed；前端 lint + build 通过；全量后端测试见 CI |
| 修改文件清单 | 见第 4 节 |
| PR 地址 | https://github.com/hukun2005/ai-erp/pull/126 |
| 上线限制 | 见第 5 节 |

---

## 2. 问题清单（含修复证据）

### P0（1 项，已修复）

#### P0-1 仓库岗位打开入库单页供应商下拉 403，阻断采购到货入库
- **业务中心/页面**：仓储中心 → 入库单（`/warehouse-center?tab=inbounds`，`Inbound.vue` / `InboundEntryWorkspace.vue`）
- **问题描述**：仓库操作员（`warehouse` 角色）进入入库单页或从创建中心快捷新建入库单时，页面加载 `GET /api/suppliers/all` 返回 403（缺少 `supplier:view`），`onMounted` 抛出未处理异常，供应商下拉为空且快捷新建 URL 清理/弹窗流程异常，无法完成采购到货入库。
- **复现步骤**：1）以 `wh01` 登录；2）打开仓储中心 → 入库单；3）观察控制台 `AxiosError 403 GET /api/suppliers/all`；4）点击「登记入库」，供应商无法选择。
- **实际影响**：仓库岗位最核心的入库操作受阻（本地 `creation-center` 仓库操作员用例失败）。
- **根因**：`/api/suppliers/all` 只允许 `supplier:view`；默认仓库角色模板按最小权限不包含 `supplier:view`；前端 `loadOptions()` 未对下拉失败降级。
- **修复方案**：`backend/app/routers/partners.py` 的 `/api/suppliers/all` 允许 `supplier:view` / `inbound:view` / `purchase:receive`（`require_any_perm`，用户级显式 deny 仍优先，数据范围照常生效）；`frontend/src/views/Inbound.vue` 的 `loadOptions()` 对供应商/仓库下拉请求失败降级为空列表，不阻断页面与快捷新建。
- **验证结果**：`creation-center.spec.js` 仓库操作员用例本地通过（之前稳定失败）；`real-usage-11.spec.js` 仓库工作台用例通过；权限矩阵后端测试 19 passed。

### P1（8 项，7 项已修复，1 项限制）

#### P1-1 销售中心默认页签为「销售报价」而非主业务「销售订单」
- **业务中心/页面**：销售中心（`/sales-center`，`BusinessCenterTabs.vue` / `SalesCenter.vue`）
- **问题描述**：进入销售中心默认落在排在最前的低频页签「销售报价」，员工每天使用的「销售订单」需要二次点击。
- **复现步骤**：管理员或销售登录 → 点击「销售中心」→ 默认激活「销售报价」。
- **实际影响**：每天多一次无效点击与一次额外列表加载；新员工易误以为销售中心只有报价。
- **根因**：`BusinessCenterTabs` 无默认页签概念，统一取第一个可用页签。
- **修复方案**：`BusinessCenterTabs.vue` 新增 `defaultTab` prop 与 `fallbackTabName`；`SalesCenter.vue` 传 `default-tab="orders"`；无权限/标签下线时仍回退到默认主业务页签。
- **验证结果**：`real-usage-11.spec.js` 用例 1（管理员/销售进入销售中心默认「销售订单」，`data-active-tab=orders`）通过；`uiux3-centers.spec.js` 相关断言按新默认更新。

#### P1-2 采购中心默认页签为「采购申请」而非主业务「采购订单」
- **业务中心/页面**：采购中心（`/purchase-center`，`PurchaseCenter.vue`）
- **问题描述**：进入采购中心默认落在「采购申请」，采购员最常用的「采购订单」需二次点击。
- **复现步骤**：登录 → 点击「采购中心」→ 默认激活「采购申请」。
- **实际影响**：采购员日常下单路径变长；与销售中心不一致。
- **根因**：同 P1-1。
- **修复方案**：`PurchaseCenter.vue` 传 `default-tab="orders"`。
- **验证结果**：`real-usage-11.spec.js` 用例 1 通过。

#### P1-3 仓库工作台「采购到货入库」跳到无权限的采购中心并落到入库结算明细
- **业务中心/页面**：我的工作台（仓库/仓库管理员）→ `roleWorkbench.js`
- **问题描述**：仓库工作台「采购到货入库」指向 `/purchase-center?tab=orders`；仓库角色无采购中心权限，页面只筛选出 `inbound:*` 对应的「入库结算明细」页签，仓库人员无法在此办理入库。
- **复现步骤**：`wh01` 登录 → 我的工作台 → 点击「采购到货入库」→ 落到采购中心「入库结算明细」。
- **实际影响**：仓库岗位主任务入口不可达，需自行摸索到仓储中心。
- **根因**：工作台入口配置未按仓库角色真实权限设计。
- **修复方案**：`roleWorkbench.js` 中 `warehouse` / `warehouse_manager` 的「采购到货入库」改为 `/warehouse-center?tab=inbounds`（入库单），提示改为「登记入库单并按供应商确认入库」。
- **验证结果**：`real-usage-11.spec.js` 用例 2（直达入库单、无入库结算明细页签、「登记入库」按钮可见；销售出库发货可达）通过。

#### P1-4 质检岗位工作台缺少待检任务/不合格品入口与质检待办
- **业务中心/页面**：我的工作台（质检/质检主管）、质量管理中心（`/quality`）
- **问题描述**：质检岗位工作台仅有「质量检验」「库存查看」两个入口；本岗位待办只取库存/生产节点，待检检验单、不合格品、CAPA 不显示。
- **复现步骤**：以质检账号登录 → 我的工作台 → 无待检入口与待办；进入质量管理中心需手动切页签并手选「待检」筛选。
- **实际影响**：质检员每天需多步操作才能找到待检任务，待办不可见。
- **根因**：`ROLE_ACTIONS.quality/quality_manager` 配置过少；`buildRoleTodos` 未接入质检总览数据。
- **修复方案**：`roleWorkbench.js` 为质检岗位增加「待检任务」（`/quality?tab=inspections&inspection_result=pending`）、「不合格品处理」（`/quality?tab=ncrs&ncr_status=open`）、「CAPA 整改」入口；`buildRoleTodos` 支持 `qualityOverview`，生成「待检检验单 / 不合格品待处理 / CAPA 未关闭」待办；`MyWorkbench.vue` 在具备 `quality:view` 时加载 `qualityApi.overview()`。
- **验证结果**：`real-usage-11.spec.js` 用例 3（入口可见、待办数量与 `/api/quality/overview` 一致、点击后 URL 带筛选且「待检」显示）通过。

#### P1-5 待办审批菜单仅对销售/采购审批权限可见
- **业务中心/页面**：经营工作台 → 待办审批（`nav_mapping.py` / `nav.py` / 我的工作台）
- **问题描述**：拥有其他单据审批权限（如仓库管理员的 `stocktake:approve`、调拨/出库/退货/应付/采购申请审批）的岗位看不到「待办审批」菜单与页面。
- **复现步骤**：以仅含 `stocktake:approve` 的仓库管理员账号登录 → 侧边栏无「待办审批」。
- **实际影响**：审批人只能从业务页逐单处理，无法集中审批；与后端 `approvals` 支持的类型不一致。
- **根因**：`nav_mapping` 与 `nav.py` 中 approvals 仅配置 `sales:approve`、`purchase:approve`。
- **修复方案**：两处 permissions 扩展为与 `approval_flow.DEFAULT_PERMISSIONS` 一致：销售/采购/出库/退货/应付/采购申请/盘点/调拨审批权限。
- **验证结果**：`real-usage-11.spec.js` 用例 4（仓库管理员菜单含 `approvals` 且可打开；仓库操作员不含）通过。

#### P1-6 创建中心缺少「收款登记」手动新建入口
- **业务中心/页面**：创建中心（全局）→ 财务 → 收款登记；财务中心 → 应收与对账（`Receivables.vue` / `creation_center.py`）
- **问题描述**：`receivable_payment` 标记 `manualSupported=False`（应收登记收款弹窗只能在列表客户行点击，无独立客户选择器），财务无法从统一新建入口登记收款。
- **复现步骤**：财务登录 → 打开创建中心 → 搜索「收款」→ 无该动作；只能到应收列表找客户行。
- **实际影响**：统一新建入口存在能力空洞；新员工不知道收款要从列表行进入。
- **根因**：登记收款弹窗依赖客户行数据，未接入 `?new=1` 与客户选择器。
- **修复方案**：`Receivables.vue` 增加客户下拉（`customerApi.all()`）、`useQuickCreate` 支持 `?new=1` 打开弹窗、选择客户后加载未收订单并自动带出未收余额、提交前校验客户必选；`creation_center.py` 将 `receivable_payment` 设为 `manualSupported=True`、`quickCreate=True`。
- **验证结果**：`real-usage-11.spec.js` 用例 5（`/finance-center?tab=receivables&new=1` 自动打开弹窗、独立选客户、标题更新、余额自动带出）通过；`creation-center.spec.js` 财务四入口用例更新并通过；后端 `test_creation_center_registry.py` 通过。

#### P1-7 业务中心快速连续切页签时旧 URL 同步晚到导致页签回退
- **业务中心/页面**：所有业务中心（`BusinessCenterTabs.vue`）
- **问题描述**：连续快速切换页签时，较早一次 `router.replace` 晚于后一次完成，`route.query.tab` 回写旧值，把当前激活页签回退到上一个（在权限收回归一场景同样复现 URL 与激活页签不一致）。
- **复现步骤**：财务中心快速点击「财务分析」→ 立即点击「发票三单匹配」，约 50ms 后激活页签被回退。
- **实际影响**：用户点击被吞/页面闪回旧页签；URL 与页面状态不一致，刷新后进入错误页签。
- **根因**：点击 setter 直接 `router.replace`，与 `watch(activeName)` 的归一调度并发；导航守卫异步刷新菜单快照使较早导航晚完成。
- **修复方案**：点击切换统一走 `scheduleNormalizeTabUrl()`（串行、去重、每次读取最新 `activeName`，导航完成后若地址与激活页签仍不一致则继续校正）；点击时立即 `touch` LRU 保证缓存顺序与激活页签同步。
- **验证结果**：`uiux3-centers.spec.js` 的 LRU 与权限收回归一逻辑本地通过（断言更新为新默认 `orders` 与 LRU 顺序 `quotes,orders`）；`real-usage-11` 全部通过。

#### P1-8（未修复，限制）SQLite 本地并发下审计写入与业务请求锁竞争
- **业务中心/页面**：后端审计中间件 / 授权接口（SQLite 演示环境）
- **问题描述**：本机 SQLite（WAL）演示库在「PUT /grants 写授权 + 页面并发请求 + 403 越权审计写入」同时发生时，后续请求（含 `/api/auth/menus`）最长阻塞约 30s（`busy_timeout`），导致本地 E2E 多角色用例与权限收回归一用例偶发超时。
- **复现步骤**：运行 `creation-center.spec.js` 多角色用例或 `uiux3-centers.spec.js` 权限收回归一用例（本机 SQLite），在授权写入后页面并发请求全部挂起；后端日志出现 `写入审计日志失败：越权访问 ... BEGIN IMMEDIATE ... database is locked`。
- **实际影响**：仅 SQLite 本地/演示高并发；PostgreSQL 正式库使用独立审计连接池 + `pg_advisory_xact_lock`，不受影响；不产生错误业务数据。
- **根因**：SQLite 单写者模型下审计 `audit.record()` 使用独立连接执行 `BEGIN IMMEDIATE` 串行写哈希链，与业务写事务在库级写锁竞争。
- **修复方案（后续）**：SQLite 模式下审计写入改单写队列/与业务同事务提交，或演示环境禁用并发审计；生产强制 PostgreSQL。
- **验证结果**：将全部前端改动回退后仍可复现（确认属 main 既有问题）；CI 同用例通过。

#### P1-9 登记收款弹窗焦点在可筛选客户下拉时 Esc 无法关闭弹窗
- **业务中心/页面**：财务中心 → 应收与对账 → 登记收款弹窗（`Receivables.vue`）
- **问题描述**：收款弹窗的客户选择框为 `filterable` 的 el-select；当键盘焦点位于该选择框内时按 Esc，el-select 内部 `handleEsc` 会 `preventDefault + stopPropagation` 吞掉事件，弹窗级 Esc 关闭逻辑收不到按键，弹窗无法用 Esc 关闭（CI 首轮 E2E 在「创建中心→收款登记」流程复现，本地按同一流程稳定复现）。
- **复现步骤**：财务登录 → 创建中心 → 收款登记 → 手动新建 → 焦点在客户选择框时按 Esc → 弹窗不关闭（只能点击右上角关闭按钮）。
- **实际影响**：键盘用户无法用 Esc 关闭收款弹窗，与系统其他弹窗 Esc 关闭行为不一致。
- **根因**：Element Plus 可筛选 select 在输入框 keydown 中阻止 Esc 冒泡，el-dialog 依赖 document 级 Esc 监听失效。
- **修复方案**：`Receivables.vue` 弹窗打开后 `@opened` 聚焦客户选择框（键盘可直接输入搜索客户），并在弹窗根节点用 `@keydown.capture` 在捕获阶段兜底处理 Esc：下拉面板展开时先交给下拉框收起，下拉关闭时按 Esc 关闭弹窗。
- **验证结果**：本地复现脚本修复后 Esc 正常关闭并回到触发按钮；`creation-center.spec.js` 多角色用例（含「焦点在客户选择框 → Esc 关闭」断言）通过；`real-usage-11.spec.js` 6 passed。

> 另：CI 首轮 `document-global.spec.js` 的「采购订单录入工作区预选」用例因采购中心默认页签改为「采购订单」后，从 `?tab=orders` 跳到 `/#/purchase-center` 不再切换页签，已打开的录入工作区保持显示并遮挡中心级导入入口；已在该用例中显式点击「返回列表」关闭工作区后再使用中心级入口（断言未放宽），本地通过。

### P2（8 项，保留）

| 编号 | 业务中心/页面 | 问题描述 | 影响 | 根因 | 建议方案 | 状态 |
|---|---|---|---|---|---|---|
| P2-1 | 生产中心/财务中心/仓储中心 | 生产 16 页签、财务 9 页签，命名存在重叠（入库单/采购入库/入库结算明细） | 新员工需记忆页签位置 | 多轮迭代叠加，页签未合并 | 合并命名/按业务域重排（生产已分组折叠） | 保留 |
| P2-2 | 经营看板 | 单页首屏约 8 个并发请求 | 请求偏多 | 指标卡各自调用接口 | 合并聚合接口或按需加载 | 保留（P95 均 <40ms） |
| P2-3 | 企业初始化 | 22 步向导与三处导入入口（初始化/智能单据/数据交换）概念重叠 | 新企业不清楚从哪导入 | 历史功能叠加 | 统一导入入口与向导步骤合并 | 保留 |
| P2-4 | 销售订单 | 手工建单严格预留 vs 文件识别欠货双口径缺少引导文案 | 销售不知如何欠货接单 | 规则有意区分但缺提示 | 库存不足提示中引导上传订单文件走欠货确认 | 保留 |
| P2-5 | 生产（旧 `/production` 入口） | 旧入口仍保留，完工校验弱于新工作区 | 兼容期绕过风险 | 兼容保留 | 旧入口完工前增加报工校验或下线 | 保留 |
| P2-6 | BOM 工作台 | 版本对比中替代料显示「待核实」 | 版本对比信息不完整 | 对比逻辑未展开替代料 | 对比视图展示替代料差异 | 保留 |
| P2-7 | 财务中心 | 深度报表指标到单据钻取有限 | 需手动跳转查明细 | 报表未统一带下钻参数 | 指标卡带筛选跳明细 | 保留 |
| P2-8 | 库存中心/创建中心 | 库存期初仅支持智能文档导入（无手动新建） | 无法手工录入期初 | 既有产品边界 | 已如实标记，不伪造入口 | 保留 |

---

## 3. 测试与验收证据

| 类别 | 结果 |
|---|---|
| 新增岗位级 E2E（`real-usage-11.spec.js`，真实后端 + Vite） | **6 passed** |
| 导航中心回归（`navigation-centers.spec.js` + 新增用例） | 11 passed |
| 创建中心回归（`creation-center.spec.js`） | 10 passed + 1 例受本机 SQLite 锁等待阻塞（CI 通过） |
| UIUX3 中心回归（`uiux3-centers.spec.js`） | LRU/分组用例通过；权限收回归一用例本机受同一锁等待阻塞（CI 验证） |
| 后端一致性/并发/幂等/财务/质量（7 文件） | 28 passed |
| 后端创建中心/权限/权限矩阵（3 文件） | 19 passed |
| 前端 ESLint（改动文件） | 通过（exit 0） |
| 前端构建 `npm run build` | 成功（24.25s） |
| CI（GitHub Actions） | 见 PR #126 checks（后端 SQLite / PostgreSQL / 前端构建 / Playwright E2E） |

---

## 4. 修改文件清单

**后端**
- `backend/app/routers/partners.py`：`/api/suppliers/all` 读权限扩展（`supplier:view` / `inbound:view` / `purchase:receive`，显式 deny 优先）
- `backend/app/nav_mapping.py`：待办审批 permissions 扩展到全部单据审批权限
- `backend/app/nav.py`：待办审批 `perms_any` 同步扩展
- `backend/app/services/creation_center.py`：`receivable_payment` 改为手动可用（`manualSupported=True`、`quickCreate=True`）
- `backend/tests/test_creation_center_registry.py`：更新断言（全部动作可用 + 收款登记路由/查询参数）

**前端**
- `frontend/src/views/BusinessCenterTabs.vue`：`defaultTab` 支持、默认回退、URL 同步串行化与重调度、点击即时 LRU
- `frontend/src/views/SalesCenter.vue` / `PurchaseCenter.vue`：默认页签 `orders`
- `frontend/src/utils/roleWorkbench.js`：仓库/仓库管理员入口修正；质检入口与质检待办
- `frontend/src/views/MyWorkbench.vue`：加载质检总览并传入待办生成
- `frontend/src/views/Receivables.vue`：登记收款客户选择器、`?new=1`、余额自动带出
- `frontend/src/views/Inbound.vue`：下拉加载失败降级
- `frontend/e2e/real-usage-11.spec.js`：新增岗位级 E2E（6 用例）
- `frontend/e2e/creation-center.spec.js`：收款登记能力断言与流程（含焦点在客户选择框时 Esc 关闭弹窗）
- `frontend/e2e/document-global.spec.js`：采购订单录入工作区在默认页签改为 orders 后显式返回列表再使用中心级导入入口
- `frontend/e2e/uiux3-centers.spec.js`：新默认页签与 LRU 断言

**文档（9 份）**
- `docs/reports/REAL_USAGE_11_PAGE_INVENTORY.md`
- `docs/reports/REAL_USAGE_11_ROLE_SIMULATION.md`
- `docs/reports/REAL_USAGE_11_UI_AUDIT.md`
- `docs/reports/REAL_USAGE_11_UX_AUDIT.md`
- `docs/reports/REAL_USAGE_11_BUSINESS_GAP.md`
- `docs/reports/REAL_USAGE_11_DATA_CONSISTENCY.md`
- `docs/reports/REAL_USAGE_11_PERFORMANCE.md`
- `docs/reports/REAL_USAGE_11_E2E.md`
- `docs/reports/REAL_USAGE_11_FINAL_REPORT.md`

---

## 5. 上线限制

1. **正式环境必须使用 PostgreSQL**（项目硬约束）；SQLite 仅用于开发/本地演示，P1-8 的并发审计锁竞争只在 SQLite 演示环境出现。
2. 本地 SQLite 演示环境不建议做高并发授权变更 + 大量页面并发请求的压力测试。
3. 保留的 P2 项（生产/财务页签命名、看板并发请求、初始化向导整合、旧 `/production` 入口等）不影响已验证的核心业务闭环。
4. 本次未更新 Release、未生成安装包、未操作生产数据库；未执行 Windows 7 / Chromium 108 专项测试，未新增 Win7 兼容代码或降级依赖。
5. 最终状态：**READY WITH RESTRICTIONS**（核心岗位与关键业务闭环通过；存在上述明确限制，不影响已验证范围内的核心业务）。
