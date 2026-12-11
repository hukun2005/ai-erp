# AI-ERP 2.0 数据权限 + 现金流 + 全系统验收：最终验收报告

- 目标仓库：https://github.com/hukun2005/ai-erp
- 最终 main：`01759f6`（PR #6 合并后）
- 专项范围：全系统数据权限审计、现金流预测升级、真实业务验收（E2E/并发/性能/OCR/Windows）
- 总结论：**四项 PR 全部合并，权限与现金流目标达成；E2E、并发、性能、备份恢复有真实执行证据；Windows 安装包构建成功但安装/升级未真机验证；现金预测准确率因无历史到期快照而无法给出（不伪造）。**

---

## 一、PR 与 CI

| PR | 标题 | 状态 | CI |
|---|---|---|---|
| [#2](https://github.com/hukun2005/ai-erp/pull/2) | fix(security): 数据权限彻底审计与修复 | 已合并 | [run 48719085393](https://github.com/hukun2005/ai-erp/actions/runs/48719085393) 后端/前端均通过 |
| [#3](https://github.com/hukun2005/ai-erp/pull/3) | feat(cashflow): 现金流预测 v2 | 已合并 | [run 48721445503](https://github.com/hukun2005/ai-erp/actions/runs/48721445503) 通过 |
| [#4](https://github.com/hukun2005/ai-erp/pull/4) | test(e2e): Playwright E2E + 并发与性能 | 已合并 | [run 48722625029](https://github.com/hukun2005/ai-erp/actions/runs/48722625029) 通过 |
| [#5](https://github.com/hukun2005/ai-erp/pull/5) | test(acceptance): OCR 与 Windows 备份恢复 | 已合并 | [run 48723133658](https://github.com/hukun2005/ai-erp/actions/runs/48723133658) 通过 |
| [#6](https://github.com/hukun2005/ai-erp/pull/6) | docs: 最终验收报告 | 已合并 | [run 48723487872](https://github.com/hukun2005/ai-erp/actions/runs/48723487872) 通过 |
| — | Windows 安装包构建 | 成功 | [run 48722648503](https://github.com/hukun2005/ai-erp/actions/runs/48722648503) `conclusion=success` |

未修改仓库保护规则、未 force push、未关闭他人 PR（执行期间无其他开放 PR）。

## 二、变更文件

**权限（PR A）**
`backend/app/permissions.py`、`scoping.py`（未改逻辑，验证复用）、`services/customer_intel.py`、`services/supplier_intel.py`、`services/demand_forecast.py`、`services/cashflow.py`、`services/decision_center.py`、`services/decisions.py`、`services/replenishment.py`、`services/ai_service.py`、`routers/decision.py`、`routers/ai.py`、`ai/tools/planning.py`、`models.py`、`database.py`

**现金流（PR B）**
`backend/app/services/cashflow.py`（重写为 v2）、`routers/decision.py`（快照/评估接口）、`frontend/src/api/index.js`、`frontend/src/views/DecisionCenter.vue`

**测试与工具（PR A/B/C/D）**
`backend/tests/test_data_permission.py`（18）、`test_cashflow_model.py`（9）、`test_e2e_business_flow.py`（1）、`test_concurrency.py`（2）、`test_ocr_scenarios.py`（6）、`test_backup_restore.py`（3）、`backend/scripts/bench_perf.py`、`frontend/playwright.config.js`、`frontend/e2e/decision-center.spec.js`

**文档**
8 份交付文档（见第十节）。

## 三、修复的权限问题

| # | 问题 | 修复 | 验证 |
|---|---|---|---|
| 1 | 未声明角色 `data_scope` 默认 `all`（失败放开） | 默认 `own` | 单测 |
| 2 | 客户分析只过滤客户主表，订单/回款/退货/商品/环比/应收全公司口径 | 按客户归属集合过滤全部关联查询 | API + 服务层 |
| 3 | 销售机会文案暴露"全公司销量" | 改为同一数据范围口径 | API |
| 4 | 供应商评分/价格趋势/履约/报价无范围 | 供应商可见性由本人采购单反推，聚合按 `created_by` 过滤 | API |
| 5 | 需求预测/补货全公司销量 | `forecast_product/forecast_all/record_snapshot/evaluate/get_replenishment` 全链路 owner | 服务层 + AI 工具 |
| 6 | 预测快照跨用户共享 | 快照新增 `owner/detail`，评估按范围隔离 | 单测 |
| 7 | 现金流应收应付全量、暴露企业银行余额 | 按范围过滤；本人范围 `balance_source=restricted`、期初 0 | 服务层 + API 403 |
| 8 | 异常检测泄露他人停滞订单号与金额 | 按 `created_by` 过滤 | API |
| 9 | 决策记录列表/统计/更新跨用户 | 列表与统计按归属过滤，更新校验归属 | API（PATCH 403） |

## 四、角色测试结果

> 仓库无 Department 模型，也无"部门负责人"角色；本次以两个不同负责人模拟两个团队。

| 角色 | 数据范围 | 验证结果 |
|---|---|---|
| 管理员 | all | 可见全量经营总览、异常、决策记录、现金流余额 |
| 财务 | all | 现金流接口 200；可见企业资金余额 |
| 销售 A/B | own | 仅本人客户及其交易；他人客户画像 403；AI 工具只返回本人客户 |
| 采购 A/B | own | 仅本人采购单涉及的供应商、采购价、履约；AI 补货按本人销量 |
| 仓管 | all | 企业级库存可见（既有设计，未改变） |
| 未声明角色 | own（失败关闭） | 单测通过 |

自动化结果：`test_data_permission.py` 18 项全部通过。

## 五、现金流模型变化

- **分层**：A 真实资金余额（总账 1001/1002，回退银行流水）／B 概率性应收应付／C 趋势预测；A 类在三种情景中一致，不打折。
- **口径修正**：从"客户/供应商汇总"改为"逐单据"：`订单金额 − 已核销收付款 − 已确认退货 + 期初余额`，已结清/已取消自动排除，一张单只出现一次。
- **客户回款模型**：历史回款天数中位/均值、离散度、置信度（0.15–0.9），预计到期日 = 今天 + max(周期 − 账龄, 0)；供应商侧同构。
- **三情景**：保守（回款推迟 20%、回收 85%、收入 80%、支出 110%）／基准／乐观（回款提前 15%、收入 120%），假设随接口返回。
- **滚动区间**：7 天按天、30 天每 7 天、90 天每 15 天；期末资金逐桶滚动；区间外单据不虚增本期。
- **风险预警**：7/30/90 天缺口、大额逾期（带订单号）、应付集中、现金流恶化、采购超资金。
- **留痕**：`prediction_snapshots(kind='cashflow', owner, detail)`；只对已结束周期回填误差，个人范围快照不伪造实际值。

## 六、预测准确率

- **样本数：0**。v2 之前没有任何现金流预测快照，最早一条也需要 7/30/90 天后才能回填。
- 已用自动化测试验证回填链路：40 天前的 30 天预测回填实际余额 10,000 并计算误差；当天快照不回填；个人范围快照标记 `skipped_scope_limited`。
- 评估口径：`误差 = |预测期末余额 − 实际资金余额| / max(|预测|,|实际|,1)`，准确率 = 1 − 平均误差，按 7/30/90 分档，样本 < 8 条只作观察值。
- **明确声明：本次不提供任何"生产准确率"数字。**

## 七、数据来源与统计周期

| 类别 | 来源 | 周期/口径 |
|---|---|---|
| A 资金 | `Voucher/VoucherLine` 1001/1002（已过账），回退 `BankStatement` 净额 | 当前时点余额 |
| B 应收 | `SalesOrder(confirmed/completed)`、`Payment+PaymentAllocation`、`SalesReturn`、`OpeningBalance(customer)` | 逐单余额与账龄 |
| B 应付 | `PurchaseOrder(received)`、`SupplierPayment+Allocation`、`PurchaseReturn`、`OpeningBalance(supplier)` | 逐单余额与账龄 |
| 回款/付款画像 | 已过账收付款，`付款日 − 下单日`（0–365 天） | 全历史，按伙伴聚合 |
| C 趋势 | 近 90 天销售订单金额、采购订单金额 | 日均 × 预测天数 |
| 绩效数据 | 5,000 销售单 / 5,000 采购单 / 50,000 明细 / 1,000 商品 / 500 客户 / 200 供应商 | SQLite 6.0MB |

## 八、测试结果汇总

| 项目 | 结果 | 证据 |
|---|---|---|
| 后端全量回归（本机） | `186 passed`（147 既有 + 39 新增） | 见第十一节命令 |
| 权限矩阵 | 18/18 通过 | `test_data_permission.py` |
| 现金流口径 | 9/9 通过 | `test_cashflow_model.py` |
| API 端到端 | 1/1 通过（订单 1000 → 收款 400 → 应收 600 → 现金流 600 → 客户分层 1000/400） | `test_e2e_business_flow.py` |
| Playwright UI E2E | 2/2 通过（真实 uvicorn + Vite + Chromium） | `frontend/e2e/decision-center.spec.js` |
| 并发（读路径） | 2/2 通过（6 线程 ×12、8 线程 ×24） | `test_concurrency.py` |
| 性能 | 常规查询 ≤ 1.1s，复杂统计最慢 1.53s（目标 3s） | `bench_perf.py`，见性能报告 |
| OCR 场景 | 6/6 通过（归一化/金额核对/候选/告警），真实图片识别**环境阻塞** | `test_ocr_scenarios.py` |
| 备份恢复 | 3/3 通过（备份→改数据→恢复回环） | `test_backup_restore.py` |
| Windows 构建 | 成功（NSIS 安装包） | run 48722648503 |
| Windows 安装/升级/GUI | **未执行（环境阻塞）** | 见 Windows 报告 |

## 九、未解决问题与阻塞

1. **无部门模型**：无法实现"部门负责人看部门数据"，需要先补 `Department` 与 `User.department_id`。
2. **公海客户语义**：`own` 范围看不到 `owner=""` 客户；如需"公海可读"应做成显式开关而非放宽过滤。
3. **供应商无归属字段**：`own` 范围按"本人采购单涉及供应商"推断，可能漏掉尚未下单的新供应商。
4. **现金流数据源缺口**：无发票到期日、付款计划、银行账户余额模型，B 类到期日只能按历史天数推算；A 类依赖总账或流水。
5. **预测准确率无样本**：需要财务按日/周保存快照并等待周期结束。
6. **并发写单未压测**：仅验证读路径并发；SQLite 单写锁场景需专门压测。
7. **Windows 安装/覆盖升级/卸载**：本机无交互式桌面会话，未真机验证；建议在 Windows 测试机或自托管 runner 执行，并在升级前强制备份。
8. **OCR 真实图片**：无 `VISION_API_KEY`，未做真实图片识别；测试替换的是外部模型边界。
9. **UI E2E 覆盖有限**：仅驾驶舱两页；退出登录、逐业务页巡检、报表导出、前端异常态未自动化。
10. **Playwright 未入 CI**：需要额外安装 Chromium 并拉起双服务，建议独立 job 并缓存浏览器。
11. **需求预测 N+1**：1000 商品全量预测 1.4s，后续可改一次聚合。

## 十、交付文档

1. `docs/AI_ERP_2.0_SECURITY_CASHFLOW_AUDIT.md`
2. `docs/AI_ERP_2.0_PERMISSION_TEST_REPORT.md`
3. `docs/AI_ERP_2.0_CASHFLOW_MODEL.md`
4. `docs/AI_ERP_2.0_CASHFLOW_ACCURACY_REPORT.md`
5. `docs/AI_ERP_2.0_E2E_TEST_REPORT.md`
6. `docs/AI_ERP_2.0_PERFORMANCE_REPORT.md`
7. `docs/AI_ERP_2.0_WINDOWS_ACCEPTANCE_REPORT.md`
8. `docs/AI_ERP_2.0_FINAL_ACCEPTANCE_REPORT.md`（本文）

## 十一、复现命令

```bash
# 后端全量测试
cd backend && python -m pytest -q

# 权限矩阵 / 现金流 / E2E / 并发 / OCR / 备份
python -m pytest -q tests/test_data_permission.py tests/test_cashflow_model.py \
  tests/test_e2e_business_flow.py tests/test_concurrency.py \
  tests/test_ocr_scenarios.py tests/test_backup_restore.py

# 性能基线
python scripts/bench_perf.py

# UI 端到端
cd ../frontend && npm run test:e2e
```
