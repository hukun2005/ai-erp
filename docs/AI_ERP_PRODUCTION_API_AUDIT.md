# AI-ERP 生产 API 盘点与统一迁移（PR-B1）

> 基线：`main` `1168d2a`
> 本轮范围：生产旧接口与生产协同中心的共享读取契约、兼容标识、旧接口下达服务适配、回归测试。
> 重要结论：**生产服务层尚未完全统一**。本 PR 不能标记为“生产订单统一完成”，只完成阶段 1 读取共享与下达适配。

## 1. 路由盘点

### 1.1 旧生产接口（兼容层）

`backend/app/routers/production.py`，前缀 `/api/production-orders`，共 10 个路由：

| 方法 | 路由 | 能力 | 本轮状态 |
|---|---|---|---|
| GET | `/` | 生产订单列表 | 已改为共享读取查询，保留旧排序 |
| GET | `/{order_id}` | 生产订单详情 | 已改为共享读取查询 |
| POST | `/` | 新建生产订单（允许无 BOM 草稿） | 保留旧业务规则，未迁移 |
| POST | `/{order_id}/status` | 下达 / 完工入库 / 取消 | 下达已改为调用共享服务；完工/取消保留旧规则 |
| POST | `/{order_id}/issue` | 生产领料 + 幂等键 | 保留旧规则，未迁移 |
| GET | `/{order_id}/issue-preview` | 领料需求与实时库存 | 保留，未迁移 |
| POST | `/{order_id}/processes/{process_id}/scan` | 工序扫码报工 | 保留，旧接口独有 |
| POST | `/{order_id}/expenses` | 登记生产费用 | 保留，旧接口独有 |
| DELETE | `/{order_id}/expenses/{expense_id}` | 删除生产费用 | 保留，旧接口独有 |
| DELETE | `/{order_id}` | 删除草稿 | 保留，旧接口独有 |

### 1.2 生产协同中心

`backend/app/routers/production_center.py`，前缀 `/api/production-center`，当前共 **151 个路由注册**。按能力分为：

- 元数据、参数、生产策略
- 产线、产能、维护、故障、利用率
- 生产工单：列表/详情/新建/下达/取消/冻结/准备度/台账/偏差/领料/报工/消耗/完工
- 销售订单分析与转生产
- 补货、预测、自动排程、重排、强制加急、计划版本
- MRP、缺料、采购建议、供应商绩效
- 物料预留、备料任务
- 超领、损坏、退料
- 异常中心、经营总览、今日排程、学习
- 打印、批次、追溯
- BOM/工艺路线版本、版本锁定与变更
- 设备、运行、故障、维护计划/任务/日历
- 班次、交接班
- 成本明细、成本结算、成本偏差、销售订单利润
- 自动化巡检、知识库、模拟器

完整路由以 `backend/app/routers/production_center.py` 与 `/openapi.json` 为准；本文件只保留重复/兼容分析所需的清单。

## 2. 重复能力对照

| 旧接口能力 | 新中心对应能力 | 当前关系 | 可否直接删除旧接口 |
|---|---|---|---|
| 列表 | `GET /orders` | 已共享 `list_orders_page`；旧接口保留 id 倒序，新中心按优先级排序 | 否 |
| 详情 | `GET /orders/{id}` | 已共享 `load_order`；旧接口保留旧字段，新中心返回执行账本 | 否 |
| 新建 | `POST /orders` | 旧接口允许无 BOM 草稿；新中心要求可用 BOM | 否 |
| 下达 | `POST /orders/{id}/release` | 旧接口改为调用 `release_work_order(..., legacy=True)`，旧工序/BOM 快照/来源关联语义迁入 `legacy_release.py`；新中心默认分支仍只固化用料/状态 | 否 |
| 取消 | `POST /orders/{id}/cancel` | 旧接口按领料量退回原仓；新服务走材料取消/退料服务 | 否 |
| 领料 | `POST /orders/{id}/issue` | 旧接口有独立幂等键/请求指纹；新中心走材料台账/预留 | 否 |
| 领料预览 | `GET /orders/{id}/readiness`、`/ledger` | 返回结构不同，旧页面仍依赖旧格式 | 否 |
| 完工 | `POST /orders/{id}/complete` | 旧接口不要求报工，新中心要求先有报工记录和良品数量 | 否 |
| 工序扫码 | 无完全等价接口 | 旧页面能力，必须保留 | 否 |
| 生产费用 | `POST /orders/{id}/cost-items` 等 | 旧费用与旧成本计算口径仍独立 | 否 |
| 删除草稿 | 无完全等价接口 | 旧页面能力，必须保留 | 否 |

结论：旧接口与新中心共享 `ProductionOrder`、`ProductionMaterial`、库存流水与同一个数据库；**查询路径已共享、旧接口下达已迁入共享服务**，但新建、领料、完工、取消、状态机与成本口径尚未完全统一。不能删除旧接口。

## 3. 本轮已实现的统一与兼容

### 3.1 共享读取查询

新增 `backend/app/services/production_center/queries.py`：

- `list_orders_page`：统一关键字、状态、分页、产品关联查询；旧接口保留 id 倒序，新中心保留优先级倒序。
- `load_order`：统一按 id 读取工单，保留两套入口原有的 404 文案。
- 新旧列表/详情因此使用同一套数据源和关联加载，不再各自维护查询 SQL。

### 3.2 旧接口弃用标识

旧路由响应增加：

```http
X-AI-ERP-Deprecated: production-orders; use /api/production-center/orders
```

这是兼容提示，不改变 URL、请求参数或响应结构。

### 3.3 契约测试

新增 `backend/tests/test_production_compat_contract.py`：

- 旧接口创建的工单可被新中心读取。
- 新中心创建的工单可被旧接口读取。
- 两个列表入口都能命中同一工单。
- 两个入口最终指向同一个 `ProductionOrder` 主键。
- 旧接口返回弃用提示。

回归结果：

- `test_production_compat_contract.py`：2 passed
- `test_pr05_bom_production.py` + `test_production_center.py` + `test_production_final_expansion.py`：56 passed（460.60s）

### 3.4 旧接口下达适配共享服务

- 旧 `POST /api/production-orders/{id}/status` 的 `release` 分支不再保留一份独立实现，改为调用 `production_center.orders.release_work_order(db, order, user, legacy=True)`。
- 旧语义（工序、BOM 快照、来源关联、旧成本口径）迁入 `backend/app/services/production_center/legacy_release.py`；旧路由只负责兼容参数、提交事务和原有审计。
- 新生产协同中心仍走 `release_work_order` 默认分支；本轮没有静默改变新中心的下达规则，也没有把旧接口切换到新中心语义。
- 旧路由的 `_refresh_cost`、`DEFAULT_PROCESSES` 和重复下达代码已移除。
- 回归：上述 4 个生产测试文件合计 **58 passed**（615.42s）。

## 4. 尚未完成的统一项（必须继续）

1. **统一状态机**：`draft/planned/released/in_progress/completed/cancelled` 的转换条件、权限、库存/财务/记录影响仍需一套权威规则；旧接口新增 `planned` 支持需单独评估。
2. **统一下达语义**：旧接口下达已迁入共享服务，但仍走 `legacy=True` 分支（工序、BOM 快照、来源关联、旧成本）；新中心走默认分支。两条语义尚未合并成一套，不能静默切换。
3. **统一领料**：旧接口的请求指纹/幂等键与新材料台账需要合并，保留“同一扫码事件不重复报工/扣料”。
4. **统一完工**：旧接口允许不报工直接完工，新中心要求报工，属于业务规则差异；需产品确认后合并，不能静默改变。
5. **统一生产成本**：旧接口按 `issued_qty * cost_price + expenses` 计算，新中心按材料消耗/损坏/退料/费用计算，口径不同；需建立统一成本服务。
6. **统一扫码/费用入口**：明确是作为旧接口兼容功能保留，还是迁入新中心后废弃旧页面。
7. **调用量统计和最终删旧**：需先给旧接口记录调用量，确认调用方迁移后再评估删除；本轮未删除任何旧接口。

## 5. 建议的后续 PR-B2

1. 先建立 `ProductionOrderStateMachine` 与 `ProductionCostService` 的权威实现。
2. 在旧接口下达已适配共享服务的基础上，确认新旧下达的业务差异，再决定统一分支或保留兼容开关。
3. 将旧接口“领料/完工/取消”逐步改为统一服务适配器，保留旧响应结构。
4. 新增新旧接口同口径回归测试（状态、库存、财务、成本、审计）。
5. 增加旧接口调用量指标与迁移清单，再评估删除。

在此之前，旧接口必须继续保留；本轮不删除任何生产 API、页面或字段。
