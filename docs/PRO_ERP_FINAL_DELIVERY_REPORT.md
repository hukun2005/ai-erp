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
| PR-14 | 权限收口（#75） | `/api/doc-links` 写接口声明式鉴权、报表接入数据范围、单据成交价按角色脱敏 | 7 passed + 采购/销售回归 15 passed + `PRO_ERP_ACCESS_HARDENING.md` |
| PR-15 | 金额精度治理（#76） | 110 个金额列写入按分舍入、精度体检与历史尾差 dry-run 规整 | 5 passed + 财务/生产/仓储回归 29 passed + `PRO_ERP_MONEY_PRECISION.md` |
| PR-16 | 开放 API 平台（#77） | 写入 API（幂等草稿单）、有效期/IP/调用统计、Webhook 订阅与重试死信 | 6 passed + 回归 47 passed + `PRO_ERP_OPEN_API_PLATFORM.md` |
| PR-17 | 企业初始化中心（#78） | 22 步向导、真实数据检测、启用门禁、前端向导页 | 5 passed + `npm run build` + `PRO_ERP_SETUP_CENTER.md` |

---

## 2. 能力落地概览

| 能力域 | 状态 | 说明 |
|---|---|---|
| 销售/采购/仓储/生产闭环 | 已完成 | 单据状态机、库存引擎、审批与快照 |
| 质量与库存联动 | 已完成 | IQC 冻结、NCR 处置、精确解冻 |
| 财务精度 | 已完成（写入按分舍入） | 110 个金额列写入前统一舍入，提供体检与 dry-run 规整；数据库列仍 Float（见 §5） |
| 单据与打印 | 已完成 | 模板版本、批量打印、幂等生成 |
| 权限与数据范围 | 已完成（含报表与单据价格） | 声明式权限 + 路由审计门禁 + 报表范围对拍 + 成交价脱敏；应收应付字段级脱敏仍待做 |
| AI 经营中心 | 已完成（查询与草稿） | 范围过滤、越权审计、补货转采购/生产草稿 |
| 可靠性 | 已完成（8 类检测） | 只读检测、人工处理、不自动改数据 |
| UI/UX 与移动端 | 已完成（核心场景） | 统一抽屉、页内标签、手机 6 入口；其余页面逐步迁移 |
| 开放 API | 已完成（只读 + 写入草稿 + Webhook） | API Key/scope/限流/有效期/IP、写入幂等、Webhook 签名重试；管理界面未做 |
| 企业初始化 | 已完成（向导与门禁） | 22 步、真实数据检测、期初确认门禁、前端向导页 |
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
- 开放 API：`test_pr13_open_api.py` 覆盖鉴权、scope、限流、停用、轮换；`test_pr16_open_api_platform.py` 覆盖写入幂等、有效期/IP 白名单、Webhook 签名与死信；
- 权限收口：`test_pr14_access_hardening.py` 覆盖单据关联写权限、报表 own 范围对拍、成交价脱敏；
- 金额精度：`test_pr15_money_precision.py` 覆盖金额列登记、写入按分舍入、历史尾差体检与确认后规整；
- 企业初始化：`test_pr17_setup_center.py` 覆盖 22 步检测、人工确认与启用门禁；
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
| `PRO_ERP_EXTENSIONS.md` | 开放 API 只读 v1 与未实现扩展项 |
| `PRO_ERP_ACCESS_HARDENING.md` | 单据关联权限、报表数据范围、成交价脱敏 |
| `PRO_ERP_MONEY_PRECISION.md` | 110 个金额列清单、写入舍入、体检与规整 |
| `PRO_ERP_OPEN_API_PLATFORM.md` | 写入 API、API 管理中心、Webhook |
| `PRO_ERP_SETUP_CENTER.md` | 22 步初始化向导与启用门禁 |
| `PRO_ERP_E2E_ACCEPTANCE_REPORT.md` | 端到端验收与限制 |

---

## 5. 未实现与遗留限制（不计入完成项）

| # | 事项 | 影响 | 计划 |
|---|---|---|---|
| 1 | 金额列仍 `Float`，未迁移 `Numeric` | 存储层只保证 2 位小数，>15 位有效数字的理论误差仍在；AI 计费 3 列按例外保留高精度 | 独立迁移 PR：重建表 + 全量对拍 + 回滚脚本，建议随 PostgreSQL 一起切 `NUMERIC(18,4)` |
| 2 | 应收/应付明细、银行账户列表未逐字段接入字段权限 | 字段级脱敏不完整（销售/采购单据成交价已脱敏） | 与前端「无权限」占位联动 |
| 3 | 财务类报表（账龄、总账）未接 `data_scope_rules` | 销售/采购/生产/综合报表已对拍，财务报表仍只靠端点权限 | 与权限矩阵共用夹具统一验证 |
| 4 | 其余单据页仍用各自详情抽屉 | 交互不统一，但功能完整 | 按 `PRO_ERP_UI_UX_MOBILE.md` §5 逐页迁移 |
| 5 | HR / 固定资产 / 预算 / 项目管理 / 多币种 | 未实现（P2） | 需先出领域模型与业务需求分析再开发 |
| 6 | 开放 API 无管理界面；限流与 Webhook 投递为进程内/同步 | 多实例额度放大；订阅端慢会拖慢建单响应 | 前端「开放 API 中心」页 + 异步投递队列 + Redis 限流 |
| 7 | 开放 API 写入仅覆盖销售/采购订单草稿 | 出入库、生产工单、应收应付写入未开放 | 按场景评估，必须复用审批与幂等 |
| 8 | AI 对话链路未做逐工具 E2E；未接真实模型 | 对话侧行为未端到端验证 | 增加对话级 E2E（模型替身） |
| 9 | E2E 仅 Chromium、仅 390×844 一档手机 | 跨浏览器/机型未验证 | 补 WebKit/Firefox 与平板视口 |
| 10 | 初始化向导内不做逐步入库表单、无企业档案表 | 每步跳转既有页面；企业名称/税号未建模 | 需要时新增 `company_profile` 与向导内嵌导入 |
| 11 | 多实例权限一致性靠「每次请求读库」 | 无缓存一致性风险，但每次请求多几次查询 | 如引入缓存，需权限版本号强校验 |
| 12 | WMS 高级作业（波次拣货、PDA、指定批次出库）与 MES 工艺路线/设备 OEE | 未实现，当前为批次+FEFO 与工单级执行 | 复用统一库存与生产服务，按独立 PR 分批 |

---

## 6. 发布前检查清单

1. `backend`：`python -m pytest -q` 全绿；升级前 `ensure_schema()` 会做幂等补列，建议先备份 SQLite 文件；
2. `frontend`：`npm run build` 成功，Win7/Chromium 108 构建任务通过；
3. 端到端：`npx playwright test` 6 个 spec 全绿；
4. 权限：用销售/仓管/财务账号各走一遍菜单与直调接口，确认 403 符合预期；
5. 打印：至少用一台真实打印机验证一类单据套打；
6. 开放 API：如启用，先在管理接口创建客户端并轮换一次密钥，确认旧密钥失效；写入接口必须带 `Idempotency-Key`；
7. 金额：升级后先调 `GET /api/finance/precision/audit?only_issues=true`，确认历史尾差为 0 再开放录入；
8. 初始化：新企业按「系统设置 → 企业初始化向导」逐项确认，期初未确认前不要点「正式启用」。

---

## 7. 结论

任务书的核心业务闭环、权限与审计、财务精度、质量联动、打印、UI/移动端、AI 数据范围、可靠性检测、
开放 API（只读 + 写入草稿 + Webhook）与企业初始化中心均已落地并有可复现证据。

本轮（PR-14～PR-17）补齐了四类此前的「已登记缺口」：单据关联写权限与报表数据范围、金额写入按分舍入、
开放 API 写入与 Webhook、22 步初始化向导与启用门禁。

§5 的 12 项遗留问题如实登记：其中金额 `Numeric` 迁移、财务报表范围对拍、应收应付字段级脱敏、
开放 API 管理界面属于发布前建议优先处理项；WMS 高级作业、MES 工艺路线/设备、HR/资产/预算/项目/多币种
属于后续批次，未计入完成项。
