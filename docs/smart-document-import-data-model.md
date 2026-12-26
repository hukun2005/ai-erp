# 智能文档导入：数据模型

## 1. `document_import_tasks`

一条记录 = 一个文件 × 一个目标模块。一个文件包含多类业务时，会拆成多条任务，共用 `batch_no` 与文件 SHA256。

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | int PK | |
| `task_no` | varchar(40) unique | `DI` + 时间 + 随机串 |
| `batch_no` | varchar(40) index | 同一次上传的批次号 |
| `username` / `role` | varchar | 创建人与其角色快照 |
| `filename` | varchar(200) | 清理后的原始文件名 |
| `stored_path` | varchar(300) | 相对 `UPLOAD_DIR` 的路径 |
| `file_sha256` | varchar(64) index | 去重与追溯 |
| `file_size` | int | 字节 |
| `file_type` | varchar(10) | `docx/doc/xlsx/xls/csv` |
| `source_label` | varchar(120) | 工作表名 / 表格序号 / CSV |
| `module` | varchar(30) index | 目标模块 key，空字符串=未识别 |
| `module_label` | varchar(30) | 模块中文名 |
| `status` | varchar(20) index | 状态机，见架构文档 |
| `confidence` | float | 分类置信度 |
| `detection_source` | varchar(20) | `rule` / `ai` / `manual` |
| `row_total` | int | 预览行数（含排除行） |
| `success_count` / `failed_count` / `skipped_count` | int | 导入统计 |
| `mapping_json` | text | 按来源保存的映射快照与模板签名 |
| `options_json` | text | 提交选项（重复策略、库存模式、低置信度确认） |
| `result_json` | text | 解析摘要、分类候选、失败明细、撤销记录 |
| `error_message` | text | 可读错误 |
| `duplicate_of` | int nullable | 命中的历史任务 id |
| `tenant_id` | varchar(40) index | 企业/租户范围（默认 `default`），重复检测按租户隔离 |
| `content_fingerprint` / `content_fp_version` | varchar(64) / varchar(10) | 规范化内容指纹及算法版本（7.0） |
| `content_kind` / `extract_method` / `extract_confidence` | varchar / varchar / float | 内容类型、提取方式（`structured_parse` / `none`）、提取置信度 |
| `fingerprint_at` / `fingerprint_summary` | datetime / text | 指纹生成时间与摘要（工作表数、行数等） |
| `business_fingerprint` / `business_fp_version` / `business_key` | varchar | 业务字段指纹、算法版本、业务身份键（模块 + 往来单位 + 单号） |
| `business_summary_json` | text | 业务字段规范化摘要（用于对比差异与疑似相似度判断） |
| `dedup_state` / `dedup_decision_json` | varchar(20) / text | 判定级别（duplicate/suspected/new/confirmed_*）与可解释判定依据 |
| `dedup_lock_key` | varchar(120) nullable unique | 文件级并发锁键 `tenant:sha256`，仅主任务持有 |
| `commit_key` | varchar(120) nullable unique | 提交幂等锁键 `tenant:business_fingerprint`，无正式写入或撤销时释放 |
| `created_at` / `updated_at` / `started_at` / `finished_at` | datetime | |

关系：`rows` 一对多，级联删除。

## 2. `document_import_rows`

一条记录 = 一个预览行。提交时逐行更新状态，原始数据永不覆盖。

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | int PK | |
| `task_id` | FK index | |
| `row_no` | int | 任务内序号 |
| `source_location` | varchar(120) | 例如「客户资料 第 3 行」 |
| `raw_json` | text | `{headers, values, context, source, index}` |
| `mapped_json` | text | 原始值按映射后的字段字典 |
| `normalized_json` | text | 清洗后的字段字典 |
| `match_json` | text | 主数据匹配结果（客户/供应商/商品/仓库） |
| `issues_json` | text | 校验问题与清洗说明数组 |
| `confidence` | float | 本行使用列的最小映射置信度 |
| `status` | varchar(20) index | `pending/ready/warning/error/excluded/imported/skipped/failed` |
| `entity_type` / `entity_id` / `entity_no` | | 导入后的实体 |
| `error` | text | 失败原因 |
| `excluded` | bool index | 是否人工/自动排除 |
| `created_at` | datetime | |

## 3. `document_import_mapping_rules`

只有真实导入成功的映射才会写入，且默认 `verified=True`。

| 字段 | 类型 | 说明 |
|------|------|------|
| `module` | varchar(30) index | 业务模块 |
| `source_key` | varchar(120) index | 原始列名 |
| `target_field` | varchar(60) | ERP 字段 |
| `template_signature` | varchar(64) index | 表头集合 SHA1 |
| `source` | varchar(20) | `rule/ai/user` |
| `success_count` / `fail_count` | int | 使用次数 |
| `version` | int | 人工改字段时递增 |
| `verified` / `verified_by` | bool / varchar | 验证状态 |
| `last_used_at` / `created_by` / `created_at` / `updated_at` | | |

唯一约束：`(module, source_key, template_signature)`。

## 4. JSON 结构示例

### `mapping_json`

```json
{
  "module": "customer",
  "segments": {
    "客户资料": {
      "module": "customer",
      "template_signature": "b1c2...",
      "columns": [
        {
          "source": "客户名称",
          "target": "name",
          "label": "客户名称",
          "confidence": 0.97,
          "source_type": "rule"
        }
      ],
      "missing_required": [],
      "low_confidence": [],
      "warnings": []
    }
  }
}
```

### `result_json`

```json
{
  "parse": {
    "file_type": "xlsx",
    "kind": "excel",
    "metadata": {},
    "warnings": [],
    "segments": [{ "source": "客户资料", "headers": ["客户名称"], "row_count": 1 }],
    "classification": { "segments": [], "warnings": [], "ai_used": false }
  },
  "results": [{ "row_no": 1, "entity_type": "Customer", "entity_id": 5, "action": "create" }],
  "failures": [],
  "undo": { "undone": 1, "blocked": [], "details": [] }
}
```

## 5. 索引与性能

- `task_no` 唯一、`batch_no`、`username`、`file_sha256`、`status`、`module` 均有索引；
- 7.0 新增：`ux_document_import_tasks_dedup_lock (dedup_lock_key)`、`ux_document_import_tasks_commit_key (commit_key)` 唯一索引，`tenant_id`、`content_fingerprint`、`business_fingerprint`、`business_key`、`dedup_state` 普通索引；
- `rows.task_id` 与 `rows.status` 有索引；
- 首页列表只查任务表，不加载行；
- 预览分页查询在 Python 层按任务行排序切页（单任务最多 5000 行），避免 SQLite 复杂分页；
- 解析行数、列数、Sheet 数均有上限，防止超大文件拖垮桌面端。

## 6. 兼容性

- 未引入 Alembic；新表由现有 `ensure_schema()` 使用的 `Base.metadata.create_all()` 自动创建；
- 旧数据库升级后首次启动会自动补建三张新表，不需要手工迁移；
- 7.0 的重复识别字段由 `ensure_schema()` 中 `_ensure_document_import_dedup()` 增量补列、回填历史租户与主任务锁键并创建索引；历史指纹字段允许为空，按需渐进补齐，不重新解析历史文件；
- 所有新字段均可空或有默认值，不影响旧数据。
