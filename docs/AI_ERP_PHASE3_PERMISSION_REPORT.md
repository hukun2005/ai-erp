# AI-ERP 4.0 阶段三：精细化权限报告（RBAC / 字段级）

- 代码：`backend/app/services/field_guard.py`、`backend/app/permissions.py`、`backend/app/routers/products.py`、`backend/app/routers/field_registry.py`
- 分支/PR：[#39](https://github.com/hukun2005/ai-erp/pull/39) `feat/p3-security`

## 一、模型与既有能力

- 用户 → 角色 → 权限（字符串集合），服务端 `require_perm` 校验。
- 字段六维权限 `BusinessFieldPermission`：查看/修改/打印/导出/筛选/排序，支持角色级与用户级，配置 API 已存在（`/api/field-registry/permissions`）。
- 数据范围：订单按 owner 过滤；仓库/部门/客户范围的统一配置尚未实现。

## 二、本轮新增：字段级权限服务端执行

### 1. 双层判定

```
是否可见 = 系统基线(角色, 字段) AND 业务配置(角色/用户, 字段).can_view
```

- 系统基线：成本/平均成本/采购价 = 管理员、财务、采购；销售价/毛利率/信用额度 = 管理员、财务、销售；银行账户 = 管理员、财务；联系方式 = 管理员、销售、采购；薪酬 = 管理员、财务。
- 业务配置只能在基线上收紧，**不能把成本价配置给任意角色**，避免「改配置即越权」。
- 用户级配置优先于角色级。

### 2. 脱敏执行点

| 接口 | 脱敏字段 |
|---|---|
| `GET /api/products`（列表） | cost_price、avg_cost、sale_price |
| `GET /api/products/scan`（扫码） | 同上 |
| `POST /api/products`、`/quick`、`PUT /api/products/{id}` 返回 | 同上 |
| `can_export_field` | 导出前判定，与查看权限分离 |

数值型字段脱敏为 `0`，文本型为 `***`，前端无需感知真实值。

### 3. 角色模板

新增「质检员」「质量主管」两个角色模板，权限包含 `quality:view/manage/approve`、`consistency:view/manage`；原有管理员、总经理、财务主管/人员、销售主管/人员、采购主管/人员、仓管、生产等角色保留。

## 三、真实测试结果（本地）

`backend/tests/test_rbac_field_permission.py`：**2 passed**

1. 管理员可见成本价与销售价；销售角色成本价为 0、销售价可见；通过配置 API 将销售角色的 `product.sale_price` 设为不可查看后，销售接口返回 0，管理员不受影响；扫码接口同样脱敏。
2. 系统中存在第二名可审批人时，制单人审批自己的采购单返回 403。

## 四、未完成 / 限制

1. 报价、销售订单明细、采购订单明细中的价格字段尚未统一接入 `field_guard`，目前只覆盖商品主数据。
2. 客户联系方式、供应商银行账户的 API 输出与导出未全部接入脱敏。
3. 数据范围权限未扩展为可配置（仓库/客户/供应商/部门及下级）；新模块按全企业范围设计。
4. 导出接口的字段权限校验函数已提供，但各导出路由尚未逐一接入。
5. 权限变更、字段权限配置变更已有审计（既有 `record`），但未做权限冲突检测与临时授权到期自动回收。
