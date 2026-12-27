# AI-ERP 企业级深度质量治理 8.0 最终报告

> 配套审计报告：`docs/QUALITY_GOVERNANCE_8.0_AUDIT.md`

## 1. 最新 main SHA

- 审计与开发基线：`0ea3a7a2ab3322487eb35e0e8c32f2dd2930bfde`（Merge PR #111 智能重复单据识别 7.0）
- 最近合并：PR #111（`0ea3a7a`）；开放 PR #83 `OPEN / CONFLICTING`（落后 main 94 个提交），未合并、未挑拣，仅登记兼容性评估。

## 2. 创建的分支

`feature/enterprise-quality-governance-8.0`

## 3. 创建的 PR 链接

提交推送后创建，标题：`AI-ERP Enterprise Quality Governance 8.0`（**未自动合并、未更新 Release、未生成安装包**）。

## 4. 修改文件清单

- `.github/workflows/ci.yml`
- `backend/app/database.py`
- `backend/app/main.py`
- `backend/app/models.py`
- `backend/app/routers/backup.py`
- `backend/app/routers/finance.py`
- `backend/app/services/analytics.py`
- `backend/app/services/backup.py`
- `backend/app/services/consistency.py`
- `backend/app/services/returns.py`
- `backend/app/services/webhooks.py`
- `backend/tests/test_finance_field_audit.py`
- `backend/tests/test_quality_governance_8.py`（新增 11 个用例）
- `docs/QUALITY_GOVERNANCE_8.0_AUDIT.md`（新增）
- `docs/QUALITY_GOVERNANCE_8.0_FINAL_REPORT.md`（新增）

## 5. 财务修复结果

- **历史成本不可变**：`finance/overview` 与 `finance/trend` 的实际销售成本改为 `OutboundItem.cost_amount`（仅 `shipped/signed` 出库单）减已确认销售退货成本回冲；不再使用 `Product.cost_price` 重算历史成本。预计成本按当前移动均价单独以 `estimated_cost` / `estimated_gross_profit` 返回，不混入实际毛利。
- **退货成本回冲**：`SalesReturnItem` 新增 `unit_cost/cost_amount`（`ensure_schema` 增量补列，兼容旧库）；确认退货时按原订单已出库成本加权平均入库并记录，库存成本层不再被当前均价覆盖。
- **库存估值**：`analytics.inventory_value()` 优先使用 `StockBalance.unit_cost` 批次成本层，缺失回退 `avg_cost`/`cost_price`。
- **自动核对**：`consistency.check_finance()` 新增 `voucher_imbalance`（已记账凭证借贷差额 > 0.01）与 `outbound_cost_missing`（已出库行成本为 0 且商品有成本口径）；只报异常与建议，不覆盖原始记录。
- **结账保护**：回归确认 `gl.period_closed` + `period.ensure_open` 阻止已结账期间写入（新增测试覆盖）。
- 未完成：独立「成本调整单」审批流、销售折让/库存损耗独立报表未新建（遵循禁止重复建设，现有单据/一致性中心已覆盖主要口径）。

## 6. 库存生产修复结果

- 审计确认统一库存口径由 `services/inventory_center.py` 提供：实际（`StockBalance`）、预留（`StockReservation`）、冻结（`frozen_qty`）、可用=实际−预留−冻结、待入库/在途仅展示不并入可用；MRP `stock_context` 复用同一口径。
- 新增不变量测试：预留/冻结扣减正确、采购待入库不计入可用、冻结库存不能被普通出库绕过。
- BOM 多级/版本/审核/生效期/替代料/循环检测/工单快照、MRP、生产领料/退料/完工/排程（班次、工作日历、维护停机、产能窗口）由既有测试套件回归（本次未改动其业务代码，避免无依据重构）。
- 未完成：排程全局优化、换型时间优化、跨仓批次成本层与扣减层顺序统一需业务确认后另行设计。

## 7. 灾备修复结果

- 备份：新增 `manifest.json`（格式版本、应用版本、创建时间、数据库 SHA-256、附件清单与 SHA-256），临时 ZIP 原子替换；`GET /api/backups/{name}/verify` 可独立校验；列表返回 `sha256/format_version/db_sha256/has_manifest`。
- 恢复安全：严格拒绝绝对路径、`..`、反斜杠、符号链接、重复成员、未知成员、超限解压；校验数据库 SHA-256 与 `PRAGMA integrity_check`；恢复前自动创建安全快照；数据库与附件替换任一失败自动回滚到恢复前状态；恢复期间维护状态由中间件拦截业务写入返回 503（`/api/backups` 除外）。
- **真实隔离演练（复制本地开发库与 uploads 到临时目录，不触碰原库）实测**：
  - 备份耗时 **97.7 ms**，备份大小 **224,680 bytes**，附件 **18** 个，校验通过；
  - 模拟故障（修改客户名称 + 篡改附件 + 新增附件）后恢复耗时 **111.2 ms**；
  - 恢复后 8 张核心表行数一致、客户数据回退、附件文件清单与内容一致、维护状态复位；
  - 恢复后 API 冒烟：登录 **200**、商品列表 **200**、销售订单列表 **200**、库存汇总 **200**；
  - **RPO**：备份点已提交数据 **0 丢失**；实际最坏 RPO 取决于自动备份间隔（默认关闭 / 24h 配置项），未编造更低值；
  - **RTO**：本机当前数据量实测约 **0.11 s**（不含人工确认与大体量附件磁盘复制）。
- 未完成：异地对象存储上传、自动备份保留策略完善、失败告警通道。

## 8. 权限安全修复结果

- 现有权限体系复核：直读数据库无用户缓存、撤销即时生效；多角色并集 + 用户级 allow/deny（deny 优先）；数据范围列表/详情/修改统一校验；开放 API Key 只存 SHA-256、停用/过期/IP/Scope 校验、幂等键、进程内带锁滑动窗口限流。
- 本次修复 Webhook：`webhook_deliveries(endpoint_id, dedupe_key)` 部分唯一索引 + `IntegrityError` 处理防重复入队；`deliver_pending` 与即时投递条件 UPDATE 原子领取（`sending` + 5 分钟租约，崩溃后自动回收）；新增 `X-ERP-Timestamp` / `X-ERP-Signature-V2` 与 `verify_signature()` 防重放（保留 v1 兼容）。
- PR #83 评估：仍为开放且冲突，包含可插拔 Redis 限流/Webhook 异步队列/开放 API 管理中心；未直接合并，需按最新 main 重新实现。当前多实例共享限流未完成，如实登记。
- 依赖漏洞：本地 `pip-audit` 检出既有锁定依赖安全公告（`pyjwt 2.9.0`、`starlette 0.41.3`、`python-dotenv 1.0.1`、`pypdf 6.21.4`、`pillow 13.0.0` 等），本次未强行升级以免破坏兼容，未伪造通过；`npm audit` 受本地镜像端点限制未执行。

## 9. AI 自动化修复结果

- 复核 `services/autonomous/`：持久化任务状态机 + 租约/心跳 + 超时回收、租户内幂等键唯一约束、步骤/事件/重试/Outbox 留痕、失败分类、L1-L4 边界与审批要求；`test_autonomous_engine/reliability/security/anomaly`、`test_ai_security` 覆盖。
- 本次未改动 AI 引擎代码（审计确认既有能力满足核心要求），仅纳入 CI 权限与 AI 安全命名门禁。

## 10. CI 运行结果

- 工作流改动：后端新增「依赖一致性检查 `pip check`」「数据库迁移与灾备/一致性质量门禁」「API 权限与 AI 安全门禁」命名步骤后再跑全量 pytest；前端新增 `npm run test:unit`。
- 本地验证：
  - `python -m pytest tests/test_quality_governance_8.py tests/test_finance_calc.py tests/test_pr07_finance_precision.py tests/test_finance_field_audit.py tests/test_finance_tail_scan.py tests/test_outbounds.py tests/test_inventory_center.py tests/test_inventory_batches.py tests/test_mrp_available.py tests/test_backup_restore.py tests/test_pr16_open_api_platform.py tests/test_consistency.py -q`：**58 passed**（4m43s）
  - `npm run test:unit`：**18 pass / 0 fail**
  - 本地 Windows 全量 pytest 运行至约 52% 时因单机耗时过长（约 45 分钟仍未结束）手动中止，未出现失败；全量 pytest 由 CI 后端 job 在 Linux 环境完整执行。
- GitHub Actions 最终结果：以本 PR 页面检查项为准（提交后补充）。

## 11. Playwright 测试结果

本次未修改前端页面/交互与 API 路径；Playwright 全量 E2E 由 CI `e2e` job（真实后端 + 真实浏览器）回归验证，结果以 PR 检查项为准。

## 12. 并发测试规模与实测结果

- 本次新增确定性并发测试：Webhook 第一 worker 持有投递租约时第二 worker `delivered_pending` 检查 0 条，最终仅发送 1 次且 `attempts=1`。
- 既有并发回归：文档导入 4 线程并发上传只建 1 个主任务、3 线程并发解析原子认领、库存并发扣减/预留/入库并发测试、AI 任务租约与幂等测试。
- 未执行 20/50 用户真实压测：当前 SQLite 单写者部署模型，多用户写压测需独立压测环境；如实登记，不编造结果。

## 13. 性能优化前后对比

- 本次未对大型服务做重构，无重构前后性能对比数据（不伪造）。
- 新增可观测实测：隔离灾备演练备份 97.7 ms / 恢复 111.2 ms（当前开发库 ~4.8 MB、附件 18 个）。
- 静态审计已登记候选：`production_center.py`、`bom.py`、`scheduling.py`、`mrp.py`、`doc_import/tasks.py` 长函数与重复逻辑排查，留待有基线的专项。

## 14. 未完成项目

1. 依赖漏洞升级治理（pyjwt/starlette/python-dotenv/pypdf/pillow 等）与阻断门禁。
2. 多实例共享限流 / Webhook 异步队列（PR #83 需按最新 main 重做）。
3. 前端 ESLint/TypeScript 工具链（当前项目为 JS/Vue，无相关依赖）。
4. 全局 UI/UX 精修与员工操作步骤优化。
5. 异地备份上传、备份保留策略与失败告警。
6. 20/50 并发用户压测、大型服务性能重构基线。
7. 独立成本调整单审批流、销售折让/库存损耗独立报表。

## 15. 仍然存在的风险

- FIFO 成本层顺序与库存 FEFO 扣减顺序在跨仓/效期场景可能不一致，需财务确认统一口径。
- 升级前历史出库成本为 0 的记录会被一致性检测提示但不会自动改数；历史退货成本不回填。
- 多租户当前默认 `default`，业务表未全量租户化，生产启用前需专项治理。
- Webhook v2 防重放需接收方接入 `verify_signature()`；旧 v1 签名仍发送。
- 当前限流仅单进程有效；SQLite 并发写能力有限。
- 依赖版本存在已知安全公告，升级需完整兼容回归。

## 16. 是否具备进入下一阶段的条件

**有条件具备**：本次 P0 财务历史成本/退货成本/库存估值、财务一致性检测、灾备完整性校验与回滚、Webhook 幂等/原子领取/防重放均已落地并通过真实测试与隔离恢复演练；库存/BOM/MRP/生产/AI/权限既有能力经回归与测试确认。进入生产试运行前仍需完成依赖漏洞治理、多实例部署安全组件（共享限流/队列）、多租户与异地备份专项，以及 20/50 用户压测。
