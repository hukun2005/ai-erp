# AI-ERP 企业正式交付前最终审计 6.0

## 1. 结论摘要

**最终评级：B 级（仅允许限定范围试运行，不批准无条件正式交付）。**

本轮以仓库最新 `main` 的真实代码为基线，发现并修复了 6 类会导致重复入账、丢失库存更新或超额预留的并发缺陷，其中 5 类由修复前的真实并发回归动态复现。修复后，新增的 7 项真实并发/冻结口径回归全部通过；最新 `main` 的 GitHub CI 四个任务也全部成功。但备份恢复仍不是可审计的企业灾备流程，财务自动凭证与出库成本口径不足，远程部署默认仍是明文 HTTP，且没有真实员工 UAT、目标规模性能测试、生产数据迁移演练和 Windows 10/11 安装升级验收。因此不能判定为 A 级。

允许的试运行范围、禁止范围和下一阶段工作见第 8、9 节。本次未新增员工工作台、未新增业务模块，未执行 Windows 7/Chromium 108 专项测试，未访问或修改任何生产数据库，未合并任何 PR，未发布 Release 或更新安装包。

## 2. 审计基线

| 项目 | 实测值 |
|---|---|
| 原目标仓库 | https://github.com/hukun2005/ai-erp |
| 原 `main` SHA | `1539fd63570b34462fc4bd825762f9c0c09e10f7` |
| 原 `main` 提交时间 | 2026-12-25T18:23:37+08:00 |
| 审计日期（Asia/Shanghai） | 2026-12-25 |
| 审计分支 | `audit/enterprise-go-live-6.0` |
| 本地隔离副本 | `ai-erp-enterprise-audit-6.0` |
| 开放 PR | #83（未合并，不计入本次交付基线） |
| 最近合并 PR（抽样核对） | #108 `1539fd6`、#109 `4093dc5`、#107 `f18abc3`、#106 `be079ac`、#104 `765ffe1`、#103 `3141744`、#102 `08809e5` |
| 最新 `main` CI | run 51769976805，后端测试、前端构建、Playwright E2E、桌面端配置检查 4/4 success |

验证方式：

- 用 `gh api`/`gh pr`/`gh run view` 重新读取 main、开放 PR、最近合并 PR、最近 CI 任务和结论。
- 克隆最新 main 后创建独立审计分支；未使用工作区中其他旧分支的未提交修改或历史审计结论。
- 静态阅读业务、库存、权限、财务、备份、CI、桌面端与限制文档。
- 在独立临时 SQLite 数据库执行只读代码审查、前端构建和回归测试；未在真实生产数据库执行压力、迁移或恢复。

## 3. 实际检查范围

### 3.1 架构与模块

- 后端：FastAPI 路由（`backend/app/routers`，包括销售、采购、入库、出库、退货、调拨、盘点、调整、生产/BOM、质量、财务、总账、备份、权限等）；SQLAlchemy 2 模型与服务；SQLite 默认连接、WAL、`ensure_schema()` 增量补列。
- 前端：Vue 3 + Vite + Element Plus；生产构建；`frontend/tests/unit` 权限菜单、路由、导入解析单元测试；不将单元测试等同 Playwright E2E。
- 桌面：Electron 主进程/预加载配置与升级、备份触发路径的源代码与既有限制；未在 Windows 10/11 实机安装/升级/卸载。
- CI/交付：`.github/workflows/ci.yml`、`release.yml`、现有性能/稳定性/财务/权限审计文档。

### 3.2 核心文件（本轮直接检查或修改）

- 库存/事务：`backend/app/services/stock.py`、`reservation.py`、`outbound.py`、`sales_orders.py`、`returns.py`、`transfer.py`、`backend/app/routers/inbounds.py`、`purchase.py`、`backend/app/versioning.py`、`backend/app/database.py`。
- 权限：`backend/app/deps.py`、`permissions.py`、`security.py`、`scoping.py`、`services/access_control.py`、`routers/auth.py`、`routers/uploads.py`、`services/files.py`、`routers/ledger.py`、`routers/period.py`。
- 财务/成本：`backend/app/services/gl.py`、`backend/app/services/production_center/costing.py`、`backend/app/models.py` 的 `Account`、`Voucher`、`VoucherLine`、`AccountPeriod`、`Payment`、`Invoice` 等，及财务/总账/期间路由。
- 备份/运维/性能：`backend/app/services/backup.py`、`routers/backup.py`、`scheduler.py`、`desktop/electron/diagnostics.js`、`backend/scripts/bench_enterprise_scale.py`、`backend/tests/test_backup_restore.py`、`test_concurrency.py`、`test_database_pool_config.py`、`docs/AI_ERP_ENTERPRISE_SCALE_REPORT.md`。
- 近期合并功能：PR #106–#109 的差异统计与当前主分支实现，`docs/smart-document-center-limitations.md`、`docs/production-center-limitations.md`、`backend/tests/test_document_import_intelligent.py`、`test_production_collaboration.py` 等。

## 4. PR #108 / #109 整合判断

- **PR #109（BOM 与生产协同）**：合并提交 `4093dc5` 在 main 上；生产协同后端服务、MRP、排程、领料/退料、完工、追溯、成本、生产中心页面与测试已合并。当前限制文档仍明确：采购在途不扣减净需求、排程是单目标启发式、不良/返工不进入隔离库存、无后台任务队列、未做真实 Win7 验证。故属于“已整合且有测试的功能”，不是“企业级有限产能/完整成本核算已验收”。
- **PR #108（智能单据中心）**：合并提交 `1539fd6` 在 main 上；模板记忆/范围、别名、历史元数据、解析与验证、前端导入视图及 552 行相关测试均已合并。限制文档说明单租户、OCR 依赖引擎、复杂版式仍人工核对、同步请求无队列、打印状态只代表已提交。故属于“已整合并可试用的文档导入能力”，不等于所有扫描件/版式都已验证。
- 这两个 PR 的合并和 main CI 成功只证明代码已进入 main 且既有 CI 通过；没有自动产生真实员工 UAT、生产规模压力或企业数据迁移的通过证据。

## 5. 本轮实际测试结果

| 验证项 | 状态 | 实际证据 |
|---|---|---|
| 最新 main GitHub CI | 已执行且通过 | run 51769976805：后端、前端、E2E、桌面配置 4/4 success；不作为本地并发或灾备实测 |
| 修复前库存并发回归 | 已执行但失败（修复依据） | 新增 `backend/tests/test_enterprise_inventory_concurrency.py` 当时 5 failed / 1 passed，64.06s；失败集中在真实并发写路径 |
| 修复后库存并发回归 | 已执行且通过 | 同一文件 7 passed，52.75s；临时 SQLite、独立 Session、真实 FastAPI 路由、线程屏障同步发请求；含冻结库存排除及 8/10 退货自计数修正回归 |
| 受影响既有后端回归 | 已执行且通过 | 幂等/采购/销售 15 passed（111.27s）；出库 4 passed（30.57s）；工作流/调拨/备份 19 passed（90.00s）；退货审批/单据关联 16 passed（120.05s）；审计追加保护/哈希链 4 passed（29.64s）；合计 58 个既有用例 + 7 个新增 = 65 passed |
| 前端生产构建 | 已执行且通过 | `node node_modules/vite/bin/vite.js build`，2519 modules，12.28s；有父目录 tsconfig `es2024` 警告但不阻断 |
| 前端单元测试 | 已执行且通过 | 18 tests，18 pass，0 fail（权限菜单/路由/导入解析） |
| Playwright E2E | 分支首轮已执行但失败；修复后待分支 CI 复跑 | run 51788978253 实际 122 项：117 passed / 2 failed / 2 skipped / 1 did not run。失败为 `core-modules.spec.js` 固定等待竞态和 `hybrid-return.spec.js` 确认自计数回归；已修复，不把修复前结果当通过 |
| 备份/恢复自动化 | 仅检查现有测试代码；本报告不宣称完成企业级恢复演练 | 现有 `test_backup_restore.py` 只覆盖 SQLite 文件往返和未知文件名拒绝，不含损坏归档/并发写/升级/异地恢复 |
| 20/50/100 并发性能压测 | 未执行 | 无真实 HTTP 压测、CPU/内存/连接池/慢 SQL/P99 实测；旧报告数值不作本轮结果 |
| Windows 10/11 安装、升级、回退 | 未执行 | 只阅读配置/桌面脚本；未打包、未发布 |
| 真实员工 UAT | 未执行 | 只有测试账号/自动化；需按岗位由企业人员签字 |
| 生产数据迁移演练 | 未执行 | 只有脚本/文档级检查，无多轮真实结构迁移证据 |

### 5.1 定向回归的说明

修复后已重跑：`test_idempotency_flow.py`、`test_pr02_purchase_closure.py`、`test_pr03_sales_closure.py` 共 **15 passed / 0 failed，111.27s**；`test_outbounds.py` **4 passed，30.57s**；`test_order_workflow.py`、`test_pr04_warehouse_closure.py`、`test_backup_restore.py`、`test_upgrade_backup.py` 共 **19 passed，90.00s**；`test_document_link_completion.py`、`test_v108_approval_exec.py` 共 **16 passed，120.05s**；`test_audit_center.py` **4 passed，29.64s**。加上 7 个新增并发/冻结口径用例，本轮本地共执行 **65 个不同用例，全部通过**（测试进程均隔离临时 SQLite）。本地未完成修复后全量套件；最新修复后的全量结果以 GitHub Actions 的 `audit/enterprise-go-live-6.0` PR 检查为准，不把未完成或被中断的本地测试写成通过。定向结果若与 CI 时序不同，以重新运行的 CI/失败日志继续定位，不以删除断言换取绿色。

## 6. 问题清单

### P0（阻断路径，已修复）

| 编号 | 复现证据 | 影响 | 修复与回归 |
|---|---|---|---|
| P0-1 | `test_concurrent_inbound_confirm_of_same_document_posts_once`：修复前 2 个确认请求均 200 | 同一入库单可重复入库存/写多条流水 | `inbounds.py` 条件状态声明 `draft→confirmed`；`versioning.claim_status`；同文件用例修复后通过 |
| P0-2 | `test_concurrent_distinct_inbounds_both_increment_without_lost_update`：修复前最终库存/商品汇总为 150（应 200） | 并发入库丢失更新，账实不符 | `stock.lock_product_rows` 取得商品行写锁后再读余额；修复后 200，流水首尾 100→150→200 |
| P0-3 | `test_concurrent_ship_of_same_outbound_deducts_once`：修复前一个 200、一个 500 | 同一出库单状态竞争，产生未处理异常；不同 OQC/数据排列下可能重复扣减 | `outbound.ship` 先条件声明 `draft→shipped` 再扣库存；修复后仅一个成功，无 5xx，库存 90 |
| P0-4 | `test_concurrent_cancel_of_shipped_outbound_restocks_once`：修复前两个取消请求均 200 | 重复回库/流水/预留副作用，库存一致性不可信 | `outbound.cancel` 条件声明取消；修复后仅一个成功、回库流水 1 条、库存恢复 100 |
| P0-5 | `test_concurrent_order_confirmation_does_not_over_reserve`：修复前两个订单确认均 200 | 100 库存可被两个各 70 的订单同时预留，形成 140 超额占用 | 订单确认先锁定商品行并按 `StockBalance.quantity-frozen_qty-活跃预留` 校验；修复后一单一单成功，预留 70 |
| P0-6 | 代码审计发现退货确认只做非原子草稿检查；新增 `test_concurrent_return_confirmation_restocks_once`；分支首次 E2E 进一步发现状态声明后把自己计入已退数量 | 并发确认可能重复入库/重复记账；合法的大额退货被误拒 | 状态声明 + 商品锁；已退数量查询排除当前退货单 ID；回归改为 8/10 退货，库存 90→98、流水 1 条 |

上述修复之后，**已证实 P0 在回归用例覆盖范围内关闭**；不等于整个系统再无 P0，未覆盖的盘点、手工调整、生产领退料、成本冲销仍需补充专用并发用例。

### 附加修复（P1，已关闭）

- **生产库审计日志写入被追加保护触发器阻断**：分支首次 E2E 的 `uvicorn-e2e.log` 显示 `record()` 先 INSERT、再回写 hash，触发 `UPDATE audit_logs SET hash=?`，被 SQLite 追加保护触发器拒绝，异常被捕获后审计记录丢失并堆出大量 traceback。修复为 `BEGIN IMMEDIATE` 串行化后读取上一条 hash，显式设置 `created_at`，一次 INSERT 带齐 `prev_hash/hash`；`test_audit_center.py` 新增“启用触发器后仍写入且链有效”回归，4 passed（29.64s）。
- **E2E 测试竞态**：`core-modules.spec.js` 在标题可见后只固定等 800ms，慢机器上成功的 `/api/sales-orders` 响应晚到被误判“未请求”；改为 `expect.poll` 最多等 30s 响应，不放松接口状态/500 断言。分支首次 E2E 117 passed；这两项修正后的复验以最新 PR checks 为准。

### P1（未解决，限制正式交付）

1. **备份范围/失败处理不足**：`services/backup.py:27-33,57-90` 对非 SQLite 会退回默认路径，找不到库时 `_snapshot_db` 直接返回；`create_backup` 仍可能生成只含上传附件的“成功”压缩包。只备份 SQLite+uploads，不含 `.env`/桌面配置/密钥存储；无清单、哈希、加密、保留/异地。自动备份默认关闭（`config.py:161-163`），失败告警不足（`scheduler.py:143-152`）。
2. **恢复非原子且无预恢复保护**：`services/backup.py:106-139` 对运行库直接写回，数据库和 uploads 分两步替换，无维护锁/预恢复快照/完整性校验/版本/缺件清单；损坏 zip、异常中断可能留下混合状态。路由 `routers/backup.py:32-39` 只捕获 `ValueError`，其他 I/O/DB 异常会成为 500。
3. **桌面诊断备份/恢复语义不一致**：`desktop/electron/diagnostics.js:118-135` 直接复制运行中的 db/-wal/-shm，非在线备份 API，且没有对应恢复入口；诊断包包含配置和业务库，存在敏感信息外带风险（`diagnostics.js:86-115`）。
4. **远程/生产配置安全边界不足**：后端可由桌面启动为局域网监听且未强制 TLS（`desktop_entry.py`、electron 启动参数），远程地址可为 HTTP；`SECRET_KEY` 默认值/示例占位值只是告警或直接接受（`config.py:33,185-190`）。CI 设置的是 `JWT_SECRET`，代码实际读 `SECRET_KEY`，导致 CI 使用开发默认密钥。登录无频率限制/锁定（`routers/auth.py:42-55`）。仅适合同一受信设备的本机试用，不应直接暴露到不可信局域网/公网。
5. **附件静态目录公开**：`main.py:149-150` 将 uploads 挂载为无需鉴权的 StaticFiles；随机 UUID 文件名不等于授权。拿到 URL 的未登录者可能读取上传文件；不能宣称附件访问隔离已完成。
6. **财务自动凭证口径不完整**：`services/gl.py:266-401` 按已确认销售订单全单确认收入/成本并删除重建自动凭证；不是按实际出库/开票/退货逐笔过账，成本取当前 `avg_cost` 而非实际出库成本，部分出库/退货/采购入库单与订单口径可能不一致。可以称为业务台账+辅助凭证初版，不能称为完整、可审计的法定财务核算。
7. **生产协同未覆盖的边界**：`docs/production-center-limitations.md` 明确采购在途不扣减、调度为启发式、无后台队列、不良/返工不进入隔离库存、无真实 Win7 验证；这些限制应在试运行合同中列明。生产领料/退料的并发只做了源码/唯一键/行锁审查，未完成专门并发复现。
8. **权限/对象级隔离未达到企业全覆盖**：已有 `test_pr09_permission_matrix`、越权/数据范围/字段脱敏测试，但 `/uploads` 公开、导出/打印临时文件、桌面诊断包和后台任务仍需要专门渗透测试；系统没有真实多租户表，不能向多企业共用同一实例的部署模式交付。

### P2（一般问题）

- `main.py:235-244` 的 `/api/health` 仅返回固定 `ok` 和配置/调度名，不检查数据库可写、磁盘、最近备份、迁移版本；不应当作 Kubernetes/企业监控 readiness。
- 日志/审计：非桌面启动未落盘规范、缺少集中日志/告警和结构化指标；`audit.py` 对 `X-Forwarded-For` 的处理不应在未配置可信代理时直接信任。
- CI 设置 `SCHEDULER_ENABLED=0` 不覆盖自动备份/调度；`release.yml` 禁用签名且无安装/升级/恢复烟测；Ubuntu 测试不能替代 Windows 文件锁/安装验证。
- 性能：`docs/AI_ERP_ENTERPRISE_SCALE_REPORT.md` 是旧基线结果，报告中的“中位”字段与结果 JSON 的 max/mean 标注需复核；`test_concurrency.py` 只有小规模只读请求，不是 100 并发企业压测；`test_database_pool_config.py` 只是连接池配置断言。SQLite 100 写并发不能由 WAL + 连接池推导。
- 前端大组件/轮询风险（`DocumentImport.vue`、`EnterpriseSpreadsheetGrid.vue`、`MainLayout.vue` 轮询）尚无本审计分支的真实大数据集/低配机测量。

### P3（后续改进）

- `models.py`、`services/pro_data.py`、`routers/bom.py`、`routers/production_center.py`、`services/production_center/*` 等多个 1000–4000 行文件维护成本高；拆分必须伴随回归测试，不作为本轮交付前置条件。

## 7. 分项结论

- **业务闭环**：销售→采购→入库→出库→退货→调拨主路径已有大量路由与单元/集成测试，PR #108/#109 确已整合；但本次未完成一条由真实岗位 UAT 确认的端到端闭环，场景 A/C 仅看代码/测试存在性，不能标记“已人工验收”。
- **库存一致性**：已证实的并发丢失更新、重复确认、超额预留已修复，新增 7 项回归通过。统一读取 `StockBalance`（含 frozen）并使用已有 stock 服务；但直接改 `StockBalance` 的其余路径和批量/后台任务尚未全覆盖，不能承诺任意 SQL 并发下绝对一致。
- **权限安全**：声明式权限门禁、用户/角色/deny/数据范围/字段脱敏有测试与实现；未发现经动态复现的跨用户 P0 绕过，但附件公开与部署默认安全未达正式交付。
- **财务核算边界**：应收/应付/收付款/发票/税务报表/期间/总账凭证已有代码与部分测试；不是完整财务核算系统。需要额外专业会计准则确认、实际出库成本结转、凭证审核/冲销/审计、总账与业务对账后才可承担法定财务核算。
- **并发/性能**：仅完成本机临时 SQLite 的小规模并发库存回归；没有真实 HTTP/持续负载/CPU/RSS/P95/P99，不能宣称支持 50/100 用户极限性能。
- **备份/灾备**：SQLite 在线备份 API 和 zip 恢复单元测试存在，但不是企业可审计灾备；没有本次独立环境的完整数据恢复演练，RPO/RTO 只能作为建议目标而非已达成能力。
- **数据迁移/UAT/生产部署**：未执行旧系统数据迁移演练、真实岗位签字 UAT、Windows 10/11 安装升级验收、HTTPS/密钥/监控检查；这些是正式交付前必须完成的专项。

## 8. 允许与禁止的交付范围

**可作为 B 级限定试运行（必须保留人工复核、每日外部备份、仅本机/受信内网）：**

1. 单一企业、单组织的小规模试点；使用隔离测试数据库先导入脱敏/经授权的数据。
2. 采购入库、销售订单草稿/确认、出库、退货、调拨的常规低并发操作；由财务/仓库人员每日核对库存与单据。
3. 智能单据中心作为人工复核的导入助手：模板记忆/别名/历史元数据在授权文件、明确范围、人工确认后使用；不能将 AI/OCR 输出直接作为正式过账依据。
4. 生产工单/BOM/MRP/排程作为计划建议；MRP 结果需考虑文档列出的采购在途未建模等限制并由计划员确认。
5. 财务使用现有应收应付、收付款和报表做业务辅助台账；法定报表、成本结转、税务申报由专业财务系统/人员复核，不得把本系统报表直接作为完整会计账簿。

**暂不允许交付/必须补验：**

- 多租户或不同企业共享数据库/附件存储；未授权公开网络或直接暴露 HTTP/无 TLS 的局域网部署。
- 50/100 用户生产压力、长时间稳定性、故障注入下的吞吐/SLA 承诺；未做真实 HTTP 压测前的“企业级 100 并发通过”宣传。
- 自动无人值守财务月结、法定总账、实际成本核算、税务合规性签字；不要把辅助凭证报表当成完整财务核算。
- 在没有经过演练的备份、升级回退和迁移回退方案前，导入唯一真实生产账套或覆盖唯一数据副本。
- 未完成真实岗位 UAT、安全透渗、Windows 10/11 安装升级验证前的“A 级正式交付”。

## 9. 下一阶段必须完成的工作

1. 备份/恢复：备份失败必须失败并告警；停写/维护模式、预恢复备份、完整性/版本/附件清单校验、原子替换/失败回滚；数据库+uploads+配置+权限联合恢复演练并记录大小/耗时/丢失情况；制定并验证 RPO/RTO 与异地/加密保留策略。
2. 安全：生产强制随机 `SECRET_KEY`/拒绝示例值；远程强制 TLS，限制 CORS，登录限速/锁定；附件下载改为与业务权限一致并补测试；诊断包默认脱敏且不含业务库/明文密钥。
3. 财务：按实际出库、退货、发票、收付款建模自动凭证，区分标准成本与实际成本，保留历史快照、红字冲销/审核/审计链；由专业财务确认范围，未实现部分明示不适用。
4. 生产/库存：给生产领料/退料、盘点、调整、成本冲销、质量冻结/解冻补并发测试与隔离行锁；对多商品并发建立锁顺序和死锁重试策略；执行库存余额=流水=仓库/批次/预留/冻结的自动核对清单。
5. 性能：真实 uvicorn + 临时 SQLite WAL + 合成企业规模数据，逐级 5/20/50/100 并发，按查询/写混合记录 p50/p95/p99、吞吐、错误分类、CPU/RSS、连接池和慢 SQL；无法承载的等级明确标未执行，不能用 TestClient 只读结果替代。
6. CI/发布：修正 `SECRET_KEY` 配置，增加 Windows job、备份恢复/调度测试、安装升级烟测、签名与版本回退；修复 release 禁用签名风险，保持不自动合并/不自动发布。
7. 迁移/UAT：完成至少两轮迁移演练（商品/客户/供应商/仓库/BOM/期初库存/批次/未完成订单/工单/应收应付），记录映射、重复/缺失、数量金额核对、日志与失败回退；按管理员/销售/采购/仓库/生产/管理岗位执行真实 UAT 并签字，不接受以单元测试代替。

## 10. 财务能力真实成熟度

详见 [finance-scope-audit.md](finance-scope-audit.md)。简要结论：已有应收/应付/收付款/发票/部分税务/总账科目与凭证/期间关账等“业务台账 + 辅助财务”能力；缺完整法定核算所需的实际成本、凭证审核/红字冲销、税务合规与审计链闭环，因此不标记为完整财务系统，也未在本轮擅自新增总账/会计模块。

## 11. 配套审计文件

- [企业业务闭环审计](enterprise-business-closure-audit.md)
- [库存一致性与事务安全审计](inventory-consistency-audit.md)
- [权限安全与数据隔离审计](permission-security-audit.md)
- [财务能力与成本边界](finance-scope-audit.md)
- [并发与性能审计](concurrency-performance-audit.md)
- [备份、恢复与运维审计](backup-disaster-recovery-audit.md)
- [企业 UAT 检查表](enterprise-uat-checklist.md)
- [企业已知限制](enterprise-known-limitations.md)

## 12. 交付判定

当前状态适合**B 级、限定范围、带人工复核和外部备份的试运行**；不满足 A 级正式交付所需的数据恢复、财务核算边界、生产部署安全、性能/UAT/迁移全部证据。PR 仅提交审计与修复供人工审查，禁止自动合并、自动发布或自动更新安装包。
