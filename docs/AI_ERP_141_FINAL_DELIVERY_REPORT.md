# AI-ERP 1.4.1 最终交付报告

> 生成时间：2026-12-14（CI 为长任务，报告中标注「截至撰写时」的实测状态）

## 1. 基线
- 最新 main SHA：`41905450efe3acff454baec1a2e36b9022cf022f`（Merge PR #53）
- 后端版本：`0.7.0`；桌面端：1.4.0
- 审计前开放 PR：0

## 2. 本轮创建的 PR（未自动合并）
| PR | 分支 | 内容 | 优先级 |
|---|---|---|---|
| #54 | `feat/141-a-frontend-integration` | 后端能力前端统一接入 + PRE_AUDIT 文档 | P0 |
| #55 | `feat/141-b-oqc-gate` | OQC 出库强制控制与授权放行 | P0 |
| #56 | `feat/141-d-e2e-gate` | E2E 强制 CI 门禁与失败证据 | P0 |
| 待创建 | `docs/141-delivery` | 本报告及其余 1.4.1 文档 | — |

**已合并 PR：0**（按任务要求不自动合并）。

## 3. CI 实测（截至撰写时）
| PR | 前端构建 | 前端构建(Win7) | 桌面配置 | E2E | 后端测试 | 后端测试(Py3.8) |
|---|---|---|---|---|---|---|
| #54 | ✅ success | ✅ success | ✅ success | ✅ success | ✅ success | ⏳ in progress |
| #55 | ✅ success | ✅ success | ✅ success | ✅ success | ⏳ in progress | ⏳ in progress |
| #56 | ✅ success | ✅ success | ✅ success | ⏳ in progress | ⏳ in progress | ⏳ in progress |

> 未完成项不标记为通过；以后端长任务最终结果为准，若有失败将按日志修复，不删除用例。

## 4. 本地测试结果
- `pytest tests/test_consistency_async.py tests/test_qms_automation.py` → 5 passed
- `pytest tests/test_oqc_gate.py tests/test_outbounds.py` → 7 passed
- `pytest tests/test_feature_parity.py` → 2 passed
- `frontend npm run build` → 通过（PR-A、PR-B 分支均验证）
- **未执行**：完整后端全量 pytest（约 40–55 分钟）、完整 Playwright 本地运行、PostgreSQL 集成/并发测试。

## 5. 数据库迁移
- 无 Alembic；沿用 `Base.metadata.create_all` + `database.py::ensure_schema` 补列。
- 本轮新增：`system_settings.oqc_enforce_mode`（默认 `off`，`_ensure_system_setting_columns` 负责老库补列），无破坏性变更。

## 6. 安全检查
- 新增数据范围页仅 `user:manage` 可配置，有效范围只读展示，前端不推断授权。
- 质量放行仅 `quality:approve`，原因必填并写审计；测试覆盖越权拒绝（403）。
- 审批快照/变更评估/重审仅 `approval:manage` 可操作，后端二次校验。
- 未修改 Branch Protection、未绕过权限、未使用假数据。

## 7. 未完成项目（明确标注）
- PR-B 余下：NCR/让步/报废/退供应商/重大返工/NCR 关闭/CAPA 关闭接入 approval_flow；库存调整/报废/盘点差异阈值审批；审批执行失败的统一执行结果与幂等。
- PR-C：金额 Decimal/Numeric 迁移方案与执行、库存并发改造、PostgreSQL 并发测试。
- PR-D 余下：销售/采购/生产/质量/权限闭环 E2E；PostgreSQL 集成测试。
- PR-E：ProTable 压测/虚拟滚动、统一指标口径组件、移动端四业务、打印中心统一入口。
- PR-F：异步任务数据库认领/租约/超时恢复/多实例。
- PR-G：仅完成路线图文档，无代码。
- 未更新 Windows 安装包，未创建 Release。

## 8. 风险与阻塞
- 全量后端测试与 E2E 运行时间长，最终绿色状态需以 PR 页为准。
- 金额 Float 与库存并发是成熟 ERP 的基础风险，尚未消除，需独立专项。
- 异步任务仅单实例安全，多实例部署前必须完成 PR-F 改造。
- `system_settings` 新增列依赖启动时 `ensure_schema`；已运行实例需重启生效。

## 9. 结论
本轮完成了「后端能力→前端入口」的打通（数据范围、审批快照、质量库与指标、一致性异步）、OQC 出库强制控制闭环，以及 E2E 强制门禁。财务精度、库存并发、异步多实例、移动端与打印中心等仍为差距，已在对应报告中如实标注，未以未执行测试冒充通过。
