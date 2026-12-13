# AI-ERP 4.0 阶段三：现有仓库审计（质量 / 权限 / 审批）

- 审计基线：`origin/main` = `efe3a92`，并核对阶段二分支 #36/#37 的单据关联与审计能力
- 审计方式：直接阅读代码，不依据旧任务书
- 审计日期：2026-12-13

---

## 一、已实现且可复用

### 1. 权限

| 能力 | 证据 | 说明 |
|---|---|---|
| 角色 → 权限字典 | `permissions.py::ROLE_DEFINITIONS` / `ALL_PERMISSIONS` | 15+ 角色，权限为字符串集合 |
| 服务端鉴权 | `deps.py::require_perm`、各路由 `Depends(require_perm(...))` | 关键 API 已服务端校验 |
| 数据归属过滤 | 销售/采购订单的 owner 过滤（`ensure_owner`/`scope_owner`） | 部门/本人范围部分实现 |
| 字段六维权限 | `models.py::BusinessFieldPermission`（查看/修改/打印/导出/筛选/排序） | 已有配置 API `/api/field-registry/permissions` |
| 字段目录 | `services/field_registry/catalog.py`（`sensitive=True` 标记成本类字段） | 新模块可登记字段 |
| 成本字段基线 | `permissions.py::can_view_cost`、`routers/products.py` | 仅商品列表/扫码 |

### 2. 审批

| 能力 | 证据 |
|---|---|
| 多级审批、会签（counter）、或签（or）、单人（single） | `models.py::ApprovalRule`、`services/approval_flow.py` |
| 金额区间、条件分支（客户等级、信用超限、毛利率、商品分类、仓库） | `approval_flow.context_for/matching_rules` |
| 审批人名单 / 按角色权限审批 | `split_approvers`、`_has_level_access` |
| 委托审批 | `ApprovalDelegation`、`resolve_principals` |
| 超时提醒 | `services/approval_sla.py` |
| 模板 | `services/approval_templates.py` |
| 审批留痕 | `ApprovalLog`（level、principal、action、comment） |

### 3. 质量

| 能力 | 证据 | 缺口 |
|---|---|---|
| 生产损坏记录含质量结论 | `models.py::ProductionDamageRecord`（quality_result、reworkable、scrapped_qty、status） | 仅生产损坏，不是检验 |
| 生产退料质量状态 | `models.py::ProductionReturnRecord.quality`（qualified/pending/rejected） | 仅退料 |
| 生产报废/返工 | `services/production_center/` 相关接口 | 无检验单驱动 |
| IQC/IPQC/FQC/OQC | 无 | 阶段三新增 |
| NCR / CAPA / 供应商质量档案 / 批次质量追溯 | 无 | 阶段三新增 |

## 二、部分实现

1. **权限**：有角色权限与字段权限配置，但字段权限此前只对商品列表/扫码的成本价生效；导出未校验字段权限；报价/订单明细中的价格未脱敏。
2. **数据范围**：订单按 owner 过滤，但仓库、客户/供应商范围、部门下属范围未形成统一配置。
3. **审批**：无「申请人不能审批自己单据」校验；无流程版本快照（发布新规则会影响进行中的审批路径）。
4. **通知**：审批 SLA 有提醒服务，但无统一通知中心与已读/偏好。
5. **质量**：仅有结果字段，没有检验任务、抽样、不合格隔离与处理数量台账。

## 三、尚未实现（本轮新增）

1. 统一质量检验单（IQC/IPQC/FQC/OQC）、检验项目、抽样与放行状态。
2. NCR 不合格品流程（隔离冻结、逐条处理、数量防重复）与 CAPA。
3. 供应商质量档案、批次质量追溯。
4. 字段级权限服务端统一执行（商品价格类、导出判定）。
5. 申请人自审拦截。
6. 质量审批权限 `quality:approve`、质检角色模板。

## 四、主要风险

| 风险 | 说明 |
|---|---|
| 未检验物料直接投产/出货 | 无检验单据与冻结联动 |
| 不合格数量被重复处理 | 无处理数量台账 |
| 仅前端隐藏敏感字段 | 此前导出/其他接口可绕过 |
| 自审 | 制单人可直接审批自己的单据 |
| 审批路径漂移 | 规则修改影响进行中的审批 |

## 五、实际落地文件与表

- 新增表：`quality_inspections`、`quality_inspection_items`、`non_conformance_reports`、`ncr_dispositions`、`capa_records`。
- 新增：`services/quality.py`、`services/field_guard.py`、`routers/quality.py`。
- 修改：`routers/inbounds.py`（入库自动生成 IQC）、`routers/products.py`（字段脱敏）、`services/approval_flow.py`（自审拦截）、`permissions.py`（质量权限与角色）。
- 历史数据影响：只新增表；历史入库不会补建 IQC；历史商品价格按新规则展示。

## 六、测试方案（已执行）

1. 质量：IQC 自动生成、不合格冻结、返工解冻、报废扣减、超量处理拦截、CAPA 关闭、供应商合格率、批次追溯（3 个用例）。
2. 权限：成本/销售价脱敏、配置收紧、扫码接口一致、自审拦截（2 个用例）。
3. 回归：审批执行 14 项、出入库 40 项、Python 3.8 兼容 2 项。
