# AI-ERP 下一阶段底层架构统一与企业级稳定性验收报告（阶段版）

> 生成时间：2026-12-17（Asia/Shanghai）
> 最新 `main`：`1168d2a6055c7100092251e3438eb1ec2bbfcb29`
> 结论：**未完成最终验收**。本报告只记录截至当前已经验证的结果，不把“代码已提交/PR 已创建”等同于“功能已验收”。
> 当前全部 PR 保持 OPEN，未自动合并；未执行 force push、未删除分支、未更新安装包、未创建 Release。
> 按用户要求，系统关机将在全部目标完成、报告定稿并验证后执行；当前未关机。

## 1. 最新仓库状态

- 基线 `main`：`1168d2a`（Merge PR #80）。
- PR #84/#85 仍为 OPEN、MERGEABLE，base 均为 `1168d2a`。
- 原有开放 PR #81/#82/#83 未修改。
- 本轮新增 PR #86–#94，全部基于 `main`，保持 OPEN。
- 本轮未执行任何生产数据迁移或数据库结构变更。

## 2. PR #84 / #85 审查结论

审查报告：`docs/AI_ERP_PR84_PR85_REVIEW.md`

| 项目 | 结果 |
|---|---|
| PR #84 状态 | OPEN，CLEAN/MERGEABLE；head `cd784b9` |
| PR #85 状态 | OPEN，CLEAN/MERGEABLE；head `6253e5b` |
| 共享文件 | 无 |
| 代码冲突 | 无；两 PR 分别对 main 执行 `git merge-tree` 成功 |
| 数据库风险 | 无迁移、无字段变更 |
| API 风险 | #84 收紧必需初始化步骤不可跳过；#85 改变菜单/目录页面 name，旧 URL redirect 兼容 |
| 测试覆盖 | 两 PR 各自 CI 全绿 |
| 推荐顺序 | **先 #84，后 #85** |
| 是否已合并 | 否，由用户决定 |

## 3. 各 PR 状态

| PR | 内容 | 状态 | CI |
|---|---|---|---|
| [#84](https://github.com/hukun2005/ai-erp/pull/84) | 初始化向导空白修复、错误/空状态 | OPEN | 全绿 |
| [#85](https://github.com/hukun2005/ai-erp/pull/85) | 导航中心整合、旧 URL、权限标签 | OPEN | 全绿 |
| [#86](https://github.com/hukun2005/ai-erp/pull/86) | PR #84/#85 审查报告 | OPEN | 全绿 |
| [#87](https://github.com/hukun2005/ai-erp/pull/87) | 生产工单共享读取、旧下达适配生产服务 | OPEN | 新提交 CI 运行中（前一轮全绿） |
| [#88](https://github.com/hukun2005/ai-erp/pull/88) | 统一模型兼容通道 + 文档中心 OCR 模型网关 | OPEN | 全绿（run 49849775313） |
| [#89](https://github.com/hukun2005/ai-erp/pull/89) | 财务金额字段审计与只读尾差扫描 | OPEN | 新提交 CI 运行中（前一轮全绿） |
| [#90](https://github.com/hukun2005/ai-erp/pull/90) | AI 工具风险/审批元数据、L3 待审批留痕与批准后一次性执行 | OPEN | 新提交 CI 运行中（前一轮全绿） |
| [#91](https://github.com/hukun2005/ai-erp/pull/91) | 企业级规模并发基准、连接池、经营概览热点 | OPEN | 全绿（run 49840515120） |
| [#92](https://github.com/hukun2005/ai-erp/pull/92) | 下一阶段架构与稳定性验收报告（阶段版） | OPEN | 全绿（run 49847784833，正在继续更新） |
| [#93](https://github.com/hukun2005/ai-erp/pull/93) | 权限矩阵审计兼容 FastAPI 延迟包装路由 | OPEN | 全绿（run 49847643920） |
| [#94](https://github.com/hukun2005/ai-erp/pull/94) | 多实例角色权限覆盖按数据库版本即时重载 | OPEN | CI 运行中 |

## 4. 生产 API 统一情况

详细盘点：`docs/AI_ERP_PRODUCTION_API_AUDIT.md`

已完成：

- 旧生产接口与新生产协同中心共享 `list_orders_page` / `load_order` 查询层。
- 旧 `/api/production-orders` 增加 `X-AI-ERP-Deprecated` 兼容提示。
- 旧接口下达已调用 `production_center.orders.release_work_order(..., legacy=True)`；旧工序、BOM 快照、来源关联、旧成本口径迁入 `legacy_release.py`，旧路由移除重复实现。
- 契约测试：2 passed；生产相关回归：58 passed（615.42s）。

未完成：

- 状态机未统一；旧接口与生产协同中心仍各自处理 `draft/planned/released/in_progress/completed/cancelled` 的转换。
- 下达语义仍有两支：旧接口走共享服务的 `legacy=True` 分支（工序、BOM 快照、来源关联、旧成本）；新中心走默认分支（固化用料/状态）。已共享服务入口，但尚未合并为同一套语义。
- 领料：旧接口的请求指纹/幂等键与新材料台账尚未合并。
- 完工：旧接口允许不先报工；新中心要求报工，属于规则差异。
- 取消、成本口径、扫码/费用入口尚未统一。
- 旧接口未删除，旧页面、旧字段、工序扫码、生产费用能力保留。

结论：**生产服务统一完成共享读取、兼容标识与旧接口下达服务适配（阶段 1+），不能标记为生产统一完成。**

## 5. 旧 API 保留与迁移情况

- 旧生产 API 路径、参数、响应结构与排序保持。
- 旧接口保留工序扫码、生产费用、领料预览、删除草稿等旧页面能力。
- 旧 URL 与旧页面仍在；新中心作为统一业务中心入口。
- 未统计真实调用量，未删除任何旧 API。
- 后续必须先补调用量指标与迁移清单，再评估删除。

## 6. AI 底层架构调整情况

详细审计：`docs/AI_ERP_AI_INFRASTRUCTURE_AUDIT.md`、`docs/AI_ERP_AI_TOOL_RISK.md`

已完成：

- 文档中心 OCR 在无 `VISION_API_KEY` 时优先走 `ai.vision.ocr` 模型网关。
- 新增 `ai_models/legacy.py`，统一 `.env` LLM/VISION 通道的 Base URL、API Key、模型名、超时与请求构造；`ai_service`、doc_import、vision、OCR 的旧兼容分支全部改走该通道。
- AI 工具新增风险等级、自动执行、审批要求、超时、审计规则、输出 Schema 元数据。
- 需审批工具在注册表执行前返回 `approval_required`，不会调用 handler；被阻断的尝试写入 `AiActionLog` 的 **L3 / pending_approval**，记录用户、角色、工具、参数并返回审批记录编号；写日志失败不能放行。
- 新增 `execute_approved` 与 `POST /api/ai/tools/run` 的 `approval_log_id`：必须匹配 L3、approved、同一用户、同一工具、同一参数；执行前重新校验权限与参数；审批记录只能成功执行一次，参数不匹配/重复使用不调用 handler。
- 回归：AI 兼容通道/AI 助手/文档导入/OCR 相关 **46 passed**；工具风险/助手/安全 **34 passed**（89.50s）。

未完成：

- `.env` 兼容通道已集中但仍独立于模型中心预算、能力检测和主备切换；视觉解析仍有 `vision.py` 与 `ocr.py` 两套业务逻辑。
- 审批后一次性执行已在工具注册表实现，但尚未接入 `AutonomousTask` 任务链，也尚无真实业务高风险写工具；审批记录无过期策略。
- `timeout_seconds` 尚未在同步执行器中强制执行；`output_schema` 仍为通用 object。
- `AutonomousTask` 既有 reliability / engine / security / anomaly 测试 **38 passed**（350.02s）；尚未做多进程/多实例与真实故障恢复审计。
- OCR 网关调用未传入当前用户，调用日志用户归属待补。
- 现有模型调用测试主要覆盖 mock/路由，不覆盖真实多模型切换。

结论：**AI 入口、兼容通道与风险/待审批留痕阶段完成，底层基础设施尚未全部统一。**

## 7. 重复代码清理清单

已清理/共享：

- 生产旧/新 API 的列表和详情查询 SQL 合并到共享查询模块。
- 旧生产下达分支迁入 `production_center/legacy_release.py`，旧路由不再维护一份独立下达实现。
- 经营驾驶舱应收/应付基数从 ORM 实体加载改为列查询。
- 经营驾驶舱异常检测不再重复调用两次。
- 文档中心 OCR 不再维护独立的 HTTP 视觉模型调用作为首选路径。
- `.env` LLM/VISION 兼容 HTTP、URL、Key、超时集中到 `ai_models/legacy.py`。

未清理（候选）：

- 生产 `production.py` 与 `services/production_center/*` 的新建/领料/完工/取消/成本逻辑，以及新旧下达语义的差异分支。
- 视觉解析 `vision.py` 与 `document_center/ocr.py`。
- 应收/应付汇总在各服务中的重复读取（本轮只优化了 ORM 字段加载，未做请求级缓存）。
- 财务金额 `round` 调用（当前审计约 233 处匹配）。
- 既有重复报表/决策/链路看板展示接口（需按业务口径进一步确认，未删除）。

## 8. 财务精度审计结果

详细报告与完整字段清单：`docs/AI_ERP_MONEY_FIELD_AUDIT.md`

- 扫描 251 个 Float 列：金额 108、数量 82、比率/测量 57、语义不明确 4、未分类 0。
- 明确没有独立汇率字段；只有 currency 字符串字段。
- 现有 `finance_calc` 使用 Decimal/ROUND_HALF_UP，但覆盖不完整。
- 未修改数据库字段，未迁移历史数据。
- 约 233 处 `round` 金额处理匹配待逐项复核。
- 4 个语义不明确字段：`decision_records.actual_effect`、`prediction_snapshots.predicted/actual/error`。
- 新增只读扫描脚本 `audit_money_tails.py`（SQLite `mode=ro`，只执行 SELECT），检查金额尾差与半厘边界。
- 本地开发库 `backend/erp.db`：63 个已存在金额列扫描、45 列因旧库缺表跳过；尾差 0、半厘边界 0。
- `repro-setup-main/erp.db`：108 个金额列扫描；尾差 0、半厘边界 0。
- 以上仅为本地开发/复现库，不是生产库；生产只读副本扫描尚未执行。
- 数据库仍大量使用 Float，金融风险等级高。

结论：**审计与只读本地扫描完成，生产扫描、数据库迁移和统一计算覆盖未完成。**

## 9. 权限和数据隔离结果

已有权限矩阵测试、数据范围测试、AI 工具权限/数据隔离测试；本轮复跑：

- `test_data_permission.py`、`test_permission_security.py`、`test_pr11_ai_scope.py`、`test_pr09_permission_matrix.py` 合计 **34 passed**。
- 本地 FastAPI `0.165.0` 下，路由以 `_IncludedRouter` 懒加载，原审计脚本扫描 `app.routes` 时看不到内部路由，白名单被误判为 stale；项目锁定依赖为 FastAPI `0.115.4`，CI 使用锁定版本通过。
- PR #93 已让审计脚本递归遍历 `original_router.routes`，同时兼容 0.115.4 与 0.165.0；本地权限矩阵现已通过。
- 该问题属于测试工具版本兼容，不是业务权限漏洞。
- PR #94 增加角色模板版本签名与原子替换覆盖；`get_current_user` 在模板变化时重载本进程的 `has_permission(role)`/数据范围覆盖，防止多实例下 AI 工具、字段判断等使用旧的进程内权限。
- PR #94 回归：`test_access_control.py` + `test_pr14_access_hardening.py` + `test_role_override_multi_instance.py` + `test_permission_security.py` **20 passed**（188.66s）。

未完成：

- 真实多进程/多部署实例权限同步测试（PR #94 用共享 DB 的签名变化模拟另一实例；尚未启动两个服务进程实测）。
- 部门/客户/供应商/仓库隔离的全量 API 覆盖。
- 字段级敏感信息与 AI 工具跨模块权限的完整边界。

## 10. 数据一致性与并发结果

已完成/已有证据：

- 现有 `test_concurrency.py`、`test_idempotency_flow.py`、`test_pr05_bom_production.py`、`test_production_center.py` 等覆盖并发读、重复提交、生产领料幂等、重复出库/审核；本轮复跑 `test_concurrency.py` + `test_idempotency_flow.py` **6 passed**（60.97s）。
- 本轮生产相关回归 58 passed（615.42s）；财务/应收/应付/决策回归 19 passed、17 passed；财务字段审计与尾差扫描测试 3 passed；`AutonomousTask` reliability / engine / security / anomaly 测试 38 passed（350.02s）。
- 100 并发读基准（SQLite + TestClient）修复连接池后错误率 0，但延迟不达标。

未完成：

- 100 并发写压测（销售出库、生产领料、收款核销、重复提交）。
- 数据库断连、连接池耗尽、服务重启、任务恢复。
- 多实例下的任务防重与定时调度。
- 真实 PostgreSQL/MySQL 集成测试。

## 11. 性能结果

详细报告与原始结果：`docs/AI_ERP_ENTERPRISE_SCALE_REPORT.md`、`docs/AI_ERP_ENTERPRISE_SCALE_RESULT.json`

- 400,000 行 full 数据，SQLite 71.5 MB，构建 88.5 秒。
- 普通列表/库存查询 P95 59–461 ms，7 个接口达到 ≤1s。
- `/api/decision/overview` P95 14,036.8 ms，未达 ≤3s。
- 10/25/50/100 并发错误率均为 0（连接池修复后），但 100 并发 P95 约 539.9 秒。
- 瓶颈：84,902 条异常被全量构造；AR/AP 基数重复读取；健康评分重复检测（后两项已修）。
- 修复后直接 profile：overview 12.7s → 7.5s，core_metrics 1.21s → 0.32s。
- 优化后完整 100 并发基准尚未重跑。

目标达成：普通查询通过、复杂报表失败、100 并发延迟失败。

## 12. 100 用户并发结果

| 并发 | 错误率 | P95 |
|---:|---:|---:|
| 10 | 0% | 25,082.1 ms |
| 25 | 0% | 102,849.5 ms |
| 50 | 0% | 230,034.8 ms |
| 100 | 0% | 539,906.8 ms |

该结果是单进程 SQLite + TestClient 的非生产基准；不能等同于多实例生产吞吐，也不能据此宣称通过 100 用户并发验收。

## 13. 多数据库测试结果

未完成。当前只执行了 SQLite 临时库测试；项目 requirements 支持关系型数据库配置，但本轮未在真实 PostgreSQL/MySQL 上运行建表、查询、迁移和并发验证。

## 14. 多实例测试结果

未完成真实多进程多实例测试。PR #94 已针对“角色模板变更后其他实例的进程内角色覆盖陈旧”问题增加版本签名检查与原子重载，并用测试模拟共享库另一实例修改权限后的重载；权限路由本身每次直读数据库。

仍未验证：

- 真实多进程/多部署环境下的权限同步。
- AI 任务状态同步。
- 调度防重。
- API 限流共享。
- 文件存储共享。
- 其他进程内缓存一致性。

## 15. 故障恢复测试结果

未完成。服务重启、数据库断开、AI 模型超时、网络中断、后台任务中断、上传中断、连接池耗尽恢复等均无本轮独立实测证据。已有 `AutonomousTask` 重试/恢复机制与部分幂等测试，但不能替代完整故障恢复验收。

## 16. 新增 PR 链接

- PR #86：https://github.com/hukun2005/ai-erp/pull/86
- PR #87：https://github.com/hukun2005/ai-erp/pull/87
- PR #88：https://github.com/hukun2005/ai-erp/pull/88
- PR #89：https://github.com/hukun2005/ai-erp/pull/89
- PR #90：https://github.com/hukun2005/ai-erp/pull/90
- PR #91：https://github.com/hukun2005/ai-erp/pull/91
- PR #92：https://github.com/hukun2005/ai-erp/pull/92
- PR #93：https://github.com/hukun2005/ai-erp/pull/93
- PR #94：https://github.com/hukun2005/ai-erp/pull/94

## 17. CI 结果

| PR | CI run | 结果 |
|---|---|---|
| #84 | 49789566159 | 全绿 |
| #85 | 49796910412 | 全绿 |
| #86 | 49810148086 | 全绿 |
| #87 | 49990199843 | 最新提交后端/Python 3.8 待完成；前端、桌面、E2E 通过；前一轮 49812431453 全绿 |
| #88 | 49849775313 | 全绿（兼容通道提交） |
| #89 | 49991035235 | 最新提交运行中；前一轮 49813960796 全绿 |
| #90 | 49990594164 | 最新提交运行中；前一轮 49815505984 全绿 |
| #91 | 49840515120 | 全绿（含 Python 3.8 47m54s） |
| #92 | 49847784833 | 全绿；本次文档更新触发新一轮 |
| #93 | 49847643920 | 全绿（含 Python 3.8 41m58s） |
| #94 | 待生成 | 运行中 |

## 18. 尚未解决的问题

| 项 | 状态 | 风险 |
|---|---|---|
| 生产状态机/下达/领料/完工/成本统一 | 部分完成：共享读取、旧下达适配；状态机/领料/完工/取消/成本未完成 | 高 |
| 生产旧接口真实调用量 | 未统计 | 中 |
| AI `.env` 兼容通道收敛 | 部分完成：HTTP/URL/Key 集中到 `legacy.py`，仍独立于模型中心预算/主备 | 中 |
| AI 工具接入 L1/L2/L3 审批 | 部分完成：L3 pending 记录 + 批准后一次性执行已实现；AutonomousTask 未接，真实写工具未开放 | 高 |
| AI 任务中心并发/恢复审计 | 未完成 | 中 |
| 财务 Float 存储迁移 | 未完成；本地只读尾差扫描 0 尾差，生产只读副本未扫描 | 高 |
| 财务 `round` 计算覆盖 | 未完成 | 高 |
| 100 并发延迟达标 | 未完成 | 高 |
| 100 并发写压测 | 未完成 | 高 |
| PostgreSQL/MySQL 真实测试 | 未完成 | 高 |
| 多实例一致性 | 部分完成：角色权限覆盖版本重载已实现并通过模拟测试；真实多进程未测，任务/调度/缓存未验证 | 高 |
| 故障恢复 | 未完成 | 高 |
| 最终报告定稿与关机 | 未完成 | — |

## 19. 风险等级

- **整体：高**。原因是核心业务服务仍有两套实现、财务金额仍为 Float、100 并发延迟远未达标、多实例与故障恢复未验证。
- 生产旧接口仍承担扫码/费用等独有功能，不能直接删除；错误合并会造成业务能力丢失。
- 财务迁移若无备份/回滚/数据扫描，可能产生历史金额尾差与对账差异。
- 当前测试多为 SQLite + TestClient，不能替代生产多实例与真实数据库测试。

## 20. 下一阶段建议

1. 先合并 #84 → #85（用户决定），再处理 #86–#94；不要自动合并。
2. 生产：以 #87 的共享读取和旧下达适配为基础，继续统一状态机、下达语义、领料、完工、取消、成本；迁移前建立旧接口调用量指标。
3. AI：已将 `.env` 兼容 HTTP 集中；后续评估并入模型中心预算/主备，补齐审批通过后的写工具执行器与任务中心恢复测试。
4. 财务：先统一计算入口和真实数据扫描，再对核心表做独立迁移 PR（备份/回滚/对账）。
5. 性能：实现异常检测 top-N 收集与总数统计，重跑优化后 full 基准与 100 并发。
6. 稳定性：增加 100 并发写、PostgreSQL/MySQL、多实例、重启/断连/任务恢复测试。
7. 全部完成后：定稿本报告、汇总 PR/CI 证据、检查工作树、按用户要求执行系统关机。

## 结论

**最终验收尚未通过。** 已完成的部分是真实的：初始化空白修复、导航整合、生产共享读取与旧下达适配、OCR 网关与 `.env` 兼容通道统一、财务审计与只读尾差扫描、AI 工具风险护栏、L3 待审批留痕与批准后一次性执行、角色权限覆盖多实例版本重载、企业级基准和连接池修复均有代码、测试或实测证据。未完成的部分同样明确：生产服务全量统一、AI 全基础设施统一、财务迁移、100 并发性能、多数据库、真实多实例和故障恢复。

本报告为阶段版；在全部目标完成并验证前，不执行系统关机。
