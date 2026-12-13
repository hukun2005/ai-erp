# AI-ERP 4.0 阶段二：统一单据关联与业务追溯报告

- 代码：`backend/app/services/document_link.py`、`backend/app/routers/document_links.py`、`models.py::DocumentLink`
- 前端：`DocumentTrace.vue`（全业务追溯工作台，随 UI PR 提交）
- 分支/PR：[#36](https://github.com/hukun2005/ai-erp/pull/36) `feat/p2-doc-link`

## 一、统一关联模型

`document_links` 表字段：

| 字段 | 说明 |
|---|---|
| source_type / source_id / source_no / source_line_id | 来源单据类型、ID、单号、行 ID（0 表示整单） |
| target_type / target_id / target_no / target_line_id | 目标单据类型、ID、单号、行 ID |
| relation_type | 关系类型：convert/requirement/receipt/inbound/shipment/invoice/payment/return/transfer/quality/... |
| quantity / amount | 本次关联数量与金额，支持部分执行累计 |
| status | active / reversed |
| created_by / created_at | 建立人与时间 |
| reversed_by / reversed_at / reverse_reason | 撤销留痕 |

约束与规则：

1. `(来源, 来源行, 目标, 目标行, 关系)` 唯一索引，禁止重复建立同一业务关系。
2. 同一关系重复提交且数量金额一致时幂等返回；不一致直接 400，禁止静默覆盖历史。
3. 行 ID 用 0 而非 NULL，避免 SQLite 唯一约束对 NULL 失效。
4. 只允许撤销，不提供物理删除；撤销后记录保留在追溯链中（状态 reversed）。
5. 来源与目标不能是同一张单据；数量金额不得为负。

## 二、已接通的业务链

| 业务动作 | 自动建立的关系 | 代码位置 |
|---|---|---|
| 采购入库确认 | 采购订单 → 入库单（receipt，按商品匹配采购行，按行记录数量金额） | `routers/inbounds.py::change_status` |
| 采购入库取消 | 批量撤销上述关联并填写原因 | 同上 |
| 销售出库发货 | 销售订单 → 出库单（shipment，优先用订单行 ID，缺失时按商品匹配） | `services/outbound.py::ship` |
| 出库取消 | 批量撤销关联 | 同上 |
| 其它单据 | 通过 `/api/doc-links` 手工建立，写操作限单据/采购/库存/生产管理角色 | `routers/document_links.py` |

未自动接通的链路（如实列出）：报价转订单、销售订单→生产工单、工单→领料/完工入库、发票→订单、收付款→核销、退货→原单。这些单据已有外键或单号字段，但需要逐条确认业务口径后再接，避免建立错误关系。

## 三、追溯能力

1. `GET /api/doc-links/document/{type}/{id}`：上游、下游、执行汇总（按关系与目标类型聚合数量金额与笔数）、单据描述。
2. `GET /api/doc-links/trace?doc_type=&doc_id=&depth=`：双向 BFS 展开，层级 1–6、节点上限 200–500，去环并返回 `truncated` 标记。
3. `GET /api/doc-links/timeline/{type}/{id}`：关联建立/撤销 + 审批日志合并时间线。
4. `GET /api/doc-links/search?keyword=`：销售订单、采购申请/订单、出入库、工单、报价、退货、调拨、盘点、发票、收付款、商品编码/名称统一搜索。
5. `POST /api/doc-links`、`POST /api/doc-links/{id}/reverse`：手工建链与撤销，均写审计日志。

## 四、真实测试结果（本地）

`backend/tests/test_document_link.py`：**4 passed**

1. 销售订单确认 → 出库 → 发货后自动建立 shipment 关联；上游/下游/执行汇总（数量 3、金额 450）正确；追溯链节点与边正确；时间线含关联事件。
2. 采购订单 → 入库确认自动建立 receipt 关联；取消入库后关联变为 reversed 且带原因。
3. 手工关联幂等、数量冲突被拒绝、撤销必须填原因、已撤销关系不能重复启用。
4. 追溯搜索命中销售订单；销售角色可读追溯、不能手工建链（403）。

回归：`test_outbounds.py`、`test_inbound_recognize.py`、`test_inventory_batches.py` 共 40 passed。

## 五、已知限制

1. 追溯逐节点查询，未做批量预加载；超大业务链以节点上限截断并提示。
2. 关联本身不校验目标单据是否存在，由一致性中心「孤立关联」检查兜底发现。
3. 历史单据未回填关联；上线前的业务链只能通过外键字段查看。
4. 前端页面随后续 UI PR 提交，本轮不宣称页面已完成。
