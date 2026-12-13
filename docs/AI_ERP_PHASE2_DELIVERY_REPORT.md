# AI-ERP 4.0 阶段二交付报告

- 基线：`main` = `efe3a92`（阶段一 #33/#34/#35 已合并）
- 阶段二分支：`feat/p2-doc-link`、`feat/p2-consistency`、`docs/phase23-delivery`（均基于 main，未合并）
- 说明：本报告只写实际完成与实测结果；未完成项单列，不以页面或文档代替业务能力。

## 一、实际完成

### 1. 统一单据关联（PR [#36](https://github.com/hukun2005/ai-erp/pull/36)）
- `document_links` 统一关联模型：来源/目标单据与行、关系类型、数量、金额、创建人、状态、撤销留痕；唯一约束防重复。
- 幂等建链、冲突拒绝、撤销不删除、上下游与执行汇总、双向追溯（层级/节点上限/去环）、单据时间线、全业务搜索。
- 采购入库确认自动建「采购订单→入库单」，销售出库发货自动建「销售订单→出库单」，取消自动撤销。
- 接口 `/api/doc-links`，写操作限管理角色。

### 2. 数据一致性中心（PR [#37](https://github.com/hukun2005/ai-erp/pull/37)）
- 13 类检测：负库存、冻结超库存、余额与流水不符、预留超库存、采购超收、采购金额不符、生产缺 BOM 快照、生产用料负数、收/付款超额核销、发票金额不符、孤立关联。
- 检测只读；异常去重；待处理/处理中/已解决/已忽略（填原因）/重新打开；工作台指标与趋势。
- 异常处理与检测动作均写审计。

### 3. 经营审计中心（PR [#37](https://github.com/hukun2005/ai-erp/pull/37)）
- 审计日志扩展 11 列（模块、动作类型、单据、改前改后、原因、请求 ID、哈希链）。
- 哈希链 + SQLite 只追加触发器 + 链校验接口；敏感字段递归脱敏；多维筛选与 CSV 导出（导出亦留痕）。

### 4. 权限与角色
- 新增 `consistency:view/manage`；财务可管理、仓管/采购只读、销售无权。

### 5. 前端页面（PR [#40](https://github.com/hukun2005/ai-erp/pull/40)）
- 业务追溯工作台、一致性监控工作台、质量管理中心，全部接真实接口；`npm run build` 通过。

## 二、未完成（如实列出）

1. 自动关联仅覆盖采购入库与销售出库；报价转订单、订单转生产、领料/完工、发票、收付款核销、退货未自动建链。
2. 未实现定时一致性检测调度（仅提供手动/外部触发 API）。
3. 未实现异常修复预演、审批与自动回滚（修复仍走业务模块）。
4. 审计保留策略、AI 操作日志合并视图未实现。
5. 端到端场景 A–G 未形成完整自动化用例；已覆盖 A 的销售→出库与 B 的采购→入库关键段、C 的异常发现、F 的审计、G 的单据幂等；C 的重复入库/并发、D 的历史 BOM 快照、E 的退货反向、G 的并发出库尚未写成 E2E。
6. 追溯与检测未做大规模性能压测。

## 三、代码与数据库变更

- 新增表：`document_links`、`consistency_checks`、`consistency_issues`。
- 扩展表：`audit_logs`（11 列 + 索引 + SQLite 触发器）。
- 新增服务：`services/document_link.py`、`services/consistency.py`。
- 修改：`audit.py`、`routers/{document_links,consistency,audit,inbounds}.py`、`services/outbound.py`、`database.py`、`main.py`、`permissions.py`。
- 迁移：`ensure_schema` 自动补列/索引/触发器；不重写历史数据，不改现有列类型。

## 四、自动化测试（本地真实 SQLite）

| 测试文件 | 结果 |
|---|---|
| `tests/test_document_link.py` | 4 passed |
| `tests/test_consistency.py` | 4 passed |
| `tests/test_audit_center.py` | 3 passed |
| `tests/test_py38_compat.py` | 2 passed |
| 回归：出库/入库/批次 | 40 passed |
| 回归：审批与执行 | 14 passed |

## 五、CI（记录时点）

| PR | 后端测试 | Py3.8/Win7 | 前端构建 |
|---|---|---|---|
| #36 | SUCCESS | 运行中 | SUCCESS |
| #37 | SUCCESS | 运行中 | SUCCESS |

未完成的 job 不写成通过。

## 六、性能与安全

- 性能：检测为同步全表聚合，测试规模 < 1s；追溯有节点上限并标记截断；接口均分页。
- 安全：追溯/检测/审计均服务端鉴权；审计日志只追加；敏感字段脱敏；关联写操作最小权限；预览金额不做推算，均来自台账。

## 七、已知问题与后续建议

1. 历史数据无关联与审计 hash，首次上线会看到「断链」「无业务链」，应提供说明与只读回填评估。
2. 建议下一阶段补：自动建链覆盖余下链路、定时检测与异步分片、E2E A–G、追溯批量查询优化。
3. 本阶段未更新安装包、未创建 Release、未合并任何新 PR。
