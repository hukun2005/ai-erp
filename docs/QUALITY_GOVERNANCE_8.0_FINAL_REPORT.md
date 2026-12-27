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
- `backend/requirements.txt`、`backend/requirements-dev.txt`
- `backend/app/config.py`
- `backend/app/database.py`
- `backend/app/main.py`
- `backend/app/models.py`
- `backend/app/routers/backup.py`
- `backend/app/routers/finance.py`
- `backend/app/services/analytics.py`
- `backend/app/services/backup.py`
- `backend/app/services/consistency.py`
- `backend/app/services/open_api.py`
- `backend/app/services/production_center/mrp.py`
- `backend/app/services/returns.py`
- `backend/app/services/webhooks.py`
- `backend/tests/test_finance_field_audit.py`
- `backend/tests/test_quality_governance_8.py`（新增 13 个用例）
- `docs/QUALITY_GOVERNANCE_8.0_AUDIT.md`（新增）
- `docs/QUALITY_GOVERNANCE_8.0_FINAL_REPORT.md`（新增）

## 5. 财务修复结果

- **历史成本不可变**：`finance/overview` 与 `finance/trend` 的实际销售成本改为 `OutboundItem.cost_amount`（仅 `shipped/signed` 出库单）减已确认销售退货成本回冲；不再使用 `Product.cost_price` 重算历史成本。预计成本按当前移动均价单独以 `estimated_cost` / `estimated_gross_profit` 返回，不混入实际毛利。
- **退货成本回冲**：`SalesReturnItem` 新增 `unit_cost/cost_amount`（`ensure_schema` 增量补列，兼容旧库）；确认退货时按原订单已出库成本加权平均入库并记录，库存成本层不再被当前均价覆盖。
- **库存估值**：`analytics.inventory_value()` 优先使用 `StockBalance.unit_cost` 批次成本层，缺失回退 `avg_cost`/`cost_price`。
- **自动核对**：`consistency.check_finance()` 新增 `voucher_imbalance`（已记账凭证借贷差额 > 0.01）与 `outbound_cost_missing`（已出库行成本为 0 且商品有成本口径）；只报异常与建议，不覆盖原始记录。
- **结账保护**：回归确认 `gl.period_closed` + `period.ensure_open` 阻止已结账期间写入（新增测试覆盖）。
- 复核确认既有库存调整单已支持 `adjust_type=cost`（调整后单位成本、原因、金额、操作人、过账/取消与审计），未重复建设；销售折让/库存损耗独立报表未新建。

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
- 新增异地/第二存储镜像：`BACKUP_MIRROR_DIR` 配置后每次备份同步复制 ZIP 与 `.sha256` 校验旁文件；`BACKUP_RETENTION_COUNT`（默认 30）自动清理主目录与镜像目录最旧备份；`GET /api/backups/status` 暴露最近备份时间、失败原因、镜像错误、维护状态；镜像失败不影响主备份但记录告警日志。
- 未完成：对象存储 SDK（S3/OSS）直传未接入（当前通过可挂载/同步目录实现异地第二副本）。

## 8. 权限安全修复结果

- 现有权限体系复核：直读数据库无用户缓存、撤销即时生效；多角色并集 + 用户级 allow/deny（deny 优先）；数据范围列表/详情/修改统一校验；开放 API Key 只存 SHA-256、停用/过期/IP/Scope 校验、幂等键、进程内带锁滑动窗口限流。
- 本次修复 Webhook：`webhook_deliveries(endpoint_id, dedupe_key)` 部分唯一索引 + `IntegrityError` 处理防重复入队；`deliver_pending` 与即时投递条件 UPDATE 原子领取（`sending` + 5 分钟租约，崩溃后自动回收）；新增 `X-ERP-Timestamp` / `X-ERP-Signature-V2` 与 `verify_signature()` 防重放（保留 v1 兼容）。
- 开放 API 多实例限流：新增数据库共享固定窗口限流（`api_rate_limit_counters` 复合主键 + `INSERT ... ON CONFLICT ... RETURNING` 原子自增，SQLite/PostgreSQL 通用），默认 `OPEN_API_RATE_LIMIT_BACKEND=db`，`memory` 可回退单进程滑动窗口；数据库异常时回退进程内限流并记录告警。测试用两个独立 session 清空内存桶后验证共享计数与 429。
- PR #83 评估：仍为开放且冲突，包含可插拔 Redis 限流/Webhook 异步队列/开放 API 管理中心；未直接合并，按最新 main 重做仍需保留。Webhook 已具备落库异步重试调度（`scheduler._webhook_retry`）+ 原子领取 + 租约恢复，不依赖 PR #83。
- 依赖漏洞治理：升级 `fastapi 0.115.4→0.168.5`、`PyJWT 2.9.0→2.15.0`、`python-dotenv 1.0.1→1.2.2`、`pypdf 6.21.4→7.2.0`（starlette 随 fastapi 升级至 1.10.0 修复公告）；CI 新增 `pip-audit` 阻断步骤，仅显式忽略无上游修复版本的 `pillow 13.0.0 CVE-2026-137940`；本地 `pip-audit` 结果 `No known vulnerabilities found, 1 ignored`。`npm audit` 受本地镜像端点限制未执行。

## 9. AI 自动化修复结果

- 复核 `services/autonomous/`：持久化任务状态机 + 租约/心跳 + 超时回收、租户内幂等键唯一约束、步骤/事件/重试/Outbox 留痕、失败分类、L1-L4 边界与审批要求；`test_autonomous_engine/reliability/security/anomaly`、`test_ai_security` 覆盖。
- 本次未改动 AI 引擎代码（审计确认既有能力满足核心要求），仅纳入 CI 权限与 AI 安全命名门禁。

## 10. CI 运行结果

- 工作流改动：后端新增「依赖一致性检查 `pip check`」「依赖漏洞检查 `pip-audit`」「数据库迁移与灾备/一致性质量门禁」「API 权限与 AI 安全门禁」命名步骤后再跑全量 pytest；前端新增 `npm run test:unit`；后端超时调整为 40 分钟。
- 本地验证（第一轮提交，CI run 52064079155 全部通过：后端全量 762 passed、前端 18 单测 + 构建、桌面配置、Playwright E2E 全量 17m47s）：
  - 定向回归 58 passed（4m43s）；前端单测 18 pass。
- 追加变更本地验证：
  - `pytest tests/test_quality_governance_8.py tests/test_pr13_open_api.py tests/test_pr16_open_api_platform.py tests/test_backup_restore.py -q`：**27 passed**
  - `pytest tests/test_mrp_available.py tests/test_production_center.py tests/test_pr05_bom_production.py -q`：**49 passed**
  - `pytest tests/test_quality_governance_8.py tests/test_pr16_open_api_platform.py tests/test_pr13_open_api.py tests/test_permission_security.py tests/test_ai_security.py tests/test_autonomous_security.py tests/test_finance_field_audit.py -q`：**49 passed**（升级依赖后）
  - `pip-audit -r requirements.txt --ignore-vuln CVE-2026-137940`：**No known vulnerabilities found, 1 ignored**
  - 追加提交的完整 CI 结果以 PR 检查项为准。

## 11. Playwright 测试结果

本次未修改前端页面/交互与 API 路径；Playwright 全量 E2E 由 CI `e2e` job（真实后端 + 真实浏览器）回归验证，结果以 PR 检查项为准。

## 12. 并发测试规模与实测结果

- 本次新增确定性并发测试：Webhook 第一 worker 持有投递租约时第二 worker `delivered_pending` 检查 0 条，最终仅发送 1 次且 `attempts=1`。
- 既有并发回归：文档导入 4 线程并发上传只建 1 个主任务、3 线程并发解析原子认领、库存并发扣减/预留/入库并发测试、AI 任务租约与幂等测试。
- **5/20/50 并发用户真实压测（隔离复制开发库 + 真实 uvicorn + httpx 多线程，混合 GET 仪表盘/库存汇总与 POST 库存调整出入库，每用户 16 请求）**：
  - 5 用户：80 请求，80 个 2xx，0 错误，1.57 s，50.9 RPS，平均 44.2 ms，P95 86.6 ms
  - 20 用户：320 请求，320 个 2xx，0 错误，5.86 s，54.6 RPS，平均 137.5 ms，P95 585.7 ms
  - 50 用户：800 请求，800 个 2xx，0 错误，14.3 s，56.0 RPS，平均 330.9 ms，P95 1673.6 ms
  - 环境限制：SQLite WAL 单机部署、本机回环网络；高并发延迟随写锁排队增长，生产多实例建议切换 PostgreSQL 并复测。

## 13. 性能优化前后对比

- **MRP 多级 BOM 展开 N+1 优化（`services/production_center/mrp.py`）**：单次展开内缓存商品与有效 BOM 查询（`_product_cache`/`_bom_cache`），保持公共 API 与结果不变。基准（10 半成品 × 20 原料 = 200 叶节点）：SQL 查询 **84 → 44 次（-47.6%）**，单次展开平均耗时 **36.44 ms → 21.49 ms（-41.0%）**；`test_mrp_available`/`test_production_center`/`test_pr05_bom_production` 49 passed。
- 新增可观测实测：隔离灾备演练备份 97.7 ms / 恢复 111.2 ms（当前开发库 ~4.8 MB、附件 18 个）。
- 未重构：`production_center.py`、`bom.py`、`scheduling.py`、`doc_import/tasks.py` 的长函数/重复逻辑未系统拆分（需独立基线专项，避免无依据大改）。

## 14. 未完成项目

1. `pillow 13.0.0` 的 CVE-2026-137940 上游暂无修复版本（CI 显式忽略并登记）；`npm audit` 受本地镜像限制未执行；PR #83 的 Redis 限流/开放 API 管理中心需按最新 main 重做（当前用数据库共享限流替代）。
2. 前端 ESLint/TypeScript 工具链（当前项目为 JS/Vue，无相关依赖）。
3. 全局 UI/UX 精修与员工操作步骤优化（本轮仅审计现有交互规范，未新增工作台）。
4. 对象存储（S3/OSS）直传（当前以 `BACKUP_MIRROR_DIR` 目录镜像实现第二副本）。
5. 大型服务（`production_center.py`/`bom.py`/`scheduling.py`/`doc_import/tasks.py`）重构与更多 N+1 基线（已完成 MRP 展开优化）。
6. 销售折让/库存损耗独立报表（既有成本调整单已复核可用）。

## 15. 仍然存在的风险

- FIFO 成本层顺序与库存 FEFO 扣减顺序在跨仓/效期场景可能不一致，需财务确认统一口径。
- 升级前历史出库成本为 0 的记录会被一致性检测提示但不会自动改数；历史退货成本不回填。
- 多租户当前默认 `default`，业务表未全量租户化，生产启用前需专项治理。
- Webhook v2 防重放需接收方接入 `verify_signature()`；旧 v1 签名仍发送。
- 开放 API 限流默认使用共享数据库原子计数（多实例共享同一库时有效）；若配置 `memory` 则仅单进程有效；SQLite 并发写能力有限（50 用户压测 0 错误但 P95 延迟上升至 1.67 s）。
- `pillow 13.0.0` 存在上游暂无修复版本的 CVE-2026-137940（CI 显式忽略并登记），其余锁定依赖已升级并通过 `pip-audit`。

## 16. 是否具备进入下一阶段的条件

**有条件具备**：本次 P0 财务历史成本/退货成本/库存估值、财务一致性检测、灾备完整性校验与回滚、Webhook 幂等/原子领取/防重放均已落地并通过真实测试与隔离恢复演练；库存/BOM/MRP/生产/AI/权限既有能力经回归与测试确认。进入生产试运行前仍需完成依赖漏洞治理、多实例部署安全组件（共享限流/队列）、多租户与异地备份专项，以及 20/50 用户压测。
