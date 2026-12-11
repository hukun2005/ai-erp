# Windows 三系统兼容性审计报告

> 审计时间：2026-12-11（复审）
> 审计对象：`hukun2005/ai-erp`，起点 `main@b3323eb`（v1.1.0，PR #8 合并后），
> 复审时 `main@af97ff7`（PR #12 合并后）
> 审计原则：先读代码与真实版本，再给结论；不依据历史版本或记忆推广。

## 1. 仓库与流水线现状（复审时）

| 项目 | 实际值 |
|---|---|
| 最新 `main` | `af97ff7`（Merge PR #12，2026-12-11 15:30 +08:00） |
| 未合并 PR | #10（Python 3.8 修复，CI 全绿）、#13（一致性测试与验收文档） |
| 最近 CI | `main` 全绿；#10 全绿；#13 的 py3.8 job 因 `openpyxl` 遗漏失败（已在本分支修复） |
| 桌面端 Electron（现代） | **45.7.0**（Chromium 156.0.8078.129） |
| 桌面端 Electron（Win7） | **22.3.27**（Chromium 108.0.5359.215） |
| 桌面端 electron-builder | 26.18.0 |
| 桌面端 electron-updater | 6.8.11 |
| 后端 Python（现代 CI） | 3.11；本机复审用 3.13.15 |
| 后端 Python（Win7） | 3.8.10（本机实测） |
| 后端打包 | PyInstaller 6.11.1（CI），本机复审用 6.22.3 |
| 前端 | Vue 3.5 / Vite 5.4 / Element Plus 2.8 / ECharts 5.5 / Pinia 2.2 |
| 数据库 | SQLite（WAL），`ensure_schema()` 建表 + 增量 ALTER TABLE |
| 用户数据 | `%APPDATA%\AI-ERP\data`（Electron userData） |
| 更新机制 | electron-updater generic provider；`latest` / `win7` 两条 metadata 通道；更新 URL 仍为占位地址 |

## 2. 关键结论：起点其实是"单一 Win7 兼容版本"

审计发现的第一个事实与任务书假设不同：

- 项目**当前主版本用的就是 Electron 22.3.27**，也就是"最后支持 Windows 7"的版本；
- 并不存在一个"现代 Electron 主版本"；
- 因此本次专项的真实工作不是"给 Win7 降级"，而是**把主版本升到受支持的 Electron 45，
  同时把 22.3.27 保留成独立的 Win7 兼容运行环境**。

Python 侧同样如此：`requirements.txt` 里的 pydantic 2.9.2 / pillow 13 / pypdf 6.21 /
reportlab 5.1 都要求 Python ≥ 3.9，**当前代码根本无法在 Python 3.8 下安装依赖**，
更无法在 Win7 上运行后端。

## 3. 逐项审计结果

### 3.1 Electron 与桌面壳

| 检查项 | 结果 |
|---|---|
| Electron API（main/preload/renderer） | 只用到 `app`/`BrowserWindow`/`Menu`/`dialog`/`ipcMain`/`shell`/`contextBridge`/`requestSingleInstanceLock`/`setWindowOpenHandler`，在 22 与 45 中签名一致 |
| 窗口/托盘/单实例 | 一致，无需分叉 |
| 后端子进程管理 | `spawn` + 健康检查 + `taskkill /T /F` 清理，版本无关 |
| 用户数据位置 | `app.getPath('userData')`，版本无关，升级不丢 |
| 打包配置 | 原为 `package.json.build` 单套配置，无 Electron 版本覆盖能力 |
| 安装包命名 | `AI-ERP-Setup-${version}.exe`，两个系统无法区分 |
| 安装前系统检测 | **无**（原 NSIS 无自定义 include） |
| 更新通道 | 单一 `latest`，Win7 与 Win10/11 会互相覆盖 |

### 3.2 Python 后端（对 Win7 是硬阻塞）

| 依赖 | 起点版本 | Python 要求 | Win7 可用性 |
|---|---|---|---|
| fastapi | 0.115.4 | ≥3.8 | ✅ |
| uvicorn | 0.32.0 | ≥3.8 | ✅ |
| SQLAlchemy | 2.0.36 | ≥3.7 | ✅ |
| PyJWT | 2.9.0 | ≥3.8 | ✅ |
| python-dotenv | 1.0.1 | ≥3.8 | ✅ |
| httpx | 0.27.2 | ≥3.8 | ✅ |
| pydantic | 2.9.2 | ≥3.9 | ❌ 需降到 2.7.4 |
| python-multipart | 0.0.33 | ≥3.9 | ❌ 需降到 0.0.20 |
| python-docx | 1.2.0 | ≥3.9 | ❌ 需降到 1.1.2 |
| reportlab | 5.1.0 | ≥3.9 | ❌ 需降到 4.2.2 |
| pypdf | 6.21.4 | ≥3.9 | ❌ 需降到 4.3.1 |
| pillow | 13.0.0 | ≥3.9 | ❌ 需降到 10.4.0 |

**代码层阻塞（实测）**：在 CPython 3.8.10 上直接 `pytest` 启动失败：

1. `app/models.py`：SQLAlchemy 求值 `Mapped[float | None]` / `Mapped[dict | None]` 等 11 处 → `ArgumentError`；
2. `app/routers/decision.py`：Pydantic 求值 `float | None` → `TypeError`（提示需要 `eval_type_backport`）；
3. `app/routers/ai.py`：FastAPI 求值 `str | None`；
4. `app/services/invoice_matching.py`：无 `from __future__ import annotations` 时 def 阶段求值 `tuple[float, float]`；
5. `tests/test_inbound_recognize.py`：使用 `str.removeprefix`（3.9+）。

### 3.2.1 复审新增发现（本轮修复）

| 编号 | 问题 | 证据 | 修复 |
|---|---|---|---|
| R7 | `backend/desktop_entry.py` 使用 `list[logging.Handler]`，无 future import，Python 3.8 在 def 阶段抛 `TypeError`；旧检查器只扫 `app/` 与 `tests/`，漏掉了打包入口 | CPython 3.8.10 实测；静态扫描定位 | 补 future import；检查器改为扫描整个 backend（165 个文件）并区分“有/无 future import”的求值时机 |
| R8 | `backend/scripts/check_sms.py` 使用 `dict[str, str]`，同类 3.8 启动问题 | 静态扫描 | 补 future import |
| R9 | `requirements-win7.txt` 含中文注释，Python 3.8 自带 pip 21.1.1 在中文 Windows 按 GBK 读取，安装阶段 `UnicodeDecodeError` | 本机 CPython 3.8 venv 实测 | 锁定文件改为纯 ASCII；补齐全部传递依赖精确版本 |
| R10 | `requirements-win7.txt` 遗漏 `openpyxl`，PR #13 的 py3.8 CI 在导入 `app.main` 时失败 | GitHub Actions run 48736790972 | 补回 `openpyxl==3.1.5` |
| R11 | `modern.nsh` / `win7.nsh` 用 `CurrentVersion` 判断系统；Windows 10/11 该值仍为 `6.3`，主版本安装包会误判为 Windows 8.1 并 `Abort` | 本机 Windows 11 注册表实测 `CurrentVersion=6.3`、`CurrentMajorVersionNumber=10` | 改用 `CurrentMajorVersionNumber`；增加配置检查防回退；NSIS include 补 UTF-8 BOM |
| R12 | `desktop/configs/base.json` 引用不存在的 `ai-erp-user-manual-v1.6-20261114.pdf`，安装包构建会因 `extraResources` 源文件缺失失败 | `Test-Path` = False；构建日志 | 改用仓库内真实存在的 `ai-erp-user-manual.pdf`，并在配置检查中断言文件存在 |
| R13 | `build-flavor.mjs modern --dir` 同时传 `--win nsis`，electron-builder 仍走 NSIS 目标，`npm run pack:*` 与 `--dir` 语义失效 | 本机实测；代码 | `--dir` 与 `--win nsis` 显式二选一 |
| R14 | `_migrate_stock_balance_batches()` 的索引重建顺序没有回归测试，后续改动容易把 `CREATE INDEX` 放回 `DROP TABLE` 之前 | 代码审查 | 现有代码已是先删表后建索引；补充注释与老库迁移测试，锁定“重建后索引仍存在” |

### 3.3 前端

| 检查项 | 结果 |
|---|---|
| 构建目标 | `vite.config.js` **未设置** `build.target`（默认 `modules`，约 Chrome 87+） |
| Win7 内核 | Electron 22 = **Chromium 108**，高于默认目标，理论可运行 |
| 现代 API 扫描 | 未使用 `Object.groupBy` / `toSorted` / `Array.fromAsync` / `structuredClone` / `Intl.Segmenter`；仅 `flatMap`（Chrome 69+）、`??`/`?.`（Chrome 80+） |
| Polyfill | **不需要**（无缺失 API），也不因此删减页面功能 |
| 构建目标锁定 | 无（后续升级 Vite/依赖可能悄悄提高目标） |

### 3.4 数据库与数据安全

| 检查项 | 结果 |
|---|---|
| 结构 | SQLite，`Base.metadata.create_all` + 显式 `ALTER TABLE` 增量补列/索引 |
| 三系统结构一致性 | 同一份 `models.py`，天然一致 |
| 升级前备份 | **缺失**：`lifespan` 直接 `ensure_schema()`，无自动备份 |
| 卸载删数据 | `deleteAppDataOnUninstall=false`（已正确） |
| 并发 | WAL + `busy_timeout=5000`（已正确） |

### 3.5 CI/CD

| 检查项 | 结果 |
|---|---|
| CI 矩阵 | 仅后端(3.11) + 前端构建；无 Python 3.8、无 Win7 目标构建 |
| 安装包构建 | 单个 `windows-latest` job，只产出一个 exe |
| Win7 真机验收 | 无（GitHub runner 无法替代 Win7） |
| 依赖完整性检查 | 无 `pip check` |

## 4. 风险清单

| 编号 | 风险 | 影响 |
|---|---|---|
| R1 | 若继续用 Electron 22 作为唯一版本，Win10/11 用户长期停留在 EOL 内核 | 安全与性能 |
| R2 | 若简单把 Electron 升到 45，Win7 用户直接无法启动 | 功能中断 |
| R3 | Python 3.8 代码不兼容（已确认 5 类问题） | Win7 后端无法启动 |
| R4 | 两套安装包同名/同更新源 | 互相覆盖，可能把 Electron 45 推给 Win7 |
| R5 | 迁移无备份 | 升级失败可能损坏业务数据 |
| R6 | 后续开发只在新版本验证 | Win7 兼容被悄悄破坏 |

## 5. 处置方案（已实施）

| 风险 | 处置 | 落地 PR |
|---|---|---|
| R1/R2 | 双运行环境：`configs/electron.modern.json`（45.7.0）与 `electron.win7.json`（22.3.27），业务代码共用 | PR #9 |
| R3 | `requirements-win7.txt` + 运行期注解改写 + `check_py38_compat.py` + CI py3.8 全量测试 | PR #10 |
| R4 | 产物分名（`Win7` / `Win10-11`）、更新通道分离（`win7.yml` / `latest.yml`）、安装包系统检测 | PR #9 / #12 |
| R5 | 升级前自动备份 `backup_before_upgrade()` | PR #13 |
| R6 | CI 增加 py3.8 全量测试、win7 前端构建、配置漂移检查、功能一致性守护测试 | PR #10 / #11 / #12 / #13 |
| R7-R8 | 打包入口与检查脚本的 3.8 运行期注解修复，检查范围扩到整个 backend | PR #13 |
| R9 | Win7 依赖锁定改为 ASCII，补齐传递依赖精确版本 | PR #13 |
| R10 | 补回 `openpyxl`，修复 py3.8 CI 导入失败 | PR #10 / #13 |
| R11 | 安装包改用 `CurrentMajorVersionNumber`，修复 Win10/11 误判 | PR #13 |
| R12 | 安装包使用真实存在的使用手册 | PR #13 |
| R13 | `--dir` 打包语义修复 | PR #13 |
| R14 | 批次库存迁移索引重建顺序修复 + 老库迁移测试 | PR #13 |

## 6. 本轮实际验证

| 验证 | 环境 | 结果 |
|---|---|---|
| 后端全量测试（现代） | Python 3.13.15 / Windows 11 26300 | 195 passed |
| 后端全量测试（Win7 锁定依赖） | CPython 3.8.10 / Windows x64 | 195 passed |
| 3.8 静态兼容检查 | 165 个 py 文件 | 通过 |
| cp38 轮子安装 | `pip install --no-index`，全部 cp38/py3 wheel | 通过，`pip check` 无冲突 |
| 前端 Win7 构建 | Vite 5.4.21 / chrome108 | 成功，114 个产物 |
| Electron 45 解包构建 | Windows 11 | 成功；日志 Electron 45.7.0 / Chromium 156.0.8078.129 |
| Electron 22 解包构建 | Windows 11 | 成功；日志 Electron 22.3.27 / Chromium 108.0.5359.215 |
| Python 3.8 冻结后端 | PyInstaller 6.11.1 / CPython 3.8.10 | 成功；`/api/health=ok`，自动建库/WAL/日志正常 |
| 两套解包应用启动 | Windows 11 | 主窗口显示、后端 `/api/health=ok`、正常关闭无残留；Electron 22 版日志出现“建议改用主版本”提示 |
| NSIS include 编译 | makensis 3.0.4.1 | 两个脚本编译通过 |
| 全量 NSIS 安装包（CI） | GitHub windows-latest | 成功（run 48742961690）：modern 152,519,045 bytes / win7 97,013,704 bytes，两条 yml 均生成 |
| 全量 NSIS 安装包（本机） | Windows 11 本机 | 在本机生成 uninstaller 阶段被系统拦截（exit 2），未完成 |

## 7. 未解决 / 未验证

1. **Windows 7 真机验收未执行**（无可用 Win7 SP1 虚拟机）：安装、启动、渲染、输入法、打印、AI 联网均未在 Win7 上实测。
2. PyInstaller 6.x 官方仅"支持 Windows 8+"，其 bootloader 以 Win7 特性级别编译；冻结 exe 在 Win7 的真实启动仍需验证。
3. **CI 构建与安装验收是两件事**：CI 已产出两套 NSIS 安装包，但本机执行安装器时被系统策略拦截，且安装/覆盖升级/卸载尚未在测试机执行。
4. 更新源仍是占位地址 `https://updates.example.com/ai-erp/`，自动更新未做真实拉取。
5. 真实大模型 API 未测试（本机无 Key）；只验证了未配置 Key 的规则引擎降级。
6. Windows 7 的 TLS 1.2 / 根证书状态、企业代理、中文输入法、打印未验证。

以上均在 `WINDOWS7_COMPATIBILITY_REPORT.md` 与 `WINDOWS_FINAL_ACCEPTANCE_REPORT.md` 中列为"未通过/未验证"，**不视为已完成**。
