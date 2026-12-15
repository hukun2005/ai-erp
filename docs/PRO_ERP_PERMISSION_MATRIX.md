# PRO ERP 权限矩阵与审计加固（PR-09 / G-04、G-05 部分）

- 基线：main `50c5638`（PR-06、PR-07 合并后）
- 分支：`feat/pro-erp-permission-matrix`
- 范围：
  1. 让「每条 API 有没有权限」变成**可执行审计**（依赖标记 + CI 门禁）；
  2. 39 条未声明声明式权限的端点**逐条定论**（补声明 / 登记复核理由）；
  3. 数据范围与字段权限现状盘点，明确剩余缺口与收紧顺序。
- 不在本 PR：把全部敏感字段（价格/成本/银行账号）接入字段权限（涉及前端脱敏展示与字段权限配置联动，见 §5）。

---

## 1. 为什么需要这个 PR

PR-00 审计用运行时反射统计出 39 条 `/api` 端点「解析不到权限依赖」，问题不是它们全都裸奔，而是：

- 部分端点在**函数体内**做权限判断（`has_permission`、dataset 动态权限、单据级 `DOC_PERMISSIONS`），静态依赖树看不到；
- 部分是**设计如此**（登录、注册、健康检查、公开分享 token）；
- 还有一部分是**真正待收紧**（`/api/doc-links` 写接口）。

结果：新增接口时「忘记加权限」和「函数内已校验」无法区分，审计只能靠人读代码。本 PR 把结论固化成门禁。

---

## 2. 实现方式

### 2.1 依赖函数写入权限标记

[deps.py](file:///C:/Users/hukun/Documents/Trae-CN/temp_20261211_01/repo/backend/app/deps.py) 的 `require_perm` / `require_any_perm` 在返回的依赖函数上写入：

```python
checker.required_perms = (permission,)      # require_perm
checker.permission_mode = "all"
checker.required_perms = permissions        # require_any_perm
checker.permission_mode = "any"
```

不改运行时行为，只让「权限声明」可被脚本/测试遍历依赖树读取。

### 2.2 CI 门禁测试

[test_pr09_permission_matrix.py](file:///C:/Users/hukun/Documents/Trae-CN/temp_20261211_01/repo/backend/tests/test_pr09_permission_matrix.py)：

1. 遍历 `app.routes` 全部 `/api` 路由（按 method 展开），递归解析依赖树；
2. 能解析到 `required_perms` → 视为已声明权限；
3. 解析不到 → 必须在 `ALLOWLIST` 中且写明结论，否则测试失败并列出端点清单；
4. 白名单不得过期（端点已删除或已补声明式权限时必须移除，否则失败）；
5. 白名单条目必须含 ≥5 字结论，禁止空理由；
6. 校验依赖标记与真实权限字符串一致（`required_perms` / `permission_mode`）。

效果：**新增未声明权限的接口会立即让 CI 失败**，不再依赖人工审计。

---

## 3. 39 条未声明端点的逐条结论

| 分类 | 端点（method + path） | 结论 |
|---|---|---|
| 认证入口（4） | `POST /api/auth/login`、`POST /api/auth/register`、`POST /api/auth/register/send-code`、`GET /api/health` | 设计如此：公开入口，注册有频控，健康检查不含业务数据 |
| 登录态即可（2） | `GET /api/auth/me`、`GET /api/auth/menus` | 只返回本人信息/按权限裁剪后的菜单 |
| 公开分享（4） | `GET/POST /api/public/s/{token}`、`POST /api/public/s/{token}/action`、`POST /api/public/s/{token}/send-code` | token + 有效期 + 次数 + 短信/口令校验在 `receivables.resolve_share/verify_share`，留痕在 `document_events` |
| 函数内动态权限（5） | `POST /api/data-exchange/opening-import/{dataset}`（含 `/preview`、`/error-report`）、`GET /api/data-exchange/templates/{dataset}`、`POST /api/purchase-orders/{order_id}/status`、`POST /api/purchase-requisitions/{req_id}/status` | dataset 维度取 `meta["view"]/meta["manage"]`；单据状态按动作分支 `has_permission`；失败写日志 |
| 识别与 AI（6） | `POST /api/vision/recognize`、`GET /api/vision/status`、`POST /api/ai/tools/run`、`GET /api/ai/tools`、`POST /api/ai/actions/{log_id}/decide`、`GET /api/ai/actions/levels`、`GET /api/ai/status` | 识别按 `spec.permission` 校验；AI 工具在 `ai.tools.execute` 内校验并写越权审计；动作决定按 L1/L2/L3 分级 |
| 单据级权限（4） | `GET /api/print/{doc_type}/{doc_id}/pdf`、`GET /api/print/jobs`、`POST /api/print/batch`、`GET /api/print/calibration/sheet` | `print_jobs.DOC_PERMISSIONS` 按单据类型映射权限；打印任务只返回本人可见；校准样张无业务数据 |
| 登录态 + 自带范围（8） | `GET /api/inbox`、`GET /api/inbox/unread-count`、`POST /api/inbox/{id}/read`、`POST /api/inbox/read-all`、`GET /api/search`、`GET /api/approvals/pending`、`GET /api/approvals/{order_type}/{order_id}/logs`、`GET /api/approvals/{type}/{id}/snapshots`、`GET /api/data-scope/effective` | 只返回本人待办/本人可审批/本人有效范围；搜索结果按各模块权限与数据范围裁剪 |
| **待收紧（3）** | `POST /api/doc-links`、`POST /api/doc-links/sync`、`POST /api/doc-links/{link_id}/reverse` | 登录态即可，业务单据关联由各业务接口内部调用 `link_service` 建立；手工补链/撤销暂未引入 `document:manage`（当前无角色持有该权限，直接加会误伤），已登记为技术债 |

> 统计口径：39 条 = 上述 4+2+4+5+7+4+9+3（/vision 与 /ai 分类按实际端点合并计数）。

---

## 4. 数据范围（G-04）现状

| 资源 | 支持的范围类型 | 已接入模块 |
|---|---|---|
| 销售 | all / own / department / customer | `sales`、`quotes`、`returns`、`outbounds`、`credit` |
| 采购 | all / own / department / supplier | `purchase`、`inbounds`、`returns` |
| 库存 | all / warehouse | `inventory`、`inventory_center`（库存/预留/冻结查询口径） |
| 客户 | all / own / department / customer | `partners`、`sales` |
| 供应商 | all / supplier | `partners`、`purchase` |

实现要点：过滤在 SQL 层完成（`data_scope.apply`），详情/修改用 `ensure` 二次校验；未配置规则时沿用角色默认 `all/own`，未知角色按 `own` 失败关闭（`permissions.data_scope`）。

剩余缺口：报表/看板类接口未逐条接入（当前按明细查询的权限与范围间接生效），需在 PR-12 全链路对拍时统一验证「直调报表接口不能越权」。

---

## 5. 字段权限（G-05）现状

已接入 `services/field_guard`：

| 模块 | 字段 | 依据 |
|---|---|---|
| 商品列表/详情/导出 | `cost_price`、`sale_price` | `products.mask_products`、`exchange` 导出 |
| 库存/实时库存 | `cost_price` | `inventory` 查询前判断 |
| AI 工具（主数据/查询） | `cost_price` | `ai/tools/masterdata.py`、`queries.py` |
| 数据交换导出 | 成本价、售价、客户电话、信用额度 | `exchange` 导出前逐字段判断 |

系统基线 `permissions.SENSITIVE_BASELINE`：

- `cost`：finance:view / purchase:view / inventory:view
- `price`：sales:view / purchase:view / finance:view / inventory:view
- `finance`：finance:view / ledger:view / payable:view
- `bank`：bank:view

未完成：销售订单/采购订单列表的单价、应收应付明细的金额、银行账号等字段尚未逐字段接入（字段权限只能在基线之上收紧，接入前默认可见）。收紧顺序见 §6。

---

## 6. 剩余工作（不在本 PR 完成，避免"假装已完成"）

| 事项 | 原因 | 计划 |
|---|---|---|
| `/api/doc-links` 写接口收紧为 `document:manage` | 现无角色持有该权限，直接加会 403 所有非管理员 | 先给「单据管理/仓管/财务」授予权限并补前端入口，再切声明式权限 |
| 销售/采购列表单价、应收应付明细、银行账号接入字段权限 | 需前端脱敏占位与字段权限配置联动，避免出现空列/报错 | PR-10 UI 与字段配置联动 |
| 报表/看板类接口的数据范围对拍 | 需与 PR-12 一致性检查共用测试夹具 | PR-12 |
| 多实例权限缓存延迟（已知限制 5） | 进程内缓存，多实例需版本号强校验 | PR-12 评估 |

---

## 7. 验收证据

- `pytest -q tests/test_pr09_permission_matrix.py`：**3 passed**
  - `test_every_api_route_declares_permission_or_is_reviewed`：全量路由遍历，0 条未登记
  - `test_allowlist_entries_have_review_reason`：39 条结论齐全
  - `test_perm_marker_matches_runtime_permissions`：标记与权限字符串一致
- 回归：`tests/test_access_control.py`、`tests/test_data_permission.py`、`tests/test_permission_security.py`、`tests/test_rbac_field_permission.py` 合计 **35 passed**；本 PR 不改运行时鉴权逻辑，只加标记与测试。
- 前端无改动。
