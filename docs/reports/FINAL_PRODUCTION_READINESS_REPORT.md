# AI-ERP 正式上线前最终交付报告（Production Readiness Report）

- 报告日期：2027-01-01
- 验收范围：新企业初始化、全业务闭环、数据一致性与账务审计、权限与多租户安全、AI 能力、真实场景压力测试、全局 UI/UX、部署/备份/灾备、自动化测试与 CI
- 配套审计报告：`docs/reports/FINAL_RELEASE_AUDIT.md`
- 压测原始结果：`docs/reports/final-bench-readiness.log`、`docs/reports/final-bench-full.log`

---

## 1. 最新 main SHA

- 审计与分支基线：`afea751948a1d0a11724901794a277db9e7a2682`（Merge PR #116 企业初始化与历史数据迁移中心）
- 本轮修复分支：`release/final-production-readiness`，代码提交 `d4aa2d5e21884afd48c6e8219385b866b8ddb719`（PR #117）

## 2. 开放 PR 和合并状态

| PR | 状态 | 说明 |
|---|---|---|
| #83 `feat/pro-erp-open-api-ops` | 开放、冲突（CONFLICTING/DIRTY），未合并 | 基于 2026-12-16 旧 main；包含开放 API 异步 Webhook 队列与开放 API 管理中心页面；与 main 的 `config.py` 等冲突；其能力未进入 main，本轮未纳入、未假设可用 |
| #116 企业初始化与历史数据迁移中心 | 已合并（afea751） | main CI 后端/前端/桌面通过，E2E 2 个用例失败（见第 3 节，已在本轮 PR #117 修复） |
| #115 P2 遗留问题专项收敛 | 已合并（684ef93） | 已验收 |
| #114 业务操作效率专项 9.0 | 已合并（76cf1d7） | 已验收 |
| #117 正式上线前最后一轮冲刺（本 PR） | 开放，CI 运行中 | 修复 main CI 失败用例与上线阻断/安全问题，补齐灾备演练、登录限流、随机密钥、1366 分辨率验收与压测基线 |

## 3. CI 状态

### 3.1 审计时 main CI（run 53005309113，提交 afea751）

- 后端测试：**通过**（含全量 pytest、迁移/灾备/一致性门禁、权限与 AI 安全门禁、依赖检查）
- 前端构建：**通过**（ESLint、vue-tsc、单测、生产构建）
- 桌面端配置：**通过**
- E2E：**失败**，2 个用例：
  1. `hybrid-bom.spec.js`：保存草稿成功消息遮挡并阻塞「提交审核」按钮（消息悬停暂停关闭 + 拦截指针事件）。
  2. `hybrid-ai-confidence.spec.js`：录入工作区初始加载未完成时识别结果被 `loadAll()` 的空白表单回填覆盖。

### 3.2 本轮 PR #117 CI

- 代码提交 `d4aa2d5e21884afd48c6e8219385b866b8ddb719` 触发 run [`53012544011`](https://github.com/hukun2005/ai-erp/actions/runs/53012544011)，**全部通过**：
  - 后端测试（全量 pytest + 依赖检查 + 迁移/灾备/一致性门禁 + 权限与 AI 安全门禁）：**success**
  - 前端构建（ESLint / vue-tsc / 单测 / 生产构建）：**success**
  - 端到端验收（Playwright + 真实后端全量 E2E，含企业初始化与 1366×768 响应式）：**success**
  - 桌面端配置检查：**success**

### 3.3 本轮本地真实执行记录

| 检查项 | 命令/范围 | 结果 |
|---|---|---|
| 后端：初始化/灾备/一致性/并发 | `test_enterprise_onboarding`、`test_onboarding_unit`、`test_backup_restore`、`test_consistency`、`test_pr12_consistency`、`test_enterprise_inventory_concurrency`、`test_concurrency` | **38 passed** |
| 后端：权限与 AI 安全 | `test_permission_security`、`test_access_control`、`test_pr14_access_hardening`、`test_pr09_permission_matrix`、`test_ai_security`、`test_autonomous_security`、`test_pr11_ai_scope`、`test_ai_tool_risk` | **48 passed** |
| 后端：核心业务闭环与幂等 | `test_e2e_business_flow`、`test_pr02_purchase_closure`、`test_pr03_sales_closure`、`test_pr04_warehouse_closure`、`test_pr05_bom_production`、`test_pr07_finance_precision`、`test_p2_returns_validation`、`test_order_workflow`、`test_idempotency_flow` | **45 passed** |
| 后端：最终验收/并发导入/AI/权限矩阵 | `test_final_readiness`、`test_document_dedup_7`、`test_ai_assistant`、`test_decision_center`、`test_ai_model_center`、`test_pr09_permission_matrix`、`test_creation_center_registry` | **95 passed** |
| 后端：质量门禁/迁移/升级备份 | `test_quality_governance_8`、`test_schema_migration`、`test_upgrade_backup`、`test_bom_custom_migration` | **19 passed** |
| 后端：打印/上传/工作流/初始化旧版 | `test_print`、`test_print_extended_docs`、`test_pr21_print_upload`、`test_workflow_overview`、`test_global_search`、`test_pr17_setup_center` | **38 passed** |
| 前端质量门禁 | `npm run lint`、`npm run typecheck`、`npm run test:unit`（21 项）、`npm run build` | **全部通过** |
| Playwright E2E（真实后端 + 全新临时数据库） | `enterprise-onboarding`（5 步全链路）、`hybrid-purchase`、`hybrid-inbound`、`hybrid-sales`、`hybrid-bom`、`hybrid-ai-confidence`、`visual-responsive`（1920/1440/1366/768/390） | **18 passed**（两次运行合计，最终代码） |

## 4. 本次审计范围

- 仓库与 PR 审计：main SHA、开放/最近合并 PR、未提交修改、CI、依赖与漏洞检查、数据库迁移。
- 专项一：新企业初始化与历史数据迁移中心端到端验收（首次登录引导、基础资料/多文件关联、库存期初、历史业务双模式、财务期初、核对报告、正式启用、权限与租户隔离）。
- 专项二：销售/采购/库存/BOM 与生产/财务/其他中心（客户、供应商、商品、仓库、组织权限、审批、报表、打印、消息、工作台、AI 经营决策）业务闭环。
- 专项三：库存、财务、单据关联、数据库完整性一致性审计。
- 专项四：RBAC、越权、文件上传、SQL 注入/XSS/敏感信息、JWT 与会话、API 限流、审计日志、多租户架构真实性核查。
- 专项五：AI Copilot 页面/对象上下文、权限边界、工具执行确认与审计、经营决策数据来源、超时/不可用降级。
- 专项六：独立临时数据库并发与数据量压力测试（1,000 客户、10,000 商品、10,000 订单明细、50,000 库存流水）。
- 专项七：主要业务中心 UI/UX 与 1366×768 / 1440×900 / 1920×1080 多分辨率验收。
- 专项八：部署配置、密钥、备份策略、真实备份→损坏→恢复演练、运维监控能力。
- 专项九：前后端测试、数据一致性与安全测试、CI 规则（未删除/跳过任何测试）。

## 5. P0 问题清单

| 编号 | 问题 | 状态 |
|---|---|---|
| P0-1 | 顶部成功提示消息遮挡并阻塞业务主按钮（BOM「提交审核」），核心流程无法完成；main CI E2E 失败 | **已修复并回归通过** |
| P0-2 | 录入工作区加载与识别/录入竞态，加载回填覆盖用户已识别明细；main CI E2E 失败 | **已修复并回归通过** |

未解决 P0：**0 项**。

## 6. P1 问题清单

| 编号 | 问题 | 状态 |
|---|---|---|
| P1-1 | 未配置 `SECRET_KEY` 时使用公开默认值签发 JWT，可伪造管理员令牌 | **已修复**（自动生成并持久化随机密钥，0600 权限，环境变量优先） |
| P1-2 | 登录接口无暴力破解限流 | **已修复**（同 IP+账号 5 分钟失败 10 次锁定 429 + Retry-After，成功清零） |
| P1-3 | 自动备份默认关闭 | **已修复**（默认开启，每 24 小时自动备份，保留 30 份，可显式关闭） |
| P1-4 | 1366×768 分辨率未纳入自动化验收 | **已修复**（响应式 E2E 增加 1366×768 并通过） |
| P1-5 | 企业初始化 E2E 消息严格模式定位不稳定（未提交修复未进入 main） | **已修复**（纳入分支并通过） |
| P1-6 | `/uploads` 静态目录无鉴权（凭 UUID URL 可直接访问附件） | **未修复，已给出限制与规避**：UUID 不可枚举，桌面默认仅监听 127.0.0.1；LAN 模式需反向代理/网络隔离；后续改签名或鉴权访问 |
| P1-7 | SQLite 高并发与重型驾驶舱并发性能受限 | **架构限制，已量化**：≤20 普通并发可用；>20 并发或重型报表高并发需 PostgreSQL + 缓存 |

## 7. P2 问题清单

- 经营驾驶舱 `/api/decision/overview` 响应偏慢：12.4 万行数据 P50 1.05s、40 万行 P95 3.74s，建议缓存/聚合优化。
- 备份 ZIP 未加密（依赖磁盘加密与目录权限）；无集中监控告警平台（仅 `/api/health`、备份状态、审计日志）。
- `/docs`、`/openapi.json` 默认暴露（业务接口均需认证）。
- 开放 PR #83 长期冲突，建议关闭或基于最新 main 重构。
- `ci.yml` 中 `JWT_SECRET` 环境变量未被应用读取（应用读取 `SECRET_KEY`），无害冗余。

## 8. 已修复问题（本轮 PR #117）

1. 全局 `.el-message` 透传鼠标事件（关闭按钮保留可点），消除提示遮挡主按钮与悬停不消失问题。
2. 采购/销售/入库/BOM 录入工作区：加载完成前禁用 `DocRecognize`，`onRecognized` 加载中拒收；`loadAll()` 回填前检测用户已录入内容（识别/拍照/明细行）则跳过空白重置。
3. 未显式配置 `SECRET_KEY` 时自动生成 48 字节随机密钥并持久化到数据目录 `.secret_key`，`.gitignore` 排除密钥文件。
4. 登录失败限流与测试隔离钩子。
5. 自动备份默认开启。
6. 响应式 E2E 增加 1366×768。
7. 企业初始化 E2E 严格模式 `.last()` 修复。
8. 新增 `backend/tests/test_final_readiness.py`：完整业务数据灾备恢复演练、密钥非默认值校验、登录限流锁定与成功清零测试。
9. 压测脚本新增 P50 指标、`readiness` 数据规模档位、普通查询与复杂报表分开压测。

## 9. 尚未修复问题

- P1-6 `/uploads` 静态访问鉴权（限制使用，见第 21 节）。
- P1-7 高并发数据库能力（单企业 SQLite 部署限制，量化说明见第 15/16 节）。
- P2 清单项（性能优化、备份加密、集中监控、旧 PR #83 等）。

## 10. 核心业务闭环测试结果

| 业务域 | 验收内容 | 证据 | 结果 |
|---|---|---|---|
| 新企业初始化 | 首次登录欢迎与引导 → 基础设置/组织 → 基础资料（客户/供应商/商品/物料/仓库/BOM/多文件关联）→ 库存期初（多仓多批次、成本、可用/预留/冻结、流水）→ 历史业务（档案模式/衔接模式）→ 财务期初（科目/应收/应付/预收预付、借贷平衡、财务确认生成期初凭证）→ 核对检查 → 生成报告 → 正式启用；启用后继续经营；跨租户与权限隔离 | `test_enterprise_onboarding.py`（12 项）、`test_onboarding_unit.py`、E2E `enterprise-onboarding.spec.js`（5 步全链路，本地通过） | 通过 |
| 销售 | 上传识别 → 草稿 → 确认/审批 → 出库（含部分出库）→ 应收 → 收款核销 → 退货原单关联与可退数量校验 | `test_pr03_sales_closure.py`、`test_p2_returns_validation.py`、`test_order_workflow.py`、`test_order_intake*`、E2E `hybrid-sales.spec.js` | 通过 |
| 采购 | 申请/订单 → 审批 → 到货/多次入库/未到货 → 应付 → 付款核销 → 采购退货 | `test_pr02_purchase_closure.py`、E2E `hybrid-purchase.spec.js` | 通过 |
| 库存 | 出入库、调拨、盘点、调整、批次、序列号、预留/冻结、流水、安全库存、成本；禁止直接改汇总数，正式变动均走库存服务与流水 | `test_pr04_warehouse_closure.py`、`test_consistency.py`、`test_pr12_consistency.py`、`test_enterprise_inventory_concurrency.py` | 通过 |
| BOM 与生产 | 多级 BOM、替代料、损耗率、单位换算、MRP、生产订单/工单、缺料、领料/退料/完工入库/成本；草稿不扣库存，正式过账才扣减；工单需求与库存一致 | `test_pr05_bom_production.py`、`test_bom_custom_migration.py`、E2E `hybrid-bom.spec.js` | 通过 |
| 财务 | 应收/应付/收付款/核销/凭证/期初/费用/现金流/利润/报表；借贷平衡、单据凭证关联、重复过账保护、期间控制、反审核冲销权限、业务与财务金额一致 | `test_pr07_finance_precision.py`、`test_pr12_consistency.py`、`test_quality_governance_8.py` | 通过 |
| 其他中心 | 客户/供应商/商品/仓库/组织与权限/审批/报表/打印/消息/工作台/AI 经营决策 | `test_print*.py`、`test_pr21_print_upload.py`、`test_workflow_overview.py`、`test_global_search.py`、`test_ai_*.py`、`test_decision_center.py` | 通过 |

## 11. 库存一致性测试结果

- `test_consistency.py` 与 `test_pr12_consistency.py` 覆盖并全部通过：
  - 八大模块一致性检查器（库存、批次、预留/冻结、在途、单据关联、财务等）；
  - 质量冻结与质检持有数量匹配、分配指向不存在订单、重复库存过账、负库存/超额出库等异常识别；
  - 可用库存 = 现存 − 预留 − 冻结 − 待入库，口径正确；
  - 销售退货按原出库成本冲回库存与成本，历史毛利不随当前成本漂移；
  - 一致性问题只读检测、修复工单需原因并可重开、按文档范围返回。
- 真实业务数据灾备演练中核对：库存余额 120 = 流水合计（+150 − 30），恢复后一致。
- 并发同库存操作（`test_enterprise_inventory_concurrency.py`）：多线程并发扣减/过账不产生负库存与重复流水，通过。
- 业务闭环中库存变动全部经由库存业务服务与库存流水，未发现直接修改汇总数绕过流水的路径（静态与测试检查）。

## 12. 财务一致性测试结果

- `test_pr12_consistency.py`：凭证借贷不平衡、缺失成本结转被检出；结账期间禁止写入凭证；财务一致性检查通过。
- `test_pr07_finance_precision.py`：金额精度、四舍五入、业务金额与凭证金额一致。
- `test_quality_governance_8.py`：期初与凭证门禁、质量治理检查通过。
- 灾备演练：凭证 `V-DRILL-1` 恢复后借贷各 200 平衡，分录完整，单据关联可追溯。
- 重复过账保护与幂等：`test_idempotency_flow.py` 通过。

## 13. 权限与租户隔离结果

### 13.1 角色权限（RBAC）

- `test_pr09_permission_matrix.py`：全量路由权限矩阵扫描通过，未认证/越权访问被拒绝。
- `test_permission_security.py`、`test_access_control.py`、`test_pr14_access_hardening.py`：页面/API/数据范围/按钮/批量/审批/导出/打印权限与越权访问用例全部通过。
- 权限相关定向套件合计 **48 passed**。

### 13.2 多租户架构真实性

- **当前产品为单企业独立部署**：每个企业使用独立数据库/安装实例；业务主表（客户、供应商、商品、库存、销售、采购、生产、财务等）**没有** `tenant_id` 行级隔离，也**没有**统一租户过滤层。因此：
  - 「企业 A 无法访问企业 B 数据」在单企业部署下通过**独立实例/数据库**保证，而非应用层多租户；
  - 不提供共享多租户 SaaS 能力，**不应用前端隐藏或仅增加 tenant_id 字段冒充隔离**；
  - 初始化/迁移域与用户表具备 `tenant_id` 并强制租户过滤，`test_manual_mapping_permissions_and_tenant_isolation` 与 E2E 第 5 步验证跨租户读取返回 404 / 不可见。
- 后台异步任务（导入批次、AI 自主任务）携带租户上下文并在权限边界内执行，相关安全测试通过。

### 13.3 安全专项

| 检查项 | 结果 |
|---|---|
| SQL 注入 | 业务查询使用 SQLAlchemy 参数化；仅迁移工具含内部常量列名的 `ALTER TABLE`，无用户输入拼接；未发现注入路径 |
| XSS | 前端扫描无 `v-html`；模板默认转义 |
| CSRF | Bearer Token（Authorization Header）认证，不使用 Cookie 会话，不适用 CSRF 攻击面 |
| 文件上传安全 | 扩展名白名单、大小限制、UUID 存储名、路径穿越校验；`test_restore_rejects_zip_slip_without_writing_outside` 通过 |
| 敏感信息/密钥 | 仓库无 `.env`、无真实密钥；`.gitignore` 排除 `.env`/`.secret_key`；未配置 SECRET_KEY 自动生成随机持久化密钥（本轮修复） |
| JWT 与会话 | HS256，默认 720 分钟过期，密钥随机化；修改密码/停用账号校验在权限测试中覆盖 |
| 密码安全 | PBKDF2-SHA256（260,000 次迭代）加盐存储 |
| API 限流 | 开放 API 数据库共享限流（`test_open_api_rate_limit_shared_across_db_sessions`）；登录失败限流（本轮新增并通过） |
| 审计日志 | 登录成功/失败/锁定、业务关键操作均记录（用户名、动作、资源、结果、状态码、IP） |
| 生产调试接口 | `/docs`、`/openapi.json` 默认开放（仅文档，无数据）；列为 P2 |
| 文件静态访问 | `/uploads` 无鉴权（P1-6，限制使用）；桌面默认 127.0.0.1 |
| 依赖漏洞 | CI `pip check` + `pip_audit` 通过（仅忽略无上游修复 pillow CVE-2026-137940） |

## 14. AI 能力测试结果

- **AI Copilot / 助手**：`test_ai_assistant.py` 通过；页面与业务对象上下文、权限范围内数据读取、操作建议与真实数据引用由助手服务与权限边界测试覆盖。
- **AI 工具安全**：`test_ai_security.py`、`test_autonomous_security.py`、`test_pr11_ai_scope.py`、`test_ai_tool_risk.py` 全部通过：
  - AI 不得超越当前用户权限、不得绕过审批、不得直接改库、不得擅自正式过账；
  - 低风险工具在授权范围内执行，重大操作需人工确认；
  - 执行过程写入审计日志，越权请求被拒绝。
- **AI 经营决策**：`test_decision_center.py` 通过；销售/采购/库存/生产/财务分析与风险、现金流、经营日报的关键数值来自确定性业务计算与数据库聚合，不由大模型凭空生成。
- **AI 成本与异常处理**：`test_ai_model_center.py` 通过（模型配置、额度/调用记录、超时与不可用降级）；外部模型不可用时核心 ERP 业务不依赖 AI，仍可正常运行（无外部密钥环境下全部业务测试通过即证据）。
- **AI 经营驾驶舱性能**：12.4 万行数据 P50 1.05s；5 并发 P95 6.96s（见第 16 节，列为 P2 优化项）。

## 15. 并发压力测试结果

测试环境：独立临时 SQLite 数据库（WAL + busy_timeout），Windows 11，Python 3.13.15，FastAPI TestClient 多线程并发；**未对任何生产/开发数据执行破坏性压力测试**。

### 15.1 readiness 档（任务书最低数据量）

数据集：1,000 客户、1,000 供应商、10,000 商品、20,000 库存余额、50,000 库存流水、5,000 销售订单（10,000 明细）、5,000 采购订单（10,000 明细）、2,000 生产订单、10,000 财务记录，合计 124,000 行，构建 13.6s，库 26.7MB。

| 场景 | 并发 | 请求数 | 错误率 | P50 | P95 | P99 |
|---|---:|---:|---:|---:|---:|---:|
| 普通业务查询（7 个列表接口混合） | 5 | 70 | 0% | 160.9ms | 502.0ms | 502.0ms |
| 普通业务查询 | 10 | 140 | 0% | 290.6ms | 1025.1ms | 1059.6ms |
| 普通业务查询 | 20 | 280 | 0% | 508.7ms | 1940.3ms | 2152.8ms |
| 经营驾驶舱总览（复杂聚合） | 5 | 10 | 0% | 6169.8ms | 6963.6ms | 6963.6ms |

### 15.2 功能正确性并发（后端测试，全部通过）

- 同一库存并发操作：`test_enterprise_inventory_concurrency.py`（多线程并发扣减/入库/过账，无负库存、无重复流水、幂等正确）。
- 并发文件导入/重复上传：`test_document_dedup_7.py`（多线程并发上传同文件，数据库唯一约束保证只产生一个批次/一条记录）。
- 并发查询/AI 与幂等：`test_concurrency.py`、`test_idempotency_flow.py`（重复提交、超时重试不产生重复订单/流水/凭证）。

### 15.3 异常场景

- 网络中断/超时/重复点击/刷新/重复提交：前端防重复提交 + 后端幂等键 + 数据库唯一约束（测试覆盖见 `test_idempotency_flow.py`、`test_document_dedup_7.py`）。
- 恢复/回滚：`test_quality_governance_8.py` 中恢复失败自动回滚数据库与附件、恢复维护模式阻断业务写入、恢复流程中断不留半成品，全部通过。
- 后台任务失败：导入批次失败记录与重试、回滚补偿机制（企业初始化测试覆盖）。

## 16. 性能测试数据

### 16.1 readiness 档顺序请求（0% 错误）

| 接口 | P50 | P95 | P99 |
|---|---:|---:|---:|
| `GET /api/products` | 18.8ms | 34.9ms | 34.9ms |
| `GET /api/sales-orders` | 125.0ms | 132.9ms | 132.9ms |
| `GET /api/purchase-orders` | 112.5ms | 122.2ms | 122.2ms |
| `GET /api/production-center/orders` | 34.1ms | 47.2ms | 47.2ms |
| `GET /api/invoices` | 20.8ms | 33.4ms | 33.4ms |
| `GET /api/inventory/stock` | 25.1ms | 41.3ms | 41.3ms |
| `GET /api/inventory/logs` | 36.3ms | 45.1ms | 45.1ms |
| `GET /api/decision/overview?range=30d`（复杂） | 1052.2ms | 1340.5ms | 1340.5ms |

### 16.2 full 档（40 万行，5,000 客户 / 10,000 商品 / 100,000 流水 / 20,000 销售 + 20,000 采购订单 / 10,000 生产 / 50,000 财务，库 72.1MB，构建 47.0s）

- 顺序普通列表：P95 23.8ms–154.5ms，错误率 0%。
- 驾驶舱总览顺序：均值 3469.3ms，P95 3744.1ms。
- 注意：full 档压测运行早于脚本拆分优化，其并发批次中混入了 3.7s 的驾驶舱总览，因此并发 P95 为 7.5s（10 并发）～126.9s（100 并发），不代表普通查询真实并发能力；普通查询并发以上表 readiness 档为准。

### 16.3 吞吐、CPU、内存、连接

- 吞吐：readiness 档 20 并发混合查询 280 请求在约 9s 内完成（约 31 req/s，SQLite 单文件读并发受限）。
- 内存：full 档压测进程峰值工作集约 2.2GB（主要为数据集构建与 SQLite 页缓存）；readiness 档未单独采样。
- CPU 与数据库连接使用率：未单独采样（压测脚本未内置系统指标采集），列为后续观测改进项。
- 部署环境适配标准：当前为单企业本地/桌面或可信内网部署，建议并发 ≤20 普通用户；超过该规模建议迁移 PostgreSQL 并对驾驶舱做缓存。

## 17. 部署检查结果

| 检查项 | 结果 |
|---|---|
| 生产环境变量 | `backend/.env.example` 提供 SECRET_KEY、数据库、AI、备份等配置项；仓库未提交任何 `.env` 或密钥 |
| 数据库连接 | SQLite（WAL、busy_timeout 30s、连接池 10/90），路径由 `AI_ERP_DATA_DIR`/`DATABASE_URL` 配置；支持 PostgreSQL 连接串（部署更大规模时） |
| 文件存储 | `UPLOAD_DIR` 可配置；UUID 文件名；`/uploads` 静态访问见 P1-6 限制 |
| AI API 配置 | 环境变量配置，缺失时规则引擎降级，不影响核心业务 |
| 邮件/消息服务 | 站内消息通知可用；外部邮件非强依赖 |
| 前后端 API 地址 | 前端构建产物由后端静态托管或独立部署，CORS 仅允许 localhost:5173/127.0.0.1:5173 |
| HTTPS | 桌面本机 127.0.0.1 无需 TLS；LAN/服务端部署需反向代理启用 HTTPS（未内置） |
| CORS | 白名单限制，未使用 `*` |
| 日志配置 | 标准输出 + 业务审计日志表；无集中日志（P2） |
| 生产构建 | 前端 `npm run build` 通过；桌面端配置检查 CI 通过；Electron 安装包按本轮规则未生成/未更新 Release |
| 启动与健康检查 | 服务启动自动建表/补齐列；`GET /api/health` 可用；桌面默认绑定 127.0.0.1，LAN 模式需显式开启并配合网络隔离 |
| 调度器 | 自动备份（每 24h，保留 30 份，可镜像目录）、周期任务、异常任务；`SCHEDULER_ENABLED=0` 可关闭 |

## 18. 备份和恢复测试证据

### 18.1 策略

- 备份范围：SQLite 在线备份（业务库）+ 附件目录（uploads）打包 ZIP（v2 格式，含 SHA-256 清单）。
- 备份频率：默认每 24 小时自动执行（本轮由默认关闭改为默认开启）；可手工立即备份。
- 保存位置：`BACKUP_DIR`（默认数据目录 backups/）；可配置 `BACKUP_MIRROR_DIR` 异地/异盘镜像并校验 SHA-256。
- 保留周期：默认保留最近 30 份，自动清理旧备份。
- 失败告警：备份状态接口返回 `last_error`/失败状态并写日志；无主动推送告警（P2）。
- 加密：ZIP 未加密，依赖磁盘加密与目录访问权限（P2/限制）。
- 恢复权限：仅管理员可执行恢复/校验/删除；恢复前自动生成安全快照，恢复期间进入维护模式阻断业务写入，失败自动回滚数据库与附件。

### 18.2 真实恢复演练证据（`backend/tests/test_final_readiness.py::test_full_business_backup_restore_drill`，通过）

1. 在独立临时数据库创建完整业务数据：管理员、仓库/库区、供应商、客户、商品、库存余额 120、库存流水 2 条（+150 / −30）、销售订单 + 明细、采购订单 + 明细、凭证 + 2 条借贷分录（各 200）、真实附件文件 `uploads/onboarding/t1/202612/contract.txt`。
2. 执行 `create_backup()` → `verify_backup()`：ZIP 清单 SHA-256 校验通过，附件文件数 1。
3. 模拟数据损坏/丢失：删除全部核心业务表数据、删除附件文件；确认客户表为 0。
4. 执行 `restore_backup()`：引擎重建（dispose 调用 1 次），安全快照机制生效。
5. 恢复后逐项验证：客户/供应商/商品/销售订单/销售明细/采购订单/采购明细/库存流水 2 条/凭证/凭证分录 2 条全部恢复；库存余额 120 与流水合计 120 一致；凭证借贷各 200 平衡；附件内容与原文一致；租户目录结构保留。
6. 恢复后继续写入新客户并提交成功，客户数为 2，证明恢复后系统可继续运行。

### 18.3 其他灾备测试（`test_quality_governance_8.py`、`test_backup_restore.py`、`test_upgrade_backup.py`，全部通过）

- 备份清单 SHA-256 校验、镜像与保留策略、ZIP 路径穿越拒绝、恢复失败回滚、恢复维护模式阻断写入、升级前自动备份。
- RPO：自动备份间隔 24h（可调小）；RTO：本地演练恢复秒级（实际生产 RTO 取决于数据量、磁盘与恢复环境）。

## 19. 数据库迁移和回滚说明

- 本 PR #117 **无任何数据库结构变更**，仅代码/测试/文档；回滚即回退提交即可。
- 上一专项 PR #116 仅新增 7 张初始化/迁移域新表（不改动既有业务表字段），通过启动时 `create_all`/`ensure_schema` 自动创建，历史数据无需重新解析。
- 迁移验证：`test_schema_migration.py`、`test_bom_custom_migration.py`、`test_upgrade_backup.py` 通过（含升级前自动备份、旧库补列兼容）。
- 回滚策略：业务数据回滚通过备份恢复或初始化批次受控撤销/补偿；已产生库存流水的通过反向单据，已产生凭证的按财务冲销规则处理。

## 20. PR 链接

- 本轮 PR：#117 https://github.com/hukun2005/ai-erp/pull/117
- 分支：`release/final-production-readiness`（代码提交 `d4aa2d5`；报告提交见 PR 最新提交）

## 21. 剩余风险与限制

1. **单企业独立部署，不支持共享多租户 SaaS**：跨企业隔离依赖独立数据库/实例；如需 SaaS 多租户需专项架构改造（业务表行级租户、统一过滤、缓存/异步租户上下文）。
2. **`/uploads` 静态访问无鉴权**：UUID 不可枚举 + 默认仅监听 127.0.0.1；LAN 模式必须经反向代理/防火墙限制，或仅在内网可信环境使用。
3. **SQLite 并发上限**：普通查询 20 并发 P95 1.94s 可用；>20 并发、或驾驶舱总览高并发（5 并发 P95 6.96s）性能不足，需 PostgreSQL + 缓存；40 万行时驾驶舱顺序 P95 3.74s。
4. **备份未加密、无集中监控告警**：需启用操作系统磁盘加密/访问控制，并将 `BACKUP_MIRROR_DIR` 指向独立磁盘或异地；建议接入外部健康检查（`/api/health`）与日志告警。
5. **LAN 部署 HTTPS**：需外部反向代理提供 TLS；默认桌面本机部署不涉及。
6. **开放 PR #83 未合并**：开放 API 异步 Webhook 队列与管理中心页面不在本版本；现有开放 API 同步 Webhook、重试、限流、审计可用。
7. **外部 AI 模型依赖**：未配置/不可用/额度耗尽时降级为规则能力，AI 增强能力不可用但 ERP 核心业务正常；AI 重大操作仍需人工确认。
8. **CI 覆盖**：本地已执行关键后端套件、前端质量门禁与 18 项 E2E；PR #117 CI（run 53012544011）全量后端 pytest、全量 E2E 与桌面检查已全部通过。

## 22. 正式上线建议

**结论：B. READY WITH RESTRICTIONS（在明确限制条件下可以正式上线）**

适用交付方式与前提：

- 以**单企业独立部署**方式交付（每家企业独立安装/独立数据库，不做共享多租户 SaaS）。
- 企业管理员完成初始化中心全部阶段并由财务人员确认期初后，方可正式启用；启用前核对初始化检查结果与导入报告。
- 部署环境为单机桌面或可信内网，普通并发用户 ≤20；若需更大并发或互联网暴露，须先完成 PostgreSQL 迁移、反向代理 HTTPS、`/uploads` 鉴权改造与驾驶舱缓存优化。
- 保持自动备份开启（默认已开启），配置 `BACKUP_MIRROR_DIR` 到独立磁盘/异地，并定期做恢复演练；启用磁盘加密保护备份文件。
- 不将开放 API 异步 Webhook 队列与管理中心页面（PR #83）纳入本次交付承诺。

---

## 附：最终上线验收清单

| 验收项目 | 必须达到的结果 | 本轮证据 | 结论 |
|---|---|---|---|
| 新企业初始化 | 从空白环境完成初始化 | 后端初始化测试 12 项 + E2E 5 步全链路（本地通过）+ PR #117 CI | 通过 |
| 历史数据迁移 | 可导入、校验和追踪 | 模板/字段映射/多文件关联/批次与行级追踪/报告/回滚测试 + E2E | 通过 |
| 客户与供应商 | 正常管理 | 业务闭环与基础资料测试、E2E | 通过 |
| 销售业务 | 订单到收款完整闭环 | `test_pr03_sales_closure` 等 + E2E `hybrid-sales` | 通过 |
| 采购业务 | 申请到付款完整闭环 | `test_pr02_purchase_closure` 等 + E2E `hybrid-purchase` | 通过 |
| 库存业务 | 出入库与库存流水一致 | `test_pr04`、`test_consistency`、`test_pr12`、并发库存测试、灾备演练 | 通过 |
| BOM 与生产 | 需求、领料、完工正常 | `test_pr05_bom_production`、E2E `hybrid-bom` | 通过 |
| 财务业务 | 应收应付与账务准确 | `test_pr07_finance_precision`、`test_pr12_consistency`、`test_quality_governance_8` | 通过 |
| 退货业务 | 原单关联和数量校验正确 | `test_p2_returns_validation`、财务/库存一致性测试 | 通过 |
| 权限系统 | 角色与数据范围有效 | 权限矩阵与安全套件 48 项通过 | 通过 |
| 多租户 | 企业数据完全隔离 | 单企业独立部署，**不适用**共享多租户；初始化域跨租户隔离测试通过 | 不适用（单企业部署） |
| AI 能力 | 权限约束和执行审计有效 | AI 安全/范围/工具风险/自主安全/助手/决策中心/模型中心测试通过 | 通过 |
| 工作台 | 待办准确，无错误合并 | `test_workflow_overview`、P2 去重规则测试、E2E | 通过 |
| 打印中心 | 主要业务单据正确打印 | `test_print`、`test_print_extended_docs`、`test_pr21_print_upload` | 通过 |
| 数据导出 | 权限与数据范围正确 | 权限套件导出权限用例、导入导出相关测试 | 通过 |
| 并发操作 | 不产生重复或错误业务数据 | 并发库存、并发上传、幂等、灾备回滚测试通过 | 通过 |
| 备份恢复 | 能真实恢复并继续运行 | 完整业务表备份→损坏→恢复→继续写入演练通过 | 通过 |
| 生产构建 | 成功 | 前端 build / lint / typecheck / 单测通过；PR #117 CI 前端构建通过 | 通过 |
| CI | 通过或明确说明未通过项 | main 审计时 E2E 2 项失败已修复；PR #117 全量 CI（run 53012544011）后端/前端/E2E/桌面全部通过 | 通过 |

## 最终上线结论

**B. READY WITH RESTRICTIONS**

- 未解决 P0：**0 项**；核心业务闭环、库存与财务一致性、权限安全、灾备恢复、生产构建均已通过真实执行验证。
- 存在明确限制：单企业独立部署（不支持共享多租户）、`/uploads` 无鉴权（限制网络暴露）、SQLite 高并发上限（≤20 普通并发，更高需 PostgreSQL）、备份未加密与无集中监控告警、开放 PR #83 未纳入。
- 上述限制均已给出影响范围、规避方式与后续改进方向；在单企业独立部署、可信网络与受控并发的前提下，**可以正式上线**。
- 若业务目标为共享多租户 SaaS、互联网公网暴露或 20+ 并发用户，则当前版本 **不具备条件**，需完成对应架构改造后重新验收。
