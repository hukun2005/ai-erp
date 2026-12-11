# 智能文档导入：架构设计

## 1. 目标与边界

把企业现有的 Word / Excel / CSV 表格转换成 ERP 可用的结构化数据，覆盖：

- 客户资料、供应商资料、商品资料
- 库存盘点 / 期初库存
- 采购订单、销售订单、报价单（只生成草稿，进入现有审批流）
- 其余业务类型（入库、出库、退货、应收、应付、银行流水、员工、BOM）识别后明确标记「暂不支持直接导入」，并给出可执行原因

设计原则：

1. **先预览、后写入**。上传不产生任何业务数据，必须人工确认后提交。
2. **不猜、不改业务含义**。清洗只处理格式（空格、货币符号、千分位、日期写法），不修改金额、数量、主体名称。
3. **AI 只是增强**。没有大模型时规则引擎必须完整可用；AI 返回必须经过白名单校验，失败自动降级。
4. **可追溯**。原始文件、原始值、映射、清洗结果、匹配结果、失败原因、撤销记录全部落库。

## 2. 分层

```text
frontend/src/views/DocumentImport.vue
        │  HTTP（上传 / 轮询 / 预览 / 提交 / 报告）
        ▼
backend/app/routers/document_import.py        接口与权限
        ▼
backend/app/services/doc_import/
  ├─ security.py        文件类型、压缩炸弹、路径穿越、落盘
  ├─ parsers.py         Word / Excel / CSV 解析
  ├─ classifier.py      AI + 规则业务分类
  ├─ mapping.py         表头映射、历史规则、AI 兜底
  ├─ normalize.py       格式归一化
  ├─ matching.py        与 ERP 已有主数据匹配
  ├─ validation.py      必填、勾稽、重复、模块支持性
  ├─ dispatcher.py      写入 ERP（主数据 / 草稿单据 / 库存台账）
  └─ tasks.py           任务编排、拆分、预览、重试、报告
```

## 3. 处理流程

1. `POST /api/document-import/upload`
   - 校验扩展名与文件头，限制大小、数量
   - 计算 SHA256，同用户重复文件先返回历史任务
   - 落盘 `uploads/document_import/<batch>/<uuid>.<ext>`
   - 建 `DocumentImportTask`（状态 `UPLOADED`），交给 FastAPI `BackgroundTasks`
2. 后台 `process_task_by_id()` 使用独立数据库会话解析
   - `PARSING`：解析文件，输出「片段」：表头 + 数据行 + 上下文键值
   - `CLASSIFYING`：逐片段识别模块；同一文件多业务类型时复制任务并按模块拆分（共用 `batch_no` / 文件 SHA256）
   - `MAPPING`：映射表头、清洗、匹配、校验，写入 `DocumentImportRow`
   - `PREVIEW_READY` 或 `FAILED`
3. 前端轮询任务列表（2.5 秒），打开详情查看预览、映射、问题与报告
4. `POST /tasks/{id}/commit`
   - 再次校验模块权限与业务前置条件
   - 主数据逐行独立 SAVEPOINT；单据按单号分组整单写入；库存走 `services.stock.apply_stock_change`
   - 更新行状态与任务统计，成功的映射沉淀为学习规则
5. 报告与撤销
   - `GET /tasks/{id}/report` / `report.xlsx`
   - `POST /tasks/{id}/undo`：只撤销本任务新建的主数据、草稿单据与期初库存

## 4. 状态机

| 状态 | 含义 | 可执行动作 |
|------|------|-----------|
| `UPLOADED` | 已落盘，等待解析 | 取消 |
| `PARSING` / `CLASSIFYING` / `MAPPING` | 后台处理 | 取消（不保证立即中断） |
| `PREVIEW_READY` | 可预览、可提交 | 重新识别、重映射、编辑行、校验、提交、取消 |
| `IMPORTING` | 写入中 | 禁止重复提交 |
| `COMPLETED` | 全部成功 | 查看报告、撤销 |
| `PARTIALLY_COMPLETED` | 部分成功 | 查看报告、重试失败行、撤销可逆部分 |
| `FAILED` | 无成功行或解析失败 | 修正后重试、撤销可逆部分 |
| `CANCELLED` | 用户取消 | 只读 |

## 5. 为什么一个文件拆成多条任务

一个工作簿常同时包含客户、商品、库存多个 Sheet。若强行放在一条任务里：

- 客户导入失败会阻塞商品导入；
- 每个模块的权限、校验、提交选项不同；
- 失败统计与报告无法按业务解释。

因此识别后按模块拆分，每条任务独立预览、提交与重试，批次号用于在页面上聚合查看。

## 6. 与现有功能的复用

- 库存写入复用 `app/services/stock.py::apply_stock_change`，自动生成库存台账；
- 单据号复用 `app/utils.py::gen_order_no`；
- 数据范围复用 `app/scoping.py::own_scope`；
- 权限复用 `app/permissions.py`，新增 `document:view` / `document:import` 与各模块原有写权限；
- 审计复用 `app/audit.py::record`；
- 大模型配置复用 `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`，未配置时规则引擎独立工作。

## 7. 文件清单

| 文件 | 作用 |
|------|------|
| `backend/app/models.py` | 新增 3 张表 |
| `backend/app/routers/document_import.py` | 13 个接口 |
| `backend/app/services/doc_import/*.py` | 解析与导入引擎 |
| `backend/app/permissions.py` | 新增文档导入权限 |
| `backend/app/main.py` | 注册路由 |
| `backend/requirements*.txt` | 新增 `xlrd`（仅旧版 .xls） |
| `frontend/src/views/DocumentImport.vue` | 一级页面 |
| `frontend/src/api/index.js` | `documentImportApi` |
| `frontend/src/router/routes.js` | 路由与菜单 |
| `backend/tests/test_document_import.py` | 13 组自动化测试 |
