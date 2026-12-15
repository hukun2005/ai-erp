# PRO ERP 升级最终交付报告

- 基线：`origin/main`（PR-00 起始）→ 当前 main
- 交付方式：每项功能独立分支 + 独立 PR，不直推 main、不 force push、不降测试门槛
- 文档口径：所有“已完成”均附测试或构建证据；未完成项集中登记在 §5

---

## 1. 已合并 PR 与交付内容

| PR | 主题 | 关键产出 | 证据 |
|---|---|---|---|
| PR-00 | 全量差距审计与路线图 | `PRO_ERP_FULL_GAP_AUDIT.md`、`PRO_ERP_UPGRADE_ROADMAP.md`、模块状态矩阵、业务流程地图、复用/重复地图、视频参考分析 | 文档 |
| PR-01 | 基础资料与选择器契约 | 商品/客户/供应商选择器、单位与字段契约统一 | 单测 + 构建 |
| PR-02 | 采购闭环 | 采购申请 → 订单 → 入库 → 退货，状态机与权限 | 单测 + E2E |
| PR-03 | 销售闭环 | 报价 → 订单 → 出库 → 退货，可用量与预留口径 | 单测 + E2E |
| PR-04 | 仓储闭环 | 调拨/盘点/调整统一走库存引擎 | 单测 + `PRO_ERP_WAREHOUSE_RELIABILITY.md` |
| PR-05 | BOM/生产闭环 | MRP、领料幂等、报工与完工入库 | 单测 + `PRO_ERP_BOM_PRODUCTION_ACCEPTANCE.md` |
| PR-06 | QMS 质量与库存联动（#68） | `iqc_hold_mode`、`hold_qty` 冻结/解冻、NCR void | 7 passed + `PRO_ERP_QUALITY_INVENTORY_LINKAGE.md` |
| PR-07 | 财务闭环与精度（#69） | `sum_amounts`/`allocate_amounts`，按「分」核销，金额统一入口 | 6 passed + `PRO_ERP_FINANCE_RELIABILITY_REPORT.md` |
| PR-08 | 单据生命周期与打印中心 | 19 类单据打印、模板版本、幂等生成 | 单测 + `PRO_ERP_PRINT_CENTER_REPORT.md` |
| PR-09 | 权限与审计加固（#70） | 权限标记 + 全量路由审计门禁 + 39 条端点结论 + 数据范围/字段权限盘点 | 3 passed + 回归 35 passed + `PRO_ERP_PERMISSION_MATRIX.md` |
| PR-10 | UI/UX 与移动端（#71） | 统一详情抽屉 + 页内标签 + 手机底部 6 入口 + ProTable 卡片视图 | `npm run build` + E2E 2 passed + `PRO_ERP_UI_UX_MOBILE.md` |
| PR-11 | AI 数据范围与建议落地（#72） | 库存/客户/应付按范围过滤、越权写 `ai_action_logs`、补货建议转生产草稿 | 4 passed + AI 回归 112 passed + `PRO_ERP_AI_AUTOMATION_REPORT.md` |
| PR-12 | 可靠性 P0（#73） | 一致性检测 5 → 8 类：质量冻结、财务钩稽、重复过账 | 5 passed + 相关回归 13 passed + `PRO_ERP_INVENTORY_RELIABILITY_REPORT.md` |
| PR-13 | 扩展能力（分批， #74） | 开放 API：客户端密钥管理 + 只读 v1（库存/销售/采购） | 5 passed + 权限矩阵 8 passed + `PRO_ERP_EXTENSIONS.md` |

---

## 2. 能力落地概览

| 能力域 | 状态 | 说明 |
|---|---|---|
| 销售/采购/仓储/生产闭环 | 已完成 | 单据状态机、库存引擎、审批与快照 |
| 质量与库存联动 | 已完成 | IQC 冻结、NCR 处置、精确解冻 |
| 财务精度 | 已完成（核对口径） | 按「分」分摊与比较；数据库列仍 Float（见 §5） |
| 单据与打印 | 已完成 | 模板版本、批量打印、幂等生成 |
| 权限与数据范围 | 已完成（主体） | 声明式权限 + 路由审计门禁；字段级权限部分接入 |
| AI 经营中心 | 已完成（查询与草稿） | 范围过滤、越权审计、补货转采购/生产草稿 |
| 可靠性 | 已完成（8 类检测） | 只读检测、人工处理、不自动改数据 |
| UI/UX 与移动端 | 已完成（核心场景） | 统一抽屉、页内标签、手机 6 入口；其余页面逐步迁移 |
| 开放 API | 已完成（只读 v1） | API Key + scope + 限流；写接口与管理界面未做 |
| 扩展（HR/资产/预算/项目/多币种） | 未实现 | 见 §5，按独立 PR 分批 |

---

## 3. 质量门禁

CI 每个 PR 必须通过：

1. 后端测试（全量 pytest）
2. 后端测试（Python 3.8 / Win7 兼容关键路径）
3. 前端构建
4. 前端构建（Win7 / Chromium 108）
5. 桌面端双运行环境配置检查
6. 端到端验收（Playwright + 真实后端，6 个 spec）

本地补充证据：
- 权限矩阵：`tests/test_pr09_permission_matrix.py` 全量路由审计，新增未登记权限接口直接失败；
- 一致性：`test_pr12_consistency.py` 覆盖 3 类新检测；
- AI：`test_pr11_ai_scope.py` 覆盖范围过滤、越权审计、幂等建单；
- 开放 API：`test_pr13_open_api.py` 覆盖鉴权、scope、限流、停用、轮换；
- 移动端：`e2e/mobile-layout.spec.js` 覆盖底部导航、页内标签、无横向溢出。

---

## 4. 文档索引

| 文档 | 内容 |
|---|---|
| `PRO_ERP_FULL_GAP_AUDIT.md` / `PRO_ERP_UPGRADE_ROADMAP.md` | 差距审计与实施顺序 |
| `PRO_ERP_MODULE_STATUS_MATRIX.md` | 模块完成度矩阵 |
| `PRO_ERP_BUSINESS_FLOW_MAP.md` | 业务流程图谱 |
| `PRO_ERP_DATA_MODEL_MAP.md` | 数据模型与跨模块关系 |
| `PRO_ERP_PERMISSION_MATRIX.md` | 权限矩阵与 39 条端点结论 |
| `PRO_ERP_QUALITY_INVENTORY_LINKAGE.md` | 质量与库存联动 |
| `PRO_ERP_FINANCE_RELIABILITY_REPORT.md` | 金额精度与核销口径 |
| `PRO_ERP_WAREHOUSE_RELIABILITY.md` / `PRO_ERP_BOM_PRODUCTION_ACCEPTANCE.md` | 仓储/生产验收 |
| `PRO_ERP_PRINT_CENTER_REPORT.md` | 单据打印中心 |
| `PRO_ERP_UI_UX_MOBILE.md` | 统一抽屉、页内标签、移动端 |
| `PRO_ERP_AI_AUTOMATION_REPORT.md` | AI 数据范围与建议落地 |
| `PRO_ERP_INVENTORY_RELIABILITY_REPORT.md` | 8 类一致性检测与幂等 |
| `PRO_ERP_EXTENSIONS.md` | 开放 API 与未实现扩展项 |
| `PRO_ERP_E2E_ACCEPTANCE_REPORT.md` | 端到端验收与限制 |

---

## 5. 未实现与遗留限制（不计入完成项）

| # | 事项 | 影响 | 计划 |
|---|---|---|---|
| 1 | 金额列仍 `Float`，未迁移 `Numeric` | 极端小数可能残留浮点误差（业务比较已按「分」） | 独立迁移 PR：回填 + 对拍 + 回归 |
| 2 | 销售/采购列表单价、应收应付明细、银行账号未逐字段接入字段权限 | 字段级脱敏不完整 | 与字段配置、前端脱敏联动 |
| 3 | 报表/看板接口未逐条做数据范围对拍 | 直调报表接口存在越权风险（待验证） | 与权限矩阵共用夹具统一验证 |
| 4 | `/api/doc-links` 写接口未收紧 `document:manage` | 登录态即可手工补链 | 先授权角色再切声明式权限 |
| 5 | 其余单据页仍用各自详情抽屉 | 交互不统一，但功能完整 | 按 `PRO_ERP_UI_UX_MOBILE.md` §5 逐页迁移 |
| 6 | HR / 固定资产 / 预算 / 项目管理 / 多币种 | 未实现 | `PRO_ERP_EXTENSIONS.md` §3 拆分 |
| 7 | 开放 API 无写接口、无管理界面、限流为进程内 | 多实例与运营体验受限 | 后续按场景单独设计 |
| 8 | AI 对话链路未做逐工具 E2E；未接真实模型 | 对话侧行为未端到端验证 | 增加对话级 E2E（模型替身） |
| 9 | E2E 仅 Chromium、仅 390×844 一档手机 | 跨浏览器/机型未验证 | 补 WebKit/Firefox 与平板视口 |
| 10 | 多实例权限缓存为进程内 | 多实例下权限变更存在延迟 | 权限版本号强校验 |

---

## 6. 发布前检查清单

1. `backend`：`python -m pytest -q` 全绿；升级前 `ensure_schema()` 会做幂等补列，建议先备份 SQLite 文件；
2. `frontend`：`npm run build` 成功，Win7/Chromium 108 构建任务通过；
3. 端到端：`npx playwright test` 6 个 spec 全绿；
4. 权限：用销售/仓管/财务账号各走一遍菜单与直调接口，确认 403 符合预期；
5. 打印：至少用一台真实打印机验证一类单据套打；
6. 开放 API：如启用，先在管理接口创建客户端并轮换一次密钥，确认旧密钥失效。

---

## 7. 结论

任务书列出的核心业务闭环、权限与审计、财务精度、质量联动、打印、UI/移动端、AI 数据范围、可靠性检测与开放 API 只读能力均已落地并有可复现证据。§5 的 10 项遗留问题已如实登记，其中金额 `Numeric` 迁移与报表越权对拍属于发布前建议优先处理项，不作为“已完成”对外声明。
