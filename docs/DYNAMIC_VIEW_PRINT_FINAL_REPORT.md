# 企业级动态业务视图与打印配置中心 最终报告

分支：`feature/dynamic-view-print`
基线：`main` @ `865678f`（含 PR #20）
报告时间：2026-12-12

本报告只写已经落地并能给出证据的内容；未完成、未验证或有边界的地方单独列在
「未解决问题」，不做"已通过"式表述。

---

## 1. 审计结果（摘要）

完整审计见 [`docs/DYNAMIC_VIEW_PRINT_AUDIT.md`](DYNAMIC_VIEW_PRINT_AUDIT.md)。

- 列表/详情原本是硬编码 `el-table` 列，后端序列化一次返回全部字段，**没有字段白名单**。
- 唯一字段级能力是 `permissions.can_view_cost(role)`，其余字段对所有有模块权限的角色可见。
- 打印能力存在两套：智能单据中心（`services/document_center` + `DocumentTemplate` 系列）
  与旧式 `/{id}/print.docx`；渲染器 `services/pdf_render.py` 已支持 PDF 纸张/字号/水印/条码/签字栏。
- 权限体系为 `permissions.py` + `deps.require_perm`，`User` 原本没有租户/部门/岗位字段。
- BOM 主表/明细没有生产线、损耗率、工艺、材料总成本这些列；审批流只覆盖销售/采购/出库/退货/付款/领料/盘点。

结论：字段注册、四级视图、独立打印配置、字段级权限属新增能力；渲染、审批日志、
权限校验、AI 任务路由全部复用，不重复建设智能单据模板中心。

---

## 2. 架构设计

四层彻底分离，代码位置：

| 层 | 职责 | 实现 |
| --- | --- | --- |
| 业务数据层 | 真实业务数据 | `services/dynamic_view/service.py` 通过正式模型/序列化读取，打印也走这里 |
| 字段权限层 | 字段是否存在、六维权限 | `services/field_registry/service.py`（目录 + 基线 + 角色/用户权限行） |
| 动态展示层 | 列表/详情字段、顺序、宽度、分组、筛选、排序 | `services/view_config/service.py`（四级合并 + 锁定） |
| 打印配置层 | 打印字段、模板、版式、快照 | `services/print_center/service.py`（独立于视图） |

请求链路：

```
/api/dynamic-view/{module}      → 生效视图(四级合并) → 字段权限裁剪 → 业务取数 → cells/labels
/api/print-center/{data,pdf}    → 打印权限校验 → 业务服务重新读数 → pdf_render → 历史+快照
/api/view-config/*              → 视图 CRUD/默认/版本/恢复
/api/field-registry/*           → 字段目录/启停/字段权限/版本
```

关键隔离：页面配置与打印配置使用不同表、不同接口、不同字段集合；任一视图配置
被删除或字段被停用，打印仍按注册表与打印权限独立工作。

---

## 3. 数据库变化

新增 10 张表（`models.py` 末尾追加，`ensure_schema()` 的 `create_all` 自动建表）：

1. `business_field_definitions` 字段注册表
2. `business_field_permissions` 字段六维权限（角色/用户两级）
3. `business_field_registry_versions` 注册表变更留痕
4. `business_view_configs` 四级视图
5. `business_view_versions` 视图历史版本
6. `business_print_templates` 打印模板
7. `business_print_template_versions` 打印模板版本
8. `business_print_history` 打印历史
9. `business_print_snapshots` 打印快照
10. （审计稿中的 `business_view_assignments` 未单独建表：共享与默认由
    `is_shared` / `is_default` 表达，避免空表；如需"一人多视图分配"再补）

`users` 新增 3 列（`database._ensure_dynamic_view_columns`，老库 `ALTER TABLE` 补齐，
默认值与索引齐备）：`tenant_id`、`department`、`position`。

回滚：新表可整体删除，业务表未改动；`users` 三列为空默认值，回退旧版本不阻塞读写。

---

## 4. 字段注册结果

`services/field_registry/catalog.py` 登记 8 个模块、约 120 个字段，全部可在模型或
既有服务里找到来源：

| 模块 | 字段数 | 说明 |
| --- | --- | --- |
| BOM | 24 | 主表 + 明细 + 计算字段（材料总成本 / 单位材料成本） |
| 商品 | 16 | 含成本价/均价/售价（敏感） |
| 销售订单 | 32 | 含审批人/审批时间（来自 `approval_logs`） |
| 采购订单 | 24 | 含已入库数量、审批信息 |
| 库存 | 13 | 现存/占用/可用/在途/库存金额 |
| 生产工单 | 18 | 含 BOM 编号、工单成本（敏感） |
| 客户 | 10 | 信用额度敏感 |
| 供应商 | 8 | — |

与任务书示例的差异（**未虚构字段**）：

- BOM 无「生产线 / 损耗率 / 工艺要求」：不对 BOM 注册假字段；生产线属于生产工单
  （`production_orders.line_id`），已在生产模块真实登记相关字段。
- BOM 无审批流：不为 BOM 注册审批人/审批时间，界面不会出现永远为空的假审批信息；
  销售/采购的审批人取自真实 `approval_logs`（多条审批取最后一次通过记录）。
- 「材料总成本 / 单位材料成本」是计算字段（Σ 明细数量 × 物料成本，再按标准产出折算），
  `source` 明确标注 `computed`，不是数据库列。

同步策略：代码目录为唯一事实来源，启动或首次访问时幂等同步；已存在的记录只更新
结构型属性，不覆盖管理员改过的标签/说明/启停状态；目录中已删除的字段自动停用。

---

## 5. 四级视图与继承

- 层级：`enterprise` / `department` / `position` / `personal`，按
  「系统默认 → 企业 → 部门 → 岗位 → 个人」逐层合并。
- 合并规则：高层显式列出的字段前置并解除低层隐藏；宽度、详情分组按组 key 覆盖合并；
  筛选逐项覆盖；排序按最近一层提供的列表整体替换。
- 企业锁定字段（`locked_fields_json`）在最终列中强制保留，个人无法隐藏；锁定只允许
  企业管理员设置。
- 越权保护：个人只能写 `level_key = 自己用户名` 的配置；部门/岗位只有
  `view:config:manage` 且属于该部门/岗位（或企业管理员）才能维护；企业级只有管理员。
- 版本：每次保存前写 `business_view_versions` 快照，支持历史查看与恢复。
- 恢复默认：取消个人默认标记，回到上级继承结果，不删除已有命名视图。

---

## 6. 页面接入情况

| 模块 | 动态列表 | 动态详情 | 页面入口 |
| --- | --- | --- | --- |
| BOM | ✅ 已接入（`DynamicTableView.vue`） | ✅ 分组详情 + 明细表 | BOM 页新增"自定义显示 / 切换视图 / 恢复默认 / 打印"，并保留"经典视图"回退 |
| 销售订单 / 采购订单 / 库存 / 生产工单 | ✅ 后端 `/api/dynamic-view/{module}` 可用 | ✅ 后端可用 | ⏳ 前端页面尚未切换（第二批） |
| 商品 / 客户 / 供应商 | ⏳ 仅字段目录与视图配置 | — | — |

BOM 页面的回退：动态视图接口异常时组件提示"动态视图暂不可用"，可一键切换到经典
固定列页面；创建/编辑/删除仍走原有 BOM 接口（保存后会刷新动态表格）。

统一配置入口：`系统 → 个性化与显示配置`（`ViewConfigCenter.vue`），包含
字段目录、视图管理、打印模板、字段权限、AI 配置助手、打印历史 6 个标签。

---

## 7. 打印接入情况

- 与页面完全分离：`business_print_templates` 独立保存 `fields/ layout / options`；
  页面隐藏的成本字段，只要用户有打印权限即可打印（有测试覆盖）。
- 两种模式：不选模板 = 临时打印（每次重选字段）；保存模板 = 复用/复制/设默认/看版本。
- 版式：纸张 A4/A5、横纵向、份数、字号、水印、单号条码、企业名称、页脚、签字栏、Logo。
  Logo 只接受上传目录内的文件（路径穿越防护），渲染失败不影响打印。
- 数据来源：`/api/print-center/pdf` 由 `dynamic_view.load_record` 重新查询正式业务数据，
  不使用前端已加载内容；未审批/缺失字段显示为空或"—"，不编造。
- 留痕：每次生成 PDF 写 `business_print_history` + `business_print_snapshots`
  （字段、展示文本、状态、模板版本、操作人、SHA-256 数据哈希、`is_draft` 草稿标记），
  历史详情读取快照，业务数据后续变化不会改变归档内容（有测试覆盖）。
- 导出：新增 `/api/dynamic-view/{module}/export`（xlsx），只输出具备 `export` 权限的字段，
  与页面、打印同规则。

---

## 8. 字段权限与安全

六维权限：查看 / 修改 / 打印 / 导出 / 筛选 / 排序，`business_field_permissions` 支持
角色级与用户级；用户级只在角色级基础上收紧（逐项 AND），不会提权。

敏感字段系统基线（不可被企业配置突破）：

| 分组 | 需要的角色权限（任一） |
| --- | --- |
| cost | finance:view / purchase:view / inventory:view |
| price | sales:view / purchase:view / finance:view / inventory:view |
| finance | finance:view / ledger:view / payable:view |
| bank | bank:view |

后端强制过滤点：

- 字段目录接口（`/api/field-registry/fields`）按权限裁剪；
- 动态列表/详情（列与值都裁剪，`_values` 也不含无权字段）；
- 原生 BOM 列表/详情/当前 BOM（`field_service.narrow_record`，成本字段不出现在响应里）；
- 打印数据与 PDF（逐字段校验，越权字段直接 403 并列出字段）；
- 导出（只导出有 `export` 权限的字段）；
- AI 草稿（只把用户有权字段交给模型，返回结果再次过滤）。

租户隔离：所有新表带 `tenant_id`，查询显式过滤；`User.tenant_id` 默认 `default`。
测试用例人为写入 `tenant_id=other-tenant` 的企业视图，当前租户的生效视图不受影响。

AI 安全：任务 key `ai.view.config`，只做结构化草稿；模型不可用时返回
`manual_fallback=true`，手工配置不受影响（有测试覆盖）。

---

## 9. 测试情况（本地实际执行）

| 用例集 | 结果 |
| --- | --- |
| `tests/test_dynamic_view.py`（新增 11 个用例） | 11 passed |
| `tests/test_schema_migration.py` `test_py38_compat.py` `test_feature_parity.py` `test_ai_security.py` | 全部通过 |
| `tests/test_print.py` `tests/test_data_permission.py` | 全部通过 |
| `tests/test_e2e_business_flow.py` `tests/test_ai_assistant.py` | 23 passed |
| 前端 `npm run build` | 构建成功 |
| `scripts/check_py38_compat.py --verbose` | 通过 |
| 浏览器 E2E（`localhost:5173` + `uvicorn:8000`，登录 admin/admin123） | 3 步通过 |

浏览器 E2E 实际验证内容：
1. `系统 → 个性化与显示配置`：页面标题、6 个标签（字段目录/视图管理/打印模板/字段权限/AI 配置助手/打印历史）
   均渲染，字段目录表格首行为「BOM 编号」。
2. BOM 页面：显示「自定义显示（16 列）」按钮与 BOM 编号列（16 列来自注册表可用字段）；
   点击后抽屉列出全部字段（含「物料成本 敏感」「材料总成本 敏感」等敏感标记与上移/下移）。
3. 通过接口创建 BOM `BOM202612120001` 后，列表出现该行；点击「打印」弹出
   「打印配置 · BOM202612120001」，含「表头字段（16）」复选框组与「生成 PDF」按钮。

本地全量 `pytest -q` 执行到 37%（约 150+ 用例，全部通过）后因本机长时间无新增输出被手动
终止，完整覆盖以 PR CI 的 Linux 全量 job 为准（结果见第 11 节）。

未在浏览器里验证的部分：PDF 实际下载/打印预览（服务端 PDF 由 pytest 覆盖），
以及 Electron 桌面打印通道。

新增用例覆盖：注册表幂等同步、敏感字段对销售角色不可见、四级合并与锁定字段、
个人不能维护企业视图、切换命名视图生效、动态列表/详情字段裁剪、页面外字段在授权下可打印、
越权打印被拒（403 且给出字段名）、打印快照不随业务数据变化、模板版本/复制/删除、
字段权限收紧后生效视图即时变化、租户隔离、AI 无模型时降级。

---

## 10. 性能设计

- 字段目录、权限行、生效视图均有进程内缓存（TTL 30s + 写入即失效），缓存键包含
  字段目录指纹与配置版本号，避免逐字段查库。
- 列表取数按模块一次性 join/selectinload 关联（明细、商品、客户、供应商），
  审批人/审批时间批量一次查询，避免 N+1。
- 排序在数据库层完成（每模块声明可排序的列映射，只接受注册过的排序字段）。
- 分页默认 20，导出上限 2000 行。
- 未做压测：本轮没有大 BOM / 多租户并发的实测数据，见「未解决问题」。

---

## 11. PR 与 CI 状态

- 分支：`feature/dynamic-view-print`（在 `main` 之上追加式修改，未改他人代码）。
- PR：[#21](https://github.com/hukun2005/ai-erp/pull/21)。
- 提交：`8be724a` 后端 → `423514b` 前端 → `fc31858` 测试与文档 → `b8659ec` 视图切换修复。
- CI（run `48973510801`，commit `b8659ec`）5/5 通过：

| Job | 结果 | 耗时 |
| --- | --- | --- |
| 后端测试（Linux 全量） | ✅ pass | 6m44s |
| 后端测试（Python 3.8 / Win7 兼容关键路径） | ✅ pass | 13m24s |
| 前端构建 | ✅ pass | 24s |
| 前端构建（Win7 / Chromium 108） | ✅ pass | 27s |
| 桌面端双运行环境配置检查 | ✅ pass | 15s |

- `backend-win7` 关键路径用例集已加入 `tests/test_dynamic_view.py`，即在 Python 3.8 下也跑过
  本轮新增用例。
- 未执行任何强推、未绕过分支保护、未关闭/合并他人 PR。

---

## 12. 未解决问题

1. **多企业切换入口**：隔离机制（`tenant_id`）已落地并有测试，但当前部署仍是单租户，
   没有"企业 A / 企业 B"切换 UI 与租户管理页；要真正服务多企业需要接入租户登录上下文。
2. **其他模块页面接入**：销售、采购、库存、生产目前只有后端动态接口，前端仍是原固定列
   页面；商品/客户/供应商只有字段目录与视图配置。
3. **旧导出接口**：`inventory`、`payables`、`data_exchange` 的历史导出仍是角色级权限，
   未按字段过滤；统一到 `/api/dynamic-view/{module}/export` 需要逐个替换并回归。
4. **原生接口字段过滤仅 BOM**：销售/采购等原生列表接口仍返回全部字段（无字段级裁剪），
   需要按 BOM 的方式逐个接入 `narrow_record`。
5. **打印能力边界**：Electron/浏览器/PDF 三条通道中，本轮只验证了服务端 PDF 生成；
   桌面静默打印、打印机选择依赖 Electron 主进程能力，未做改动也未声称支持。
6. **Win7 实机**：没有 Win7 设备，仅通过 Python 3.8 静态检查与 3.8 关键用例保证语法与
   依赖兼容，不代表 Win7 实机验收。
7. **打印模板设计器的拖拽**：已支持字段选择、顺序/宽度/标题/对齐等配置存储与渲染，
   但没有实现可视化拖拽画布（当前为表单式配置）。
8. **性能压测**：缓存与批量读取已实现，但缺少大数据量/多用户并发的实测报告。

---

## 13. 后续建议

1. 接入租户登录上下文与租户管理页，把 `tenant_id` 从"字段存在"变成"请求级强制隔离"，
   并为跨租户读取补 404/403 审计。
2. 第二批页面接入：销售订单 → 采购订单 → 库存 → 生产工单，逐模块替换列表/详情并保留回退。
3. 把 `narrow_record` 推广到所有返回业务字段的原生接口，并给旧导出统一加字段白名单。
4. 打印模板设计器升级为可视化拖拽（左侧字段池、中间画布、右侧属性），复用现有
   `layout_json`（`widths/titles/align`）结构即可平滑扩展。
5. 为打印中心补"重新打印历史快照"能力（用存档数据重建 PDF），满足审计场景。
6. 增加 `tests/test_dynamic_view_perf.py`：构造大 BOM 与多用户并发，验证缓存命中率与
   P95 响应时间，并把结果写入本报告。
