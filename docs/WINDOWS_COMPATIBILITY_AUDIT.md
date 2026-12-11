# Windows 三系统兼容性审计报告

> 审计时间：2026-12-11
> 审计对象：`hukun2005/ai-erp`，起点 `main@b3323eb`（v1.1.0，PR #8 合并后）
> 审计原则：先读代码与真实版本，再给结论；不依据历史版本或记忆推广。

## 1. 仓库与流水线现状（审计时）

| 项目 | 实际值 |
|---|---|
| 最新 `main` | `b3323eb`（Merge PR #8，version 1.1.0） |
| 未合并 PR | 无 |
| 最近 CI | 全绿（`CI`、`Build Desktop`） |
| 桌面端 Electron（起点） | **22.3.27**（devDependency） |
| 桌面端 electron-builder（起点） | ^25.1.8 |
| 桌面端 electron-updater（起点） | ^6.3.9 |
| 后端 Python（CI） | 3.11 |
| 后端打包 | PyInstaller 6.11.1，onedir（`backend/erp-server.spec`） |
| 前端 | Vue 3.5 / Vite 5.4 / Element Plus 2.8 / ECharts 5.5 / Pinia 2.2 |
| 数据库 | SQLite（WAL），`ensure_schema()` 建表 + 增量 ALTER TABLE |
| 用户数据 | `%APPDATA%\AI-ERP\data`（Electron userData） |
| 更新机制 | electron-updater generic provider，`latest.yml` |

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

## 6. 未解决 / 未验证

1. **Windows 7 真机验收未执行**（无可用 Win7 SP1 虚拟机）：安装、启动、渲染、输入法、打印、AI 联网均未在 Win7 上实测。
2. PyInstaller 6.x 官方仅"支持 Windows 8+"，其 bootloader 以 Win7 特性级别编译；冻结 exe 在 Win7 的真实启动仍需验证。
3. Win7 的 TLS 1.2 / 根证书依赖系统补丁状态，无法在 CI 中模拟。

以上均在 `WINDOWS7_COMPATIBILITY_REPORT.md` 与 `WINDOWS_FINAL_ACCEPTANCE_REPORT.md` 中列为"未通过/未验证"，**不视为已完成**。
