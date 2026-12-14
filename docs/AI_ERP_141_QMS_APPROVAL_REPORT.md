# AI-ERP 1.4.1 质量与高风险审批报告（PR-B）

## 结论
本轮完成 OQC 出库强制质量控制与授权放行闭环；NCR/报废/库存调整接入 approval_flow 等余下项**未完成**，如实列于文末。

## 1. OQC 出库强制控制（已完成）
策略配置（`system_settings.oqc_enforce_mode`，管理员在「系统设置」维护）：

| 模式 | 行为 |
|---|---|
| `off`（默认） | 仍自动创建 OQC 任务，但不拦截发货，保持旧系统兼容 |
| `inspected` | 必须已完成 OQC 检验且非不合格/冻结，否则禁止出库 |
| `passed` | 必须 OQC 合格或已授权放行 |

实现要点：
- 在 `services/outbound.py::ship()` 中、扣减库存**之前**由服务端校验；前端禁用按钮不能绕过。
- 拦截时先把自动生成的 OQC 检验任务落库（`db.commit()`），质检完成后重试发货即可。
- 拦截返回 409，detail 明确指出哪个商品未检验/不合格，并提示放行路径。
- 默认 `off` 由 `ensure_schema` 补列为 `off`，老库升级零影响。

## 2. 质量授权放行（已完成）
- 接口：`POST /api/quality/inspections/{id}/waive`，仅 `quality:approve`。
- 只允许 OQC 检验单；原因必填（`min_length=1`）；重复放行拒绝。
- 写审计（`record_change`：前后 `release_status`/`result` + 原因 + 操作人）。
- 放行只改检验单状态，不改库存；出库仍走正常发货与库存流水。

## 3. 前端
- 系统设置页新增 OQC 策略单选与说明。
- 质量中心检验单列表对 OQC 行提供「质量放行」入口（按 `quality:approve` 显示），填写原因后提交。

## 4. 测试
`backend/tests/test_oqc_gate.py`：
1. 默认 off 不拦截且创建 OQC；
2. passed 模式拦截（409）、普通销售无放行权限（403）、授权放行后发货成功；
3. inspected 模式拦截、放行原因必填（422）。

本地结果：`pytest tests/test_oqc_gate.py tests/test_outbounds.py` → 7 passed。

## 5. 未完成项（明确标注）
- NCR 让步接收/报废/退供应商/重大返工/NCR 关闭/CAPA 关闭接入统一 `approval_flow`：未完成。
- 库存报废、大额调整、盘点差异阈值、冻结释放、负库存特殊处理、批次状态变更的可配置审批：未完成。
- 审批通过后执行失败的「失败不得显示成功」统一执行结果字段与幂等执行器：未完成（现有审批执行已有部分幂等，但未统一到质量/库存高风险动作）。
- 上述项需要新增审批单据类型与执行器，属于下一阶段 P0，不在本 PR 伪称完成。
