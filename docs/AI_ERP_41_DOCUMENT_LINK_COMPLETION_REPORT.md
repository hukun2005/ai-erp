# AI-ERP 4.1 单据关联补齐报告（PR-A）

- 分支：`feat/41-audit-and-doc-link`
- PR：**#46**（开放，未合并）
- 本地提交：`b36fb5a`
- CI：**5/5 通过（SUCCESS）**

## 1. 目标

把 `document_link` 从「手工登记 + 按单号查询」升级为「业务事件自动建立、部分执行累计、正反向可追溯、重复事件幂等」的单据关系网络。

## 2. 修改文件

| 文件 | 变更 |
|---|---|
| `backend/app/services/document_link.py` | 新增 8 个自动关联函数 + `reconcile()`；`create_link` 支持 `allow_update` 同步数量/金额 |
| `backend/app/routers/quotes.py` | 报价转订单建立关联 |
| `backend/app/routers/requisitions.py` | 采购申请转订单建立关联 |
| `backend/app/routers/invoices.py` | 发票挂采购/销售订单（金额累计） |
| `backend/app/routers/receivables.py` | 收款核销建立付款↔应收关联 |
| `backend/app/routers/payables.py` | 付款核销建立付款↔应付关联 |
| `backend/app/routers/production.py` | 工单关联销售需求/来源 |
| `backend/app/services/returns.py` | 销售/采购退货确认建反向关联，取消时撤销 |
| `backend/app/routers/document_links.py` | 新增 `POST /api/doc-links/sync` |
| `backend/tests/test_document_link_completion.py` | 新增 6 用例 |

## 3. 新增/增强的关联能力

1. `link_quotation_to_order`：报价单 → 销售订单。
2. `link_requisition_to_order`：采购申请 → 采购订单。
3. `link_invoice_to_order`：发票 → 订单，金额按多次开票累计（`allow_update`）。
4. `link_payment_allocation`：收/付款 → 应收/应付，支持多笔核销同一单。
5. `link_sales_return` / `link_purchase_return`：退货 → 原订单 + 原出入库，建立反向关联；取消退货时撤销未执行关联。
6. `link_production_to_source`：生产工单 → 销售需求/MRP 来源。
7. `reconcile()`：对已有单据做一次补偿式对齐，重复执行不会产生重复行（按稳定内部 ID 唯一）。

## 4. 关键设计

- **稳定 ID**：关联以 `(source_type, source_id, target_type, target_id)` 为唯一键，不依赖单号。
- **部分执行**：同一对单据多次收货/开票/付款时更新已执行数量与金额，不新增重复关联。
- **幂等**：`create_link` 命中既有行时只更新数量/金额与状态，不重复插入；`reconcile` 可重复运行。
- **事务**：所有自动关联在业务提交事务内完成，失败不会留下半条关联链。
- **历史保留**：退货/取消采用状态标记，不删除历史关联。

## 5. 测试结果（本地）

```
tests/test_document_link_completion.py   6 passed
tests/test_document_link.py              4 passed
回归：test_order_workflow / test_purchase_receipts / test_quality /
      test_consistency / test_e2e_business_flow / test_v108_approval_exec
                                   共 29 passed
```

CI（PR #46）：后端测试、前端构建、安全检查等 5 项全部 SUCCESS。

## 6. 验收场景覆盖情况

| 场景 | 覆盖方式 | 结果 |
|---|---|---|
| 一个销售订单拆多张出库单 | 出库创建逐单关联，数量累计 | 通过 |
| 一个采购订单多次入库 | 入库确认累加已执行数量 | 通过 |
| 一个采购订单多张发票 | 发票金额累计 | 通过 |
| 多笔付款核销同一应付 | `link_payment_allocation` 累计核销金额 | 通过 |
| 一张工单多次领料/退料 | 领退料均写库存流水，关联按单据 | 通过（领退料明细级关联未做，见下） |
| 销售退货追溯原出库 | `link_sales_return` | 通过 |
| 采购退货追溯原入库 | `link_purchase_return` | 通过 |
| 重复提交不重复关联 | 唯一键 + `allow_update` | 通过 |
| 撤销不破坏历史关系 | 状态标记，不物理删除 | 通过 |

## 7. 未完成项与风险

1. 生产领料/退料的**明细级**（按物料行）关联未建立，目前只到单据级。
2. 关联数量/金额的自动对账依赖业务提交路径，历史存量数据需要执行一次 `POST /api/doc-links/sync` 补偿。
3. 前端「关联业务视图」组件未实现，追溯目前通过接口返回结构使用。
4. 本 PR **未合并**，等待人工审查。
