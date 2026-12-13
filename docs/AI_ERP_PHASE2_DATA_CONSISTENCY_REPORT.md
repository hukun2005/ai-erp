# AI-ERP 4.0 阶段二：数据一致性检测报告

- 代码：`backend/app/services/consistency.py`、`backend/app/routers/consistency.py`、`models.py::ConsistencyCheck/ConsistencyIssue`
- 前端：`ConsistencyCenter.vue`（监控工作台，随 UI PR 提交）
- 分支/PR：[#37](https://github.com/hukun2005/ai-erp/pull/37) `feat/p2-consistency`

## 一、设计原则

1. **只读检测**：检测过程不新增、不修改、不删除任何业务数据。
2. **统一口径**：库存可用量统一复用 `inventory_center`（可用 = 实际 − 预留 − 冻结），不另算一套。
3. **异常去重**：同一问题用 `fingerprint` 唯一，重复检测只累加 `occurrence_count` 与最近发现时间。
4. **处理留痕**：已解决/已忽略不会被再次检测自动重置；忽略必须填原因、解决必须填结果；支持重新打开。
5. **人工修复**：不提供自动修复；修复走各模块既有流程（盘点调整、反核销、退货等）与审批。

## 二、已实现的检测项（13 类）

| 模块 | 问题类型 | 判定 | 等级 |
|---|---|---|---|
| 库存 | 库存为负 | `stock_balances.quantity < 0` | 高 |
| 库存 | 冻结超过库存 | `frozen_qty > quantity` | 高 |
| 库存 | 余额与流水不符 | 同（商品,仓库,库位,批次）流水 `change_qty` 累计 ≠ 余额 | 中 |
| 库存 | 预留超过实际库存 | 活跃预留合计 > 实际库存合计 | 高 |
| 采购 | 超量入库 | 已确认入库 − 已确认退货 > 订单数量 | 高 |
| 采购 | 订单金额与明细不符 | 表头 `total_amount` ≠ 明细 `amount` 合计（税率 0 时） | 中 |
| 生产 | 缺 BOM 快照 | 进行中/已完工且有用料，但 `bom_snapshot` 为空 | 高 |
| 生产 | 用料数量为负 | required/issued/consumed/damaged/scrapped/returned 任一 < 0 | 高 |
| 财务 | 收款核销超订单金额 | 有效收款单核销合计 > 销售订单金额 | 高 |
| 财务 | 付款核销超订单金额 | 有效付款单核销合计 > 采购订单金额 | 高 |
| 财务 | 发票金额与订单不符 | 发票价税合计 ≠ 关联订单金额（> 0.01） | 中 |
| 关联 | 孤立关联 | 关联的来源/目标单据不存在 | 低 |

每条异常包含：编号（`CI000001`）、类型与中文名、模块、风险等级、关联单据与商品、期望值/实际值、风险金额、原因说明、修复建议、首次/最近发现时间、发现次数、处理状态、处理人、处理时间、处理结果/忽略原因。

## 三、检测范围与接口

- `POST /api/consistency/checks`：`all` 全企业、`module`（inventory/purchase/production/finance/document）、`document`（`类型:ID`）。
- `GET /api/consistency/issues`：按模块、等级、状态、单据类型/ID、关键字分页筛选。
- `GET /api/consistency/issues/{id}`：详情与建议。
- `POST /api/consistency/issues/{id}/status`：pending / processing / resolved / ignored。
- `GET /api/consistency/summary?days=7`：今日检测数、今日异常、高风险、待处理/处理中/已解决/已忽略、模块分布、等级分布、近 N 日趋势、最近一次检测。
- `GET /api/consistency/checks`：检测历史。
- 权限：`consistency:view` 查看，`consistency:manage` 检测与处理；财务拥有管理权，仓管/采购只读，销售无权。

## 四、真实测试结果（本地）

`backend/tests/test_consistency.py`：**4 passed**

1. 全量检测成功；测试库中「有余额无流水」被发现为 `balance_log_mismatch`；检测历史与工作台指标可查；销售角色执行检测返回 403。
2. 注入负库存、冻结超库存、预留超库存、生产缺快照、用料负数、孤立关联后，六类异常全部检出；检测结束后库存仍为注入值（证明未自动修改数据）。
3. 忽略不填原因返回 400，标记解决不填结果返回 400；解决后再次检测状态保持 resolved 且次数累加；可重新打开为 pending。
4. 单据级检测只返回目标单据异常；`scope_key` 格式错误返回 400。

## 五、性能与规模

- 当前为同步全表扫描 + 聚合查询，测试库（数百行）耗时 < 1 秒；万级数据量需改为分批 + 异步任务，本报告不宣称已支持超大规模。
- 检测结果落库（`consistency_checks` / `consistency_issues`），不占用业务表；接口均分页。

## 六、已知限制

1. 未实现定时任务调度（依赖外部调度触发同一 API）。
2. 余额与流水比对对「期初余额未导流水」的老数据会产生中等级异常，这是设计上的提示，不是误报逻辑错误。
3. 发票检查仅覆盖能通过 `order_no` 关联到订单的发票。
4. 修复预演/审批/回滚未内建，修复仍走各业务模块。
