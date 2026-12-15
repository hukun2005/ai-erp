# AI-ERP 1.4.1 角色权限矩阵

> 本矩阵由 `backend/app/services/access_control.py::DEFAULT_ROLE_TEMPLATES` 与 `backend/app/nav.py` 实际计算生成。
> 角色模板可编辑，本表是初始配置，不是不可变规则。

## 1. 一级菜单可见性

| 角色 | 经营工作台 | 销售管理 | 客户与供应商 | 采购管理 | BOM 与工程 | 生产管理 | 质量管理 | 库存仓储 | 财务管理 | 企业管理 | AI 智能中心 | 系统设置 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 系统管理员 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 企业负责人 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 销售经理 | ✅ | ✅ | ✅ | — | ✅ | ✅ | — | ✅ | — | ✅ | ✅ | — |
| 销售人员 | ✅ | ✅ | ✅ | — | ✅ | ✅ | — | ✅ | — | ✅ | ✅ | — |
| 采购经理 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | — | ✅ | ✅ | — |
| 采购人员 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | — | ✅ | ✅ | — |
| 仓库管理员 | ✅ | ✅ | — | ✅ | ✅ | ✅ | ✅ | ✅ | — | ✅ | ✅ | — |
| 仓库操作员 | ✅ | — | — | ✅ | ✅ | ✅ | — | ✅ | — | ✅ | ✅ | — |
| 生产经理 | ✅ | — | — | — | ✅ | ✅ | ✅ | ✅ | — | ✅ | ✅ | — |
| 生产人员 | ✅ | — | — | — | ✅ | ✅ | — | ✅ | — | ✅ | ✅ | — |
| 质量经理 | ✅ | ✅ | ✅ | ✅ | — | ✅ | ✅ | ✅ | — | ✅ | ✅ | — |
| 质检人员 | ✅ | ✅ | ✅ | ✅ | — | ✅ | ✅ | ✅ | — | ✅ | ✅ | — |
| 财务经理 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | — |
| 财务人员 | ✅ | ✅ | ✅ | ✅ | — | — | — | ✅ | ✅ | ✅ | ✅ | — |
| 普通员工 | ✅ | — | — | — | — | — | — | ✅ | — | ✅ | ✅ | — |

说明：

- 「企业管理」对多数角色可见是因为基础资料/个性化配置使用 `product:view`、`view:config:view` 等只读权限；
- 「AI 智能中心」可见是因为 `ai:assist`、`document:view` 等基础权限；
- 「系统设置」仅系统管理员/企业负责人可见；
- 质量角色未获得 BOM 查看权限，避免跨职责读取工程数据。

## 2. 典型页面 × 操作权限（节选）

| 页面 | 菜单权限 | 新增/编辑 | 审核 | 导出/打印 |
|---|---|---|---|---|
| 销售订单 | `sales:view` | `sales:manage` | `sales:approve` | `document:print` |
| 采购订单 | `purchase:view` | `purchase:manage` | `purchase:approve` | `document:print` |
| BOM | `bom:view` | `bom:manage` | `bom:manage` | — |
| 生产订单 | `production:view` | `production:manage` | `production:approve` | — |
| 生产协同中心 | `production:view` | `production:issue` | `production:approve` | — |
| 质量管理 | `quality:view` | `quality:manage` | `quality:approve` | — |
| 库存管理 | `inventory:view` | `inventory:adjust` | `stocktake:approve` | — |
| 应付与付款 | `payable:view` | `payable:manage` | `payable:approve` | — |
| 发票管理 | `invoice:view` | `invoice:manage` | — | `document:print` |
| 账号与标签权限 | `user:manage` | `user:manage` | — | — |

菜单权限与操作权限独立：勾选页面只代表可见，新增/编辑/审核/导出/打印需单独勾选。

## 3. 角色默认数据范围

| 角色 | 默认范围 |
|---|---|
| 系统管理员、企业负责人、销售经理、采购经理、仓库管理员、生产经理、质量经理、质检人员、财务经理、财务人员 | 全企业 |
| 销售人员、采购人员、生产人员、普通员工 | 仅本人负责 |
| 仓库操作员 | 全企业（仓库作业需要跨仓可见） |

更细的仓库/客户/供应商/部门范围通过 `data_scope_rules` 配置，用户级规则覆盖角色级规则。

## 4. 账号授权维度

| 维度 | 实现 |
|---|---|
| 主角色 | `users.role` |
| 多角色 | `user_role_bindings`，权限取并集 |
| 单独授权 | `user_permission_grants`，allow 追加 |
| 权限回收 | allow/deny，deny 优先 |
| 临时授权 | `expires_at`，过期自动失效 |
| 部门 | `users.department` + `data_scope` department 规则 |
| 仓库/客户/供应商范围 | `data_scope_rules` |
| 权限有效期 | 用户级授权 `expires_at` |
| 权限变更记录 | `permission_change_logs` |

## 5. 权限即时生效矩阵

| 变更 | 是否需重新登录 | 生效点 |
|---|---|---|
| 修改角色权限 | 否 | 下一次请求（后端读库）+ 前端菜单刷新 |
| 分配/撤销多角色 | 否 | 同上 |
| 用户级 allow/deny | 否 | 同上 |
| 部门/岗位变更 | 否 | 下一次数据范围查询 |
| 停用账号 | 否 | 下一次请求（账号有效性与权限版本） |
| 数据范围规则变更 | 否 | 下一次 SQL 查询 |
