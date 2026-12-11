# 智能生产协同中心 · 测试报告

## 1. 执行方式

```bash
cd backend
python -m pytest tests/test_production_center.py -q     # 专项
python -m pytest -q                                     # 全量回归
python scripts/check_py38_compat.py                     # Python 3.8 语法兼容
cd ../frontend && npm run build                         # 前端生产构建
```

## 2. 专项用例（35 项，全部通过）

| 分类 | 用例 | 验证点 |
|---|---|---|
| 产线与产能 | `test_line_capability_and_maintenance` | 日产能 480 分钟、适配、维护窗口、利用率 |
| 排程 | `test_auto_schedule_assigns_lines_and_versions` | 工单排入产线、2 小时、版本 V1 快照 |
| 排程 | `test_schedule_dry_run_does_not_write` | 试排不落库 |
| 排程 | `test_frozen_order_not_moved_by_reschedule` | 冻结工单不被重排 |
| 排程 | `test_line_without_speed_is_skipped_not_faked` | 未配置产能不虚构 |
| 计划版本 | `test_plan_version_restore_keeps_started_orders` | 恢复历史版本，已开工保持不变 |
| 加急 | `test_urgent_analysis_three_options` | 库存/插单/加班三方案与物料齐套 |
| 加急 | `test_urgent_apply_low_risk_creates_order` | 低风险自动建单排程 |
| MRP | `test_mrp_shortage_and_purchase_suggestion` | 120 需求 − 100 库存 = 缺 20，采购建议 |
| MRP | `test_multi_level_bom_explosion` | 多级 BOM 展开为叶级原料 60 |
| 预留 | `test_allocation_prevents_double_reservation` | 重复预留被拒、分配总览、备料齐套、释放 |
| 领料 | `test_issue_materials_deducts_stock_and_writes_ledger` | 扣库存 20、台账流水、重复提交 409 |
| 领料 | `test_issue_over_remaining_is_rejected` | 超领料上限被拒 |
| 报工 | `test_report_requires_balanced_quantities` | 投入不等于产被拒 |
| 报工 | `test_report_idempotency` | 重复报工不重复累计 |
| 消耗 | `test_consume_uses_bom_and_actual_input` | 10 × 2 = 20，线边余额 0 |
| 超领 | `test_overissue_flow_request_approve_issue_return` | 申请→提交→批准→发料→退料→完成 |
| 超领 | `test_high_risk_overissue_requires_approval` | 高风险转人工审批、拒绝后不能发料 |
| 超领 | `test_overissue_issue_cannot_exceed_approved` | 发料不能超过批准数量 |
| 超领 | `test_overissue_risk_cannot_be_lowered_by_client` | 客户端传 risk_level 被忽略 |
| 超领 | `test_auto_approve_low_risk_overissue` | 开启自动批准后低风险直接通过 |
| 损坏 | `test_line_damage_and_scrap_confirmation` | 产线损坏不重复扣库存、超量被拒、报废确认 |
| 损坏 | `test_warehouse_damage_deducts_stock` | 仓库损坏扣减库存 |
| 退料 | `test_pending_return_not_available_until_released` | 待检不恢复库存，放行后恢复，重复放行 400 |
| 完工 | `test_complete_receipts_finished_goods_and_cost` | 良品入库 9、成本 770、重复完工幂等 |
| 完工 | `test_complete_without_report_is_rejected` | 未报工不能完工 |
| 完工 | `test_complete_returns_unused_materials` | 剩余 9 自动退料，成本 11×38.5 |
| 取消 | `test_cancel_order_returns_line_materials` | 取消退回 20、状态 cancelled |
| 销售 | `test_sales_order_analysis_and_plan` | 库存 5 抵 5、待生产 5、不重复建单 |
| 异常 | `test_exception_scan_and_resolve` | 缺料异常生成与处理 |
| 分析 | `test_learning_and_overview_use_real_results` | 样本 1 时置信度低且不给建议、总览/偏差 |
| 权限 | `test_schedule_requires_permission` | 销售不能排程/改配置 |
| 权限 | `test_approve_requires_approval_permission` | 销售不能审批超领 |
| 产线异常 | `test_line_fault_triggers_maintenance_and_reschedule` | 故障写入停机窗口并重排 |
| 供应商 | `test_supplier_performance_does_not_fabricate_rates` | 无到货日期不虚构准时率 |

## 3. 覆盖到的关键验收点

- 真实数据 → 库存流水 → 材料台账 → 完工入库全链路。
- 出货/领料数量来自实际业务，BOM 需求与实际领料分列。
- 超领申请、批准、发料、退料分阶段，申请不等于发料。
- 计划冻结、已开工保护、版本恢复。
- 多级 BOM、缺料、采购建议。
- 权限隔离与风险分级不可被客户端篡改。
- 重复报工/完工/领料幂等。
- 无数据时不编造（产能、供应商准时率、学习建议）。

## 4. 未覆盖 / 待补充

- 真实并发压测（当前验证幂等与事务，不做多进程并发写压测）。
- 与智能单据中心联调（依赖 PR #15 合并）。
- 前端自动化 UI 测试（本次为构建 + 手工浏览器验收）。
- Windows 7 实机验证不在本次范围内（用户明确不处理 Win7）。
