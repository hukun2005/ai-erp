# 智能单据中心 · API 文档

前缀：`/api/document-center`，除登录外全部需要 `Authorization: Bearer <token>`。

## 元数据

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/meta` | document:view | 业务类型、范围、格式、OCR 引擎状态、字段目录 |
| GET | `/business-types` | document:view | 已接入的 18 类业务单据 |
| GET | `/field-catalog?doc_type=` | document:view | 可映射的 ERP 字段目录 |

## 模板

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/templates?doc_type=&enabled=` | document:view | 模板库列表（含映射摘要） |
| POST | `/templates/upload` | document:manage | 多文件上传解析；`multipart/form-data`：`files`、`doc_type`、`scope_type`、`scope_id`、`name`、`is_default` |
| GET | `/templates/{id}` | document:view | 详情、字段、版式、版本、历史引用数 |
| PUT | `/templates/{id}` | document:manage | 修改名称/类型/范围/默认/启停/配置 |
| POST | `/templates/{id}/reanalyze` | document:manage | 重新解析；可带新文件 |
| PUT | `/templates/{id}/mappings` | document:manage | 保存字段映射并追加版本 |
| POST | `/templates/{id}/duplicate` | document:manage | 复制模板 |
| POST | `/templates/{id}/default` | document:manage | 设为默认模板 |
| DELETE | `/templates/{id}?force=` | document:manage | 有历史引用时返回 400；`force=true` 转为归档 |
| GET | `/templates/{id}/versions` | document:view | 版本列表 |
| POST | `/templates/{id}/versions/{version}/restore` | document:manage | 恢复历史版本（生成新版本） |
| GET | `/templates/{id}/file` | document:view | 下载源模板 |
| POST | `/templates/{id}/preview` | document:view | 用真实记录或示例数据预览，返回 PDF/DOCX/XLSX 流 |

模板上传响应：

```json
{
  "items": [
    {
      "id": 1, "doc_type": "inbound", "source_format": "docx",
      "template_version": 1, "field_count": 18, "item_table": true,
      "mappings": [{"target_field": "t_0", "source_field": "doc.doc_no", "label": "单据编号"}],
      "warnings": []
    }
  ],
  "errors": []
}
```

## 业务数据与生成

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/business-records?doc_type=&keyword=` | document:view + 业务权限 | 搜索可生成单据 |
| GET | `/business-records/{doc_type}/{id}` | document:view + 业务权限 | 真实数据、完整性、匹配模板、候选模板 |
| POST | `/generate` | document:generate + 业务权限 | 生成并落库，支持 `idempotency_key` |
| POST | `/generate/custom` | document:generate | 自定义单据：用户填写单号、往来单位、明细后生成 |
| POST | `/generate/preview` | document:generate + 业务权限 | 生成前预览，不落库 |
| GET | `/generated?doc_type=&status=&limit=` | document:view | 生成历史 |
| GET | `/generated/{id}` | document:view | 生成记录及数据快照 |
| GET | `/generated/{id}/file` | document:view + 业务权限 | 下载/内联查看文件（写审计） |
| POST | `/generated/{id}/print` | document:print + 业务权限 | 记录打印/导出 |
| POST | `/generated/batch-print` | document:print | 合并多张已生成 PDF |
| GET | `/print-records?limit=` | document:view | 打印记录 |

生成请求：

```json
{
  "doc_type": "outbound",
  "record_id": 123,
  "template_id": 2,
  "output_format": "pdf",
  "copies": 1,
  "watermark": "",
  "idempotency_key": "outbound-123-v1"
}
```

生成响应：

```json
{
  "id": 9, "doc_type": "outbound", "business_no": "OB20261211001",
  "template_id": 2, "template_version": 3, "output_format": "pdf",
  "output_filename": "销售出库单_OB20261211001.pdf",
  "download_url": "/api/document-center/generated/9/file",
  "page_count": 1, "file_hash": "...", "snapshot_hash": "...",
  "review_required": false, "warnings": [], "generation_status": "generated"
}
```

错误：业务单据不存在、状态禁止、XLSX 模板缺失等返回 400，并写入一条 `generation_status=failed` 的生成记录。

## 识别

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| POST | `/recognize` | document:recognize | `multipart/form-data`：`file`、可选 `doc_type` |
| GET | `/recognitions?limit=` | document:view | 识别历史 |
| GET | `/recognitions/{id}` | document:view | 识别详情 |
| POST | `/recognitions/{id}/retry` | document:recognize | 重新识别 |

识别响应字段：

- `engine`：`pdf_text` / `vision` / `tesseract` / `office_text` / 空；
- `status`：`succeeded` / `partial` / `unsupported` / `failed`；
- `fields[]`：原始文本、标准化值、置信度、页码、状态；
- `items[]`：推断明细，标记 `inferred=true`、`needs_review`；
- `matching`：客户/供应商/商品候选，多候选不自动选中；
- `requires_authorization=true`，`next_action` 明确提示不能自动成为正式业务记录。

## 权限

| 权限 | 说明 | 默认授予 |
|---|---|---|
| document:view | 查看模板/生成/识别/打印历史 | 销售、采购、仓库、财务、管理员 |
| document:manage | 上传、修改、映射、版本、删除/归档 | 管理员 |
| document:generate | 生成单据 | 销售、采购、仓库、财务、管理员 |
| document:recognize | 上传识别 | 销售、采购、仓库、财务、管理员 |
| document:print | 打印/批量合并 | 销售、采购、仓库、财务、管理员 |
