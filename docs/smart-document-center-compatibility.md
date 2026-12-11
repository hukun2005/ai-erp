# 智能单据中心 · Windows 7 / 10 / 11 兼容性报告

## 1. 依赖审计

| 依赖 | 主环境 | Win7 环境 | 说明 |
|---|---|---|---|
| python-docx | 1.2.0 | 1.1.2 | 纯 Python；DOCX 解析与写入 |
| openpyxl | 3.1.5 | 3.1.5 | 纯 Python；XLSX 解析与填充 |
| reportlab | 5.1.0 | 4.2.2 | PDF 生成；使用内置 CID 字体 STSong-Light，不依赖系统字体 |
| pypdf | 6.21.4 | 4.3.1 | PDF 文本层、页数、合并；未使用新版本独占 API |
| pillow | 13.0.0 | 10.4.0 | 图片方向纠正、对比度、清晰度、PDF 背景图 |
| xlrd | 已安装 | 可选 | XLS 只做识别；未安装时提示另存为 XLSX |
| numpy | 可选 | 可选 | 仅用于倾斜校正与模糊评分，导入失败自动降级 |
| pytesseract/Tesseract | 可选 | 可选 | 未安装时图片 OCR 返回 unsupported，不伪造结果 |
| 视觉模型 API | 可选 | 可选 | 未配置时不发起网络请求 |

没有新增原生编译依赖；没有引入 PyMuPDF、paddleocr、onnxruntime 等大体积/平台绑定库。

## 2. 语法与运行时

- 所有新增模块使用 `from __future__ import annotations`，兼容 Python 3.8 注解行为。
- 未使用 `match`、`dict |`、`str.removeprefix`、`zip(strict=)` 等 3.9+ 语法。
- `Path.unlink(missing_ok=True)`、`datetime.isoformat(timespec=)` 在 Python 3.8 可用。
- 前端构建使用现有 `vite.config.js`：Win7 使用 `chrome108` 目标，未引入新浏览器 API；PDF 预览依赖浏览器内置 PDF 查看器。
- Electron 仍使用 Chromium 系统打印对话框，未新增原生打印模块。

## 3. 能力矩阵

| 能力 | Win7 | Win10/11 | 降级/提示 |
|---|---|---|---|
| DOCX/XLSX 模板解析 | 支持 | 支持 | - |
| XLS 模板识别 | 支持（需 xlrd） | 支持 | 无法原格式导出，提示另存 XLSX |
| PDF 模板识别/复刻 | 支持 | 支持 | 复刻版需人工核对 |
| 图片模板复刻 | 支持 | 支持 | 通用锚点需人工校准 |
| PDF 文本层 OCR | 支持 | 支持 | - |
| 图片 OCR | 依赖视觉模型/Tesseract | 同左 | 无引擎时明确返回 unsupported |
| 倾斜校正/模糊检测 | 有 numpy 时启用 | 有 numpy 时启用 | 无 numpy 时降级为方向纠正与对比度检测 |
| 批量合并打印 | 支持 | 支持 | 仅 PDF |
| 20MB 以上文件 | 拒绝 | 拒绝 | 明确提示压缩/拆分 |

## 4. 实机验证状态

- Windows 11：本次已完成全量后端测试、前端构建、浏览器验收。
- Windows 10：沿用同一 Chromium/FastAPI 运行路径，未单独实机验证。
- Windows 7：完成依赖版本与语法审计；本次未在 Win7 实机运行，需在发布前用 `requirements-win7.txt` 再做一次安装与冒烟测试。
