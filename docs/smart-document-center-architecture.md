# 智能单据中心 · 架构设计

## 1. 分层

```
前端 DocumentCenter.vue
  ├─ TemplatePanel        模板库、上传、解析结果、版本、映射
  ├─ GenerationPanel      业务单据 → 自动选模板 → 预览 → 生成
  ├─ RecognitionPanel     图片/PDF/Office 识别结果与人工核对
  └─ PrintPanel           生成历史、打印记录、批量合并打印
        │
        ▼
/api/document-center/*（routers/document_center.py）
        │
        ▼
services/document_center/
  ├─ registry.py      全业务单据注册表、字段目录、签字栏
  ├─ resolver.py      真实业务数据 → 统一 DocumentData
  ├─ security.py      扩展名/大小/ZIP 炸弹/宏/加密 PDF/像素上限
  ├─ parser.py        DOCX/XLSX/XLS/PDF/图片 → 版式 + 字段锚点
  ├─ mapping.py       字段映射、默认建议、数据转换、映射完整性
  ├─ selection.py     模板范围与确定性优先级
  ├─ renderers.py     DOCX/XLSX/PDF/图片复刻/通用 PDF
  ├─ ocr.py           PDF 文本层 / 视觉模型 / Tesseract 可替换识别
  └─ generation.py    编排、落盘、快照、版本引用、批量合并
        │
        ▼
现有业务模型 / docx_render.py / pdf_render.py / files.py / audit
```

## 2. 核心数据流

1. 上传模板
   - `validate_upload` 校验格式、大小、ZIP 炸弹、宏、加密 PDF。
   - `parse_template` 生成 `layout`（版式）与 `analysis`（字段、明细表、页面、警告）。
   - 保存模板源文件、版本 1、字段映射行。
2. 保存映射
   - 用户确认/调整 `target_field → source_field`。
   - 追加模板版本，历史生成单据继续引用旧版本。
3. 业务生成
   - `resolver.resolve(doc_type, record_id)` 读取真实业务表。
   - `selection.select_template` 按范围与优先级选模板。
   - `mapping.apply_mapping` 把真实数据映射成填充值。
   - `renderers.render_output` 输出 PDF/DOCX/XLSX。
   - 保存生成文件、数据快照、快照哈希、文件哈希。
4. 打印
   - 前端打开 PDF，调用系统打印对话框。
   - `DocumentPrintRecord` 记录打印机、纸张、份数、方式、操作人。
   - 批量打印把多张已生成 PDF 合并为一个文件再打印。

## 3. 模板自动选择

优先级从高到低：

1. 客户 / 供应商专属（`scope_type=customer|supplier` 且 `scope_id` 命中）；
2. 仓库专属；
3. 组织/分支机构；
4. 全局模板；
5. 同分时：`is_default` 优先 → 模板版本高优先 → id 小优先。

不会随机选择。生成接口支持显式指定 `template_id`，但必须属于同一单据类型且范围匹配。

## 4. 渲染矩阵

| 模板来源 | 生成 PDF | 生成 DOCX | 生成 XLSX | 说明 |
|---|---|---|---|---|
| 内置版式（无模板） | 通用 PDF | 内置 Word | 不支持 | 始终可用 |
| DOCX | 通用 PDF（读取同一数据） | 套模板/标签锚点 | 不支持 | 占位符与标签均可填充 |
| XLSX | 通用 PDF | 不支持 | 原工作簿填充 | 保留列宽、合并、样式、分页设置 |
| XLS | 复刻 PDF | 不支持 | 不支持 | 提示另存为 XLSX 才能保留原格式 |
| PDF | 版式复刻 PDF | 不支持 | 不支持 | 标记“复刻版请核对” |
| 图片 | 图片背景 + 锚点填充 PDF | 不支持 | 不支持 | 标记“复刻版请核对” |

## 5. 真实数据原则

- 出库单明细取 `OutboundItem.quantity`；销售订单数量只作为对照字段 `order_quantity`。
- 入库取 `InboundItem`，退货取退货明细，调拨取来源/目标仓库，盘点取账面/实盘/差异。
- 取消、作废、驳回状态禁止生成；未生效状态生成时带“草稿”水印并写入警告。
- 生成快照保存完整数据、映射、模板版本与时间，模板后续升级不改变历史文件。
- 打印不会修改业务单据，也不会触发入账、付款、库存调整或审核。

## 6. 安全设计

- 文件：扩展名白名单、20MB 上限、ZIP 条目/解压体积/压缩比检查、路径穿越检查、拒绝 `.docm/.xlsm` 等宏文件、加密 PDF 拒绝、图片像素上限。
- 权限：`document:view / manage / generate / recognize / print`，同时校验对应业务查看权限（如 `sales:view`）。
- 审计：模板上传/修改/解析/恢复/删除、生成/失败、下载、打印、识别/重试均写审计。
- 识别：输出只作为草稿，低置信度标记 `needs_review`，不自动写正式业务记录；提示词明确禁止编造。
