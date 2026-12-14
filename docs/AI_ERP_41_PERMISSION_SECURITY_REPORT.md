# AI-ERP 4.1 权限与数据安全报告（PR-B）

- 分支：`feat/41-b-permission-security`
- PR：**#47**（开放，未合并）
- 本地测试：新增 9 用例 + 回归 88 用例全部通过
- CI：以后端/前端流水线结果为准（提交时部分检查运行中，见交付总报告）

## 1. 目标

复用现有 RBAC 与 `field_guard`，把数据范围与字段权限从「前端隐藏」升级为「后端 SQL 强制」，并堵住导出与 AI 两条越权通道。

## 2. 修改文件

| 文件 | 变更 |
|---|---|
| `backend/app/models.py` | 新增 `data_scope_rules`、`data_scope_change_logs` |
| `backend/app/services/data_scope.py` | 新增：规则解析、SQL 过滤、详情校验、有效范围 |
| `backend/app/routers/data_scope.py` | 新增配置/有效范围/变更历史接口 |
| `backend/app/routers/sales.py`、`purchase.py` | 列表与详情接入范围过滤（含指定客户/供应商） |
| `backend/app/routers/partners.py` | 客户/供应商列表与增删改接入范围校验 |
| `backend/app/routers/inventory.py` | 库存分布/流水按仓库范围过滤；成本按字段权限脱敏 |
| `backend/app/services/exchange.py`、`routers/data_exchange.py` | 导出按 `can_export_field` 动态裁剪列 |
| `backend/app/ai/tools/masterdata.py`、`queries.py` | AI 工具改用字段权限判定 |
| `backend/tests/test_permission_security.py` | 新增 9 用例 |

## 3. 数据范围模型

- 维度：`resource ∈ {sales, purchase, inventory, customer, supplier}` × `scope_type ∈ {all, own, department, warehouse, customer, supplier}`。
- 优先级：**用户级 > 角色级 > 角色默认值（all/own）**，配置只能收紧，不能放宽 RBAC。
- 失败关闭：配置了 warehouse/customer/supplier 范围但 ID 为空时返回空集，避免配置失误导致越权。
- 资源支持矩阵（保存时校验，非法组合返回 400）：

| 资源 | 支持范围 |
|---|---|
| 销售订单 | 全企业 / 本人 / 本部门 / 指定客户 |
| 采购订单 | 全企业 / 本人 / 本部门 / 指定供应商 |
| 库存 | 全企业 / 指定仓库 |
| 客户 | 全企业 / 本人 / 本部门 / 指定客户 |
| 供应商 | 全企业 / 指定供应商 |

## 4. 字段与导出保护

1. 库存列表与概览：`cost_price`、`stock_value` 按 `can_view_field(product, cost_price)` 脱敏为 0。
2. 期末导出：成本价、售价、客户电话、信用额度按 `can_export_field` **从 Excel 中删除整列**（不是填 0），避免「删表头仍能读列」的残留。
3. AI：`search_products` / `get_stock` 改用同一字段基线，仓库角色通过 AI 也拿不到成本价。
4. 脱敏规则沿用既有约定：金额型 → 0，文本型 → `***`。

## 5. 审计与留痕

- `data_scope_change_logs` 记录 subject、resource、变更前后 JSON、原因、操作人、时间。
- 配置变更同时写入系统审计日志（`audit.record`）。

## 6. 新增接口

```
GET  /api/data-scope/effective        # 当前用户各资源有效范围（所有登录用户）
GET  /api/data-scope/rules            # 读取角色/用户配置（user:manage）
PUT  /api/data-scope/rules            # 保存配置并留痕（user:manage）
GET  /api/data-scope/logs             # 变更历史（user:manage）
```

## 7. 安全测试（`tests/test_permission_security.py`）

| 用例 | 断言 |
|---|---|
| 未登录访问销售订单 | 401/403 |
| 仓管查看库存 | `cost_price=0`、`stock_value=0` |
| 管理员查看库存 | 成本 > 0（证明是权限差异） |
| 销售角色导出 | 无「成本价」列，有「售价」「电话」列 |
| 仓管导出 | 无成本/售价/电话/信用额度列 |
| 客户范围（指定客户） | 列表只含指定客户，公海/他人客户不可见 |
| 跨负责人访问订单详情 | 403；管理员 200 |
| 仓库范围库存 | 范围外仓库列表为空，指定仓库分布 403 |
| 非法范围配置 | 400 |
| AI 商品检索 | 返回行不含 `cost_price` |

## 8. 未完成项与风险

1. **临时授权/到期自动失效**未实现：现有 `ApprovalDelegation` 只覆盖审批委托，不等于数据临时授权。
2. **打印模板字段权限**未执行：打印中心走独立数据组装，尚未接入 `can_view_field`。
3. **权限管理页面**（角色/部门/范围/字段矩阵/冲突检测）未实现，接口已就绪。
4. 库存商品列表按「在指定仓库有余额」过滤，未把跨仓总量重新计算为范围内总量；如需严格按仓展示，需要改造库存聚合口径。
5. 供应商无 `owner` 字段，无法按「本人负责」限定，只能按指定供应商或全企业。
6. 本 PR **未合并**，等待人工审查。
