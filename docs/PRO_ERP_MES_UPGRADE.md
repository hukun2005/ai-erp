# PRO ERP MES 制造执行升级验收报告（PR-20）

对应任务书：第九部分 §9.4–§9.6（工艺路线、车间执行、设备管理），并复用既有 BOM 版本、MRP、AI 排程与审批能力。

## 1. 交付内容

### 9.4 工艺路线与工序

- 工艺路线继续使用既有 `production_route_versions`（版本号、状态、生效日期、工序 JSON），
  不新建第二套工艺定义；
- 工序字段覆盖：工序顺序 `seq`、工序名称、设备要求 `equipment_id`、产线、标准工时 `std_hours`、
  标准产能、换线时间、参数、依赖与损耗率（既有字段，PR-14 前已存在）；
- 新增 `POST /api/mes/orders/{production_id}/steps` 按工艺版本派工：
  - 默认取该产品最新工艺版本，也可显式指定 `route_version_id`；
  - 一个工单 × 一道工序生成一条 `production_step_reports`，重复调用幂等返回已有记录；
  - 产品没有工艺路线时返回 400，不会静默生成空工序。

### 9.5 车间执行

新增模型 `production_step_reports` 与接口：

| 接口 | 说明 |
|---|---|
| `GET /api/mes/orders/{id}/steps` | 工单工序执行列表 |
| `POST /api/mes/orders/{id}/steps` | 按工艺路线派工 |
| `POST /api/mes/steps/{id}/start` | 开工/复工（可指定设备与操作工） |
| `POST /api/mes/steps/{id}/pause` | 暂停（必须填原因） |
| `POST /api/mes/steps/{id}/report` | 工序报工（报工/合格/不合格/实际工时） |
| `POST /api/mes/steps/{id}/inspect` | 工序质检（pass/fail/waived） |
| `POST /api/mes/steps/{id}/dispose` | 不合格返工/报废处置 |
| `POST /api/mes/steps/{id}/transfer` | 工序转序 |
| `GET /api/mes/wip` | 在制品汇总（按产品） |

状态机与业务规则：
- `pending → started ⇄ paused → reported → inspected → transferred`；
- 不能越序开工：上道工序未转序时，下道工序开工返回 400；
- 报工数量必须闭合：`合格 + 不合格 = 报工`，且不得超过工序计划数量；每道工序只允许报工一次；
- 质检判合格时不允许存在未处置不良；判不通过必须有不合格数量；
- 转序前不合格数量必须全部完成返工或报废处置（`返工 + 报废 ≥ 不合格`）；
- 首道工序开工时工单自动从「已下达」进入「生产中」；
- 所有动作写审计日志（工序、数量、结论）。

### 9.6 设备管理

设备档案、运行记录、故障、维修计划、维护任务与产线利用率沿用既有实现（`/api/production-center/equipments*`、
`/api/production-center/lines/{id}/utilization`），本次补齐 OEE：

`GET /api/mes/oee?start_date=&end_date=&equipment_id=`

- 可用率 = 设备运行时长 / 统计窗口时长（窗口默认最近 7 天）；
- 性能 = 实际产出 /（小时产能 × 运行时长）；
- 质量 = 工序合格数量 / 工序报工数量；
- OEE = 可用率 × 性能 × 质量；
- 同时返回计划产能、实际产出、运行时长与 `data_source`（`runs+steps` 或 `no_data`），
  没有采集数据时如实返回 0，不伪造实时数据。

### 9.7 AI 生产计划

复用既有能力，未新建第二套排程：
- `/api/production-center/schedule/run`、`/reschedule`、`/schedule/board` 生成与展示排程；
- `/api/production-center/schedule/urgent/apply` 对重大变更走审批（`production_change_requests` + 审批规则）；
- AI 只给建议，生产日期、物料、设备与成本仍由业务服务落库。

## 2. 验收证据

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q tests/test_pr20_mes.py
# 3 passed
```

`tests/test_pr20_mes.py` 覆盖：
1. 派工 → 开工 → 暂停/复工 → 报工 → 质检 → 返工/报废 → 转序全链路，工单状态联动；
2. 越序开工、数量不闭合、超计划、重复报工、未质检转序、不良未处置转序全部被拒绝；
3. WIP 在转序前后正确归零；
4. OEE 使用设备运行记录与工序报工计算，字段与取值区间正确；
5. 无工艺路线时派工返回 400；销售角色调用派工返回 403。

## 3. 未完成与边界（如实登记）

| # | 事项 | 现状 | 计划 |
|---|---|---|---|
| 1 | 工序级质检单落库 | 工序质检记录结论在工序行，未生成独立 `quality_inspections` / NCR | 需要质量追溯时把工序质检接入 QMS |
| 2 | 工序级领料/退料 | 领料仍按工单 BOM 展开（既有 materials 台账），不按工序拆分 | 工序用料按需再做 |
| 3 | 设备接口自动采集 | 运行记录支持 manual/interface 两种来源，未接真实 PLC/OPC-UA | 有设备接口时补采集服务 |
| 4 | 工序级分批次报工 | 每道工序当前只允许一次报工（可先在工单级分次报工） | 多班次场景可扩展为累计报工 |
| 5 | MES 前端作业看板 | 本次只交付后端接口 | 需要时补车间看板页 |
