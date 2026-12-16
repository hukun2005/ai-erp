# AI-ERP PR #84 / #85 代码审查与安全合并顺序报告

> 审计基线：`main` `1168d2a`（2026-12-16）
> 审计对象：PR #84（`fix/setup-center-blank`，head `cd784b9`）、PR #85（`feat/navigation-centers`，head `6253e5b`）

## 1. 结论摘要

| 项目 | 结果 |
|---|---|
| PR #84 状态 | OPEN；base=`1168d2a`，head=`cd784b9`；GitHub 判定 CLEAN / MERGEABLE |
| PR #85 状态 | OPEN；base=`1168d2a`，head=`6253e5b`；GitHub 判定 CLEAN / MERGEABLE |
| 两 PR 共享文件 | 无 |
| 代码冲突 | 未发现；两个 PR 对 base 各自 `git merge-tree --write-tree` 成功 |
| 数据库迁移 | 两个 PR 均无数据库迁移 |
| API 兼容 | #84 仅收紧“必填初始化步骤不能跳过”；#85 改变 `/api/auth/menus` 与 `/api/access/catalog` 的页面 name，旧 URL 保留 redirect |
| 测试 | 两个 PR 各自全部 CI 检查通过 |
| 推荐顺序 | **先 #84，后 #85**；两者技术上可独立合并，先合并 P0 修复更利于回滚和验收 |
| 是否可以合并 | 两个 PR 均可合并；由用户决定，当前不自动合并 |

## 2. PR #84 审查

### 2.1 修改文件

| 文件 | 变化 |
|---|---|
| `frontend/src/views/SetupCenter.vue` | 修复 payload 双解包；增加加载/错误/空状态；补齐步骤展示与操作 |
| `frontend/e2e/setup-center.spec.js` | 新增 3 个真实后端 E2E |
| `backend/app/services/setup_center.py` | 禁止跳过必需的期初步骤与正式启用 |
| `backend/tests/test_pr17_setup_center.py` | 新增跳过门禁测试 |

### 2.2 业务影响

- 修复的是页面数据读取错误，不改变初始化步骤定义。
- 后端收紧“跳过”规则：期初库存、期初应收、期初应付、正式启用不允许 `skipped`。
- 旧 API 路径、参数、响应结构未改变；旧页面仍可调用。
- 未新增数据库表、字段或迁移。
- 原有 22 步和 `activation_required` 语义保留。

### 2.3 风险

- 页面在错误时仍显示标题和“未启用/加载失败”标签，但主体有明确错误提示，不会空白。
- 步骤上的“确认完成”与“跳过”会即时保存；页面没有独立草稿状态。
- 后端拒绝跳过必需步骤是预期的行为收紧，依赖旧行为的外部脚本需要调整。
- `ElMessage` 与 axios 拦截器可能对同一保存错误各提示一次，属于提示层问题，不影响数据正确性。

## 3. PR #85 审查

### 3.1 修改文件

- `backend/app/nav.py`：分组页面列表和 `PAGE_ACTIONS` 改为业务中心。
- `frontend/src/router/routes.js`：旧路由保留 redirect；新增 9 个中心路由；保留旧页 meta 兼容。
- `frontend/src/views/`：新增 `BusinessCenterTabs.vue` 与 9 个中心组件。
- `frontend/src/layouts/MainLayout.vue`、`frontend/src/stores/tabs.js`：内部标签变化同步当前页签路径，不新增一级页签。
- 测试：`backend/tests/test_access_control.py`、`frontend/e2e/navigation-centers.spec.js`、`frontend/e2e/decision-center.spec.js`。
- 报告：`docs/AI_ERP_PAGE_AND_FUNCTION_CONSOLIDATION_REPORT.md`。

### 3.2 重复代码分析

- `BusinessCenterTabs` 是统一容器，9 个中心只负责声明标签、组件和权限，没有复制原页面逻辑。
- 原页面组件仍被中心直接渲染，未复制列表、表单或详情组件。
- 旧路由重定向到中心，旧页面不再作为独立导航入口，但仍可直达兼容。
- 未新增新的生产/AI/财务 Service；本次是导航与权限展示层整合，不改变底层业务实现。
- 生产订单旧/新 API、AI 底层服务的重复仍存在，已在审计报告中列为后续独立 PR；不能通过隐藏菜单宣称服务已统一。

### 3.3 API / 权限影响

- `/api/auth/menus`、`/api/access/catalog` 的页面 `name` 从旧页面名变为中心名（如 `sales-orders` → `sales-center`）。
- 旧 URL（如 `/sales-orders`）仍可访问，由前端 redirect 到对应中心标签。
- 标签级权限过滤：`BusinessCenterTabs` 按 `perm/permsAny` 只渲染当前角色可见标签。
- 后端菜单与路由守卫仍按中心 `perms_any` 和动作权限控制；接口本身仍独立鉴权。
- 直接访问旧 URL 时，只要用户拥有该中心任一权限即可进入对应中心并只看到自己有权标签；没有数据范围扩大，但旧 URL 的页面级判断从“旧页面权限”变为“中心权限 + 标签过滤”，需要外部调用方知悉。
- 外部脚本若读取菜单 `page.name` 或按旧名字做权限判断，需要迁移；不能把本 PR 视为纯 UI 调整。

### 3.4 冲突与兼容性

- 两 PR 文件无交集；#85 修改路由后，#84 的 SetupCenter“前往处理”仍使用旧 route name，旧 route 保留 redirect，因此兼容。
- #85 未修改 SetupCenter 组件；#84 未修改导航。
- #85 未改变后端业务 API 路径；仅菜单/目录页面名变化。
- 无数据库字段、表、索引变化，无历史数据迁移。

### 3.5 风险

- 旧路由仍保留 meta，`visibleRoutes()` 仍能看到旧页面；侧栏通过后端菜单名过滤，旧页面不会显示。后续清理旧路由时必须同步检查 `defaultPath`、收藏、最近访问和历史页签。
- 中心内标签通过 query `tab` 同步，旧链接/刷新可恢复；`syncTabQuery` 只更新同一 route name 的页签路径。
- 中心可见性使用权限并集，标签负责细粒度裁剪；必须在每次权限变更后重新登录/刷新菜单验证。
- 生产/AI 服务统一未在本 PR 完成，不能将本 PR 的导航合并视为底层服务统一。

## 4. 合并顺序建议

### 推荐：`#84 → #85`

1. 先合并 #84：改动仅涉及初始化向导和启用门禁，范围小、回滚简单，所有 CI 通过。
2. 合并 #84 后重新检查 #85 的 mergeability；#85 与 #84 无文件冲突，路由 redirect 会兼容 SetupCenter 的旧 route name。
3. 再合并 #85：导航中心、权限标签过滤、旧 URL 兼容。
4. 合并 #85 后执行：
   - `/api/auth/menus` 管理员与销售/仓库/采购/财务角色核对；
   - 直接访问旧 URL（`/sales-orders`、`/finance`、`/inventory`、`/ai` 等）的 redirect；
   - 业务中心内部标签切换与刷新；
   - 初始化向导“前往处理”跳转到新中心。
5. 合并由用户执行；本轮不自动合并、不 force push、不删除分支。

### 备选：#85 → #84

技术上没有文件冲突，也可行；但不推荐，因为 P0 修复会被延后，且 #85 的审计报告引用 #84。若先合 #85，合 #84 前必须重新检查路由 redirect 与 SetupCenter 的跳转。

## 5. CI 证据

| PR | CI run | 结果 |
|---|---|---|
| #84 | [49789566159](https://github.com/hukun2005/ai-erp/actions/runs/49789566159) | 全部通过（后端 6m23s、Python 3.8 关键路径 37m18s、前后端构建、桌面配置、E2E 1m43s） |
| #85 | [49796910412](https://github.com/hukun2005/ai-erp/actions/runs/49796910412) | 全部通过（后端 10m26s、Python 3.8 关键路径 50m15s、前后端构建、桌面配置、E2E 1m46s） |

## 6. 结论

两个 PR 当前无文件冲突、无数据库风险、CI 全绿，均具备合并条件。推荐先合并 #84 修复 P0 空白问题，再合并 #85。合并后需要追加一次联合回归（重点是旧 URL、中心标签权限、SetupCenter 跳转）。

本报告不改变其他开放 PR #81/#82/#83，也不执行任何合并操作。
