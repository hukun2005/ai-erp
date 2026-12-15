# PRO ERP 质量管理与库存状态联动验收（PR-06 / G-03 部分）

- 基线：main `63ee5df`
- 分支：`feat/pro-erp-qms-inventory-linkage`
- 范围：质量管理（IQC/IPQC/FQC/OQC、NCR、CAPA、批次追溯、出库拦截）与库存状态的**联动缺口**补齐
- 不在本 PR：打印中心单据覆盖（已由 PR-08 交付 19 类，含检验报告/不合格品单）

---

## 1. 审计结论：原实现已具备的能力（不重复建设）

| 能力 | 代码证据 | 结论 |
|---|---|---|
| IQC/IPQC/FQC/OQC 自动触发（幂等） | `services/quality.py::auto_iqc_for_inbound` / `auto_ipqc_for_process` / `auto_fqc_for_production` / `auto_oqc_for_outbound`、`_auto_inspection` | 已实现 |
| 不合格 → NCR 自动生成并冻结库存 | `submit_inspection`（不合格数量调用 `create_ncr`）、`_freeze` | 已实现 |
| NCR 处理（返工/返修/让步/报废/退供应商） | `dispose_ncr`：处理数量不超剩余、报废/退供应商真实扣减库存、让步/报废需 `quality:approve` | 已实现 |
| NCR 解冻 | `dispose_ncr` 内 `_unfreeze` | 已实现 |
| CAPA 关闭强校验 | `close_capa`：必须填写效果验证且已有纠正/预防措施 | 已实现 |
| 批次质量追溯 | `batch_trace`：库存流水 + 检验 + NCR + 入库来源 | 已实现 |
| OQC 出库拦截（服务端强制） | `services/outbound.py::_oqc_block_reason` + `settings_service.effective_oqc_mode`（off/inspected/passed） | 已实现 |
| 质量授权放行 + 审计 | `POST /api/quality/inspections/{id}/waive` | 已实现 |
| 供应商质量档案/质量指标 | `supplier_quality`、`metrics` | 已实现 |

因此本 PR **不改动上述主链路语义**，只补三类真实缺口。

---

## 2. 本次修复的真实缺口

### 2.1 GAP-A：IQC 待检期间库存可被出库/领料（质量与库存状态脱节）

- 原行为：采购入库确认后库存立即计入可用量，IQC 尚未完成时物料即可被销售出库、生产领料消耗；不合格只能事后由 NCR 冻结剩余部分，已消耗部分无法追回。
- 修复：新增系统设置 **IQC 待检策略 `iqc_hold_mode`**（`off` 默认 / `hold`）。
  - `hold` 时，入库确认生成 IQC 的同时按「仓库 + 库位 + 批次」冻结待检数量（`quality_inspections.hold_qty` 记录本单持有量）；
  - 登记检验结果时 **先释放本单持有冻结，再由 NCR 按不合格数量重新冻结**，净效果是「合格部分立即可用、不合格部分继续隔离」，不会出现双重冻结；
  - 质量授权放行（`waive`）同样释放持有冻结；
  - 取消已确认入库时先释放该入库单全部 IQC 持有冻结，再回滚库存（否则会被「可用量不足」卡住）。
- 老库兼容：`system_settings.iqc_hold_mode` 与 `quality_inspections.hold_qty` 均由 `database.ensure_schema` 幂等补列，默认 `off` / `0`，升级后行为与旧版本一致。

代码位置：
- [quality.py](file:///C:/Users/hukun/Documents/Trae-CN/temp_20261211_01/repo/backend/app/services/quality.py) `hold_for_inspection` / `release_hold` / `release_inbound_holds`
- [inbounds.py](file:///C:/Users/hukun/Documents/Trae-CN/temp_20261211_01/repo/backend/app/routers/inbounds.py) 取消入库分支
- [settings_service.py](file:///C:/Users/hukun/Documents/Trae-CN/temp_20261211_01/repo/backend/app/services/settings_service.py) `effective_iqc_hold_mode`

### 2.2 GAP-B：错误 NCR 无法作废，冻结永久滞留

- 原行为：NCR 只有「逐笔处理」，没有作废入口。重复开具、来源填错的 NCR 只能靠返工/让步把数量处理掉，库存冻结无法释放。
- 修复：新增 `POST /api/quality/ncrs/{id}/void`，要求 `quality:approve`、必须填写原因：
  - 只释放「剩余数量」对应的冻结，已执行的处理记录不回溯；
  - `status=void`、`isolation_status=released`、`remaining_qty=0`，原因追加到 `analysis`；
  - 已关闭/已作废再次作废返回 400；写入 `record_change` 审计（before/after 含冻结状态）。

### 2.3 GAP-C：质量中心看不到「被质量锁定的库存」

- 修复：`GET /api/quality/overview` 增加 `held_qty`（所有检验单持有待检冻结合计）；`serialize_inspection` 增加 `hold_qty`，前端可在检验单上直接看到本单冻结核对值。

---

## 3. 配置与页面

| 位置 | 变更 |
|---|---|
| 系统设置 → IQC 待检策略 | 新增单选：`待检不冻结（兼容旧行为）` / `待检数量冻结，IQC 放行后解冻` |
| `GET/PUT /api/settings` | 新增 `iqc_hold_mode`、`iqc_hold_label`、`iqc_hold_modes`；PUT 未传该字段不覆盖现值 |
| 质量中心总览 | 新增 `held_qty` |
| 检验单列表/详情 | 新增 `hold_qty` |

---

## 4. 验收证据

测试文件：[test_pr06_quality_hold.py](file:///C:/Users/hukun/Documents/Trae-CN/temp_20261211_01/repo/backend/tests/test_pr06_quality_hold.py)（7 个用例，全部通过）

| 用例 | 验证内容 |
|---|---|
| `test_default_off_keeps_pending_stock_available` | 默认 off：待检不冻结，`hold_qty=0`、`frozen_qty=0`，旧行为不变 |
| `test_hold_mode_freezes_pending_batch_until_iqc_pass` | hold：入库即冻结 10（实际库存仍 10，可用 0），IQC 合格后解冻为 0，总库存不变 |
| `test_hold_mode_partial_failure_only_keeps_unqualified_frozen` | 8 合格 / 2 不合格：只保留 2 冻结，NCR 剩余 2，无双重冻结 |
| `test_waive_releases_hold_for_iqc` | 销售角色越权放行 403；质量审批角色放行后解冻，`hold_qty=0` |
| `test_cancel_confirmed_inbound_releases_hold` | 取消已确认入库：库存回 0、冻结回 0（修复前会报「库存被占用」） |
| `test_void_ncr_releases_remaining_freeze` | 作废释放剩余 3 冻结、`status=void`；越权 403、空原因 422/400、重复作废 400 |
| `test_exempt_inspection_never_holds_stock` | 免检单不冻结，避免 hold 模式下免检物料被锁死 |

回归（同一环境执行）：

- `tests/test_quality.py`、`tests/test_oqc_gate.py`、`tests/test_qms_automation.py`：与 PR-06 用例合计 **16 passed**
- `tests/test_schema_migration.py`、`tests/test_inventory_batches.py`、`tests/test_inventory_center.py`、`tests/test_feature_parity.py`、`tests/test_consistency.py`：**14 passed**
- 前端 `npm run build`：通过（系统设置页新增 IQC 待检策略项）

---

## 5. 仍存在的限制（如实记录，不当作已完成）

1. **待检不是独立库存状态**：hold 模式复用 `stock_balances.frozen_qty`，与预留/NCR 冻结共用同一字段，前端只能看到「冻结合计」，无法区分「待检 / 不合格 / 其他冻结」。要做独立 `pending_inspection_qty` 需改库存快照口径（PR-12 一致性专项评估）。
2. **hold 策略不追溯历史**：切换 `off → hold` 只影响之后入库生成的 IQC；已存在的待检单不补冻结；`hold → off` 时已冻结数量仍按检验结果/放行/取消入库释放，不会自动清空。
3. **抽检口径**：冻结数量按入库到货数量，而不是抽检数量；抽检未覆盖部分在检验单上仍显示为待检，需要人工按「让步/免检」处理（与原有语义一致）。
4. **OQC 拦截粒度仍是商品级**：`outbound_items` 无批次列，OQC 拦截按商品匹配，不能精确到批次；按批次出库属 PR-12/PR-13 范围。
5. **IPQC/FQC 的 NCR 冻结依赖完工已入库**：若质量先于完工入库开 NCR，冻结数量为 0，需在完工入库后再处理（本次未改生产侧时序）。

---

## 6. 与路线图的对应关系

- 工作项：G-03（单据与质量报告打印部分已由 PR-08 覆盖）、G-04/G-05 不在本 PR
- 下一个依赖项：PR-07 财务闭环与精度（金额 Decimal）、PR-09 权限加固（含质量端点权限清单复核）
