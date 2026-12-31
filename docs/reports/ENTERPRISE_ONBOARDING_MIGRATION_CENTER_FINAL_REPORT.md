# AI-ERP 企业初始化与历史数据迁移中心：最终交付报告

- 交付日期：2026-12-31
- 基线 main：`684ef9371120359e274d045774b29612d0e2e5a0`
- 分支：`feature/enterprise-onboarding-migration-center`
- PR：#116 https://github.com/hukun2005/ai-erp/pull/116
- 详细审计：`docs/reports/ENTERPRISE_ONBOARDING_MIGRATION_CENTER_AUDIT.md`
- 约束遵循：未重复开发 OCR/文档导入；未绕过权限；未直接改库存汇总表；未生成未经确认的财务凭证；未将历史档案当正式业务重放；未自动合并 PR；未更新 Release 或生成安装包；未执行 Win7/Chromium 108 专项。

## 1. 最新 main SHA

`684ef9371120359e274d045774b29612d0e2e5a0`（本次分支基线，开发前已同步；PR 创建时的 main 以 PR 页面为准）。

## 2. 仓库审计结果

- 已有初始化向导（22 步）、数据交换（期初商品/客户/供应商）、智能单据导入与 OCR、AI 模型网关、重复单据识别、自动工作中心、库存/财务正式服务。
- 审计时仅开放 PR #83（open-api 平台相关，与本次任务无关），CI 成功；工作区无未提交修改。
- 缺失企业级初始化状态机、迁移批次、模板中心、AI 迁移计划、历史档案/业务衔接模式、财务科目期初确认与冲销、迁移回滚与恢复、首次登录引导与初始化报告，本次全部补齐。
- 完整清单见审计报告。

## 3. 多租户架构审计结果

- 当前为**单企业部署**：业务主表无 `tenant_id`，没有全业务行级隔离；`User.tenant_id` 默认 `default`；`DataScopeRule` 属于数据范围控制，不等同于多租户。
- 本次不虚构多租户：新增初始化与迁移域（初始化状态/状态日志/批次/批次行/映射方案/科目期初/历史档案/文件目录）按 `tenant_id` 强制隔离，跨租户访问返回 404；界面与报告展示 `tenant_note`，如实披露单企业部署限制。
- 真正多租户改造需覆盖全部业务表、服务、异步任务、缓存、报表与文件访问，属于独立架构专项。

## 4. 已复用的原有导入能力

- `services/doc_import/security.py`：文件类型识别、CSV 解码、文件名清理、SHA-256 指纹、大小限制、文件头与 zip 炸弹检查。
- `services/doc_import/mapping.py` 与 AI 网关：规则映射 + 可选 LLM 映射通道（`ai_task_router` / `ai_legacy`），LLM 置信度封顶 0.85 强制人工确认。
- `services/stock.py`：期初库存通过 `apply_stock_change` 生成库存流水，写入 `StockReservation`。
- `services/gl.py`：复用科目表、凭证表、期间与借贷平衡规则，新增期初凭证过账/冲销函数。
- 保留旧 `SetupCenter` 初始化向导、`DataExchange` 数据交换、既有智能单据/OCR/自动工作中心；旧入口未删除，并在新中心提供跳转。

## 5. 新增的初始化模块

- 后端：`services/onboarding/engine.py`、`routers/onboarding.py`、模型 `EnterpriseOnboarding` / `OnboardingStatusLog`。
- 状态与阶段：初始化状态机、阶段跳过规则、核对清单、真实数据质量评分、下一步建议、状态日志、初始化报告。
- 前端：`EnterpriseOnboarding.vue`（顶部企业名/状态/进度/顾问入口；左侧阶段导航；右侧阶段工作区；侧边导入记录/风险提示/帮助；批次详情/映射/预览/结果/回滚；报告对话框）。
- 首次登录引导：`Dashboard.vue` 新增欢迎卡片「欢迎使用 AI-ERP」，展示进度、已完成/待完成、导入批次、风险、下一步与「开始企业初始化」，提供从零开始、导入 Excel/CSV、从其他 ERP 迁移、暂时跳过部分步骤入口；ACTIVE 后不再显示（含 KeepAlive 激活刷新）。
- 入口：经营看板首次登录引导、左侧「企业管理 → 企业初始化与数据迁移」、系统管理中心「初始化与数据迁移」页签、数据交换页快捷入口。

## 6. 新增的数据迁移服务

- `services/onboarding/templates.py`：19 类模板、版本、字段说明、必填、类型、示例、依赖、注意事项；导出 xlsx（数据表 + 填写说明表）。
- `services/onboarding/parser.py`：xlsx/csv 流式解析、标题行识别、单列 CSV 兼容、表头去重、20 万行扫描上限。
- `services/onboarding/mapping.py`：表头标准化、规则/别名/相似度匹配、LLM 可选推荐（低置信度需人工确认）、业务实体推断、依赖关系定义。
- `services/onboarding/importers.py`：客户/供应商/商品/物料/仓库/库位/BOM/库存期初/销售/采购/生产/应收应付/科目期初/预收预付导入器；高频主数据批量事务快路径与查询缓存。
- `services/onboarding/engine.py`：状态机、上传、批次、文件指纹与业务去重、请求键幂等、保存点预览校验、分批导入、失败行、暂停/恢复、后台任务、错误报告、财务确认、受控回滚、AI 迁移计划、初始化报告。
- `services/gl.py`：`post_opening_voucher`、`reverse_opening_voucher`。

## 7. 数据库迁移清单

沿用项目现有自动建表机制（`Base.metadata.create_all` / `ensure_schema`），无手工 Alembic 脚本。新增表：

| 表 | 作用 | 关键约束 |
|---|---|---|
| `enterprise_onboarding` | 企业初始化状态、基础信息、跳过步骤、启用人/时间 | `tenant_id` 唯一 |
| `onboarding_status_logs` | 状态变更操作人/时间/原因 | 按 `tenant_id` |
| `migration_batches` | 迁移批次与文件指纹/映射/状态/计数/回滚信息 | `batch_no` 唯一；`request_key`、`dedup_lock_key` 局部唯一索引 |
| `migration_batch_rows` | 逐行成功/失败/跳过结果、原因、实体关联 | 按批次/租户 |
| `migration_mapping_profiles` | 租户字段映射方案版本 | `(tenant_id, import_type, name)` 唯一 |
| `opening_account_balances` | 科目期初草稿/确认/冲销 | `(tenant_id, account_code, period)` 唯一 |
| `migration_archive_records` | 历史档案记录 | 按租户/批次 |

兼容性：全部为新表，不改既有业务表结构与数据；历史数据不受影响。

## 8. 企业初始化状态流转

状态：`NOT_STARTED` → `IN_PROGRESS` → `WAITING_REVIEW` → `READY` → `ACTIVE`，异常支持 `FAILED`、`ROLLBACK_PENDING`。

- 每次状态变更写入 `onboarding_status_logs`，记录操作人、时间、原因。
- `WAITING_REVIEW` / `READY` / `ACTIVE` 前执行阻断检查（存在错误阻断项时禁止启用）。
- 正式启用后禁止随意修改企业基础信息；首次登录引导不再出现；仍允许通过受控迁移中心增量导入。
- 跳过步骤仅允许 `master_data`、`inventory_opening`、`history`、`finance_opening`；关键前置（如 `profile`）不可跳过；跳过不绕过库存/财务正式业务前置条件。
- 回滚失败或引用阻断时批次与初始化状态进入 `ROLLBACK_PENDING`，并出现在核对清单阻断项。

## 9. 支持的导入文件和模板

文件格式：`.xlsx`、`.csv`（UTF-8/UTF-8 BOM，安全白名单、大小限制、文件头/压缩炸弹检查、公式注入防护导出）。

模板（19 类，版本化，升级保持历史版本兼容）：

客户、供应商、商品、物料、仓库、库位、BOM、库存期初、销售订单、销售订单明细、采购订单、采购订单明细、生产订单、生产领料/退料/完工、应收账款期初、应付账款期初、会计科目期初余额、预收款期初、预付款期初。

每个模板提供字段说明、必填、类型、示例、关联字段、导入注意事项与依赖模板。

## 10. AI 识别和映射能力

- 文件类型/工作表/表头/字段/类型/日期数字格式由解析器与映射模块识别，返回推断业务实体与置信度。
- 自动映射返回目标字段、原始字段、置信度、来源（规则/别名/相似度/AI）、是否需要人工确认、未映射列与缺失必填字段。
- 低置信度映射（含 LLM 推荐，置信度封顶 0.85）必须人工确认；前端可编辑映射、切换导入类型/数据模式/工作表并重新生成预览。
- 多文件关联识别：基于客户名称、供应商名称、商品 SKU 与文件样本/数据库真实资料比对，提示缺失关联与匹配数量。
- AI 迁移计划：文件清单、推荐依赖顺序、缺失资料、重复资料、字段映射与异常、迁移风险等级与原因、推荐处理步骤、AI 操作边界说明。
- AI 仅识别/解释/推荐/分析/生成计划与预览，不确认库存、不过账财务、不覆盖正式数据、不绕过权限审批、不删除原始文件。

## 11. 重复导入识别机制

- 文件级：SHA-256 指纹 + 租户 + 导入类型 + 数据模式，同文件重复上传生成 `DUPLICATE` 批次并禁止导入（强制导入可创建批次但业务唯一键仍跳过已有数据）。
- 请求级：`request_key` 幂等返回同一批次；数据库唯一索引防并发重复提交。
- 业务级：客户名称、供应商名称、商品 SKU、单据编号、BOM 编号、已有库存余额、科目期初 `(租户+科目+期间)` 等唯一键去重；不同文件相同业务数据跳过已有记录。
- 不同文件内容：仅文件名相同不判重，按指纹与业务内容分别判断。
- 回滚：按未提交/已提交未引用/已产生库存流水/已产生财务凭证/被引用分类处理；库存反向流水并释放预留冻结，财务生成冲销凭证并作废原凭证，被引用数据禁止删除并阻断回滚。

## 12. 历史档案和业务衔接模式实现情况

- **历史档案模式（archive）**：保留原单号与历史日期，创建历史销售/采购/生产订单并写入 `MigrationArchiveRecord`，备注标注 `[迁移历史档案]`；不扣库存、不生成财务凭证、不重走审批；生产领料/退料/完工记录仅支持档案模式。
- **业务衔接模式（connect）**：仅允许未完成状态（草稿/待确认/已确认等；生产 released/in_progress），校验客户/供应商/商品/BOM/仓库与已交付、已收货、已退货、剩余数量；按剩余数量映射正式未完成单据；不重复执行历史库存与财务动作；已完成单据拒绝导入。
- 界面明确区分两种模式并展示说明；批次记录数据模式。

## 13. 库存期初业务实现情况

- 不直接更新库存汇总表：调用 `stock.apply_stock_change` 生成期初库存单据关联与库存流水（`biz_type="期初库存"`、`ref_no=批次号`），并同步冻结数量、创建 `StockReservation(order_type="opening")` 记录预留。
- 校验仓库/库位/商品、批次管理商品必填批次、数量 > 0、可用/冻结/预留关系、库存成本与金额推导；缺少成本或批次明确失败提示，不编造历史成本。
- 已有库存余额拒绝重复导入，防止重复增加库存。
- 回滚：释放预留与冻结，通过反向库存流水（`biz_type="期初库存回滚"`）冲回，库存汇总与流水保持一致。

## 14. 财务期初实现情况

- 科目期初先保存为 `OpeningAccountBalance` 草稿，不直接生成凭证；校验科目存在（不存在则先加载系统预置科目，不编造科目）、期间格式、借贷非负、辅助核算客户/供应商存在、整批借贷平衡。
- 应收/应付期初写入 `OpeningBalance`；预收/预付映射到 2203/1123 科目期初草稿并带客户/供应商辅助核算，需与科目期初一并确认。
- 财务权限人员确认（`onboarding:finance`）后按期间汇总草稿再次校验借贷平衡，调用 `gl.post_opening_voucher` 生成 `source_type="opening"` 正式凭证；重复确认幂等返回。
- 回滚已确认批次：调用 `gl.reverse_opening_voucher` 生成 `opening_reversal` 冲销凭证并作废原凭证，同凭证行置 `rolled_back`；草稿直接删除。
- 财务期初确认、回滚均写审计日志并记录操作人。

## 15. 权限和租户隔离测试

- 新增权限：`onboarding:view`、`onboarding:import`、`onboarding:inventory`、`onboarding:history`、`onboarding:finance`、`onboarding:review`、`onboarding:activate`、`onboarding:rollback`；后端逐接口校验，前端仅做展示控制。
- 角色：admin 全部；finance 增加 view/finance/review；warehouse 增加 view/import/inventory/history；sales 无权限。
- 后端测试覆盖：sales 访问 403；finance 可查看与财务确认但上传历史销售 403；跨租户批次详情/导入 404，租户状态与计数独立；文件按租户存储。
- E2E 测试 5 验证：销售角色 403、财务角色财务可访问但历史越权 403、独立租户 B 批次对默认租户 404、租户 B 可访问自身批次、默认租户批次计数不被污染。
- 前端回归 `uiux-tabs-permission.spec.js` 4/4 通过，权限导航未被绕过。

## 16. 大数据导入测试

实测环境：后端本地 SQLite 临时库，真实完整链路（上传解析 + 预览校验 + 正式导入 + 逐行结果落库），客户 CSV 真实写入：

| 行数 | 上传+分析 | 正式导入 | 结果 |
|---|---|---|---|
| 1,000 | 0.05s | 0.31s | COMPLETED 1000/1000 |
| 10,000 | 0.07s | 3.39s | COMPLETED 10000/10000 |
| 50,000 | 0.12s | 23.73s | COMPLETED 50000/50000 |

机制：流式解析、分批 200 行提交、高频主数据批量事务与查询缓存、后台任务 `background=true`、`stop_after_rows` 中断恢复、失败行落库、并发/重复任务唯一约束。性能数据来自真实执行，不使用前端模拟进度。

## 17. 全链路 E2E 测试

新增 `frontend/e2e/enterprise-onboarding.spec.js`（独立临时数据目录，5 个串行场景全部通过，1.0m）：

1. 新企业管理员首次登录展示「欢迎使用 AI-ERP」引导 → 进入中心 → 开始初始化 → 保存企业基础信息 → 系统管理中心第二入口 → 下载客户模板（xlsx）。
2. 上传客户 CSV → AI 自动识别字段与置信度 → 预览显示重复客户跳过 → 人工确认映射 → 正式导入 → 重复上传同文件识别为重复文件并禁止导入 → 未知表头文件人工选择类型/字段映射后导入。
3. 导入商品 → 多级 BOM → 库存期初 → 历史档案销售订单 → 应收期初 → 科目期初 → 借贷平衡 → 财务确认生成期初凭证 → AI 迁移计划关联检查（客户/商品可关联）。
4. 通过 API 模拟导入中断（前 10 行暂停）→ 界面恢复导入完成 30 行 → 生成并导出初始化报告 → 管理员确认正式启用 → 返回经营看板首次引导不再出现。
5. 权限校验（销售 403、财务历史越权 403）与跨租户隔离（租户 B 批次默认租户 404/不可导入，租户 B 自身 200）。

覆盖任务书 20 项 E2E 场景：首次登录、进入中心、下载模板、上传客户、自动识别、人工确认映射、重复客户、正式导入、导入商品、多级 BOM、库存期初、历史销售、应收期初、关联检查、初始化报告、确认启用、重复上传识别、重复数据识别、导入中断恢复、跨租户隔离。

其他回归：`uiux-tabs-permission.spec.js` 4/4、`uiux3-centers.spec.js` 6/6、既有导航/初始化向导/角色导航回归通过；前端 `lint`、`typecheck`、`test:unit`（21 个既有单元测试）、`build` 全部通过。

后端测试：`test_onboarding_unit.py` 5 个单元测试通过；`test_enterprise_onboarding.py` 12 个集成测试通过（合计 17 个，覆盖指纹/解析/映射/标准化/重复检测/幂等/关联/BOM 循环与单位换算/库存期初/财务期初/租户隔离/权限/回滚/暂停恢复/后台任务/错误报告/性能基线）；定向回归 `test_center_auto_permissions.py`（9）、`test_rbac_dynamic_nav.py`、`test_pr09_permission_matrix.py`、`test_pr17_setup_center.py`、`test_pr07_finance_precision.py`（合计 23）全部通过。

## 18. 尚未支持的数据类型

1. 旧版二进制 `.xls`、`.doc`、PDF、图片、OCR 单据不直接在企业初始化中心导入（仍走既有智能单据中心/OCR 能力，未重复开发）。
2. 压缩包批量导入未开放。
3. 生产领料/退料/完工记录仅支持历史档案模式，不支持业务衔接重放。
4. 历史业务仅支持销售/采购/生产订单及明细、生产领料/退料/完工记录；其他旧 ERP 单据（如历史调拨、盘点、质检单、发票）未纳入。
5. 未提供针对金蝶/用友/SAP 等旧 ERP 的专用 API 连接器，当前通过 Excel/CSV 模板迁移。
6. 全业务表多租户隔离未实现（仅新增迁移域租户隔离）。
7. 模板导出为 xlsx；未提供 Word/PDF 模板。

## 19. 尚未解决的问题与风险

1. 系统整体仍是单企业部署；业务主表未按租户隔离，本次已在 UI 与报告如实披露，不能宣称全业务多租户已完成。
2. 后台导入任务当前使用应用内 `BackgroundTasks` 与数据库 `SessionLocal`；生产多进程/多实例部署建议替换为可靠任务队列并加分布式锁，当前依赖批次状态与唯一索引防重复。
3. 分组类型（BOM、销售/采购/生产订单）中断演练暂不支持按组截断，分组导入整批执行以保证组内引用一致；单行主数据支持 `stop_after_rows` 中断恢复。
4. 50,000 行性能数据基于本地 SQLite；生产 PostgreSQL/MySQL 与更大规模（百万级）仍需在目标环境压测与调优。
5. AI 字段映射在未配置模型时使用规则/别名/相似度；配置 LLM 时置信度封顶 0.85 并要求人工确认，LLM 输出质量仍受模型服务可用性影响。
6. 初始化报告当前提供界面展示与 JSON 导出，未生成 PDF/Word 版报告。
7. 复杂历史业务（部分交付、多次退货、多级 BOM 替代料历史消耗）仅做当前字段级校验，未做全历史事件流重建。

## 20. PR 链接及 CI 状态

- PR 链接：https://github.com/hukun2005/ai-erp/pull/116
- 代码提交：`567cc03`（基线 `684ef9371120359e274d045774b29612d0e2e5a0`）
- CI 运行：https://github.com/hukun2005/ai-erp/actions/runs/52998599960
- CI 结果（四项全部通过）：
  - 后端测试：pass（10m16s，全量测试包含新增单元/集成测试与金额字段审计基线更新）
  - 端到端验收（Playwright + 真实后端）：pass（18m25s，含新增企业初始化 5 个全链路 E2E 与全部既有 E2E）
  - 前端构建：pass（47s）
  - 桌面端配置检查：pass（13s）
- 合并策略：遵循用户要求**不自动合并 PR**，不更新 Release，不生成安装包；等待用户明确指令后再执行合并。

## 附：主要文件索引

- 后端：`backend/app/services/onboarding/`、`backend/app/routers/onboarding.py`、`backend/app/models.py`、`backend/app/services/gl.py`
- 前端：`frontend/src/views/EnterpriseOnboarding.vue`、`frontend/src/views/Dashboard.vue`、`frontend/src/api/index.js`、`frontend/src/router/routes.js`
- 测试：`backend/tests/test_enterprise_onboarding.py`、`backend/tests/test_onboarding_unit.py`、`frontend/e2e/enterprise-onboarding.spec.js`
