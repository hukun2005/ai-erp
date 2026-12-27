# AI-ERP 企业级深度质量治理 8.0 审计报告

- 审计时间：2026-12-27（Asia/Shanghai）
- 仓库：https://github.com/hukun2005/ai-erp
- 审计基线：`main` = `0ea3a7a2ab3322487eb35e0e8c32f2dd2930bfde`（Merge PR #111 智能重复单据识别 7.0）
- 审计分支：`feature/enterprise-quality-governance-8.0`
- 方法：拉取最新 main 后对照模型、迁移、服务层、API、前端与测试逐项核实；只读审计结论先落盘，再实施修复，禁止依据旧 SHA 推断。

## 0. 仓库与开放 PR 状态

| 项目 | 现状 |
|---|---|
| 最新 main | `0ea3a7a2ab3322487eb35e0e8c32f2dd2930bfde` |
| 最近合并 | PR #111 智能重复单据识别 7.0（`0ea3a7a`）；此前 PR #110 企业交付审计 6.0 |
| main CI | 最近一次 main push 的 CI run `51960761269` 被并发取消（`cancelled`），最近完整成功 run 为 `51794925551`（发布 1.5.8/0.8.8）；PR #111 的 PR 检查全绿 |
| 开放 PR | 仅 PR #83 `feat(open-api): 可插拔限流、Webhook 异步队列与管理中心页面（PR-22）`，状态 `OPEN`、`mergeable=CONFLICTING`，相对 main 落后 94 个提交、领先 1 个提交（2026-12-16 创建后未更新） |
| PR #83 处置 | **不合并旧分支**。分支包含 `config.py/main.py/nav.py/routers/open_api.py/services/open_api.py/services/rate_limit.py/services/webhook_queue.py/services/webhooks.py`、测试 `test_pr22_open_api_ops.py` 与前端 `OpenApiCenter.vue`；因落后 94 个提交且冲突，需按当前 main 逐文件重做/挑拣，不能直接合并 |

## 1. 审计总览

| 领域 | 已完成 | 部分完成 | 未完成 | 本次优先级 |
|---|---|---|---|---|
| 财务历史成本与利润 | 出库结转 `OutboundItem.cost_amount`、移动加权/FIFO 成本计算、期间结账保护、应收应付/核销/发票一致性检测 | 退货成本回冲、库存估值口径、财务概览/趋势实际成本口径（本次修复） | 成本调整单（独立调整原因/前后金额审批流）未单独建模；销售折让/库存损耗未单列报表 | P0 |
| 库存/BOM/MRP/生产 | 统一库存口径 `inventory_center.py`；库存余额/流水/预留/冻结/一致性检测；BOM 版本/审核/生效期/替代料/循环检测/工单快照；MRP 使用统一口径；排程跳过维护/非工作日/班次窗口；生产领料/退料/完工/并发测试 | 排程为顺序贪心排程（产能窗口与维护不重叠已验证），未做全局最优/换型优化 | 排程多产线并行能力评估、单位换算边界场景压测、库存成本与总账库存科目自动核对 | P0 |
| 灾备与恢复 | SQLite online backup + uploads ZIP、下载/列表/删除、恢复前 `confirm=true` | 备份完整性校验/清单/防 ZIP 穿越/恢复前快照/失败回滚/维护模式、`BACKUP_MIRROR_DIR` 目录镜像、保留策略、状态/失败原因查询（本次修复） | 对象存储（S3/OSS）直传未实现 | P0 |
| API 权限与数据隔离 | 权限直读数据库无进程缓存、多角色并集+用户级 allow/deny、`perm_version`；数据范围列表/详情/修改统一过滤；开放 API Key 哈希/停用/Scope/IP 白名单/幂等键 | Webhook 去重唯一索引、投递原子领取、v2 带时间戳签名防重放；开放 API 数据库共享原子限流（`api_rate_limit_counters`，默认 db 后端，异常回退内存）（本次修复） | Redis 限流/开放 API 管理中心仍在 PR #83 未合并；Webhook 签名 v2 需接收方升级校验；异地审计日志 | P1 |
| AI 自动化可靠性 | 持久化状态机+租约+心跳超时回收、幂等键唯一约束、步骤/事件/尝试/Outbox 留痕、L1-L4 等级与审批边界、租户隔离；已有 `test_autonomous_*` 覆盖 | 本次未改动 AI 引擎代码，执行回归审计 | 高风险操作金额阈值的按企业策略配置化界面审计未逐项展开 | P1 |
| UI/UX | 现有业务中心与页面架构完整，7.0 已优化智能单据重复提示 | — | 本阶段未做全局 UI/UX 精修与交互步骤专项优化 | P1（后续） |
| 性能与可维护性 | 已有批量库存口径聚合、索引补齐、金额字段审计；MRP 多级展开缓存优化（84→44 次查询、36.44→21.49 ms） | — | `production_center.py`/`bom.py`/`scheduling.py`/`doc_import/tasks.py` 未做系统性拆分 | P2 |
| CI 质量门禁 | 后端全量 pytest、前端构建、桌面端配置检查、Playwright E2E | 新增前端单测、依赖一致性、`pip-audit` 漏洞门禁、迁移/灾备/权限安全命名门禁；升级 fastapi/pyjwt/python-dotenv/pypdf（本次） | `pillow 13.0.0` CVE 无修复版本（显式忽略）；`npm audit` 受本地镜像限制 | P1 |

## 2. 已确认缺陷（审计基线代码）

### P0-1 财务历史成本使用商品当前成本价（已修复）
- 位置：`backend/app/routers/finance.py` 原 `_cost_of_orders()`（L21-L31）与 `trend()`（L85-L95）：`func.sum(SalesOrderItem.quantity * Product.cost_price)`。
- 影响：商品 `cost_price` 修改后，历史销售成本与毛利立即变化，违反历史成本可追溯与不可变要求。
- 修复：改为读取实际出库结转成本 `OutboundItem.cost_amount`（`shipped/signed`），扣除已确认销售退货成本回冲；预计成本按当前移动均价单独列示，不参与实际毛利。

### P0-2 销售退货未按原始出库成本回冲（已修复）
- 位置：`backend/app/services/returns.py` 原 `confirm_sales_return()`（L325-L337）：`apply_stock_change()` 未传 `unit_cost`，回库成本层被当前均价覆盖，退货明细无成本字段。
- 修复：新增 `SalesReturnItem.unit_cost/cost_amount`（`models.py` + `database.py::_ensure_quality_governance_8_columns` 增量迁移）；确认退货时按原订单已出库成本加权平均取成本并写入成本层与退货行，财务成本按退货成本回冲。

### P0-3 库存商品金额使用当前 `cost_price`（已修复）
- 位置：`backend/app/services/analytics.py::inventory_value()` 原 `sum(Product.cost_price * Product.stock_qty)`。
- 修复：优先按 `StockBalance.unit_cost` 批次成本层计价，缺失时回退 `avg_cost`/`cost_price`，与库存余额同源。

### P0-4 财务一致性检测缺少凭证借贷平衡与出库成本缺失检查（已修复）
- 位置：`backend/app/services/consistency.py::check_finance()` 仅检查收款/付款核销超额与发票金额差异。
- 修复：新增 `voucher_imbalance`（已记账凭证借贷差额 > 0.01）与 `outbound_cost_missing`（已出库行成本为 0 且商品存在成本口径）检测，只登记异常、不覆盖原始记录。

### P0-5 备份恢复缺少完整性校验与失败回滚（已修复）
- 位置：`backend/app/services/backup.py` 原 `create_backup()`（L74-L96）、`restore_backup()`（L106-L139）。
- 缺陷：
  1. 无 manifest/SHA-256，备份被篡改或截断无法发现；
  2. `zf.extractall(tmp_dir)` 直接解压，未显式拒绝路径穿越/绝对路径/符号链接/超大成员；
  3. 未校验 SQLite 完整性，损坏库可直接覆盖运行库；
  4. 恢复前无安全快照；数据库写回后若附件恢复失败，出现「数据库已恢复、附件未恢复」且无法回滚；
  5. 恢复期间无维护状态，业务写入可与恢复并发。
- 修复：manifest + 数据库/附件 SHA-256、ZIP 成员严格校验、SQLite `integrity_check`、恢复前自动快照、数据库+附件失败自动回滚、维护状态中间件返回 503（`main.py`）。

### P1-1 Webhook 幂等与并发投递（已修复）
- 位置：`backend/app/services/webhooks.py` 原 `emit()`（L144-L165）先查后插无唯一约束；`deliver_pending()`（L216-L233）无原子领取，多 worker 可能重复投递；签名仅覆盖 body，无时间戳/防重放辅助。
- 修复：`webhook_deliveries(endpoint_id, dedupe_key)` 部分唯一索引（模型 + 迁移）、`emit()` 捕获唯一键冲突、`deliver_pending()/即时投递` 条件 UPDATE 原子领取（`sending` + 5 分钟租约，崩溃后过期回收）、新增 `X-ERP-Timestamp` 与 `X-ERP-Signature-V2`（保留 v1 兼容）及 `verify_signature()` 防重放校验。

## 3. 潜在风险与需人工确认的业务规则

1. **成本方法口径**：系统支持移动加权平均（默认）与 FIFO；FIFO 出库成本按 `StockBalance.id` 先进先出，库存扣减按默认仓/效期（FEFO）选层，两者在跨仓/批次效期场景可能出现「成本层顺序」与「实扣批次顺序」不同，需财务确认企业采用口径；本次未改动既有扣减顺序以避免破坏历史行为。
2. **预计成本 vs 实际成本**：预计成本按当前 `avg_cost`（无则 `cost_price`）估算，仅作经营参考；实际毛利以出库结转成本为准。销售折让、库存损耗暂无独立报表口径，需业务确认是否新建单据类型。
3. **历史数据兼容**：升级前已出库行若 `cost_amount=0` 且商品有成本，将在一致性检测中登记 `outbound_cost_missing`（只提示不自动改数）；升级前退货行成本字段为 0，不回填历史数据。
4. **多租户**：当前默认 `default` 租户；用户表有 `tenant_id`，但多数业务表未全量租户化，跨租户隔离依赖现有数据范围与权限体系，生产启用多租户前需专项审计。
5. **开放 API 限流**：当前为单进程内存滑动窗口（带锁原子），多实例部署需网关或 Redis 共享限流；PR #83 含可插拔限流/Webhook 队列设计但已冲突过期，禁止直接合并。
6. **Webhook 防重放**：v2 签名与时间窗口校验需接收方接入 `verify_signature()` 才能生效；v1 签名继续发送仅为兼容旧接收方。
7. **灾备 RPO/RTO**：RPO 取决于自动备份间隔（`BACKUP_AUTO_INTERVAL_HOURS` 默认 24h，`BACKUP_AUTO_ENABLED` 默认关闭）；RTO 实测值见最终报告，仅代表当前数据量级。异地备份仅具备 ZIP 下载后自行异地保存能力，未内置云存储上传。
8. **AI 自动化**：现有 L1-L4、审批与幂等由引擎与权限层约束；企业级金额阈值按策略配置需管理员维护，禁止绕过审批的配置需人工复核。
9. **性能**：`routers/production_center.py`、`routers/bom.py`、`services/production_center/scheduling.py`、`mrp.py`、`doc_import/tasks.py` 体量较大，存在长函数/重复逻辑排查空间；本次未重构，避免破坏既有业务行为。

## 4. 本次修改文件及原因

| 文件 | 原因 |
|---|---|
| `backend/app/routers/finance.py` | 历史销售成本改为实际出库结转成本 − 退货成本回冲；新增预计成本/净收入/成本来源字段 |
| `backend/app/services/returns.py` | 销售退货按原出库成本入库与回冲，记录退货行成本 |
| `backend/app/services/analytics.py` | 库存估值改用批次成本层/移动均价 |
| `backend/app/services/consistency.py` | 新增凭证借贷平衡、出库成本缺失核对 |
| `backend/app/models.py` | 新增退货成本列；Webhook 去重部分唯一索引 |
| `backend/app/database.py` | 增量迁移退货成本列与 Webhook 唯一索引 |
| `backend/app/services/backup.py` | 备份清单/SHA-256/成员校验/恢复前快照/自动回滚/维护状态 |
| `backend/app/routers/backup.py` | 新增 `GET /api/backups/{name}/verify` |
| `backend/app/main.py` | 恢复维护状态写入拦截中间件（503） |
| `backend/app/services/webhooks.py` | 去重唯一键冲突处理、投递原子领取、v2 时间戳签名与校验函数 |
| `backend/app/services/open_api.py`、`models.py`、`config.py` | 开放 API 数据库共享原子限流（默认 db，异常回退内存） |
| `backend/app/services/production_center/mrp.py` | MRP 多级 BOM 展开缓存，消除商品/有效 BOM N+1 查询 |
| `backend/app/services/backup.py`、`config.py` | 备份目录镜像、SHA-256 旁文件、保留策略与状态查询 |
| `backend/requirements.txt`、`requirements-dev.txt` | 升级有修复版本的依赖并加入 `pip-audit` |
| `backend/tests/test_quality_governance_8.py` | 新增财务/库存/灾备/Webhook/共享限流/镜像保留回归测试（13 例） |
| `backend/tests/test_finance_field_audit.py` | 新增金额列纳入字段审计分类计数 |
| `.github/workflows/ci.yml` | 增加前端单测、依赖一致性、迁移/灾备/权限安全命名门禁步骤 |
| `docs/QUALITY_GOVERNANCE_8.0_AUDIT.md` | 本审计报告 |
| `docs/QUALITY_GOVERNANCE_8.0_FINAL_REPORT.md` | 最终验收报告 |

## 5. 未完成事项与后续优先级

- P1：`pillow 13.0.0` 的 CVE-2026-137940 上游暂无修复版本（CI 显式忽略并登记）；`npm audit` 受本地镜像限制未执行。
- P1：前端 ESLint/TypeScript 检查（项目当前为 JS/Vue，无 ESLint/TS 依赖，未新增工具链）。
- P1：全局 UI/UX 精修与员工操作步骤优化（本轮仅审计现有交互规范，保留现有业务架构）。
- P2：大型服务性能治理（已完成 MRP 展开 N+1 优化并记录前后对比，其余文件待基线专项）。
- P2：PR #83 的 Redis 限流/开放 API 管理中心（需按当前 main 重做；当前已用数据库共享限流替代多实例限流）。
- P2：对象存储（S3/OSS）直传（当前以 `BACKUP_MIRROR_DIR` 目录镜像实现第二副本）。
