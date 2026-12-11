# 智能文档导入：测试说明

## 1. 运行方式

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt

# 只跑文档导入
pytest tests/test_document_import.py -q

# 全量回归
pytest -q
```

前端构建校验：

```bash
cd frontend
npm install
npm run build
```

## 2. 覆盖范围（`backend/tests/test_document_import.py`）

| 测试 | 覆盖点 |
|------|--------|
| `test_excel_multi_sheet_split_and_commit` | 多 Sheet 拆分为客户/商品/库存三条任务；前导零 SKU 保留；库存盘点写入 `stock_qty` |
| `test_word_purchase_order_and_duplicate_upload` | Word 表头上下文（供应商/日期/单号）；合计行排除；草稿采购单与明细；重复文件提示；重复单号拦截 |
| `test_unknown_type_reclassify_and_remap` | 未知模板 → 人工指定模块 → 手工映射 → 提交成功 |
| `test_row_edit_exclude_and_undo` | 清洗错误行编辑后恢复；排除行；撤销新建客户 |
| `test_unsupported_module_is_blocked` | 银行流水被识别但不支持导入，返回可读原因 |
| `test_security_rejects_fake_excel_and_strips_path` | 扩展名伪装被拒绝；`../../evil.xlsx` 路径被清理 |
| `test_legacy_doc_fails_with_actionable_message` | 无 LibreOffice 时 `.doc` 失败并提示另存 `.docx` |
| `test_parser_formula_merged_header_and_hidden` | 公式无缓存提示；合并单元格两行表头；隐藏行/列提示 |
| `test_ai_invalid_json_falls_back_to_rules` | 大模型返回非 JSON 时自动降级规则并提示 |
| `test_document_permission_is_enforced` | 采购员导入客户返回 403 |
| `test_retry_after_master_data_created` | 主数据缺失导致失败，补齐后重试成功 |
| `test_multi_file_upload_and_cancel` | 多文件一次上传生成多条任务；取消任务后不产生业务数据 |
| `test_csv_and_report` | CSV 导入；JSON 报告；Excel 报告；映射规则沉淀 |

## 3. 手工验收清单

1. 上传只包含客户清单的 Excel：
   - 任务状态从「待解析」变为「待确认」；
   - 模块显示「客户管理」，识别来源为「规则识别」或「AI 识别」；
   - 预览显示原始值、清洗值、置信度。
2. 上传包含客户、商品、库存的多 Sheet 文件：
   - 生成 3 条任务，批次号相同。
3. 上传采购订单 Word：
   - 识别为「采购管理」；
   - 合计行自动排除；
   - 供应商不存在时提交失败，补齐后重试成功。
4. 修改一行错误数据：
   - 保存后状态从「错误」变为「可导入」；
5. 排除一行后提交：
   - 排除行不写入，成功数正确。
6. 撤销：
   - 新建客户被删除；更新记录、已确认单据被拦截并给出原因。
7. 重复上传同一文件：
   - 页面弹出「发现重复文件」；
   - 选择「查看历史」跳转到历史任务；
   - 选择「仍然导入」创建新任务。
8. 权限：
   - 采购员可以上传、预览，但提交客户导入返回 403。

## 4. 已验证结果

- 后端全量：`200 passed`（含新增 13 组文档导入测试）
- 前端：`npm run build` 成功
- 浏览器：登录 → 智能文档导入 → 上传 xlsx → 任务「待确认」→ 详情显示「演示客户 / 可导入」全部通过

## 5. 未自动化覆盖的部分

- LibreOffice 真实转换 `.doc`（依赖本机环境，仅验证了缺失时的可读错误）；
- 超大文件截断的性能表现（有上限保护，未做压力测试）；
- 大模型真实返回质量（测试使用假客户端验证降级路径）；
- Excel 极端合并/嵌套结构（已做基础处理，未穷举）。
