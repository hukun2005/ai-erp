# AI-ERP 2.1 稳定性与企业级能力升级：开发前审计

- 审计基线：`origin/main` @ `fb8a1b3`（PR #21 已合并）
- 审计时间：2026-12-12
- 审计方式：阅读仓库真实代码与模型，未运行的结论一律标注「未验证」，不引用未实测数字。

本文件只回答一个问题：**2.1 的八个方向里，哪些已经存在、哪些只能扩展、哪些必须新增，以及边界在哪。**
后续每个阶段分支都以本文件为事实基础，报告中不重复声称已有能力。

---

## 0. 部署形态（决定隔离策略的前提）

| 事实 | 证据 | 对本次任务的影响 |
| --- | --- | --- |
| 产品以桌面端单企业独立部署为主（Electron + 本地 FastAPI + SQLite） | `desktop/`、`backend/app/config.py` 的 SQLite 默认配置 | 不做大规模多租户重写；隔离重点是「同一数据库内不同租户配置不可串读」以及「配置/打印/AI 任务必须带租户键」 |
| `User` 已有 `tenant_id` / `department` / `position`，默认 `default` | `models.py` 的 `User`、`database.py` 的 `_ensure_dynamic_view_columns` | 四级视图与字段注册表已按租户过滤，可继续复用 |
| 非配置类业务表（订单、库存、单据中心模板）没有 `tenant_id` | `models.py` 中 `DocumentTemplate`、`SalesOrder` 等 | 本阶段不伪造「业务数据已多租户隔离」；只在配置类数据上做严格隔离，并在最终验收中列为已知边界 |

---

## 1. 已有字段展示能力

- 字段注册中心：`backend/app/services/field_registry/`，目录 `catalog.py` 共注册 **16 个模块、290 个字段**（本机以 `catalog.fields_of()` 统计确认）。
- 字段元数据已包含：字段类型、分组、来源、敏感标记、列表/详情/打印/导出/筛选/排序能力、默认宽度与对齐。
- 字段权限：`business_field_permissions` + `permissions.SENSITIVE_BASELINE`（成本、价格、财务、银行、人事五组基线），企业配置只能在基线之上收紧。
- 前端：`components/DynamicTableView.vue`、`components/FieldConfigurator.vue`、`views/ViewConfigCenter.vue` 已接入 9 个业务页面。

**差距：**

1. `FieldConfigurator` 只能编辑列表列（顺序、宽度、固定、对齐、排序），**没有详情分组编辑器**；后端 `view_config._sanitize_payload` 已保存 `detail.groups`，但前端 `onSaveView` / `onDesignerSave` 都没有把 `detail` 传给接口，详情分组配置在 UI 上实际不可用。
2. 详情页分组展示由 `DynamicTableView` 渲染，但无法在配置中心调整分组名称、顺序、折叠状态。

**结论：** 动态字段的底座可复用；本阶段只补「详情分组可视化编辑 + 保存链路」，不重建字段注册表。

---

## 2. 已有打印功能

存在两套并存的模板/打印体系：

| 体系 | 模型 | 服务/路由 | 特点 |
| --- | --- | --- | --- |
| 智能单据中心（旧） | `DocumentTemplate`、`DocumentTemplateVersion`、`DocumentFieldMapping`、`DocumentPrintRecord` | `services/document_center/*`、`routers/document_center.py` | 以 Word/Excel/PDF 原始版式为中心，覆盖 18 类单据，**没有 `tenant_id`** |
| 打印配置中心（V2 新增） | `BusinessPrintTemplate(+Version)`、`BusinessPrintHistory`、`BusinessPrintSnapshot` | `services/print_center/service.py`、`routers/print_center.py` | 字段级打印、四级共享、版本、SHA-256 数据哈希、快照、草稿标记 |

已确认的打印能力：

- 打印数据从正式业务服务重新读取，不依赖页面已加载数据（`build_print_data`）。
- 每次打印写历史 + 快照，快照冻结字段展示文本，业务数据后续变化不影响归档。
- 字段打印权限在后端校验，越权字段直接拒绝（`test_dynamic_view.py::test_print_field_selection_and_permission` 已覆盖）。

**差距：**

1. 两套模板互不可见：打印配置中心看不到 `DocumentTemplate`，单据中心也看不到打印模板，用户不知道「同一单据有几套版式」。
2. 没有兼容迁移入口：旧模板无法转成字段级打印模板，只能人工重建。
3. `DocumentTemplate` 没有租户键，旧模板天然是「全库共享」；不能声称旧模板已按租户隔离。

**结论：** 本阶段新增**只读聚合 + 草案迁移**，保留旧表与旧接口不动；不删除、不重建、不做破坏性迁移。

---

## 3. 已有权限系统

- 角色：`admin / sales / purchaser / warehouse / finance`，权限 key 形如 `资源:动作`，`deps.require_perm` 统一校验。
- 数据范围：`data_scope` 为 `all / own`，未知角色按 `own` 失败关闭。
- 字段级：六维权限（查看/修改/打印/导出/筛选/排序）落在 `business_field_permissions`，并受系统基线约束。
- 配置级：企业/部门/岗位/个人四级，`_resolve_level` 校验层级维护权限；个人只能维护自己。

**差距：**

1. 字段六维权限虽已落库，但「修改权限」尚未接入写接口（当前只影响展示/打印/导出）。
2. 业务单据本身的跨租户越权测试只覆盖视图配置（`test_tenant_isolation_for_view_config`），AI 任务、打印历史、标签分配缺少同类用例。

---

## 4. 已有租户隔离方式

| 数据 | 是否按租户过滤 | 证据 |
| --- | --- | --- |
| 字段注册 / 字段权限 / 字段别名 | 是 | `field_registry/service.py` 全部查询带 `tenant_id` |
| 四级视图 / 视图版本 | 是 | `view_config/service.py` 使用 `field_service.tenant_of(user)` |
| 打印模板 / 版本 / 历史 / 快照 | 是 | `print_center/service.py` 每个读写都校验 `row.tenant_id` |
| 业务标签定义 / 分配 | 是 | `services/tags.py` 全部查询带 `tenant_id` |
| AI 自动化任务 / Outbox / 指标 | **否（硬编码 `default`）** | `services/autonomous/engine.py` 的 `create_task`、`emit`、`snapshot_metrics`、`metrics_history` |
| 自动化任务路由 | **否（列表/详情不按租户过滤）** | `routers/autonomous.py` 的 `list_tasks`、`get_task`、`list_outbox` |
| 智能单据中心模板/打印记录 | **无租户列** | `DocumentTemplate`、`DocumentPrintRecord` 模型 |
| 上传文件、知识库文件 | 无租户维度（按用户/业务单据目录存放） | `services/files.py` |

**结论：** 2.1 的 P0 隔离工作聚焦「AI 任务域」：把租户键打通到任务、Outbox、指标与路由查询，并补越权测试。
旧单据模板的租户缺口作为已知边界写入最终报告，不在本阶段改表。

---

## 5. 已有业务模块与字段结构

字段注册表覆盖 16 个模块：销售订单、采购订单、库存、生产工单、BOM、客户、供应商、商品、销售出库、采购入库、销售退货、采购退货、调拨、盘点、应收、应付。

字段来源均登记为真实来源（主表、明细表、关联表、审批记录、用户档案、计算服务），未接入的字段以 `status=pending` 展示且接口不返回，避免前端出现永远为空的假字段。

**差距：** 任务书要求「销售 24 字段逐一核实」，需要在最终报告中按真实注册表逐项核对，缺失字段如实标注，不虚构。

---

## 6. 已有模板中心

- 智能单据模板中心：18 类单据（`document_center/registry.py` 的 `DOC_TYPES`），支持上传、解析、字段映射、版本、范围、使用次数、打印记录。
- 打印配置中心：字段级模板、四级共享、版本恢复、打印历史与快照。

两套体系均为真实可用功能，**不得重复建设第三套**。

---

## 7. 可复用组件 / 需扩展服务 / 需新增模型

### 可复用

- `services/field_registry`：字段目录与六维权限是唯一字段白名单来源。
- `services/view_config`：四级合并、锁定、版本、推荐，直接复用。
- `services/print_center`：打印数据、快照、历史、PDF 渲染直接复用。
- `services/autonomous/engine.py`：状态机、租约、Outbox、重试已完整，只需补超时、死信、健康监控与租户参数。
- `services/document_center`：旧模板读取与解析结果直接复用，只读聚合，不改造其存储。

### 需扩展

| 服务 | 扩展内容 |
| --- | --- |
| `services/autonomous/engine.py` | 租户参数、任务超时回收、死信查询、健康指标 |
| `routers/autonomous.py` | 租户过滤、死信与健康接口 |
| `services/tags.py` | 批量打标/取消/替换，分配审计 |
| `components/FieldConfigurator.vue` | 详情分组编辑与保存 |

### 需新增

- 统一模板聚合服务（只读）：聚合两套模板并给出迁移草案，**不新增表**。
- 性能基准脚本：`backend/scripts/bench_perf_2_1.py`（真实执行后才写报告）。

本阶段**不新增数据库表、不改已有列**，全部通过现有模型与 JSON 字段完成，迁移风险为 0。

---

## 8. 数据库迁移方案

- 本轮不新增表、不新增列；沿用 `ensure_schema()` 的 `create_all` 与增量列补齐机制。
- 若后续需要给旧模板加租户列，必须走 `database.py` 的增量迁移函数并保留旧数据默认值 `default`，且先在 `test_schema_migration.py` 中覆盖。
- 回滚：代码回退即可，无数据破坏性变更。

---

## 9. 性能与兼容现状

- 已有 `backend/scripts/bench_perf.py`（2.0 基线）、`tests/test_concurrency.py`；2.0 报告规模为 5,000 订单 / 50,000 明细，不是 10 万级。
- 2.1 要求 10 万级数据实测：需要新脚本，且报告只写实测数字与环境，不写估算。
- Windows：CI 有 `backend-win7`（Python 3.8 关键路径）与 `frontend-win7`（Chromium 108 构建）两个 job；**没有 Windows 7 实机**，最终验收必须写「未完成」，不得声称实机通过。
- 本阶段不发布安装包。

---

## 10. 与其他开放 PR 的冲突风险

- 审计时 `gh pr list` 无开放 PR，工作区干净，基线为 `origin/main`。
- 本阶段分支只触碰：`services/autonomous/*`、`routers/autonomous.py`、`config.py`、新增测试、`docs/*`，与后续模板/字段分支无文件重叠。
- 若后续分支同时修改 `main.py` 路由注册，必须在合并前先 rebase，避免注册顺序冲突。

---

## 11. 本阶段实施清单（与最终报告一一对应）

1. AI 任务域租户隔离（任务创建、Outbox、指标、列表/详情/Outbox 接口、越权测试）。
2. 任务可靠性：全局超时回收、死信查询、健康指标、恢复与幂等测试。
3. 统一模板只读聚合与迁移草案（不删旧模板）。
4. 详情分组可视化编辑（配置器 + 保存链路）。
5. 业务标签批量操作与审计。
6. 10 万级性能实测与报告。
7. 最终验收报告，未完成项如实标注。
