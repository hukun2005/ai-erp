# AI-ERP 2.0 数据权限测试报告

- 被测版本：`fix/data-permission-scope`（基于 `main` @ `e4e1180`）
- 测试文件：`backend/tests/test_data_permission.py`（新增，18 个用例）
- 测试数据：**真实写入临时 SQLite 库**的业务单据（客户、销售订单、订单明细、回款与核销、供应商、采购订单、供应商付款、决策记录），不使用 Mock 返回值。
- 测试用户：`admin`、`finance`、`sales_a`、`sales_b`、`purchaser_a`、`purchaser_b` 六类账号。

> 说明：仓库当前**没有部门（Department）模型**。本用例用"两个不同负责人（sales_a/sales_b、purchaser_a/purchaser_b）"模拟两个业务团队，验证的是现有权限模型下的真实数据隔离能力，不虚构不存在的部门级范围。

## 一、测试数据矩阵

| 数据 | 归属 | 金额/数量 | 用途 |
|---|---|---|---|
| 客户A-华东 | `sales_a` | 订单 1,000，已回款 300 | 本人数据可见 |
| 客户B-华北 | `sales_b` | 订单 5,000 | 跨负责人不可见 |
| SO-B-STALE | `sales_b` | 777，停滞 40 天 | 异常检测泄露检查 |
| 供应商A | `purchaser_a` 的采购单 | 采购 1,000 | 本人供应商可见 |
| 供应商B | `purchaser_b` 的采购单 | 采购 9,000 | 跨采购员不可见 |
| 共享商品 P-SHARED | 两人都卖过 | A 卖 10 件 / B 卖 100 件 | 销量口径隔离 |
| 独占商品 P-BONLY | 仅 `sales_b` 卖过 | 50 件 | 预测/补货不得泄露 |

## 二、权限矩阵与结果

| # | 场景 | 预期 | 实际 | 结果 |
|---|---|---|---|---|
| 1 | 未声明角色（`sales_lead`）的数据范围 | 失败关闭，按"仅本人" | `data_scope="own"`，`scope_owner=username` | 通过 |
| 2 | 销售 A 查看客户分层 | 只返回本人客户，金额不含他人 | 仅"客户A-华东"，金额 1,000，回款 300 | 通过 |
| 3 | 销售 A 查看销售 B 客户画像 | 403 拒绝 | HTTP 403 | 通过 |
| 4 | 销售 A 查看销售机会 | 不出现他人客户、不出现"全公司销量"文案 | 仅本人客户，文案已改为"同一数据范围" | 通过 |
| 5 | 采购 A 查看供应商评分 | 只含本人采购过的供应商与金额 | 仅"供应商A"，采购额 1,000（全局为 10,000） | 通过 |
| 6 | 采购 A 查看商品采购价趋势 | 只含本人采购单的报价 | 仅"供应商A" | 通过 |
| 7 | 销售 A 查看独占商品需求预测 | 本人范围预测为 0 且标记数据不足 | 预测 0，`insufficient`；全局预测 > 0 | 通过 |
| 8 | 销售 A 预测快照与准确率 | 只统计本人快照，未到期不计算误差 | `samples=0` | 通过 |
| 9 | 本人范围现金流预测 | 不返回企业银行余额，应收只含本人客户 | `balance_source=restricted`，期初 0，仅客户A | 通过 |
| 10 | 现金流接口权限 | 销售 403，财务 200 | 403 / 200 | 通过 |
| 11 | 销售 A 查看经营异常 | 不含他人停滞订单 | 不含 `SO-B-STALE`，管理员可见 | 通过 |
| 12 | 销售 A 查看/修改他人决策记录 | 列表不含、修改 403 | 列表不含；PATCH 403 | 通过 |
| 13 | AI 工具 `search_customers` | 只返回本人客户 | 仅"客户A-华东" | 通过 |
| 14 | AI 工具越权 `search_purchase_orders` | 拒绝并写审计 | `forbidden`，`audit_logs` 有 `AI 工具越权/denied` | 通过 |
| 15 | AI 补货测算（采购 A） | 日均销量按本人范围 | 独占商品日均 0.0 | 通过 |
| 16 | 服务层供应商评分范围 | 本人范围 vs 全局 | 供应商A / 供应商A+B | 通过 |
| 17 | 服务层客户分层范围 | 只含本人客户与商品结构 | 仅客户A，主销"共享商品" | 通过 |
| 18 | 决策有效性统计范围 | 全局 2 条，本人 1 条 | 2 / 1 | 通过 |

执行结果：`18 passed`（`python -m pytest -q tests/test_data_permission.py`）。

## 三、修复点与证据

| 缺陷 | 修复位置 | 关键改动 |
|---|---|---|
| 未声明角色默认 all | `backend/app/permissions.py` `data_scope` | 默认 `own`，失败关闭 |
| 客户关联统计全公司口径 | `backend/app/services/customer_intel.py` | 新增 `_allowed_customer_ids` / `_scope_receivables`，`_order_stats`、`_payment_stats`、`_return_stats`、`_product_stats`、`_recent_amounts`、`opportunities`、`profile`、`segments`、`churn_risks` 全部按客户范围过滤 |
| 供应商分析无范围 | `backend/app/services/supplier_intel.py` | 新增 `_visible_supplier_ids`，评分/价格/退货/交付/询价响应全部按 `PurchaseOrder.created_by` 过滤 |
| 补货测算全公司销量 | `backend/app/services/replenishment.py`、`ai/tools/planning.py`、`routers/ai.py`、`services/ai_service.py` | `get_replenishment(db, lead_time, owner)`，工具与接口透传 `scope_owner` |
| 需求预测跨范围 | `backend/app/services/demand_forecast.py` | `_daily_sales/forecast_product/forecast_all/record_snapshot/evaluate` 增加 `owner`；快照新增 `owner/detail` 字段（含老库迁移） |
| 现金流跨范围 | `backend/app/services/cashflow.py` | `forecast/risks/suggestions/_due_items/avg_*` 增加 `owner`；本人范围隐藏企业余额 |
| 异常检测泄露订单号 | `backend/app/services/decision_center.py` | 停滞销售订单按 `created_by` 过滤 |
| 决策记录跨用户 | `backend/app/services/decisions.py` | 列表/统计按归属过滤，更新校验归属 |
| 快照表结构 | `backend/app/models.py`、`backend/app/database.py` | `prediction_snapshots` 新增 `owner`、`detail` 列并补索引，老库启动时自动 `ALTER TABLE` |

## 四、回归结果

```text
python -m pytest -q      # backend
（见本报告末尾「全量回归」）
```

## 五、未覆盖 / 已知限制

1. **无部门模型**：无法验证"部门负责人只看本部门数据"，仓库当前也没有该角色。已在审计报告中记录为后续能力，不以伪造数据通过。
2. **公海客户**：`owner=""` 的客户在 `own` 范围下不可见（与既有 `_customers` 语义一致）；如需"公海可读"，应通过显式权限开关实现，而不是放宽 owner 过滤。
3. **供应商无归属字段**：`own` 范围按"本人采购单涉及供应商"推断，若企业希望"未下单供应商也可查看"，需要给 `Supplier` 增加负责人字段（涉及产品决策，未擅自改动）。
4. **并发下的权限缓存**：当前权限与数据范围每请求实时计算，不经过缓存，不存在"缓存失效导致越权"的路径。

## 六、全量回归

```text
$ python -m pytest -q        # backend（本机 Python 3.13.15，临时 SQLite）
165 passed, 2 warnings in 315.06s
```

- 后端：既有 `147` 项 + 新增 `18` 项权限测试，共 `165` 项全部通过。
- 前端：`npm run build`（CI 前端构建任务）。
