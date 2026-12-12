# PRODUCTION_KNOWLEDGE_E2E_TEST_REPORT

## 1. 测试文件

`backend/tests/test_production_knowledge_engine.py`（8 个测试，全部基于真实 SQLite 数据库，无 Mock 业务数据）。

## 2. 场景覆盖

| 测试 | 场景 | 关键断言 |
| --- | --- | --- |
| A `test_cold_start_never_invents_capacity` | 冷启动 | 零产能产线预测无日期；试生产后采集 1 条、建模 1 个、产能 12.5、来源真实、置信度低；再预测得到日期 |
| B `test_historical_learning_isolated_and_versioned` | 历史学习 | 3 组独立模型（12/6/5）、无效样本排除、版本递增、回滚生成新版本、学习记录完整 |
| C `test_date_prediction_respects_material_calendar_and_maintenance` | 日期预测 | 跨天排程、交期风险 >0.5、缺料无开工日期、维护窗口不可排 |
| D `test_multi_line_choice_and_conflicts` | 多线排程 | 选快线并说明理由、故障线排除、占用冲突改选 |
| E `test_staffing_model_requires_real_samples` | 人员班次 | 无样本拒绝推算；学习后 3 人 35 / 6 人 50 件每小时，人工成本可算 |
| F `test_simulator_is_read_only` | 模拟器 | 9 类方案均可运行，工单/库存/采购零变化 |
| G `test_self_correction_low_risk_auto_high_risk_approval` | 自我纠错 | 低风险自动顺延 + 版本留痕；幂等；已开工走高风险审批且计划不变；反馈学习成功 |
| H `test_end_to_end_knowledge_flow` | 端到端 | 领料→报工→完工→采集→建模→预测→模拟→扫描→反馈；材料平衡、成品入库、模型来源真实 |

## 3. 真实数据校验点

- 材料平衡：`累计发料 = 累计消耗 + 退料`（E2E 中断言差值 < 0.001）。
- 成品入库：完工后成品库存 ≥ 入库数量。
- 来源真实：预测的 `speed_source=real`，模型 `source_type=real`。
- 只读隔离：模拟前后工单字段与原料库存逐项相等。
- 审批隔离：高风险纠错前后 `plan_end` 相等，生成 pending 变更申请。

## 4. 执行方式

```bash
cd backend
python -m pytest tests/test_production_knowledge_engine.py -q
```

结果：8 passed。

全量回归：

```bash
cd backend
python -m pytest tests -q
```

结果见交付说明（原 285 项 + 新增 8 项）。

## 5. 前后端构建

- `python scripts/check_py38_compat.py`：通过（Python 3.8 语法兼容）。
- `cd frontend && npm run build`：通过。

## 6. 已知测试限制

- 预测按当前系统时间与工作日历推进，测试对跨天/周末使用「不早于」断言，避免依赖具体运行时刻。
- 未覆盖真实浏览器交互自动化；前端通过构建校验，页面结构与接口绑定由人工验收。
