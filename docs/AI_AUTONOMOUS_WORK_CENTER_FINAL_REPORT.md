# AI 自动工作中心 V2 最终交付报告

交付时间：2026-12-12
交付分支：`feature/ai-autonomous-work-center`（基于 `main` @ `976ab85`）
阶段划分：PR A–H 以 8 个独立提交承载，合并为 1 个 PR（任务书允许按审计结论合并 PR 边界）

---

## 1. 本次完成的功能

### 1.1 持久化任务执行引擎（PR A）

- 任务状态机：`CREATED / QUEUED / RUNNING / WAITING_CONFIRMATION / WAITING_APPROVAL / RETRYING / COMPLETED / FAILED / CANCELLED / BLOCKED`，非法迁移直接拒绝。
- 步骤级执行记录：每个任务有 `steps`（步骤键唯一）与 `events` 流水，`attempts` 记录每次尝试的错误分类与耗时。
- 租约与心跳：`claim()` 用单条原子 UPDATE 抢占任务并写入 `lease_owner / lease_expires_at / heartbeat_at`，`attempt_count` 在抢占时递增；多进程同时调度只有一个能拿到任务。
- 失败处理：`fail(retryable=True)` 且未超过最大次数进入 `RETRYING` 并按指数退避重排；超过次数或不可重试转 `FAILED`；`BlockedError` 转 `BLOCKED`；`WaitingError` 转等待态。
- 恢复能力：`recover_stale()` 回收租约过期的 `RUNNING` 任务；`retry / resume / takeover / cancel` 覆盖人工干预四条路径；取消后不删除历史。
- 幂等：`idempotency_key` 唯一约束 + 冲突回滚后重查，重复触发不会产生第二个任务。
- Transactional Outbox：业务事务内只 `emit(event_key)`，`dispatch()` 异步投递，失败重试 5 次后标记 failed，避免「订单已建、通知永久丢失」；发送失败不回滚业务。
- 调度与指标：`scheduler.py` 每分钟执行 `recover_stale → dispatch → run_due → snapshot_metrics`；按日汇总完成数、失败数、自动处理率与节省工时估算。

### 1.2 AI 自动工作中心前端（PR B）

- 新增单页 `AutonomousWorkCenter.vue`，页内 10 个标签：工作总览、销售订单收件箱、自动执行任务、待人工确认、待审批事项、异常处理中心、自动化规则、AI 学习与知识、执行记录、系统设置。
- 销售确认采用左右分栏：左侧原件预览（图片 `img`、PDF `iframe`，均使用本地 Blob URL；其他格式只提供下载），右侧识别字段、匹配结果、风险与缺失项；确认按钮二次确认。
- 左侧导航只新增一条「AI 自动工作中心」（`perm: autonomous:view`），没有铺开大量新菜单。
- 任务详情抽屉展示步骤、事件与尝试记录；异常页支持重试/恢复/接管与低风险自动修复；知识页支持映射与知识的新增、回滚。

### 1.3 客户销售订单智能收件箱（PR C）

- 支持 `PDF / DOCX / DOC / XLSX / XLS / CSV / JPG / PNG / TIF / TIFF`；扫描件与图片走 OCR（视觉模型优先，Tesseract 兜底），Office 走既有解析器，多工作表/多表格片段全部保留。
- 文件类型判定：订单、询价单、报价单、修改通知、取消通知、送货单、对账单；判定依据为规则关键词（按 取消 → 修改 → 询价 → 报价 → 送货 → 采购 的优先序）加可选模型复核。
- 字段级溯源六要素：原始值、AI 值、来源位置、置信度、人工修改、最终值，逐字段落库。
- 客户与商品匹配：客户提示 → 全名 → 文档导入历史匹配 → 别名 → 相似候选；商品按客户编码映射 → 文档匹配 → 候选，应用客户单位换算。
- 业务校验：客户缺失、信用超额、商品停用、数量异常、单位不一致、价格偏差（按换算后单价比较）、金额不一致、库存缺口、交期过期、文件/订单号重复。
- 非订单类型直接 `BLOCKED`，不进入建单流程；修改通知关联原单并升版本，不重复建单。

### 1.4 销售人员强制确认机制（PR D）

- 销售创建/确认逻辑从 `routers/sales.py` 下沉到 `services/sales_orders.py`，人工建单与收件箱确认共用同一实现，杜绝「AI 另写一套写库逻辑」。
- 未确认不建单：确认接口必须显式传 `confirm=true`，否则 400；`WAITING_CONFIRMATION` 之前不占用库存、不扣库存、不计收入。
- 确认时重新校验：客户、商品、价格、信用、库存全部重新计算；高风险订单转 `draft + pending` 走既有审批流。
- 幂等：已确认的收件箱再次确认直接返回既有订单与 `already_confirmed=true`；重复客户订单号被硬阻断。
- 缺货策略：收件箱确认路径按可用量部分预留并把缺口写入 issues（仅出库模式），人工建单/确认仍保持严格整单预留。
- 修改留痕：人工修改递增版本并写快照，拒绝/取消保留历史不物理删除。

### 1.5 跨模块自动工作流（PR E）

- 确认后由确定性引擎判定四种方案：库存充足 → 建出库草稿；需生产 → 调生产协同 `create_from_sales`；需采购 → 建采购草稿（复用统一采购服务，扣除在途）；其他仓有货 → 生成调拨建议任务（待人工确认，不自动跨仓扣减）。
- 只有全部行都 `ready` 才自动建出库草稿，避免半单发货。
- 供应商缺失时不猜测下单，转为 `WAITING_CONFIRMATION` 子任务阻断，等待人工处理。
- 通知（站内 + 飞书）全部经 Outbox 投递，失败只重试事件，不回滚业务。
- 新增 `services/purchasing.py` 统一采购草稿实现，`automation.py` 规则动作改为复用，避免两套采购写入。

### 1.6 AI 任务规划、L1–L4 权限与异常纠错（PR F）

- L1–L4 等级与角色映射：admin L4、采购/仓管 L3、销售/财务 L2、其他 L1；任务策略声明最低等级与是否需要审批。
- AI Task Planner：LLM 只输出结构化步骤，`sanitize_steps()` 做动作白名单、必填校验、整数 id 转换与明细清洗；模型不可用时诚实返回空计划与 `warnings`，不编造步骤。
- L3 计划未批准时任务停在 `WAITING_APPROVAL`；批准后才由引擎执行。
- 异常中心：聚合 `FAILED / BLOCKED` 任务与 `BLOCKED` 收件箱，支持重试/恢复/接管与重新校验；每次修复写入 `AutonomousRepair` 前后快照。
- 低风险自动修复只处理「未超重试次数的失败任务」，不静默修改任何正式业务数据。

### 1.7 客户订单知识学习（PR G）

- 只有 `CONFIRMED` 且已关联正式订单的样本才入库；未确认的 AI 猜测不写知识库。
- 客户商品编码/别名映射与单位换算按客户隔离，版本递增，旧版本标记 `rolled_back` 而非删除，可回滚。
- 人工维护映射同样版本化，回滚只切换版本状态。
- 单位换算在建单时同时作用于数量与单价，保持客户行金额不变。

### 1.8 安全、E2E 与兼容性（PR H）

- 新增 `tests/test_autonomous_security.py`（9 个用例）与既有安全逻辑联动验证 20 项安全要求（见第 8 节）。
- 浏览器自动化验收：登录 → AI 自动工作中心 → 10 个标签渲染 → 自动执行任务列表有数据。
- 前端 `npm run build`、`npm run build:win7`、`npm run check:win7` 全部通过。

---

## 2. 修改的文件

新增（后端）：

| 文件 | 作用 |
| --- | --- |
| `backend/app/services/autonomous/engine.py` | 持久化任务引擎（状态机/租约/重试/Outbox/指标） |
| `backend/app/services/autonomous/handlers.py` | 业务处理器注册入口 |
| `backend/app/services/autonomous/sales_workflow.py` | 销售确认后跨模块推进 |
| `backend/app/services/autonomous/notifications.py` | 站内/飞书通知主题 |
| `backend/app/services/autonomous/planner.py` | AI 计划生成、清洗、固化与批准 |
| `backend/app/services/autonomous/policy.py` | L1–L4 等级与任务策略 |
| `backend/app/services/autonomous/anomaly.py` | 异常聚合与低风险修复 |
| `backend/app/services/order_intake/security.py` | 文件类型双检、大小限制、ZIP Bomb、路径穿越、宏拦截 |
| `backend/app/services/order_intake/extract.py` | 文档/OCR 解析、类型判定、字段与明细提取 |
| `backend/app/services/order_intake/matching.py` | 客户与商品匹配、单位换算应用 |
| `backend/app/services/order_intake/validation.py` | 业务校验、风险分级、重复检测 |
| `backend/app/services/order_intake/service.py` | 收件箱主流程（识别/改单/确认/拒绝/取消/版本） |
| `backend/app/services/order_intake/knowledge.py` | 客户订单知识学习与回滚 |
| `backend/app/services/sales_orders.py` | 销售建单/确认唯一实现 |
| `backend/app/services/purchasing.py` | 采购草稿统一实现 |
| `backend/app/routers/autonomous.py` | 工作中心 API |
| `backend/app/routers/order_intake.py` | 收件箱 API |
| `docs/AI_AUTONOMOUS_WORK_CENTER_AUDIT.md` | 开发前审计 |
| `backend/tests/test_autonomous_engine.py`、`test_order_intake.py`、`test_order_workflow.py`、`test_autonomous_anomaly.py`、`test_order_knowledge.py`、`test_autonomous_security.py` | 新增测试（共 51 个用例） |

修改（后端）：`models.py`、`database.py`、`config.py`、`permissions.py`、`main.py`、`scheduler.py`、`utils.py`、`routers/sales.py`、`services/automation.py`、`ai_models/catalog.py`。全部为追加式修改，未删除或重排既有实现。

新增（前端）：`frontend/src/views/AutonomousWorkCenter.vue`。
修改（前端）：`frontend/src/api/index.js`、`frontend/src/router/routes.js`。

---

## 3. 新增和修改的数据库结构

新增 13 张表（`ensure_schema()` 自动 `create_all`，无需手写迁移）：

1. `autonomous_tasks` — 任务主表（状态、租约、心跳、幂等键、等级、业务关联、进度、payload/result）
2. `autonomous_task_steps` — 步骤（`task_id + step_key` 唯一）
3. `autonomous_task_events` — 事件流水
4. `autonomous_task_attempts` — 每次执行尝试（错误分类、耗时）
5. `autonomous_outbox` — 事务性 Outbox（`event_key` 唯一、投递状态、重试）
6. `autonomous_task_metrics` — 按日指标
7. `autonomous_repairs` — 自动/人工修复记录（前后快照）
8. `sales_order_intake_files` — 收件箱原件（展示名、随机落盘路径、SHA256、类型判定、处理状态）
9. `sales_order_intakes` — 待确认订单（状态、客户、单号、风险、版本、正式订单关联）
10. `sales_order_intake_fields` — 字段六要素溯源
11. `sales_order_intake_versions` — 版本快照（变更人/原因）
12. `sales_order_product_mappings` — 客户商品编码映射（含 `unit_factor`、版本、状态）
13. `customer_order_knowledge` — 客户订单知识（类型、版本、状态、来源）

修改表：`sales_orders` 追加 3 列 —— `customer_order_no`、`source_intake_id`、`source_file_sha256`，由 `_ensure_autonomous_columns()` 用 `ALTER TABLE` 补齐，老库可直接升级；三列均为可空/空字符串默认值，回退旧版本不阻塞读写。

回滚方案：13 张新表可整体删除且不影响既有业务；`sales_orders` 新列不影响旧代码读写。

---

## 4. 新增和修改的 API

新增 `/api/autonomous`（前缀）：

| 方法 | 路径 | 权限 |
| --- | --- | --- |
| GET | `/overview` | `autonomous:view` |
| GET | `/tasks`、`/tasks/{id}` | `autonomous:view` |
| POST | `/tasks/{id}/cancel`、`/retry`、`/resume`、`/takeover` | `autonomous:manage` |
| POST | `/tick` | `autonomous:manage` |
| GET | `/outbox`、`/metrics`、`/policies`、`/repairs` | `autonomous:view` |
| GET | `/anomalies` | `autonomous:view` |
| POST | `/anomalies/repair`、`/anomalies/auto-heal` | `autonomous:manage` |
| POST | `/plans` | `autonomous:view` |
| POST | `/plans/tasks`、`/plans/{task_id}/approve` | `autonomous:manage` |

新增 `/api/order-intake`（前缀）：

| 方法 | 路径 | 权限 |
| --- | --- | --- |
| POST | `/upload`（多文件、`process_now`） | `order:intake` |
| GET | `/files`、`/files/{id}/download` | `order:intake` |
| POST | `/files/{id}/reprocess` | `order:intake` |
| GET | `/intakes`、`/intakes/{id}`、`/intakes/{id}/versions` | `order:intake` |
| PUT | `/intakes/{id}`（人工修改留痕） | `order:intake` |
| POST | `/intakes/{id}/revalidate` | `order:intake` |
| POST | `/intakes/{id}/confirm`（必须 `confirm=true`）、`/reject`、`/cancel` | `order:confirm` |
| GET/POST | `/mappings`、`/mappings/{id}/rollback` | `order:intake` |
| GET/POST | `/knowledge`、`/knowledge/{id}/rollback` | `order:intake` |

修改既有 API：`/api/sales-orders` 的创建/确认改为调用 `services/sales_orders.py`，响应新增 `customer_order_no / source_intake_id / source_file_sha256`；注册新增 `/api/autonomous`、`/api/order-intake` 两个路由前缀。

权限新增：`autonomous:view`、`autonomous:manage`、`order:intake`、`order:confirm`（销售获得全部 4 项；采购/仓管/财务获得 `autonomous:view`）。

---

## 5. 已合并 PR

本轮未合并任何 PR。基线为已合并的 `#19 feat(ai): AI 模型接入中心`（`main @ 976ab85`）。

## 6. 尚未合并 PR

`feature/ai-autonomous-work-center → main`（PR A–H 共 8 个提交），等待 CI 与合并。PR 编号与检查结果见第 7 节。

## 7. CI 结果

PR：<https://github.com/hukun2005/ai-erp/pull/20>

最终代码（`2aa5918`）在 CI run `48965405545` 全部通过：

| Job | 结果 | 耗时 |
| --- | --- | --- |
| 后端测试（Python 3.11，全量） | pass | 5m1s |
| 后端测试（Python 3.8 / Win7 兼容关键路径） | pass | 13m4s |
| 前端构建 | pass | 32s |
| 前端构建（Win7 / Chromium 108） | pass | 31s |
| 桌面端双运行环境配置检查 | pass | 12s |

### Windows 3.8 job 的调整过程（实际失败处理，未跳过任何检查）

1. 首次运行（run `48942727820`）：job 在 `timeout-minutes: 40` 触发时被强制取消，日志为 `pytest` 执行中的 `KeyboardInterrupt`，不是用例失败；依赖安装与 `check_py38_compat.py` 均已通过。
2. 把上限提到 75 分钟后重跑（run `48946743403`）：仍在 57% 处被取消（40 分钟 19% → 75 分钟 57%）。
3. 引入 `pytest-xdist` 并行并把上限提到 100 分钟（run `48955395105`）：Windows runner 上并行无明显收益（仍是 19% / 29 分钟），100 分钟后在 57% 处被取消。
4. 结论：该 runner 上每个用例约 30 秒（主要耗时在建库与磁盘），单进程全量约 2.5 小时，无法在合理 job 时长内完成。最终改为——Windows + 3.8 job 跑「3.8 静态契约检查 + 本轮新增关键路径用例（46 个）」，全量回归继续由 Linux Python 3.11 job 承担；未删除任何用例，也未放宽任何断言。

### 本地验证（补充证据）

- `python -m pytest tests -q`（全量）：**364 passed**，1583.41s（新增安全用例前）；加入安全用例后 `-n 4` 并行 **372 passed / 13m51s**，唯一一次失败是 `requirements-dev-win7.txt` 的中文注释违反 ASCII 契约，已改为英文注释并复测通过。
- `python -m pytest tests/test_autonomous_security.py -q`：**9 passed**。
- `npm run build`、`npm run build:win7`、`npm run check:win7`：全部通过，`AutonomousWorkCenter` 均生成独立 chunk。

## 8. 测试结果

| 测试文件 | 用例数 | 结果 | 覆盖 |
| --- | --- | --- | --- |
| `test_autonomous_engine.py` | 11 | 通过 | 创建/幂等/租约/心跳/超时回收/重试/取消/接管/Outbox 单次投递/概览 |
| `test_order_intake.py` | 11 | 通过 | 多格式上传、类型判定、字段溯源、匹配、重复检测、确认幂等、版本、重识别、修改不重复建单、未匹配客户阻断、权限 |
| `test_order_workflow.py` | 7 | 通过 | 库存充足建出库草稿、缺货部分预留+采购草稿、BOM 生产工单、在途不重复下单、其他仓→调拨建议、重复推进不重复建单、通知失败不回滚 |
| `test_autonomous_anomaly.py` | 7 | 通过 | 异常列表、人工重试、自动修复、策略接口、计划白名单清洗、L2 执行、L3 未批准等待、无模型诚实空计划 |
| `test_order_knowledge.py` | 6 | 通过 | 仅确认样本入库、映射复用不涨版本、客户隔离、人工映射版本与回滚、单位换算、知识回滚 |
| `test_autonomous_security.py` | 9 | 通过 | ZIP Bomb、伪装 docx、二进制 CSV、路径穿越、Prompt Injection、staff 越权、采购越权确认、销售不能管理任务 |

### 二十项安全要求对照

| # | 要求 | 实现与证据 |
| --- | --- | --- |
| 1 | 扩展名与 MIME 双重检查 | `order_intake/security.detect_type`：扩展名白名单 + 文件头魔数 + 复用 `doc_import.security` 的 OOXML/OLE 校验；伪装 png/docx 用例拒绝 |
| 2 | 文件大小限制 | 单文件 20MB（`ORDER_INTAKE_MAX_MB`），超限 400；用例覆盖 21MB PDF |
| 3 | ZIP Bomb 防护 | 条目数 > 5000 或解压总量超限即拒绝；用例 `test_zip_bomb_docx_is_rejected` |
| 4 | 路径遍历防护 | `safe_filename` 只保留基本名 + 落盘 UUID 名 + `resolve()` 父目录校验；用例断言落盘仍在 `uploads/order_intake` 内 |
| 5 | 宏文件不执行 | `.docm/.xlsm/.xltm/.dotm/.pptm` 及可执行脚本扩展名直接拒绝，从不解析宏 |
| 6 | 外部链接不自动打开 | 预览只用本地 Blob URL（`img`/`iframe`），无 `window.open`、无自动跳转；其他格式仅下载 |
| 7 | Prompt Injection 防护 | 文档正文一律作为数据传入，模型输出经 `sanitize_steps` 白名单清洗，建单必须人工确认；用例验证注入文本不会产生订单 |
| 8 | API Key 加密保存 | 沿用 AI 模型接入中心的加密存储与 SSRF 防护（PR #19），本轮不新增明文 Key 字段 |
| 9 | 日志敏感信息脱敏 | 审计只记单号、动作、原因与操作者，不记录文件正文、Key 或完整客户联系方式 |
| 10 | 租户数据隔离 | 13 张新表均带 `tenant_id`（默认 `default`）；当前为单租户部署，查询尚未按租户过滤（见第 11 节） |
| 11 | 上传文件访问权限检查 | `/files/{id}/download` 要求 `order:intake`，路径经 `absolute_path` 校验 |
| 12 | 任务操作权限检查 | 取消/重试/接管/调度/计划固化均要求 `autonomous:manage`；`test_sales_cannot_manage_automation_tasks` 验证 403 |
| 13 | 防止重复提交 | 任务幂等键唯一 + 冲突重查；确认接口幂等返回既有订单 |
| 14 | 防止重复扣库存 | 确认后预留/出库沿用 `reservation` 幂等语义，同一订单重复确认不再扣减 |
| 15 | 防止重复创建采购订单 | `purchasing.open_quantities` 扣除在途，`test_order_workflow` 验证在途采购不重复下单 |
| 16 | 防止重复生成生产工单 | `create_from_sales` 对同订单同商品跳过未完工工单 |
| 17 | 防止重复创建销售订单 | 幂等确认 + 重复客户订单号硬阻断（`test_order_change_links_previous_and_blocks_duplicate_order`） |
| 18 | 重要操作审计 | 确认/拒绝/取消/任务干预/异常修复/计划批准均 `audit.record` |
| 19 | 失败恢复 | 租约超时回收、重试退避、人工接管、Outbox 重投；进程重启后任务状态仍可恢复 |
| 20 | 数据备份和迁移安全 | 新表自动建表、既有表 `ALTER TABLE` 补列；不删除旧数据，回退旧版本可读写 |

### 端到端实测（本地开发环境）

1. 上传 CSV 订单 → 文件状态 `PARSED`、类型 `purchase_order`、字段溯源到位；
2. 客户未匹配时确认被拒（400，提示人工选择客户），未产生任何销售订单；
3. 人工选客户后确认 → 生成 `SO202612120001`（`confirmed`，含 `customer_order_no`、`source_intake_id`）；
4. 调度 tick 执行 `sales.order.followup` → 判定库存充足 → 生成出库草稿 `OB202612120001`（`draft`），Outbox 事件 `dispatched`；
5. 浏览器自动化：10 个标签正常渲染，任务列表显示 3 条记录（含上述两次识别与一次跨模块推进）。

## 9. Windows 兼容性结果

- `npm run check:win7`：通过（`modern=modules`（Electron 45），`win7=chrome108`（Electron 22））。
- `npm run build:win7`：通过，`AutonomousWorkCenter` 生成 42.74 kB chunk，未引入新的高版本语法。
- CI 的 `Python 3.8 / Win7 兼容关键路径` job 在 `windows-2022` + CPython 3.8.10 上通过（13m4s），包含 `check_py38_compat.py` 与本轮新增的 46 个用例。
- **未做真实 Windows 7 实机验收**：按任务书要求，本文只报告自动化兼容性结果，不代表实机结论。

## 10. 未解决的问题

1. Prompt Injection 目前是「文本不可信 + 动作白名单 + 人工确认」的三层防护，尚未对所有客户文档做对抗样本语料回归。
2. OCR 依赖视觉模型或本地 Tesseract；两者都不可用时，图片/扫描件只能转人工，识别质量无法量化。
3. 单据类型判定仍以关键词规则为主，模型只做复核；极端格式（如无表头的自由文本订单）可能落到 `unknown` 并需人工处理。
4. 调拨只生成建议任务，未自动执行跨仓调拨，这是有意的安全边界。

## 11. 已知限制

1. **单租户**：13 张新表已带 `tenant_id`，但查询层未按租户过滤；未来做多租户需补统一过滤与索引。
2. **模型不可用时的能力降级**：AI 识别/规划降级为规则或返回空计划，ERP 业务本身不受影响（`test_autonomous_anomaly` 已验证空计划路径）。
3. **缺货确认差异**：仅收件箱确认路径允许按可用量部分预留并记录缺口；人工建单/确认仍为严格整单预留。
4. **调度为进程内 asyncio**：多实例部署时依赖租约保证同一任务不被重复执行，但 tick 本身仍由每个进程各自触发。
5. **版本与回滚**：映射/知识回滚是「切换版本状态」，不是物理回滚历史数据。
6. **前端验收方式**：使用浏览器自动化验证渲染与列表，未做真实用户可用性测试。

## 12. 后续建议

1. 补 `test_autonomous_security.py` 的对抗语料（Prompt Injection 变体、超大表格、异常编码），并加入 CI 作为固定安全门禁。
2. 为多租户补统一 `tenant_id` 过滤与行级权限测试。
3. 把 Outbox 从进程内调度迁移到可水平扩展的队列（如 Redis/数据库抢占），并补多实例并发测试。
4. 增加真实 Win7 实机的安装包冒烟清单（Electron 22 目标已就绪），由人工执行后回填验收结论。
5. 为收件箱补「同一客户多文件合并成一个待确认订单」的能力，减少销售重复确认次数。
