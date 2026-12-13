# AI-ERP 2.2 AI 自动工作中心可靠性与权限报告

> 结论：2.1 已交付持久化 AI 任务引擎与租户隔离，2.2 **未重建**，只做回归确认与接口权限核对；
> 本次未新增 AI 调度逻辑。

## 1. 现有可靠性能力（2.1，代码证据）

`services/autonomous/engine.py`：

- 任务持久化、租约（lease）与心跳，进程崩溃后超时回收；
- 幂等键防重复执行，失败重试与退避，超过上限进入死信；
- Outbox 事件投递，避免「业务已提交、消息丢失」；
- 健康指标与死信列表：`GET /api/autonomous/dead-letters`、`/health`；
- 租户参数贯穿任务创建与查询，避免跨企业串任务。

相关测试：`test_autonomous_engine.py`、`test_autonomous_security.py`、
`test_autonomous_reliability.py`、`test_py38_compat.py`，均在 CI 中执行。

## 2. 本次改动对可靠性的影响

- 新增的库存冻结、BOM 审核、采购到货回写全部在数据库事务内完成，
  并写 `audit.record`，不经过 AI 任务通道，不引入异步不一致；
- 首页聚合（`/api/workflow/overview`）为只读，不写任何状态；
- 无新增后台线程、无新增定时任务。

## 3. 权限核对

| 新增接口 | 权限 | 说明 |
|---|---|---|
| `POST /api/boms/{id}/audit` | `bom:manage` | 审核/停用/反审核 |
| `POST /api/boms/{id}/cost` | `bom:manage` | 成本计算 |
| `POST /api/inventory/frozen` | `inventory:adjust` | 冻结/解冻 |
| `GET /api/inventory/realtime/{id}` | `inventory:view` | 只读 |
| `GET /api/purchase-orders/{id}/receipts` | `purchase:view` | 只读 |
| `GET /api/workflow/overview` | `dashboard:view` | 只读 |
| `GET /api/boms/{id}/impact` | `bom:view` | 只读 |

- 成本字段同时受 `field_registry` 六维字段权限约束，无权限用户看不到单价/金额；
- 各接口均通过 `require_perm`，未开放匿名访问。

## 4. 缺口

- 未新增「越权访问 BOM 成本/审核」的专门测试用例（现有 `test_permissions` 覆盖通用权限）；
- AI 死信与健康指标未聚合到业务流程首页；
- 未做并发压测验证 AI 任务在 BOM/库存新事务下的租约行为（两者无直接耦合）。

## 5. 风险

- 审核接口使用 `bom:manage` 而非独立 `bom:approve`，若企业要求「制单与审核分离」，
  需要新增权限项并调整角色；当前保持与 2.1 权限体系兼容。
- 冻结/解冻与库存调整共用一个权限，需在企业内控层面约定岗位。
