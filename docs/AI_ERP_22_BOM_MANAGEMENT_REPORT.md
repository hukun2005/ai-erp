# AI-ERP 2.2 BOM 主从管理与版本控制报告

## 1. 本次解决的问题

原系统只有 `boms`（6 个业务字段）+ `bom_items`（3 个业务字段），存在以下真实缺口：

- 没有 BOM 类型、BOM 组、适用客户、关联订单、生效/失效日期、成品率、层级、成本与审核字段；
- 子件没有序号、损耗率、用量比例、客供标记、客户料号、单价/金额/税率/加工金额、所属工序；
- `version` 只是自由文本，改已审核 BOM 没有版本历史，也没有修改原因；
- 保存 BOM 时不做循环引用检测；
- 没有成本计算口径与价格来源，也没有变更影响分析；
- 生产订单只有 `bom_version` 字符串，没有下达瞬间的 BOM 明细快照。

## 2. 实现内容

### 2.1 主表字段（`boms`）

`bom_type`、`bom_group`、`customer_id`、`order_no`、`effective_date`、`expiry_date`、
`yield_rate`、`level_count`、`material_cost`、`labor_cost`、`energy_cost`、
`manufacturing_cost`、`total_cost`、`cost_source`、`cost_calculated_at`、
`audit_status`、`auditor`、`audited_at`、`previous_bom_id`、`change_reason`。

### 2.2 子件字段（`bom_items`）

`seq`、`unit`、`loss_rate`、`usage_ratio`、`is_customer_supplied`、
`customer_product_code/name/spec`、`process_name`、`unit_price`、`amount`、
`tax_rate`、`tax_price`、`tax_amount`、`work_amount`。

### 2.3 审核与版本

- 状态机：`draft → pending → approved`，`pending → rejected`，`approved → obsolete`，`approved/obsolete → reopen(draft)`。
- 新建 BOM 一律为草稿且不生效，必须审核通过才成为 `status=active` 的生产可用 BOM。
- 修改已审核 BOM：服务端**自动追加新版本行**（`previous_bom_id` 指回旧行、版本号递增、`audit_status=draft`），旧行原样保留。
- 同产品新版本审核通过时，旧版本自动置为 `obsolete/inactive`，不删除。
- 反审核/停用前检查未完成生产订单（`released/in_progress`），有引用时拒绝。

### 2.4 校验

- 成品不能是自己的子件；同一物料不能重复；物料必须存在且启用。
- 保存与审核都做循环引用检测（沿启用 BOM 向下找，回到成品即报错），并限制最大层级。
- 生效日期不能晚于失效日期。
- 子件允许原料与半成品（有下级 BOM 的成品类型），以支持多级 BOM；生产领料同步放开该限制。

### 2.5 成本

- 价格来源显式标注：`cost_price` / `moving_average` / `purchase` / `manual`，写入 `cost_source` 与 `cost_calculated_at`。
- 半成品继续向下展开，只把叶级物料计入材料成本；无法取价时该项标记 `missing`，接口返回 `cost_complete=false` 与缺价物料清单，**不按 0 元伪造成本**。
- 人工/能源/制造费由人工填写，材料费由计算得出。

### 2.6 影响分析与树形展开

- `GET /api/boms/{id}/impact`：上层 BOM 引用、关联生产订单（在用/已领料/未领料）、子件库存与未完成采购量。
- `GET /api/boms/{id}/tree?quantity=`：按启用 BOM 多级展开，返回层级、数量与循环/超层警告。
- `GET /api/boms/{id}/versions`：版本链 + 同产品全部版本。

### 2.7 生产快照

- `ProductionOrder.bom_snapshot`（TEXT/JSON）：生产订单下达时固化 BOM 编号、版本、明细与锁定时间；
  `GET /api/production-orders/{id}` 返回解析后的快照。
- 已开工工单的版本变更仍走既有 `services/production_center/bom_versions.py` 的变更申请与审批。

## 3. API 变化

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/boms` | 新增 `audit_status`、`bom_group` 筛选，返回新字段 |
| GET | `/api/boms/{id}` | 返回全部新字段与子件明细 |
| GET | `/api/boms/{id}/tree` | 多级展开 |
| GET | `/api/boms/{id}/versions` | 版本链与历史 |
| GET | `/api/boms/{id}/impact` | 变更影响分析 |
| POST | `/api/boms/{id}/audit` | `submit/approve/reject/obsolete/reopen` |
| POST | `/api/boms/{id}/copy` | 复制为新草稿 |
| POST | `/api/boms/{id}/new-version` | 按当前内容生成新版本草稿 |
| POST | `/api/boms/{id}/cost` | 按指定价格来源计算成本 |

## 4. 数据库迁移

- 全部为增量 `ALTER TABLE ADD COLUMN`，在 `database.py::ensure_schema` 的 `_ensure_bom_columns` 中执行；
- 老库首次升级时，已有 BOM 统一回填为 `audit_status='approved'`、`auditor=创建人`、`audited_at/effective_date=created_at`，避免老数据被审核流阻断；
- 不删除、不改写任何历史 BOM 行与生产订单用料；
- 回滚方式：停止使用新列即可，旧代码忽略新列；升级前有 `backup_before_upgrade` 自动备份。

## 5. 测试

`backend/tests/test_bom_management.py`（6 个用例，全部通过）：

1. 主从字段写入/回读 + 审核状态流转 + 旧版本自动停用；
2. 修改已审核 BOM 自动生成新版本且旧版本不变；
3. 循环引用在保存时拒绝；
4. 成本计算（含缺价标记）；
5. 影响分析 + 生产订单 BOM 快照 + 已审核 BOM 删除保护；
6. 多级 BOM 树形展开。

回归：`test_dynamic_view`、`test_dynamic_field_center`、`test_production_center`、
`test_e2e_business_flow`、`test_schema_migration`、`test_print` 共 65 个用例通过；
前端 `npm run build` 通过。

## 6. 未完成 / 限制

- BOM 导入/导出与打印版式尚未接入打印中心（打印字段已在字段注册中心可用，版式待 PR-I）。
- 单位一致性只做展示，不做强制换算（系统目前没有单位组/换算率模型）。
- 子件「所属工序」为文本记录，未与工艺路线版本做强关联。
- 成本不含折旧类制造费用自动分摊，仍需人工填写。
- 版本对比（左右 diff）仅返回历史列表，逐行差异对比待后续补充。
