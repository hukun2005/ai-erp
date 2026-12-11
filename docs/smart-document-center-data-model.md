# 智能单据中心 · 数据模型与迁移

## 1. 扩展既有 `DocumentTemplate`

不重复建模板表，在原表上补充：

| 字段 | 类型 | 说明 |
|---|---|---|
| source_format | VARCHAR(10) | docx/xlsx/xls/pdf/image/config |
| source_file | VARCHAR(300) | 原始模板文件路径 |
| source_filename | VARCHAR(200) | 原始文件名 |
| file_hash | VARCHAR(64) | 文件 SHA-256，便于识别重复上传 |
| template_version | INTEGER | 当前版本号 |
| scope_type | VARCHAR(20) | global/customer/supplier/warehouse/organization |
| scope_id | INTEGER | 范围对象 id |
| layout | JSON | 版式：页面、段落、表格、单元格、PDF 行坐标、图片信息 |
| analysis | JSON | 字段、明细表、警告、映射、确认状态 |
| usage_count | INTEGER | 生成使用次数 |
| updated_by | VARCHAR(50) | 最后修改人 |

旧字段 `word_file / word_filename / config / is_default / enabled` 继续保留，旧 `/api/templates` 页面兼容。

## 2. 新增表

### `document_template_versions` 模板版本
template_id、version、source_format、source_file、layout、analysis、mappings、note、created_by、created_at。
每次重新解析、映射保存、版本恢复都会追加一行；历史生成单据只引用生成时的版本号与快照。

### `document_field_mappings` 字段映射
template_id、template_version、source_field（ERP 路径）、target_field（模板字段 id）、label、field_type、transform_rule、required、confidence、mapping_status、created_at。
运行生成时优先使用模板 `analysis.mappings`（完整锚点），该表用于查询、审计与后续扩展。

### `generated_documents` 已生成单据
doc_type、business_record_id、business_no、template_id、template_version、source_data_snapshot、snapshot_hash、output_format、output_file、output_filename、file_hash、page_count、size_bytes、generation_status、error_message、idempotency_key、created_by、created_at。
`source_data_snapshot` 保存业务数据、映射、模板信息、完整性与警告；`snapshot_hash` 用于确认历史内容未被篡改。

### `document_recognitions` 识别记录
source_file、source_filename、media_type、doc_type、raw_text、extracted、confidence、matching、engine、recognition_status、error_details、matched_type、matched_record_id、created_by、created_at。
识别结果只作为草稿，不直接写业务表。

### `document_print_records` 打印记录
generated_document_id、printer_name、paper_size、orientation、print_copies、print_status、mode（browser/electron/export）、detail、operator_id、printed_at。

## 3. 迁移方式

沿用项目现有 `database.ensure_schema()`：

1. `Base.metadata.create_all()` 创建新表；
2. SQLite 通过 `ALTER TABLE` 补充 `document_templates` 新列；
3. 建立 `(scope_type, scope_id)` 索引；
4. 旧库启动时自动补齐，无需手工迁移脚本。

## 4. 关系与约束

- 模板删除前检查 `generated_documents.template_id` 引用；有引用时只能归档。
- 模板版本不改写历史 `generated_documents`。
- 生成文件保存到 `uploads/generated/YYYYMM/`，下载时做路径越界检查。
- 识别源文件保存到 `uploads/recognitions/YYYYMM/`。
- 当前仓库没有租户表，因此未添加伪造的 `tenant_id`；隔离依赖模板范围与角色权限，已在限制文档中说明。
