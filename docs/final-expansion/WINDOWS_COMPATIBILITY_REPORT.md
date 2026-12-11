# Windows 兼容性报告（静态审计）

## 1. 结论

本次扩展**没有引入任何原生扩展、DLL、图像处理或设备驱动依赖**，全部使用 Python 标准库与项目已有依赖（FastAPI、SQLAlchemy、openpyxl 等），因此不会破坏 Windows 7 SP1 x64 / Windows 10 / Windows 11 的启动与运行。

**未进行 Windows 7 实机验收**（无可用实机），本报告只包含静态审计与自动化测试结果，不代表实机通过。

## 2. 语法与运行时

- `python scripts/check_py38_compat.py` 退出码 0（无 3.9+ 专有语法）。
- 新代码统一使用 `Optional[...]` / `List[...]`，未使用 `X | None`、`dict | dict`、`match` 等 3.9+/3.10+ 语法。
- 未使用 `zoneinfo`、`graphlib`、`str.removeprefix` 等 3.9+ 标准库。

## 3. 依赖

- 未新增 `requirements.txt` / `requirements-win7.txt` 条目。
- 设备接口能力以「人工登记」为默认实现；PLC/工业网关/设备 API 接入属于后续对接事项，当前不引入第三方原生 SDK。

## 4. 前端构建

- `npm run build`（默认目标）成功。
- Win7 构建目标 `chrome108` 由现有 `vite.config.js` 控制，本次新增页面未使用 Chromium 108 不支持的语法；CI 的「前端构建（Win7 / Chromium 108）」任务通过。

## 5. 数据库

- 仅新增表，SQLite 与既有数据库文件兼容；老库启动时自动建表/补列，不做破坏性迁移。

## 6. 已知限制

- Windows 7 仅在 CI 的 Python 3.8 任务与静态检查层面验证，没有实机运行结论。
