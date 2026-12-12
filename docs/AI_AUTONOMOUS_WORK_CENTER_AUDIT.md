# AI 自动工作中心 V2 开发前审计

审计时间：2026-12-12
审计对象：`hukun2005/ai-erp`（本地 `main` @ `976ab85`，已包含 PR #19 AI 模型接入中心）
审计方式：本地仓库只读通读 + `gh` 查询远端状态。本文先于代码修改产出，作为后续 PR A–H 的实施依据。

## 0. 仓库与 CI 现状

| 项目 | 结论 |
| --- | --- |
| 最新 main | `976ab85 feat(ai): AI 模型接入中心…(#19)`，工作区干净 |
| 开放 PR | 无（`gh pr list --state open` 为空） |
| 正在运行的 CI | `main` 推送触发的 CI（run 48936444059）仍在进行；`feature/ai-model-center` 的 PR run（48934498145）同为历史 run，PR 已合并 |
| 失败测试 | 本地全量 319 passed（上一轮交付时）；本轮未发现新增失败 |
| 技术栈 | FastAPI + SQLAlchemy 2.0 + SQLite（WAL）+ Vue 3 + Element Plus；`ensure_schema()` 自动建表/补列 |
| 租户 | 当前为单租户部署；新增表统一带 `tenant_id`（默认 `default`）以便后续隔离 |

## 1. 已经实现的功能（可直接复用，禁止重建）

1. **销售订单业务闭环**：`routers/sales.py` 提供创建草稿、提交审批、多级审批、确认（信用校验 + 库存预留或直发出库）、完成、取消、打印。订单号 `gen_order_no(db, SalesOrder, "SO")`。
2. **库存预留**：`services/reservation.py` 的 `reserved_map / available_qty / reserve_for_order / release_for_order / consume_for_order`，可用量 = 现存量 − 活跃预留，整单预留、不产生半单。
3. **出库与发货**：`services/outbound.py` 按剩余未发数量建出库单，确认出库才扣库存、写 COGS、消耗预留。
4. **信用控制**：`services/credit.py`、`credit_policy.py`（block/warn 策略、超额特批）。
5. **多级审批**：`services/approval_flow.py`（条件规则、会签/或签、委托代理、`required_levels / perform_approval / describe`），`services/approvals.py` 记录审批轨迹，`approval_sla.py` 超时提醒/升级。
6. **生产协同**：`services/production_center/` 具备 MRP、工单创建（`orders.create_from_sales`）、销售需求分析（`orders.analyze_sales_order`）、排程（`scheduling`）、交期预测（`prediction`）、产能知识学习（`knowledge`/`analytics`）、异常（`exceptions`）。
7. **采购**：`routers/purchase.py` 采购单草稿/提交/审批/收货，入库走正式库存服务。
8. **智能文档导入**：`services/doc_import/` 支持 `.docx/.doc/.xlsx/.xls/.csv`，包含类型判定（扩展名 + 文件头双检）、ZIP Bomb 防护、路径穿越防护、多工作表/多表格片段、字段映射（规则 + AI）、主数据匹配、行级校验与预览；后台线程处理任务。
9. **OCR / 单据识别**：`services/document_center/ocr.py` 的 `recognize()` 覆盖 PDF 文本层、DOCX/XLSX、图片（视觉模型优先、Tesseract 兜底），输出 `fields/items/raw_text/quality/status`。
10. **通知**：`services/inbox.py` 站内消息（按权限反查用户）、`services/feishu.py` 飞书卡片、`notify_config.py` 配置与就绪判断。
11. **自动化规则**：`services/automation.py` 规则 = 触发条件 + 动作，目前只有「库存低于安全线 / 售罄 / 应收逾期 / 客户不活跃」× 「生成采购草稿 / 飞书通知」，附 `AutomationRun` 执行记录。
12. **调度器**：`scheduler.py` 进程内 asyncio 周期任务（库存巡检、效期巡检、自动化求值、审批超时、自动备份）。
13. **AI 能力底座**：`services/ai_service.py`（问答 + 工具循环）、`services/ai_audit.py`（L1–L3 动作分级 + 幂等 + `AiActionLog`）、`ai/tools/registry.py`（工具注册 + 权限 + 参数校验 + 审计）。
14. **AI 模型接入中心**：`ai_models/`（加密 Key、SSRF 防护、能力探测、任务路由、预算、用量、主备切换）+ 15 个接口 + `AiModelCenter.vue`；`router.run(db, task_key, ModelRequest)` 已具备「能力匹配 + 预算拦截 + 主备切换 + 失败不抛异常」。
15. **审计与备份**：`audit.record(...)`、`AuditMiddleware`、`services/backup.py`。
16. **前端骨架**：`router/routes.js` 自动生成菜单（`meta.perm/group/title/icon`）、`api/http.js` 统一客户端、`AiModelCenter.vue` 提供页内 `el-tabs` + 抽屉 + 权限隐藏的成熟范式。

## 2. 部分实现的功能（需扩展，不重建）

| 能力 | 现状 | 缺口 |
| --- | --- | --- |
| 自动化规则 | 规则求值 + 两种动作，同步执行 | 无任务状态机、无重试/租约/幂等键、重启丢失执行上下文 |
| 调度器 | 单进程 asyncio | 多 worker 会重复执行；无任务恢复；无心跳 |
| 审批 | 业务单据级多级审批 | 自动化任务无「待审批」状态与审批后继续执行 |
| 通知 | 站内 + 飞书即时发送 | 无发送状态、失败重试与投递记录 |
| OCR | 能识别字段/明细 | 无字段级溯源（页码/单元格/原始值/置信度）落库；TIFF/多页未显式声明 |
| 文档导入 | 面向主数据/单据批量导入 | 无客户订单「收件箱」语义：无文件类型判定（询价/修改/取消）、无重复检测、无待确认状态机、无客户商品编码映射 |
| AI 审计 | L1–L3 针对 AI 聊天动作 | 与企业自动化等级 L1–L4 未打通 |
| 生产协同 | `create_from_sales` 已存在 | 销售确认后没有自动触发，也没有跨模块编排 |
| 销售订单 | 创建/确认完整 | 创建逻辑写在 router 内，其他模块无法安全复用；订单无客户订单号/来源文件字段 |

## 3. 尚未实现的功能

1. 统一**持久化任务执行引擎**：状态机、步骤、租约、心跳、超时、重试、幂等、失败隔离、并发控制、恢复、取消、人工接管。
2. **Transactional Outbox**：正式业务数据提交后可靠入队，避免「订单已建、工作流永久丢失」。
3. **AI 自动工作中心**统一前端入口（10 个页内标签，不新增大量左侧导航）。
4. **客户销售订单智能收件箱**：多格式上传、文件类型判定、字段级溯源、客户/商品匹配、重复检测、价格/库存/交期校验、待确认订单。
5. **销售人员强制确认机制**：未确认不得建正式订单、修改留痕、确认时重新校验、版本关系、取消不删历史。
6. **跨模块自动推进编排**：库存充足/可采购/需生产/需调拨四种方案的确定性判定与任务生成、采购草稿、生产工单、调拨建议、全链路跟踪。
7. **AI Task Planner**：LLM 只产出结构化计划，确定性引擎执行，禁止 LLM 直接写库。
8. **L1–L4 自动化权限策略**与高风险审批拦截。
9. **异常中心 + 低风险自动纠错**（修复前后快照、禁止静默修改正式数据）。
10. **客户订单知识学习**：客户商品编码映射、单位换算、交货要求模板、版本与回滚、客户隔离。
11. 通知**发送状态与重试**。

## 4. 现有功能存在的问题

1. `scheduler.py` 是进程内 asyncio：多进程部署时每个进程都会跑同一批规则；进程重启后未完成任务无状态可恢复。
2. `automation.py` 执行动作是同步的，单条规则失败只写 `AutomationRun`，没有重试与幂等键，重复执行可能重复生成采购草稿。
3. `doc_import/tasks.py` 使用 `threading.Thread` 处理上传任务：进程重启后任务停在 `UPLOADED`，无恢复机制。
4. 飞书通知失败会抛 `AutomationError`，把「通知失败」变成「规则执行失败」，缺少「通知失败不回滚业务」的统一约束。
5. 销售订单创建/确认逻辑与 HTTP 层耦合（`routers/sales.py`），其他服务无法在不构造 `Request` 的情况下复用，容易诱发「AI 直接写库」。
6. `SalesOrder` 没有客户订单号、来源文件、来源识别记录字段，无法回答「这张正式订单来自哪份客户文件」。
7. 单租户假设：新增自动化/收件箱数据若不显式带 `tenant_id`，未来做隔离需要重建表。
8. OCR 结果只回传、不落字段级来源，不满足「原始值 / AI 值 / 来源位置 / 置信度 / 人工修改 / 最终值」六要素。

## 5. 可以直接复用的服务

- 文件安全：`services/doc_import/security.py`（`detect_type`、`store_file`、`sha256_hex`、`safe_filename`、`absolute_path`，ZIP Bomb/路径穿越防护）。
- 文档解析：`services/doc_import/parsers.py`（`parse_document`、`summarize_segments`、`document_text`，多工作表/多表格片段）。
- 图像识别：`services/document_center/ocr.py`（`recognize`、`match_fields`）。
- 主数据匹配：`services/doc_import/matching.py`（`match_customer`、`match_product`、`learn_alias`）。
- 字段映射与规范化：`services/doc_import/mapping.py`、`normalize.py`、`validation.py`。
- 库存：`services/reservation.py`、`services/stock.py`、`services/outbound.py`、`services/transfer.py`。
- 生产：`services/production_center/orders.py`、`mrp.py`、`prediction.py`、`analytics.py`。
- 采购：`services/replenishment.py`（补货口径与在途扣减）、`routers/purchase.py` 的草稿创建路径。
- 审批：`services/approval_flow.py`、`services/approvals.py`。
- AI：`ai_models/router.run`（任务路由、预算、主备切换、失败降级）、`ai/tools/registry.py`（权限与审计）、`catalog.TASKS`。
- 通知：`services/inbox.push`、`services/feishu.build_card/send_card`。
- 审计：`audit.record`。

## 6. 必须扩展的服务

| 服务 | 扩展方式 |
| --- | --- |
| `routers/sales.py` | 把创建/确认的业务逻辑下沉到新的 `services/sales_orders.py`，router 只做权限、审计与响应；保证「AI 确认建单」与「人工建单」走同一实现 |
| `permissions.py` | 新增 `autonomous:view`、`autonomous:manage`、`order:intake`、`order:confirm`，并授予相应角色 |
| `scheduler.py` | 新增任务引擎 tick：Outbox 投递、租约超时回收、到期任务恢复 |
| `ai_models/catalog.py` | 新增任务 key：`ai.order.kind`（文件类型判定）、`ai.order.extract`（字段提取）、`ai.autonomous.plan`（任务规划） |
| `doc_import/security.py` | 扩展允许类型到 PDF/JPG/JPEG/PNG/TIFF（在收件箱自己的安全模块内复用其 ZIP/路径逻辑，避免影响既有导入） |
| `services/inbox.py` / `feishu.py` | 由 Outbox 投递，记录发送状态与重试，失败不回滚业务 |
| `models.py` | 追加 14 张新表；`SalesOrder` 增加 3 个溯源列 |

## 7. 数据库迁移计划

- 复用 `ensure_schema()`：`Base.metadata.create_all` 自动创建新增表，无需手写迁移脚本。
- `sales_orders` 新增列（`customer_order_no`、`source_intake_id`、`source_file_sha256`）通过 `_ensure_autonomous_columns()` 用 `ALTER TABLE` 补齐，老库升级安全。
- 回滚方案：新表可整体删除且不影响既有业务；`sales_orders` 新列均为可空/默认空字符串，回退旧版本不阻塞读写。

新增表（逻辑实体，名称以实际实现为准）：

1. `autonomous_tasks` — 任务主表（状态机、租约、心跳、幂等键、等级、业务关联）。
2. `autonomous_task_steps` — 步骤（当前/已完成/等待/失败、重试次数）。
3. `autonomous_task_events` — 事件流水（可追溯）。
4. `autonomous_task_attempts` — 每次执行尝试（错误分类、耗时）。
5. `autonomous_outbox` — 事务性 Outbox（事件唯一键、投递状态、重试）。
6. `autonomous_repairs` — 自动纠错记录（修复前后快照、规则、结果）。
7. `sales_order_intake_files` — 收件箱文件（哈希、类型、判定结果、上传人/渠道/时间）。
8. `sales_order_intakes` — 待确认订单（状态、客户、订单号、日期、风险、版本、正式订单关联）。
9. `sales_order_intake_fields` — 字段六要素溯源（原始值/AI 值/来源位置/置信度/人工修改/最终值）。
10. `sales_order_intake_versions` — 版本快照与变更人/原因。
11. `sales_order_customer_mappings` — 客户别名/编码映射（含来源与置信度）。
12. `sales_order_product_mappings` — 客户商品编码 → ERP SKU 映射（含单位换算）。
13. `customer_order_knowledge` — 客户订单知识（版本、状态、来源、隔离）。
14. `autonomous_task_metrics` — 按日汇总指标（自动完成数、失败数、节省工时估算）。

## 8. API 修改计划

新增 `routers/autonomous.py`（前缀 `/api/autonomous`）：

- `GET /tasks`、`GET /tasks/{id}`（含步骤/事件）、`POST /tasks/{id}/cancel`、`POST /tasks/{id}/retry`、`POST /tasks/{id}/takeover`
- `GET /overview`（今日自动处理数、完成率、失败率、节省工时、模型状态）
- `GET /anomalies`、`POST /anomalies/{id}/repair`

新增 `routers/order_intake.py`（前缀 `/api/order-intake`）：

- `POST /upload`（多文件、多格式）、`GET /files`、`GET /files/{id}/download`
- `GET /intakes`、`GET /intakes/{id}`、`POST /intakes/{id}/revalidate`、`PUT /intakes/{id}`（人工修改并留痕）
- `POST /intakes/{id}/confirm`（强制二次确认参数）、`POST /intakes/{id}/reject`、`GET /intakes/{id}/versions`
- `GET /mappings`、`POST /mappings`、`POST /mappings/{id}/rollback`

权限：查看 `autonomous:view`；取消/重试/接管/映射管理 `autonomous:manage`；上传 `order:intake`；确认 `order:confirm`。所有接口带用户与数据范围校验。

## 9. 前端修改计划

- 新增 `frontend/src/views/AutonomousWorkCenter.vue`，页内 10 个标签：工作总览、销售订单收件箱、自动执行任务、待人工确认、待审批事项、异常处理中心、自动化规则、AI 学习与知识、执行记录、系统设置。
- 销售确认采用左右分栏：左侧原件预览（PDF/图片直链、其他格式下载），右侧识别与匹配结果；底部风险、缺失字段、价格差异、交期分析；确认按钮二次确认。
- `router/routes.js` 在「智能」分组增加一条 `ai-work-center`，`perm: autonomous:view`，不新增大量左侧导航。
- `api/index.js` 增加 `autonomousApi`、`orderIntakeApi`；长任务接口单独放宽超时。

## 10. 测试计划

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_autonomous_engine.py` | 创建/幂等/租约/心跳/超时回收/重试/取消/接管/Outbox 单次投递/概览指标 |
| `tests/test_order_intake.py` | 多格式上传、类型判定（询价/报价/修改/取消不建单）、字段溯源、客户/商品匹配、重复检测、确认建单、重复确认不重复建单、修改建版本、拒绝与取消保留历史 |
| `tests/test_order_workflow.py` | 库存充足/不足→采购/需生产/需调拨判定、生产工单与采购草稿生成、幂等不重复建单、通知失败不回滚 |
| `tests/test_order_knowledge.py` | 仅已确认样本入库、客户隔离、版本与回滚、人工纠正 |
| `tests/test_autonomous_security.py` | 扩展名/MIME 双检、大小限制、ZIP Bomb、路径穿越、宏文件拒绝、Prompt Injection 隔离、权限越权拒绝 |
| `tests/test_autonomous_anomaly.py` | 异常发现、低风险自动修复留前后快照、高风险转人工 |

## 11. 与开放 PR 的冲突风险

- 当前无开放 PR；`main` 的 CI 是已合并 PR #19 的推送 run，其改动（`ai_models/*`、`AiModelCenter.vue`）与本轮新增文件不重叠。
- 共享文件：`models.py`、`main.py`、`permissions.py`、`scheduler.py`、`frontend/src/router/routes.js`、`frontend/src/api/index.js`。本轮全部采用**追加式修改**（表追加到文件末尾、路由追加注册、权限追加列表项、菜单追加一条），不删除或重排既有内容，降低后续并行 PR 冲突概率。
- 开发基线为最新 `main`（`976ab85`），不使用强推、不覆盖 main、不绕过 Branch Protection。

## 12. 实施顺序与边界

按任务书建议拆分为 PR A→H，顺序依赖：

1. PR A 任务引擎（无业务依赖，先落地）。
2. PR B 工作中心 UI（消费 A 的接口）。
3. PR C 收件箱（复用文档解析/OCR）。
4. PR D 确认机制（依赖 C，且要求先下沉销售服务）。
5. PR E 跨模块工作流（依赖 A + D）。
6. PR F 规划与纠错（依赖 A + E）。
7. PR G 知识学习（依赖 D）。
8. PR H E2E、安全与兼容性回归、最终报告。

高风险暂停点：真实业务数据、不可逆数据库操作、付费 API、真实 Win7 实机验收均不在本轮自动执行范围内，只报告自动化结果。
