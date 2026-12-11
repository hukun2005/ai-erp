# 智能文档导入：部署与运维

## 1. 依赖

后端 `requirements.txt` 新增：

```text
xlrd==2.0.1
```

- 只用于旧版 `.xls`，纯 Python，无编译依赖；
- `.docx` 继续使用现有 `python-docx`；
- `.xlsx` 继续使用现有 `openpyxl`；
- Windows 7 兼容依赖见 `requirements-win7.txt`（同样已加入 `xlrd`）。

前端无新增 npm 依赖。

## 2. 环境变量

| 变量 | 默认 | 说明 |
|------|------|------|
| `DOC_IMPORT_MAX_MB` | 20 | 单文件大小上限 |
| `DOC_IMPORT_MAX_FILES` | 10 | 单次上传文件数 |
| `DOC_IMPORT_MAX_ROWS` | 5000 | 单 Sheet/CSV 行数上限 |
| `DOC_IMPORT_MAX_COLS` | 200 | 单 Sheet 列数上限 |
| `DOC_IMPORT_MAX_SHEETS` | 30 | 工作簿 Sheet 数上限 |
| `DOC_IMPORT_MAX_UNZIPPED_MB` | 100 | ZIP 解压总量上限 |
| `DOC_CONVERTER` | 空 | LibreOffice `soffice` 路径；为空时自动查找 |
| `DOC_IMPORT_ALLOW_LOW_CONFIDENCE` | 0 | 是否允许低置信度默认提交（不建议开启） |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | 现有配置 | 未配置时仅使用规则引擎 |

## 3. 旧版 `.doc`

优先方案：让用户另存为 `.docx`。

如需支持 `.doc`：

1. 安装 LibreOffice；
2. 确认命令行可用：`soffice --version`；
3. 或在 `.env` 指定：

```text
DOC_CONVERTER=C:\Program Files\LibreOffice\program\soffice.exe
```

转换流程：`soffice --headless --convert-to docx --outdir <临时目录> <文件>`，超时 90 秒，临时目录自动清理。

未安装时上传 `.doc` 的表现为任务 `FAILED`，错误信息明确提示另存为 `.docx` 或安装 LibreOffice，不会影响其他文件。

## 4. 数据与备份

- 原始文件：`UPLOAD_DIR/document_import/<batch>/<uuid>.<ext>`
- 数据库：新增 3 张表，由现有 `ensure_schema()` 自动创建
- 备份：现有备份功能会备份数据库；如需完整恢复导入能力，还应备份 `uploads/` 目录

## 5. 日志与排查

| 现象 | 排查 |
|------|------|
| 上传后一直「待解析」 | 查看后端日志是否有 `文档导入任务 ... 处理失败`；检查后台任务是否被禁用 |
| `.doc` 任务失败 | 检查 LibreOffice 与 `DOC_CONVERTER` |
| `.xls` 任务失败 | 检查是否安装 `xlrd==2.0.1` |
| 识别为「未识别」 | 模板表头过于特殊；在详情选择模块并手工映射 |
| 字段映射置信度低 | 检查表头是否包含单位/特殊符号；手工重映射后提交 |
| 提交失败「商品不存在」 | 先导入商品主数据，再回来说「重新校验」或「重试失败行」 |
| 提交失败「单号已存在」 | 检查历史单据；不要重复导入同一订单 |
| AI 分类未生效 | 检查 `LLM_API_KEY`；页面会提示「已启用本地规则识别」 |
| 页面任务不刷新 | 确认前端轮询未被浏览器节流；点击「刷新」 |

## 6. 性能建议

- 单个文件建议 < 5MB、行数 < 3000；
- 超大文件按业务类型拆分成多个文件；
- 多用户并发导入时，SQLite 写锁可能成为瓶颈；生产环境建议切换 MySQL/PostgreSQL（现有配置已支持）；
- 后台解析使用独立数据库会话，不与 HTTP 请求共享事务。

## 7. 安全运维

- 限制 `uploads/` 目录的操作系统访问权限；
- 定期清理历史导入文件，但保留数据库中的 SHA256 与报告；
- 不要把 `LLM_API_KEY` 写入前端或仓库；
- 关闭不需要的模块权限（从角色权限中移除 `document:import` 或对应模块写权限）。

## 8. 升级注意

- 新表自动创建，无需手工迁移；
- 若从旧版本升级，首次启动后建议用管理员账号打开「智能文档导入」确认 `/status` 正常返回模块列表；
- 前端新增路由 `document-import` 与权限 `document:view`，旧角色首次启动会自动获得（代码内角色定义已更新）；自定义角色需手动补权限。
