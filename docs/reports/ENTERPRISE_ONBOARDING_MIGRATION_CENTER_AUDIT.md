# AI-ERP 企业初始化与历史数据迁移中心：仓库审计报告

- 审计日期：2026-12-31
- 审计基线：`main` 提交 `684ef9371120359e274d045774b29612d0e2e5a0`（P2 遗留问题专项合并后）
- 开发分支：`feature/enterprise-onboarding-migration-center`
- 审计范围：后端导入/OCR/AI/模板/批次/重复检测、多租户架构、权限与导航、前端入口与工作台。

## 1. 仓库状态与开放 PR

| 项目 | 审计结果 |
|---|---|
| 最新 main SHA | `684ef9371120359e274d045774b29612d0e2e5a0` |
| 工作区 | 审计开始时无未提交修改；新任务改动均在新分支 |
| 开放 PR | 仅 #83（open-api 平台相关，与本次任务无关），CI 状态成功 |
| 已有导入/迁移实现 | 初始化向导、数据交换、智能单据导入/OCR、AI 字段映射、重复单据识别、自动工作中心 |
| 本次约束 | 不重复开发已有 OCR/文档导入；不自动合并 PR；不更新 Release 或生成安装包；不执行 Win7/Chromium 108 专项 |

## 2. 已有能力清单与复用结论

### 2.1 可直接复用

| 能力 | 位置 | 复用方式 |
|---|---|---|
| 文件安全检查、类型识别、CSV 解码、文件名清理、SHA-256 指纹、上传大小限制 | `backend/app/services/doc_import/security.py` | 迁移上传直接调用 `detect_type`、`decode_csv`、`sha256_hex`、`DocumentRejected`，仅放行 `.xlsx` / `.csv` |
| 文档解析与字段映射思路 | `backend/app/services/doc_import/parsers.py`、`mapping.py` | 新增迁移专用流式解析器与规则+LLM 映射，复用 `ai_task_router.detached_available("ai.doc.map")` 与 `ai_legacy.post_chat` 模型调用通道 |
| 上传目录与文件路径管理 | `backend/app/services/doc_import/...`、`settings.UPLOAD_DIR` | 迁移文件存放在 `UPLOAD_DIR/onboarding/<tenant>/<batch_no>/`，保留原始文件 |
| 库存正式服务 | `backend/app/services/stock.py` | 期初库存调用 `apply_stock_change` 生成库存流水，并写入 `StockReservation`；不直接改库存汇总表 |
| 财务正式服务与科目 | `backend/app/services/gl.py`、`Account` / `Voucher` / `VoucherLine` | 新增期初凭证过账与冲销函数，复用 `seed_accounts`、期间校验、借贷平衡与凭证表 |
| 已有基础资料导入 | `backend/app/services/exchange.py`、`routers/data_exchange.py`、`DataExchange.vue` | 保留原入口与功能；新中心提供企业级批次、预览、幂等、回滚与多业务迁移，不删除旧能力 |
| 旧初始化向导 | `backend/app/services/setup_center.py`、`routers/setup_center.py`、`SetupCenter.vue` | 保留 22 步初始化向导；新中心为独立一级能力，并在侧边提供旧向导入口 |
| 业务模型 | `backend/app/models.py` | 客户、供应商、商品、BOM、替代料、仓库、库位、销售/采购/生产订单、库存余额/流水/预留、期初余额等 |
| 权限与导航自动映射 | `permissions.py`、`nav.py`、`nav_mapping.py`、`deps.py` | 新增 8 个 onboarding 权限并纳入菜单/业务中心映射与中文标签 |

### 2.2 审计确认的缺失能力（本次新增）

1. 独立的企业初始化状态机、状态流转日志、首次登录引导与初始化报告。
2. 企业级迁移批次（批次 ID、租户、操作人、文件指纹、类型、数据模式、进度、成功/失败/跳过、错误、状态）。
3. 标准迁移模板中心（19 类模板、版本、字段说明、示例、依赖、注意事项）。
4. 文件上传 → 类型/表头识别 → 字段映射 → 保存点预览校验 → 正式导入 → 失败行/错误报告 → 中断恢复 → 受控回滚 的统一引擎。
5. 多文件关联识别与 AI 迁移计划（依赖顺序、缺失资料、重复资料、异常、风险、处理步骤）。
6. 历史档案模式与业务衔接模式分离。
7. 库存期初正式业务服务衔接（期初流水、冻结、预留、成本校验、重复保护、反向回滚）。
8. 财务期初草稿 → 借贷平衡 → 财务权限确认 → 正式期初凭证 → 冲销回滚。
9. 迁移批次幂等、文件指纹与业务唯一键联合去重、请求键幂等与并发唯一约束。
10. 按租户隔离的初始化状态、批次、文件路径、映射方案、科目期初、历史档案记录。

## 3. 多租户架构专项审计结论

### 3.1 现状

- 系统当前定位为**单企业部署**：`backend/app/database.py` 注释明确单租户部署；业务主表（客户、供应商、商品、库存、销售、采购、生产、财务等）没有 `tenant_id` 字段，也没有统一的行级租户过滤。
- `User` 表存在 `tenant_id` 字段，默认值为 `default`；注册/创建用户流程未形成完整的多企业租户开通体系。
- 存在 `DataScopeRule` 等按用户/角色/部门的数据范围控制，但它不是全业务表的租户隔离机制。
- 既有认证、角色权限、部门/数据范围机制可复用，但不能据此宣称全业务多租户隔离已经完成。

### 3.2 本次处理边界

- **不虚构多租户能力**：不通过简单增加 `tenant_id` 字段就宣称完成多租户隔离。
- 新增的初始化与迁移域（初始化状态、状态日志、迁移批次、批次行、映射方案、科目期初草稿、历史档案）全部按 `tenant_id` 隔离，接口层统一从当前登录用户解析租户并强制过滤；跨租户访问批次详情、导入、回滚均返回 404。
- 文件存储按 `tenant_id` 分目录隔离；迁移计划、模板、映射方案均按租户读取。
- 初始化接口返回 `tenant_note`，如实说明当前为单企业部署、业务主表尚未实现全业务租户隔离，前端顶部与初始化报告均展示该说明。
- 后续若升级为真正多租户，需要为全部业务主表、库存/财务/生产/销售/采购服务、异步任务、缓存、报表、文件访问统一引入租户上下文与强制过滤，属于独立架构改造，不在本次伪造。

### 3.3 数据迁移风险

| 风险 | 现状与缓解 |
|---|---|
| 跨租户读取文件/批次 | 新域接口全部带 `tenant_id` 过滤；文件路径包含租户；E2E 与后端测试均覆盖跨租户 404 |
| 业务主表未租户隔离 | 明确在 UI 与报告披露限制；不宣称全业务多租户 |
| 后台任务丢失租户上下文 | 后台任务通过批次 ID 读取批次，再使用 `batch.tenant_id` 处理行；批次本身已按租户校验归属 |
| 大批量导入占用请求/内存 | 流式解析、分批 200 行提交、支持后台任务、`stop_after_rows` 中断恢复、失败行落库 |
| 重复导入导致库存/财务重复 | 文件指纹 + 业务唯一键 + 批次状态/请求键唯一约束 + 库存已有余额拒绝重复 + 财务草稿唯一键 |
| 直接改表绕过业务规则 | 期初库存走 `stock.apply_stock_change`；财务走 `gl.post_opening_voucher` / `reverse_opening_voucher`；历史档案不触发库存/财务/审批 |

## 4. 预计/实际修改文件清单

### 后端

- 修改：`backend/app/models.py`、`backend/app/main.py`、`backend/app/permissions.py`、`backend/app/nav.py`、`backend/app/nav_mapping.py`、`backend/app/services/gl.py`
- 新增：`backend/app/routers/onboarding.py`
- 新增：`backend/app/services/onboarding/__init__.py`、`templates.py`、`parser.py`、`mapping.py`、`importers.py`、`engine.py`
- 新增测试：`backend/tests/test_enterprise_onboarding.py`、`backend/tests/test_onboarding_unit.py`

### 前端

- 修改：`frontend/src/api/index.js`、`frontend/src/router/routes.js`、`frontend/src/views/Dashboard.vue`、`frontend/src/views/SystemCenter.vue`、`frontend/src/views/DataExchange.vue`
- 新增：`frontend/src/views/EnterpriseOnboarding.vue`
- 新增 E2E：`frontend/e2e/enterprise-onboarding.spec.js`
- 更新既有 E2E 断言：`frontend/e2e/uiux-tabs-permission.spec.js`、`frontend/e2e/uiux3-centers.spec.js`（系统管理中心新增页签）

### 数据库变更

无手工 Alembic 迁移；沿用项目现有 `Base.metadata.create_all` / `ensure_schema` 自动建表机制，新增 7 张表：

1. `enterprise_onboarding`
2. `onboarding_status_logs`
3. `migration_batches`
4. `migration_batch_rows`
5. `migration_mapping_profiles`
6. `opening_account_balances`
7. `migration_archive_records`

新增唯一约束/索引：`enterprise_onboarding.tenant_id` 唯一；`migration_batches.batch_no` 唯一；`request_key`、`dedup_lock_key` 局部唯一索引；`migration_mapping_profiles(tenant_id, import_type, name)` 唯一；`opening_account_balances(tenant_id, account_code, period)` 唯一。

## 5. 推荐开发顺序与实际落地

1. 审计最新仓库、开放 PR、多租户与已有导入/OCR/AI/库存/财务能力（已完成）。
2. 建立模型、权限、导航映射、期初财务服务函数（已完成）。
3. 建立模板中心、解析器、字段识别/映射、AI 迁移计划（已完成）。
4. 建立统一迁移引擎：上传安全校验、批次、指纹与业务去重、预览校验、导入、失败记录、恢复、回滚（已完成）。
5. 实现基础资料、BOM、库存期初、历史业务、财务期初导入器（已完成）。
6. 实现初始化状态机、核对清单、质量评分、报告、正式启用与前端工作空间、首次登录引导（已完成）。
7. 编写后端单元/集成测试、前端 E2E、性能实测、回归与最终报告（已完成）。
8. 创建 PR 并等待 CI（不自动合并、不发布 Release/安装包）。

> PR 拆分说明：由于状态机、迁移引擎、导入器、AI 映射、前端工作空间与测试强耦合，本次按任务书允许的“根据实际代码架构合并或拆分 PR”原则合并为一个完整 PR，但保留独立测试文件、独立 E2E 场景与独立验收记录，不跳过任何测试与验收。
