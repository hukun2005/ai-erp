# PRO ERP 打印中心报告（阶段一：单据类型覆盖）

- 基线：main `a3d4cc0`
- 对应缺口：G-03（打印仅覆盖 4/18 类单据）
- 本阶段结论：**18 类要求已全部可打印**，渲染器与留痕未改动；统一入口与前端按钮组属阶段二（PR-08 后续）

---

## 1. 改动范围

| 文件 | 改动 | 类型 |
|---|---|---|
| `backend/app/services/print_docs_extra.py` | 新增：15 类单据的取数适配（生产/仓储/质量/财务） | 新增文件 |
| `backend/app/services/print_data.py` | `DOC_TYPES` 合并扩展；`build_spec` 委托扩展模块 | 追加 |
| `backend/app/routers/print_jobs.py` | `DOC_PERMISSIONS` 覆盖全部类型；`TEMPLATE_DOC_TYPE` 自动补默认 | 追加 |
| `backend/tests/test_print_extended_docs.py` | 19 条用例（15 类正印 + 注册表 + 未注册拒绝 + 404 + 批量） | 新增 |

未改动：`pdf_render.py`（渲染）、`PrintJob`（留痕结构）、`print_center.py`（模板版本）。

---

## 2. 单据类型覆盖

| # | 任务书要求 | DOC_TYPES key | 取数来源 | 权限 |
|---|---|---|---|---|
| 1 | 采购申请单 | `purchase_requisition` | `PurchaseRequisition` + items | `requisition:view` |
| 2 | 采购订单 | `purchase_order` | `PurchaseOrder` + items（原有） | `purchase:view` |
| 3 | 采购入库单 | `inbound` | `InboundOrder` + items（原有） | `inbound:view` |
| 4 | 采购退货单 | `purchase_return` | `PurchaseReturn` + items | `return:view` |
| 5 | 销售订单 | `sales_order` | `SalesOrder` + items（原有） | `sales:view` |
| 6 | 销售出库单 | `outbound` | `OutboundOrder` + items（原有） | `outbound:view` |
| 7 | 销售退货单 | `sales_return` | `SalesReturn` + items | `return:view` |
| 8 | 生产计划单 | `production_plan` | `ProductionOrder`（计划视图）+ 用料 | `production:view` |
| 9 | 生产工单 | `production_order` | `ProductionOrder`（执行视图）+ 用料 | `production:view` |
| 10 | 生产领料单 | `material_issue` | `ProductionOrder.materials`（需求/已领/待领） | `production:view` |
| 11 | 生产退料单 | `production_return` | `ProductionReturnRecord` | `production:view` |
| 12 | 产品入库单 | `finished_receipt` | `ProductionFinishedReceipt` | `production:view` |
| 13 | 仓库调拨单 | `transfer` | `TransferOrder` + items（含调出/调入库位） | `transfer:view` |
| 14 | 库存盘点单 | `stocktake` | `StocktakeOrder` + items（账面/实盘/差异） | `stocktake:view` |
| 15 | 质量检验报告 | `quality_inspection` | `QualityInspection` + items（合格率） | `quality:view` |
| 16 | 不合格报告 | `ncr` | `NonConformanceReport` + `NcrDisposition` | `quality:view` |
| 17 | 对账单 | `statement` | `StatementSnapshot`（冻结 payload） | `finance:view` |
| 18 | 收付款单 | `payment` / `supplier_payment` | `Payment` / `SupplierPayment` + 核销明细 | `finance:view` / `payable:view` |

共注册 **19 个 key**，覆盖任务书 18 类（收付款拆为收款单、付款单两类，便于不同权限）。

---

## 3. 设计约束与复用

1. **只取数不渲染**：扩展模块只产出 `doc_type/doc_no/title/meta/columns/rows/totals/remark/signs` 结构，渲染与分页、多联、水印、套打全部继续由 `pdf_render` 完成。
2. **模板机制复用**：`TEMPLATE_DOC_TYPE` 为新增类型自动补自身 key，管理员在打印模板中心为某类型配默认模板后即生效，无需改代码。
3. **权限即注册**：未在 `DOC_PERMISSIONS` 注册的类型直接 400 拒绝；新增类型必须同时补权限，测试用 `set(DOC_TYPES) == set(DOC_PERMISSIONS)` 强制约束。
4. **单据不存在返回 404**：`build_spec` 返回空字典，由路由给 404，不抛异常、不打空单。
5. **金额与数量格式**：沿用 `_num`/`_money` 统一格式，整数不显示小数点，金额两位小数。

---

## 4. 测试证据

命令：

```
cd backend
.\.venv\Scripts\python.exe -m pytest tests/test_print_extended_docs.py tests/test_print.py -q
```

结果：

- `tests/test_print_extended_docs.py`：**19 passed**（117s）
- `tests/test_print.py`（原有 4 类回归）：通过
- 断言内容：PDF 头 `%PDF`、页数、单号出现在文本层、单据中文标题出现在文本层、未注册类型 400、不存在单据 404、批量打印扩展类型可用

---

## 5. 仍未完成（阶段二）

| 项 | 说明 |
|---|---|
| 统一打印入口 | PDF 引擎与 Word 模板两套入口尚未合并为一个入口 |
| 前端按钮组 | 各页面打印按钮未统一为「打印 / 批量打印 / 打印历史」 |
| 字段权限联动打印 | `print_center.py::/data` 已按字段权限过滤，`print_jobs` 路径尚未接入 `field_guard` |
| 打印 E2E | 尚无 Playwright 断言（本阶段为后端测试） |
| 敏感字段打印留痕 | 打印记录已含模板 id 与操作人，未记录被脱敏字段清单 |

以上归入 PR-08 后续提交，不改变本阶段「18 类可打印」的事实。
