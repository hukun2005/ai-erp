# PRO ERP 权限收口与数据范围对拍（PR-14）

- 分支：`feat/pro-erp-access-hardening`
- 对应任务书：§6.5 敏感数据字段过滤、§6.6 特殊接口重审计、§4.3 统一业务审计
- 目标：把「已知待收紧」的权限缺口逐条落地为可执行门禁，不新增权限体系

---

## 1. 单据关联写接口：声明式权限

`/api/doc-links` 的 3 个写接口此前只在函数体内调用 `ensure_manage`，权限矩阵审计脚本看不到约束。本次改为声明式依赖：

| 方法 | 路径 | 权限（满足任一） |
|---|---|---|
| POST | `/api/doc-links` | `document:manage` / `purchase:manage` / `inventory:adjust` / `production:manage` |
| POST | `/api/doc-links/sync` | 同上 |
| POST | `/api/doc-links/{link_id}/reverse` | 同上 |

- 用 `require_any_perm` 生成依赖并写入 `required_perms` 标记，权限矩阵测试可直接解析；
- 判定走 `access_control.has_permission`（角色模板 + 多角色 + 用户级授权 + 有效期），不再是角色硬编码；
- 三条端点已从 `test_pr09_permission_matrix.py` 的「已知待收紧」白名单移除，重新变成「未登记即失败」；
- 旧的 `document_link.ensure_manage` / `user_can_manage_links` 是同一约束的第二套实现，已删除。

## 2. 报表数据范围对拍

`/api/reports/*` 此前只校验 `report:view`，直接调用即可统计全企业数据（绕过列表页的 own 范围）。

| 接口 | 过滤口径 |
|---|---|
| `/api/reports/overview` | 销售/采购按 `data_scope_rules`（own / 部门 / 指定客户或供应商）过滤后再 count/sum；库存流水按「指定仓库」范围过滤；生产按 own 范围过滤 |
| `/api/reports/sales` | 客户维度、商品维度两段查询都追加 `sales` 资源范围 |
| `/api/reports/purchase` | 供应商维度、商品维度两段查询都追加 `purchase` 资源范围 |
| `/api/reports/production` | own 范围按 `created_by` 过滤 |

实现要点：

- 复用 `services.data_scope`（与销售/采购列表同一套规则），不新建第二套判断；
- count / sum 与明细分页共用同一子查询，避免「列表过滤了、汇总没过滤」的口径错位；
- 范围配置了但未给具体 ID 时按「无数据」处理（失败关闭），与列表页一致。

## 3. 单据价格字段脱敏

任务书 §6.5 要求采购价、销售价不外泄。此前 `field_guard` 只覆盖商品主数据（成本价/均价/销售价），单据行的成交价仍是明文。

新增基线（`services/field_guard.ORDER_PRICE_BASELINE`）：

| 单据 | 可见角色 |
|---|---|
| 销售订单 `unit_price`/`amount`/`total_amount` | admin、sales、finance |
| 采购订单 `unit_price`/`amount`/`total_amount` | admin、purchaser、finance |

- 基线之上再叠加 `business_field_permissions` 配置，配置只能收紧；
- 脱敏只动金额语义字段，**数量、单号、状态、客户/供应商保持可见**，避免整张单据变空壳；
- 响应带 `price_masked: true`，前端可显式展示「无查看价格权限」，而不是把 0 当作真实价格；
- 覆盖列表、详情两条读路径（打印走单据级打印权限，不在此处脱敏）。

## 4. 验收证据

`pytest -q tests/test_pr14_access_hardening.py tests/test_pr09_permission_matrix.py` → **7 passed**

| 用例 | 结论 |
|---|---|
| `test_doc_links_write_requires_manage_permission` | 销售角色 POST `/api/doc-links` → 403 |
| `test_purchase_report_respects_own_scope` | purchaser（own）报表合计 1000；admin（all）合计 3000 |
| `test_purchase_order_price_masked_for_quality_role` | 质检看采购单：`price_masked=true`、金额 0、数量 10 保留；管理员原值保留 |
| `test_sales_order_price_masked_for_quality_role` | 质检看销售单：成交单价与金额脱敏，数量保留 |
| `test_pr09_permission_matrix`（回归） | 已加声明式权限的端点必须移出白名单，新增未登记端点仍失败 |

回归：`pytest -q tests/test_pr02_purchase_closure.py tests/test_pr03_sales_closure.py tests/test_purchase_receipts.py` → **15 passed**（采购/销售闭环与多单入库未受脱敏与范围过滤影响）。

## 5. 遗留与边界（如实登记）

| # | 事项 | 说明 |
|---|---|---|
| 1 | 应收/应付明细金额未逐字段脱敏 | 目前依赖 `payable:view` / `finance:view` 端点级权限；字段级脱敏待与前端「无权限」占位一起做 |
| 2 | 银行账号仅在商品/客户等既有接入点脱敏 | `BASELINE_VIEW.bank_account` 已定义，但银行账户列表尚未调用 `mask_dict` |
| 3 | 打印/导出未做价格脱敏 | 打印按单据级权限放行，导出走各自模块权限；如需「能打印不能看价」需单独设计 |
| 4 | 报表范围只覆盖 sales/purchase/production | 财务类报表（应收账龄、总账）仍按端点权限控制，未接 `data_scope_rules` |
| 5 | 多实例权限一致性 | 权限每次请求从数据库解析（无进程内缓存），多实例读写同一库天然一致；`perm_version` 仅用于前端菜单缓存刷新 |
