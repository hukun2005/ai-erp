# PRO ERP 库存与财务可靠性（PR-12 / G-14）

- 基线：main（PR-11 合并后）
- 分支：`feat/pro-erp-reliability`
- 目标：一致性检测从 5 类扩展到 8 类；过账幂等有端到端对拍；异常只登记不自动改数据

---

## 1. 检测项从 5 类扩展到 8 类

| # | 模块 key | 检测内容 | 等级 |
|---|---|---|---|
| 1 | `inventory` | 负库存、冻结超库存、余额与流水不符、预留超实际库存 | high/medium |
| 2 | `purchase` | 累计入库超订单、订单金额与明细不符、状态与入库进度不一致 | high/medium |
| 3 | `production` | 工单缺 BOM 快照、生产用料为负 | high/medium |
| 4 | `finance` | 收款/付款核销超订单金额、发票金额与订单不符 | high/medium |
| 5 | `document` | 单据关联指向不存在单据 | low |
| 6 | `quality`（新增） | 检验单待检数量 > 库存冻结（high）；库存冻结 > 待检合计（medium） | high/medium |
| 7 | `linkage`（新增） | 核销明细指向不存在的销售/采购订单；发票关联订单不存在 | high/medium |
| 8 | `idempotency`（新增） | 同一单号出现完全相同的库存流水（疑似重复过账） | medium |

实现位置：[consistency.py](file:///C:/Users/hukun/Documents/Trae-CN/temp_20261211_01/repo/backend/app/services/consistency.py) 的 `check_quality_hold`、`check_finance_linkage`、`check_posting_idempotency`，并注册进 `CHECKERS`。

前端一致性中心同步增加 3 个模块筛选与统计标签（`ConsistencyCenter.vue`），工作台按模块计数不再漏项。

设计约束（与原有 5 类一致）：
- 只读检测，不自动修改库存/财务/历史单据；
- 问题用 fingerprint 去重，重复检测只累加次数；
- 已解决/已忽略的问题不会被自动重新打开，必须人工重开；
- 新增模块 key 不改旧数据，历史 `consistency_checks.summary` 仍可读。

---

## 2. 过账幂等与并发对拍

- 新增「重复过账」检测：按 `ref_no + biz_type + 商品 + 仓库 + 库位 + 批次 + 变动数量` 分组，出现多条完全相同流水即登记，交由人工确认后走冲销，禁止删除历史流水。
- 端到端幂等回归复用既有 `tests/test_idempotency_flow.py`：重复提交、重复发货、重复审批不得产生重复业务记录；本次未修改过账代码，回归通过。

---

## 3. 验收证据

| 用例 | 结论 |
|---|---|
| `tests/test_pr12_consistency.py::test_checkers_cover_eight_modules` | `CHECKERS` 与 `MODULES` 均为 8 项且一致 |
| `...::test_quality_hold_must_match_frozen_stock` | 待检 3 / 冻结 0 → `quality_hold_not_frozen`（high） |
| `...::test_quality_frozen_more_than_hold_is_reported` | 冻结 4 / 待检 0 → `frozen_over_quality_hold`（medium） |
| `...::test_allocation_to_missing_order_is_reported` | 核销指向不存在订单 → `ar_allocation_order_missing` |
| `...::test_duplicate_stock_posting_is_reported` | 两条完全相同流水 → `duplicate_stock_posting` |
| `tests/test_consistency.py` | 全量检测、权限、工作台指标、异步任务回归通过（断言更新为 8 个模块） |
| `tests/test_idempotency_flow.py` | 重复提交/发货/审批不产生重复记录 |

执行结果：
- `pytest -q tests/test_pr12_consistency.py` → **5 passed**
- `pytest -q tests/test_idempotency_flow.py tests/test_consistency.py tests/test_pr12_consistency.py` → **13 passed**
- `pytest -q tests -k consistency` → **11 passed**
- `cd frontend && npm run build` → **成功**

---

## 4. 未完成与限制（如实登记）

| 事项 | 现状 | 建议 |
|---|---|---|
| 金额列仍为 Float | PR-07 已统一按「分」比较与分摊，但数据库列未迁移 Numeric | 独立迁移 PR（PR-12/13 登记项），需数据回填与回归 |
| 重复过账检测为启发式 | 同一单据同商品同数量两次调整可能误报 | 人工确认后忽略；后续可接入过账幂等键做精确判定 |
| 质量冻结检测依赖 `hold_qty` 准确 | 历史检验单无 hold_qty 时不参与检测 | 历史数据仅做提示，不做自动补写 |
| 报表/看板接口的数据范围对拍 | 未在本次逐接口验证 | 需与权限矩阵共用夹具，单列任务 |
| 多实例权限缓存 | 进程内缓存，多实例存在延迟 | 版本号强校验，另行评估 |

> 结论：任务书要求的 8 类一致性检测已落地并有测试；金额 Numeric 迁移、报表越权对拍与缓存强一致仍未完成，按上表登记，不计入本 PR 完成项。
