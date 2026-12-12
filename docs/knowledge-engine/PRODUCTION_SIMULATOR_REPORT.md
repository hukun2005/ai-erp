# PRODUCTION_SIMULATOR_REPORT

## 1. 定位

正式执行排产前，先对人员、班次、产线、顺序、供应、设备与插单方案做**只读推演**，对比日期、成本、风险与影响面。模拟绝不修改工单、库存、物料分配、采购单或财务数据。

## 2. 支持的方案（`scenario_type`）

| 类型 | 参数 | 说明 |
| --- | --- | --- |
| `staffing_add` | `people_count`、`line_id` | 增加人员，需该人数下有真实产出样本 |
| `staffing_reduce` | `people_count`、`line_id` | 减少人员，同上 |
| `shift_add` | `extra_shifts` | 增加班次：只增加每日可用工时，不改单位小时产能 |
| `hours_extend` | `extra_hours` | 延长每日生产时间 |
| `line_change` | `line_id` | 更换生产线 |
| `order_reorder` | `order_id` | 顺序调整（假设排到队首） |
| `supplier_delay` | `delay_days` | 原料整体延后，开工与完工顺延 |
| `equipment_downtime` | `line_id`、`downtime_days` | 整线停机 |
| `urgent_order` | `quantity`（或产品+数量） | 加急插单，返回受影响工单 |
| `due_change` | `due_date` | 交期变更后重算延期概率 |
| `early_build` | `quantity` | 提前备货 |

## 3. 输出

- `baseline`：当前产能与计划下的开工、完工、工时、成本、延期概率。
- `result`：模拟方案同口径结果；不可行时给出明确原因（如「缺少 6 人配置下的真实产出样本」）。
- `comparison`：预计开工、预计完工、工时、成本、延期概率的基线与方案对比及差异。
- `impact_orders`：插单 / 顺序调整时同产线后续工单列表（顺延提示）。
- `notes`：假设与限制说明。
- `read_only: true`。

## 4. 只读保证

- 推演全部在内存完成：`_job()` 只读产线、适配、模型、人员配置与维护窗口。
- 唯一写入是 `production_simulation_scenarios`（方案记录）。
- 测试 `test_simulator_is_read_only` 在 9 类方案执行后校验：工单状态 / 计划时间 / 产线 / 累计投产、原料库存数量全部不变，且未创建采购单。

## 5. 成本口径

- 人工：人员配置 `labor_hour_cost × people_count × 工时`（未配置则返回 null 并列入 `missing`）。
- 设备：产线设备 `hour_cost` 合计 × 工时。
- 材料：BOM 需求 × 均价，缺价时 `material_cost=null`。
- 加班倍率纳入人员配置，但模拟器不自动把延长工时换算为加班费（需企业配置加班规则后人工确认）。

## 6. API

- `POST /api/production-center/simulator/scenarios`（production:schedule，写审计）
- `GET /api/production-center/simulator/scenarios?limit=50`（production:view）

## 7. 验收证据

- `test_simulator_is_read_only`：9 类方案均可运行、有对比数据、正式数据零变化。
- `test_staffing_model_requires_real_samples`：无人员样本时模拟器拒绝推算；学习后同一方案产出可行日期与人工成本。
