# 智能文档导入：API 说明

所有接口前缀 `/api/document-import`，需要登录令牌 `Authorization: Bearer <token>`。

## 状态与能力

### GET `/status`

权限：`document:view`

返回：

```json
{
  "enabled": true,
  "ai_enabled": false,
  "max_mb": 20,
  "max_files": 10,
  "max_rows": 5000,
  "max_sheets": 30,
  "allow_low_confidence": false,
  "doc_converter": false,
  "file_types": ["docx", "doc", "xlsx", "xls", "csv"],
  "modules": [
    {
      "key": "customer",
      "label": "客户管理",
      "supported": true,
      "permission": "customer:manage",
      "reason": "",
      "allowed": true,
      "fields": [
        {"key": "name", "label": "客户名称", "type": "text", "required": true, "item": false, "enum": []}
      ]
    }
  ]
}
```

## 上传

### POST `/upload`

权限：`document:import`，`multipart/form-data`：

- `files`：一个或多个文件
- `allow_duplicate`：`true` 时忽略历史重复提示（创建关联审计任务，但确定重复仍会在提交时被阻止）
- `module`：可选，入口上下文预选的业务类型

正常响应（7.0 起附带同批次重复清单与耗时统计）：

```json
{
  "tasks": [{ "id": 1, "task_no": "DI...", "status": "UPLOADED", "module": "" }],
  "duplicates": [],
  "batch_duplicates": [
    {
      "filename": "重复文件.xlsx",
      "task_no": "DI...",
      "primary_task_no": "DI...",
      "primary_filename": "原始文件.xlsx",
      "message": "同一批次内与「原始文件.xlsx」内容完全相同，已关联主任务 ...，只解析一次"
    }
  ],
  "batch_no": "B...",
  "timings": { "sha256_ms": 0.4, "dedup_query_ms": 1.2, "ocr_ms": 0, "total_upload_ms": 8.5 }
}
```

检测到同一企业（租户）内存在相同 SHA-256 文件且 `allow_duplicate` 未设置：

```json
{
  "tasks": [],
  "duplicates": [
    {
      "level": "duplicate",
      "label": "确定重复",
      "match_type": "sha256",
      "match_label": "文件 SHA-256 完全一致",
      "id": 3,
      "task_no": "DI...",
      "filename": "客户.xlsx",
      "username": "admin",
      "created_at": "2026-12-26T10:00:00",
      "status": "COMPLETED",
      "has_formal_document": true,
      "entity_no": "SO-2026-001",
      "restricted": false,
      "message": "发现完全相同文件：原上传人 admin，上传时间 ...，当前状态 COMPLETED",
      "historical": { "id": 3, "task_no": "DI...", "filename": "客户.xlsx" }
    }
  ],
  "batch_duplicates": [],
  "message": "检测到历史导入任务，请选择查看历史结果，或确认创建新任务",
  "timings": { "sha256_ms": 0.3, "dedup_query_ms": 0.8, "total_upload_ms": 6.1 }
}
```

无权限查看历史任务时，`duplicates[0]` 返回 `restricted=true`，仅含统一提示语，`id/task_no/filename/username` 为空，不泄露历史详情。

注意：上传响应中的任务尚未解析（`UPLOADED`）。解析在响应返回后由后台任务执行，需轮询任务详情。任务详情新增 `dedup`（判定级别、依据、对比表、历史任务摘要）、`content_fingerprint`、`business_fingerprint`、`dedup_state`、`extract_method`、`extract_confidence` 等字段。

### POST `/tasks/{id}/duplicate-decision`

权限：`document:import`。记录重复单据的人工处理结果：

```json
{ "decision": "confirm_continue", "reason": "核对后确认继续导入" }
```

`decision` 仅允许 `confirm_continue`（确认继续导入）或 `mark_different`（标记为不同单据）；结果写入任务审计日志。已记录后再次提交无需重复确认，但正式业务唯一约束仍然生效。

### GET `/tasks/{id}/duplicate-check`

权限：`document:view`。返回当前任务的重复识别依据与候选对比（`{"task_id": 1, "dedup": {...}}`），用于「查看重复识别依据」。

### POST `/tasks/{id}/commit` 的疑似重复响应

高度疑似重复且未人工确认时返回 200，不写入任何正式记录，任务保持 `PREVIEW_READY`：

```json
{
  "status": "PREVIEW_READY",
  "imported": 0,
  "skipped": 0,
  "failed": 0,
  "requires_confirmation": true,
  "duplicate_check": {
    "level": "suspected",
    "label": "高度疑似重复",
    "message": "...",
    "comparison": [
      { "field": "doc_no", "label": "单据编号", "current": "PO-002", "historical": "PO-001", "different": true }
    ]
  }
}
```

请求体 `options` 可携带 `confirm_duplicate: true`（等同 `duplicate_decision: "confirm_continue"`）或 `duplicate_decision: "mark_different"` 继续导入。确定重复返回 `blocked_by_duplicate: true`、`imported: 0`、逐行失败原因（含「已存在」），不写业务表。

## 任务查询

### GET `/tasks`

查询参数：`status`、`module`、`keyword`、`batch_no`、`page`、`page_size`。

普通用户只返回自己创建的任务；管理员返回全部。

```json
{
  "total": 1,
  "page": 1,
  "page_size": 20,
  "items": [
    {
      "id": 1,
      "task_no": "DI20261211...",
      "batch_no": "B...",
      "filename": "客户.xlsx",
      "file_type": "xlsx",
      "module": "customer",
      "module_label": "客户管理",
      "status": "PREVIEW_READY",
      "confidence": 0.97,
      "detection_source": "rule",
      "row_total": 10,
      "success_count": 0,
      "failed_count": 0,
      "skipped_count": 0,
      "duplicate_of": null,
      "error_message": "",
      "mapping": { "segments": {} },
      "parse": { "warnings": [], "segments": [], "classification": {} }
    }
  ],
  "status_counts": { "PREVIEW_READY": 1 }
}
```

### GET `/tasks/{id}`

任务详情，结构同上。

### GET `/tasks/{id}/preview`

参数：`page`、`page_size`（≤200）、`status`。

```json
{
  "total": 10,
  "page": 1,
  "page_size": 50,
  "items": [
    {
      "id": 11,
      "row_no": 1,
      "source_location": "客户资料 第 1 行",
      "raw": { "headers": [], "values": [], "context": {}, "source": "客户资料", "index": 1 },
      "mapped": { "name": "演示客户" },
      "normalized": { "name": "演示客户", "level": "B" },
      "match": { "status": "none", "entity_id": null },
      "issues": [],
      "confidence": 0.97,
      "status": "ready",
      "entity_type": "",
      "entity_id": null,
      "entity_no": "",
      "error": "",
      "excluded": false
    }
  ],
  "counts": { "total": 10, "ready": 10, "warning": 0, "error": 0 },
  "mapping": { "segments": {} }
}
```

## 修正与校验

### POST `/tasks/{id}/reclassify`

```json
{ "module": "customer" }
```

人工指定目标模块，清空旧映射并按新模块重建全部行。

### POST `/tasks/{id}/remap`

```json
{
  "overrides": {
    "Sheet1": { "神秘列一": "name", "神秘列二": "phone" }
  }
}
```

保存后立即重建预览行并重新校验。目标必须在模块字段白名单内。

### POST `/tasks/{id}/validate`

```json
{ "options": { "allow_low_confidence": false } }
```

重新与最新主数据匹配、重新校验，不重新解析文件。

### POST `/tasks/{id}/rows/{row_id}`

```json
{ "values": { "level": "A" }, "excluded": false }
```

修改单元格或排除/恢复行。每次修改都会重新匹配与校验。

## 提交与生命周期

### POST `/tasks/{id}/commit`

```json
{
  "options": {
    "on_existing": "skip",
    "inventory_mode": "opening",
    "allow_low_confidence": false
  }
}
```

- `on_existing`：`skip` / `update` / `new`，仅主数据模块有效；
- `inventory_mode`：`opening`（期初入库）/ `stocktake`（盘点调整）；
- `allow_low_confidence`：显式确认低置信度映射。

返回导入统计与失败原因：

```json
{
  "task": {},
  "status": "PARTIALLY_COMPLETED",
  "imported": 8,
  "skipped": 1,
  "failed": 1,
  "failures": [{ "row": 9, "reason": "商品在系统中不存在" }]
}
```

### POST `/tasks/{id}/cancel`

```json
{ "reason": "用户在页面取消" }
```

已完成/部分完成的任务不能取消，需使用撤销。

### POST `/tasks/{id}/retry`

只重试失败行；会先重新匹配与校验。校验错误行需先修正数据或映射。

### POST `/tasks/{id}/undo`

撤销本任务新建且未被引用的主数据、草稿单据和期初库存。

```json
{
  "undone": 5,
  "blocked": [{ "row": 3, "reason": "商品已被单据引用，不能删除" }]
}
```

## 报告

### GET `/tasks/{id}/report`

返回任务汇总、计数、失败明细、映射、最多 2000 行预览数据。

### GET `/tasks/{id}/report.xlsx`

下载 Excel 报告，包含：

- 导入报告
- 失败明细
- 字段映射
- 预览数据

## 其他

### GET `/mappings?module=customer`

已学习并验证的映射规则。

### GET `/duplicates?sha256=...`

按文件指纹查询当前用户的历史任务。

## 错误码

| 状态码 | 含义 |
|--------|------|
| 400 | 文件格式/大小不合法、状态不允许、业务前置条件不满足 |
| 403 | 无 `document:*` 权限或目标模块写权限 |
| 404 | 任务/行不存在 |
