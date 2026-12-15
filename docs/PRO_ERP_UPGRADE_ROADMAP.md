# PRO ERP 升级路线图（PR-00）

- 基线：main `a3d4cc0`
- 工作项编号：G-01…G-18（见 `PRO_ERP_FULL_GAP_AUDIT.md` §5）
- 硬约束：每项功能独立 PR；不直推 main；不 force push；不自动合并；不降测试门槛；不伪造通过结果；不改安装包/不建 Release

---

## 1. 依赖关系（不可并行错序）

```
PR-01 基础资料与选择器（契约层）
   │
   ├── PR-02 采购闭环（依赖统一库存 + 单据关联 + 选择器）
   ├── PR-03 销售闭环（依赖预留/可用量口径）
   │
   ├── PR-04 仓储闭环（依赖库存引擎，产出 G-12）
   │        │
   │        └── PR-05 BOM/生产闭环（依赖 MRP + 领料幂等）
   │
   ├── PR-06 QMS（已基本完成，只补触发点与报告打印）
   ├── PR-07 财务闭环与精度（必须早于 PR-13 多币种）
   │
   ├── PR-08 单据生命周期与打印中心（依赖 PR-02/03/04/05 的单据类型）
   ├── PR-09 权限与数据范围加固（依赖所有模块的路由清单）
   ├── PR-10 UI/UX 与移动端（依赖 PR-08 统一动作）
   ├── PR-11 AI 经营中心（依赖 PR-09 数据范围）
   ├── PR-12 可靠性专项（依赖 PR-02…PR-08 的过账路径）
   └── PR-13 扩展模块（依赖 PR-07 金额精度）
```

关键结论：**PR-09 不能最先做**（没有全量路由才能定清单），**PR-08 不能最先做**（依赖单据类型），**PR-12 必须最后**（对拍前序口径）。

---

## 2. 本轮执行计划（按依赖串行，逐 PR 交付）

| 顺序 | PR | 范围 | 对应缺口 | 复用入口 | 验收 |
|---|---|---|---|---|---|
| 00 | 审计 | 5 份审计文档 | — | — | 文档合入 + 不触发功能变更 |
| 01 | 基础资料与选择器 | 币种/税率/结算方式/付款条件/运输方式主数据；统一选择器契约（库存/最近价/信用/应付） | G-10、G-11 | `products/partners/warehouses/units` 路由 + `field_guard` | 后端 CRUD + 权限；前端选择器复用同一接口；旧库 `ensure_schema` 兼容 |
| 02 | 采购闭环 | 入库行税率/生产日期；采购数量-已入库-剩余未入库三列；超收拦截；入库确认写应付业务记录 | G-01、G-09 | `stock.apply_stock_change`、`purchasing.receipt_summary`、`document_link.link_inbound_to_purchase`、`quality.auto_iqc_for_inbound` | 部分入库→应付金额=已入库金额；超收被拒；重复提交不重复入账 |
| 03 | 销售闭环 | 应收按出库实际金额；退货按原出库行冲减；销售报表补及时率/退货率 | G-02、G-09 | `outbound.ship`、`reservation.*`、`receivables.allocate` | 部分出库后应收=已出库金额；退货冲减正确 |
| 04 | 仓储闭环 | 盘点按分类/库位生成任务；调拨接入审批；批次冻结/解冻入口 | G-12 | `stocktakes.py`、`transfer.py`、`approval_flow`、`inventory_center.set_frozen` | 调拨不可绕过审批；盘点任务可筛选生成 |
| 05 | BOM/生产 | 简单工单 `/issue` 幂等键；`mrp` 与 `bom_requirement` 口径对拍；替代料覆盖验证 | G-07、G-13 | `production_center.mrp`、`materials.py`、`bom_stock` | 同输入同输出对拍通过；重复 `/issue` 返回同一结果 |
| 06 | QMS | 检验报告打印、质量与库存状态联动补齐 | G-03（部分） | `quality.*`、`print_data` | OQC 拦截/放行有完整审计 |
| 07 | 财务精度 | 金额 Decimal 方案（列类型或分单位整数），统一舍入与税额 | G-06 | `finance_calc`、`receivables`/`payables` | 分位无漂移；旧库迁移测试通过；重复核销被拒 |
| 08 | 单据与打印 | 统一动作常量/按钮组；打印补 14 类单据（领料/完工入库/盘点/调拨/检验报告/对账单/收付款等） | G-03、G-08 | `print_data.DOC_TYPES`、`pdf_render`、`print_jobs._record_job` | 18 类可打印；未注册类型被拒；打印留痕含模板版本 |
| 09 | 权限加固 | 43 条未声明端点逐条定论；数据范围扩到全部业务模块；字段权限扩到价格/成本/银行 | G-04、G-05 | `deps.require_perm`、`scoping`、`field_guard` | 未授权 API 直调 403；跨部门数据不可见；敏感字段脱敏 |
| 10 | UI/UX | 页内标签、统一详情抽屉、移动端待办/库存/领料 | G-15 | `ProTable`、`DynamicTableView` | 移动端 6 个高频场景可用 |
| 11 | AI 经营 | AI 查询按数据范围过滤；AI 采购/生产/库存建议接入业务 | G-04 依赖 | `ai/tools/*`、`ai_audit` | 越权查询被拒并留审计 |
| 12 | 可靠性 | 一致性检查对齐 8 项；过账事务/幂等全链路对拍 | G-14 | `consistency.py`、异步任务 | 注入异常能被检出且不静默改数据 |
| 13 | 扩展 | HR/资产/预算/项目/多币种/开放 API | G-16…G-18 | 复用权限/审批/打印 | 分阶段，不阻塞核心 |

> PR-11 的依赖是 PR-09 完成的数据范围能力；未完成前只能做只读建议，不允许自动执行。

---

## 3. 每个 PR 的 Definition of Done

1. 独立分支 + 独立 PR，标题含 `PR-xx` 与工作项编号。
2. 变更只覆盖本 PR 范围；共享文件按 `PRO_ERP_REUSE_AND_DUPLICATION_MAP.md` §3 规则追加。
3. 新增/修改接口必须有 `require_perm`（或说明为何只需要登录态）。
4. 必须有测试：
   - 后端：至少 1 个正向 + 1 个越权/边界用例；
   - 若改库存/财务：必须含幂等或并发用例；
   - 若改前端：`npm run build` 通过；
   - 若改关键流程：补 Playwright E2E。
5. 旧库兼容：新增列必须可空/带默认，`ensure_schema` 幂等。
6. 文档：更新对应 `docs/PRO_ERP_*.md`，不得只写"已完成"而无证据。
7. CI 全绿；如有无法解决的阻塞，在 PR 描述中明确列出，不得标记为完成。

---

## 4. 14 份最终交付文档的产出安排

| 文档 | 产出阶段 |
|---|---|
| `PRO_ERP_FULL_GAP_AUDIT.md` | PR-00（本 PR） |
| `PRO_ERP_MODULE_STATUS_MATRIX.md` | PR-00 |
| `PRO_ERP_VIDEO_REFERENCE_ANALYSIS.md` | PR-00 |
| `PRO_ERP_REUSE_AND_DUPLICATION_MAP.md` | PR-00 |
| `PRO_ERP_UPGRADE_ROADMAP.md` | PR-00 |
| `PRO_ERP_BUSINESS_FLOW_MAP.md` | PR-02 完成后（采购/销售链路定稿） |
| `PRO_ERP_DATA_MODEL_MAP.md` | PR-04 完成后（库存/批次模型定稿） |
| `PRO_ERP_PERMISSION_MATRIX.md` | PR-09 完成后 |
| `PRO_ERP_PRINT_CENTER_REPORT.md` | PR-08 完成后 |
| `PRO_ERP_BOM_PRODUCTION_ACCEPTANCE.md` | PR-05 完成后 |
| `PRO_ERP_FINANCE_RELIABILITY_REPORT.md` | PR-07 完成后 |
| `PRO_ERP_INVENTORY_RELIABILITY_REPORT.md` | PR-04/PR-12 完成后 |
| `PRO_ERP_AI_AUTOMATION_REPORT.md` | PR-11 完成后 |
| `PRO_ERP_E2E_ACCEPTANCE_REPORT.md` | 全部功能 PR 之后 |
| `PRO_ERP_FINAL_DELIVERY_REPORT.md` | 最后（汇总 PR 链接 / CI 状态 / 未实现项 / 发布阻塞项） |

---

## 5. 风险登记

| 风险 | 影响 | 缓解 |
|---|---|---|
| 金额 Float → Decimal 涉及 114 字段与旧库 | 数据迁移风险、计算回归 | 单独 PR + 迁移测试 + 逐模块切换，不全量重写 |
| `mrp` 与 `bom_requirement` 口径漂移 | BOM 页与生产页数字不一致 | 先加对拍测试再改任一实现 |
| 数据范围扩展触及全部 router | 大范围改动易冲突 | 按模块分批，先加测试后改实现，追加式修改 |
| 打印 14 类单据工作量集中 | PR 过大难审 | 按单据分组拆 2–3 个 PR |
| 多实例权限缓存延迟 | 撤权不即时 | 已在限制 5 记录；PR-09 评估改为 DB 直读或版本号强校验 |
| 无原始视频 | 交互验收依据不足 | 以 `PRO_ERP_VIDEO_REFERENCE_ANALYSIS.md` 判据为准，不臆造 |

---

## 6. 当前状态

- PR-00（本 PR）：审计完成，仅新增 5 份文档，无功能代码变更。
- PR-01 起按上表串行推进，每个 PR 单独提交、单独监控 CI、不自动合并。
