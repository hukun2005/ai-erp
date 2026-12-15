# PR-04 仓储闭环专项报告（G-12）

本报告对应缺口 **G-12 仓储闭环**，交付三件事：按分类/库位生成盘点任务、调拨接入审批、批次冻结/解冻入口复用与证据。
所有改动均从 `origin/main` 新建分支 `feat/pro-erp-warehouse-closure` 提交，不直接改主干、不自动合并。

## 一、口径与边界

| 能力 | 口径 | 是否改库存 |
| --- | --- | --- |
| 按范围生成盘点任务 | 只圈定「指定仓库 + 指定商品分类 + 指定库位」内当前有库存（`quantity > 0`）的库存行，生成 **草稿** 盘点单，账面数量取生成时点 | 否 |
| 盘点完成/差异审批 | 沿用原有流程：录入实盘 → 提交 →（有差异且开启审批时）待审批 → 通过后才写库存调整流水 | 通过后才改 |
| 调拨发出 | 未配置调拨审批规则时保持旧行为：草稿可直接发出 | 是（源仓扣减，进入在途） |
| 调拨审批 | 配置了 `doc_type=transfer` 的启用规则后，禁止直接发出，必须「提交审批」→ 逐级审批通过 → 系统自动发出 | 审批全部通过后才改 |
| 批次冻结/解冻 | 复用既有 `/api/inventory/frozen` 与 `inventory_center.set_frozen`，只改 `frozen_qty`，可用量 = 实际 − 预留 − 冻结 | 否（不写库存流水） |

关键约束：

- 调拨审批通过前不预扣库存；审批完成时先回到 `draft` 再调用 `transfer.send`，由唯一库存入口扣减。
- 盘点任务生成不预先调整库存，差异仍必须走「实盘 → 提交 → 审批」原链路。
- 冻结不伪造出入库流水，解冻（`quantity=0`）必须填写原因。
- 老库升级只补列，不重建表：`transfer_orders` 新增 `approval_required` / `approval_approved`，默认 0，`ensure_schema` 幂等补列。
- 调拨路由另做一层幂等兜底补列（`ensure_transfer_approval_columns`）：即使进程没走到启动迁移（或老库刚替换代码），调拨列表/提交审批也不会因缺列返回 500。

## 二、复用点（未另造系统）

| 需求 | 复用入口 | 说明 |
| --- | --- | --- |
| 库存扣减/入库 | `app/services/stock.py::apply_stock_change` | 调拨发出/到达/退回全部复用，不新增库存表 |
| 盘点单 | `app/routers/stocktakes.py` | 抽出 `_build_stocktake` 复用建单逻辑，原「整仓盘点」接口行为不变 |
| 调拨状态机 | `app/services/transfer.py` | 仅新增 `pending` 状态与取消待审批单，不复制状态机 |
| 通用审批 | `app/services/approval_flow.py` | `required_levels` / `context_for` / `perform_approval` / `ensure_level_permission`，支持会签、或签、委托 |
| 审批轨迹与快照 | `app/services/approvals.py`、`approval_snapshot.py` | 调拨单据纳入 `DOC_MODELS`，审批快照/轨迹可查 |
| 待办中心 | `approvals.pending_orders` | 调拨待审批单进入统一待办列表 |
| 权限 | `app/permissions.py`、`deps.require_any_perm` | 新增 `transfer:approve`；仓管持 `transfer:manage`，财务持 `transfer:view/approve` |
| 冻结 | `app/services/inventory_center.py::set_frozen` | 前端既有库存明细「冻结」入口与批量冻结均调用同一接口 |
| 自动预警 | `app/services/alerts.py` | 调拨审批通过自动发出后，复用源仓库存预警 |

## 三、接口与前端入口

### 3.1 盘点任务生成

`POST /api/stocktakes/generate`（权限 `stocktake:manage`）

```json
{
  "warehouse_id": 1,
  "categories": ["电动工具"],
  "location_ids": [1, 2],
  "remark": "A 区循环盘点"
}
```

- `categories` 为空表示不限分类；`location_ids` 为空表示该仓全部库位。
- 库位不存在或不属于所选仓库时返回 400；筛选范围无库存时返回 400「筛选范围内没有可盘点的库存」。
- 返回草稿盘点单（含明细与 `book_qty`），前端生成后直接打开录入抽屉。

前端入口：库存盘点页「按范围生成」按钮，支持分类多选、库位多选与备注。

### 3.2 调拨审批

`POST /api/transfers/{id}/status`

| action | 允许状态 | 权限 | 结果 |
| --- | --- | --- | --- |
| `submit` | draft | `transfer:manage` | 置为 `pending`，按规则计算 `approval_required` |
| `approve` | pending | 审批规则权限（默认 `transfer:approve`） | 未走完时保持 pending；走完自动发出，状态变 `in_transit` |
| `reject` | pending | 同上 | 回到 `draft`，`approval_approved` 清零，不动库存 |
| `send` | draft | `transfer:manage` | 配置了调拨审批规则时返回 400，禁止绕过 |
| `complete` | in_transit | `transfer:manage` | 目标仓入库，`completed` |
| `cancel` | draft / pending / in_transit | `transfer:manage` | 待审批直接作废；在途退回源仓 |

列表接口额外返回 `transfer_approval_enabled`，前端据此决定草稿单显示「提交审批」还是「直接发出」。

审批规则配置：审批设置页选择单据类型「库存调拨单」，权限默认 `transfer:approve`；未配置规则时调拨行为与升级前完全一致。

### 3.3 批次冻结/解冻

复用既有接口，不新增写入口：

- `POST /api/inventory/frozen`：`{balance_id, quantity, reason}`，`quantity=0` 表示解冻；权限 `inventory:adjust`。
- 库存明细抽屉按批次行提供「冻结」入口；专业库存页支持勾选库存行批量冻结。
- 冻结失败边界：数量为负、超过实际库存、数量未变化、原因为空均返回 400。

## 四、测试证据

新增测试：`backend/tests/test_pr04_warehouse_closure.py`

```
.\.venv\Scripts\python.exe -m pytest -q tests/test_pr04_warehouse_closure.py
6 passed
```

覆盖用例：

1. `test_transfer_approval_gates_send`：配置规则后直接发出被 400 拦截；仓管提交后为 `pending`；仓管审批 403（无 `transfer:approve`）；财务审批通过自动发出，源仓 5→3；到达确认后目标仓 +2。
2. `test_transfer_without_rules_can_send_directly`：未配置规则时草稿可直接发出，旧账套行为不变。
3. `test_transfer_reject_and_cancel_pending`：驳回回到草稿且库存不变；待审批单可直接取消。
4. `test_generate_stocktake_by_category_and_location`：按分类+库位生成 1 行草稿（账面 5），库存不变；无匹配分类返回 400；跨仓库库位返回 400。
5. `test_batch_freeze_requires_inventory_adjust`：销售角色冻结 403；仓管冻结 2 件后可用量 3、冻结不写流水；解冻后恢复可用 5。
6. `test_transfer_schema_guard_adds_missing_columns`：老库缺 `approval_required/approved` 时兜底补列生效且可重复执行。

相关回归（审批、盘点、库存、迁移、功能对齐）：

```
.\.venv\Scripts\python.exe -m pytest -q tests/test_v108_approval_exec.py tests/test_inventory_center.py ^
  tests/test_schema_migration.py tests/test_feature_parity.py tests/test_inventory_batches.py ^
  tests/test_v108_sla_adjust.py tests/test_approval_snapshot.py
27 passed
```

前端构建：`cd frontend && npm run build` 通过。

## 五、已知限制

- 盘点任务生成按「生成时点库存」冻结账面，之后发生的出入库不会回填到该草稿单；如需绝对时点一致，应先生成任务再冻结仓库作业（当前未实现仓库级作业锁）。
- 冻结只支持整行数量（0=全解冻或指定数量），不支持按预留拆分；冻结数量参与盘亏可动用量判断（冻结部分不参与盘亏调整）。
- 调拨审批规则沿用通用金额区间（调拨单金额按 0 处理），条件分支可使用仓库/分类/制单人；如需按调拨数量分级，需要后续扩展条件字段。
- 调拨审批通过后自动发出，若此时源仓可用库存不足，审批动作整体回滚并提示库存不足，需要重新补货后再审批。
- 待审批调拨单暂不支持修改明细，只能驳回后修改（与出库单一致）。
- 老账套的角色模板已落库，新增的 `transfer:approve` 不会自动追加到已有财务角色；升级后需在「角色权限」里勾选给审批人（`admin` 默认拥有全部权限），否则调拨会停在待审批。
