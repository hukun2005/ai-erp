# 业务一致性专项报告（企业交付质量提升 10.0 · P1）

## 1. 审计范围

- 生产：工单/BOM/领料/报工/完工（`routers/production.py`、`production_center.py`、`mes.py`、`services/bom*`）。
- 库存：出入库、预留、冻结、盘点、调拨、可用量口径（`routers/inventory.py`、`outbounds.py`、`inbounds.py`、`stocktakes.py`、`transfers.py`）。
- 销售/采购：订单创建、审批、发货/收货、退货原单关联、客户订单收件箱、文档导入（`sales.py`、`purchase.py`、`returns.py`、`order_intake.py`、`document_import.py`）。
- 财务：应收应付、收付款核销、凭证、费用、现金流、利润、期初期末（`receivables.py`、`payables.py`、`finance.py`、`ledger.py`、`period.py`、`tax.py`、`bank.py`）。
- 质量：来料/过程/成品检验、隔离、返工、报废（`routers/quality.py`、`services/quality*`）。

## 2. 本轮发现并修复的一致性问题

| 编号 | 问题 | 修复 | PR |
|---|---|---|---|
| C-01 | 认证接口每次触发孤儿授权清理写操作，并发下 `database is locked` 使单据/权限接口 500，破坏业务可用性 | 清理移至启动一次 + 审计移出事件循环 | #121 |
| C-02 | 销售/报价折扣金额未按分舍入，导致「合计 = 明细之和 − 折扣」分位不一致 | 修正金额列判定（分段匹配排除词） | #124 |
| C-03 | 看板「今日订单」用 `func.date` 过滤，跨时区/精度与索引一致性问题 | 改为 `[今日 00:00, 明日 00:00)` 时间范围比较，与 `order_date` 写入语义一致 | #123 |
| C-04 | 销售/采购列表懒加载导致高并发下列表慢且易触发连接占用 | 预加载客户/供应商/明细/商品 | #123 |
| C-05 | 可用库存口径未在测试中显式锁定（实际−预留−冻结） | 新增精度/库存不变量测试，锁定 `available_qty = stock_qty − reserved_qty − frozen_qty` | #124 |

## 3. 已有闭环与自动化覆盖（实测通过）

本轮在 SQLite 与 PostgreSQL 测试库上运行了既有业务闭环测试（均由 CI 实际执行）：

- 销售：`test_pr03_sales_closure.py`、`test_order_filters.py`、`test_order_workflow.py`、`test_order_intake.py`。
- 采购：`test_pr02_purchase_closure.py`、`test_purchase_receipts.py`、`test_purchase_receipts` 相关到货汇总。
- 库存：`test_enterprise_inventory_concurrency.py`、`test_inventory_batches.py`、`test_bom_stock.py`、`test_inventory_center.py`。
- 财务：`test_pr07_finance_precision.py`、`test_pr15_money_precision.py`、财务精度相关套件。
- 文件与审计：`test_file_security_10.py`、`test_hot_path_write_guard.py`、`test_audit_center.py`。
- 生产/质量：既有 `test_hybrid_production` 等套件（见 `backend/tests`），CI 全量后端 Job 覆盖。

本轮**没有**在 10.0 重新执行浏览器级七大岗位 + 质检岗位的完整手工模拟；岗位级验收依据见 `USER_SIMULATION_10_REPORT.md`。

## 4. 已知未解决/未深入验证的业务问题（如实）

1. 旧 `/production` 入口重定向到 `production-center`，旧 `Production.vue` 页面是否仍存在可绕过新工作区校验的入口，未在本轮重新逐页验证。
2. BOM 版本对比（ProBom）是否忽略替代料，属历史审计遗留项，本轮未修改也未复测。
3. 销售中心/采购中心默认页签（报价/请购）与一线最常用页签的差异属 UX 取舍，本轮未调整。
4. 手工销售严格预留 vs 文件导入缺货规则差异，属既有业务规则设计，未改变。
5. 财务子报表（费用、现金流、税务、银行对账）本轮未逐一重新做端到端核对，仅依赖既有自动化测试。
6. 质量岗位：来料/过程/成品检验、隔离/返工/报废的完整闭环未在本轮新增浏览器级测试。

## 5. 后续建议

按 `USER_SIMULATION_10_REPORT.md` 的缺口清单，为七大岗位 + 质检各补 1 条真实浏览器端到端用例（覆盖关键闭环与越权边界），再对上述 1/2 项做代码级确认后再宣布业务一致性完全达标。
