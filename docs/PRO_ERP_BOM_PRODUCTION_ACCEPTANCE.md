# PR-05 BOM / 生产闭环验收报告（G-07、G-13）

本报告对应缺口 **G-07 简单工单 `/issue` 无幂等键** 与 **G-13 替代料规则覆盖度待验证**，
并按路线图要求补上 `mrp` 与 `bom_requirement` 的口径对拍。
改动全部从 `origin/main` 新建分支 `feat/pro-erp-bom-production-closure` 提交，不直推 main、不 force push。

## 一、范围与结论

| 项 | 结论 | 关键证据 |
| --- | --- | --- |
| G-07 简单工单领料幂等 | 已关闭 | `/api/production-orders/{id}/issue` 支持请求体 `idempotency_key` 或 `Idempotency-Key` 头；同一键重复提交返回同一结果且不重复扣料；同键不同明细返回 409 |
| G-13 替代料 | 已关闭 | 新增 `bom_item_substitutes` 表；BOM 主从保存/版本复制/详情全链路支持；需求测算与 MRP 计划按优先级用替代料可用量覆盖缺口 |
| MRP / BOM 需求口径 | 已统一 | 两个入口共用 `mrp.explode`（含损耗率、单位换算、多级展开），对拍用例逐项比对理论需求 |
| 前端可用性 | 已落地 | BOM 编辑支持替代料多选；BOM 详情/需求测算展示替代料与覆盖量；领料提交自动携带幂等键 |
| 旧库兼容 | 已满足 | 只新增表（`create_all` 建表）与可选请求字段，不改既有列、不重建表；不传幂等键时行为与升级前完全一致 |

## 二、G-07 简单工单领料幂等

### 2.1 接口契约

`POST /api/production-orders/{order_id}/issue`

```json
{
  "warehouse_id": 1,
  "items": [{"product_id": 2, "quantity": 2}],
  "idempotency_key": "issue-20261215-0001"
}
```

- 幂等键也可通过请求头 `Idempotency-Key` 传入，请求体优先级更高。
- 键长上限 120 字符，超长截断；未传键时保持旧行为（每次调用都扣料）。
- 请求指纹 = 仓库 + 明细（商品/数量，排序后）+ 备注 + 是否整单领料，SHA-256 摘要落库。

### 2.2 行为矩阵

| 场景 | 结果 |
| --- | --- |
| 首次提交（键未使用） | 正常扣料，返回 `idempotent_replay=false` 与本次幂等键 |
| 同键 + 同明细重复提交 | 不扣料，返回当前工单状态与 `idempotent_replay=true` |
| 同键 + 不同明细 | 409「该幂等键已用于另一笔领料明细，请更换幂等键后重试」 |
| 并发同键（两个请求同时到达） | 唯一约束 `uq_production_issue_key (production_id, idempotency_key)` 拦住后到请求，整体回滚并返回先成功结果 |
| 未传键 | 旧行为不变，不写幂等表 |

数据落点：新表 `production_issue_requests`（工单、幂等键、请求指纹、仓库、明细 JSON、操作人、时间）。
幂等校验在状态校验之前执行，因此工单后续进入「已完工」也能安全重放拿到原结果，不会误报 400。

前端：`Production.vue` 打开领料抽屉即生成 `issue-<uuid>`，提交时携带；
服务端明确拒绝（400/409）后重新生成键，允许用户调整数量再次提交；网络异常保留原键，重试不会重复扣料。

## 三、G-13 替代料

### 3.1 数据模型

`bom_item_substitutes`：

| 字段 | 含义 |
| --- | --- |
| `bom_item_id` | 所属 BOM 子件行（唯一约束与替代料组合去重） |
| `product_id` | 替代物料 |
| `usage_ratio` | 用量系数：1 个主料需要多少个替代料顶替（默认 1:1） |
| `priority` | 优先级，数字越小越先用 |
| `is_active` | 停用后不再参与测算，历史单据不受影响 |
| `remark` | 备注 |

`BomItemIn.substitutes`（最多 20 行）随 BOM 新建/编辑提交，校验规则：

- 替代料不能与主料相同，也不能是 BOM 成品本身；
- 同一子件的替代料不能重复；
- 替代料必须存在、启用，且物料类型为原料/成品（可领料类型）。

### 3.2 覆盖算法（只测算，不改库存）

`mrp.substitute_coverage`：按 `priority` 依次占用替代料可用量（实际 − 预留 − 冻结），
同一替代料在一次测算内不重复占用；每条需求行输出：

- `substitute_covered_qty`：替代料可顶替的主料数量；
- `substitute_remaining_shortage_qty`：替代后仍缺的数量；
- `substitute_coverage`：逐个替代料的可用量、使用量、覆盖量、用量系数。

应用位置：

| 入口 | 输出变化 |
| --- | --- |
| `GET /api/boms/{id}/requirements` | 明细增加替代料与覆盖量；`suggested_purchase_qty` = 剩余缺口 − 待入 − 在途；缺料清单按剩余缺口判定 |
| `GET /api/production-center/mrp/plan` | 净需求先由替代料覆盖，`suggested_purchase_qty` 取剩余缺口；汇总新增 `substitute_covered_count` |
| `GET /api/boms/{id}/stock` | 子件行附带替代料及其实时库存（实际/可用/预留/冻结） |
| `GET /api/pro-data/bom-master` 与详情 | 替代料来自真实表，`unsupported_fields` 不再包含 `substitute_material` |

边界说明（写入限制，不在报告中抹去）：

- 替代料只影响**需求测算与采购建议**，不会自动改变已下达工单的用料行；
  实际领用替代料仍需按 BOM 修改或走生产协同中心的超领/替代审批流程。
- 替代料覆盖按当前可用量一次性测算，不承诺锁定库存；正式领料时库存可能已被其他单据占用。

## 四、MRP 与 BOM 需求口径对拍

两个入口均调用 `services/production_center/mrp.py::explode`，统一口径：

1. 单位换算：BOM 行单位按 `units.factor_to_base` 换算到子件基本单位；
2. 标准产出：除以 `base_qty`；
3. 损耗：乘 `(1 + loss_rate)`；
4. 多级展开到叶级原料，成环/超层给警告而不是死循环；
5. 库存口径统一来自 `inventory_center`（实际/预留/冻结/可用/待入/在途）。

对拍用例 `test_mrp_and_bom_requirement_use_same_explosion`：
BOM 用量 3、损耗 10%、计划 5 → 两个入口都返回 16.5，缺口都按同一可用库存扣减。

## 五、测试证据

新增：`backend/tests/test_pr05_bom_production.py`

```
.\.venv\Scripts\python.exe -m pytest -q tests/test_pr05_bom_production.py
8 passed
```

| 用例 | 覆盖点 |
| --- | --- |
| `test_issue_idempotency_key_deducts_once` | 首次扣料 10→8；同键重放不再扣料且 `issued_qty` 不回退；同键不同明细 409 且库存不变 |
| `test_issue_idempotency_key_via_header` | `Idempotency-Key` 请求头同样生效并回放 |
| `test_issue_without_key_keeps_old_behavior` | 不传键仍逐次扣料（旧账套行为不被静默改变） |
| `test_bom_substitute_covers_shortage` | 主料缺 4、替代料库存 5 → 覆盖 4、剩余缺口 0、建议采购 0 |
| `test_inactive_substitute_is_ignored` | 停用替代料不参与覆盖 |
| `test_substitute_validation_rejects_self_and_duplicate` | 替代料=主料 / 重复 / =BOM 成品 均 400 |
| `test_mrp_and_bom_requirement_use_same_explosion` | 两入口理论需求逐项一致（含损耗） |
| `test_mrp_plan_reports_substitute_coverage` | MRP 计划净需求 8 → 替代料覆盖 5、建议采购 3、汇总计数正确 |

回归（BOM/MRP/生产/功能对齐）：

```
.\.venv\Scripts\python.exe -m pytest -q tests/test_bom_management.py tests/test_bom_stock.py ^
  tests/test_mrp_available.py tests/test_production_center.py tests/test_feature_parity.py
54 passed
```

```
.\.venv\Scripts\python.exe -m pytest -q tests/test_pro_data.py tests/test_schema_migration.py ^
  tests/test_dynamic_field_center.py tests/test_rbac_field_permission.py
22 passed
```

前端构建：`cd frontend && npm run build` 通过。

## 六、改动清单

| 文件 | 改动 |
| --- | --- |
| `backend/app/models.py` | 新增 `BomItemSubstitute`、`ProductionIssueRequest`；`BomItem.substitutes` 关系 |
| `backend/app/schemas.py` | `BomSubstituteIn`、`BomItemIn.substitutes`、`MaterialIssue.idempotency_key` |
| `backend/app/routers/bom.py` | 替代料校验、保存、版本复制、序列化、详情预加载 |
| `backend/app/routers/production.py` | `/issue` 幂等键、请求指纹、冲突 409、并发兜底 |
| `backend/app/services/production_center/mrp.py` | 替代料随展开返回；`substitute_coverage`；MRP 计划应用覆盖 |
| `backend/app/services/bom_stock.py` | 需求测算应用替代料覆盖；BOM 库存附带替代料库存 |
| `backend/app/services/pro_data.py` | 替代料纳入真实字段，移除 `substitute_material` 不支持标注 |
| `backend/app/services/field_registry/catalog.py` | 注册 `item.substitutes` 字段权限 |
| `frontend/src/views/Bom.vue` | 编辑替代料多选、详情/需求展示覆盖量 |
| `frontend/src/views/Production.vue` | 领料携带幂等键并在明确拒绝后重生成 |
| `backend/tests/test_pr05_bom_production.py` | 新增 8 个用例 |
| `backend/tests/test_pro_data.py` | 同步「替代料已支持」的断言 |

## 七、遗留与后续

- 生产协同中心（`production_center`）已有独立的领料/超领/替代审批链路，本 PR 未改动其幂等实现；
  PR-12 可靠性专项会对全部过账路径做统一对拍。
- 替代料暂未接入 `ProductionBomVersion`（版本中心快照结构里保留了 `substitutes` 字段，当前为空数组）；
  若后续需要版本中心独立维护替代料，应在版本表结构中落库而不是复用主 BOM 行。
- 工单级齐套检查（`mrp.requirements`）仍按 BOM 原始用料计算，不自动按替代料抵扣；
  这是有意为之：已下达工单的用料依据在 BOM 快照里，不能被后续替代料改动悄悄改变。
