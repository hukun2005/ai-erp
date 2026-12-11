# Windows 10 / Windows 11 回归报告

> 原则：Windows 7 兼容不得以降低主版本的安全性、依赖或体验为代价。
> 本报告只记录**实际执行**的回归证据。

## 1. 主版本变化

| 项目 | 变更前 | 变更后 | 说明 |
|---|---|---|---|
| Electron | 22.3.27（EOL） | **45.7.0** | 受支持主版本，Chromium 140+ |
| electron-builder | ^25.1.8 | **^26.18.0** | 支持 Electron 45 打包 |
| electron-updater | ^6.3.9 | **^6.8.11** | 与 builder 26 配套 |
| Python | 3.11 | 3.11（不变） | 未降级 |
| 后端依赖 | `requirements.txt` | **未改动** | pydantic 2.9.2 / pillow 13 / pypdf 6.21 等保持 |
| 前端依赖 | 未改动 | 未改动 | Vue 3.5 / Vite 5.4 / Element Plus 2.8 |
| 前端构建目标 | 默认 `modules` | 默认 `modules` | 主版本未收紧，局域网浏览器访问不受影响 |

**结论：主版本没有为了 Win7 做任何降级。**

## 2. 自动化回归结果

| 检查 | 结果 | 位置 |
|---|---|---|
| 后端单元/集成测试（Python 3.11，186 项） | ✅ 通过 | CI `backend` job |
| 后端测试（Python 3.8，186 项） | ✅ 通过 | CI `backend-win7` job |
| 前端生产构建 | ✅ 通过 | CI `frontend` job |
| 前端 Win7 目标构建 | ✅ 通过 | CI `frontend-win7` job |
| 桌面端双环境配置检查 | ✅ 通过 | CI `desktop-config` job |
| 主进程语法检查（`node --check`） | ✅ 通过 | 同上 |
| 三系统功能一致性守护测试 | ✅ 通过 | `tests/test_feature_parity.py` |
| 升级前数据库备份测试 | ✅ 通过 | `tests/test_upgrade_backup.py` |
| 安装包构建（两个 job） | 由 `Build Desktop` 工作流执行 | 见 PR #12 |

## 3. Electron 22 → 45 升级影响评估

| 关注点 | 结论 |
|---|---|
| 主进程 API | 无破坏性变更（未使用 `remote`、`enableRemoteModule` 等已移除能力） |
| 渲染进程 | 业务页面通过 HTTP 加载，不依赖 Node 集成；`contextIsolation`/`sandbox` 保持开启 |
| 本地后端启动 | `spawn` + 健康检查逻辑与 Electron 版本无关 |
| 自动更新 | `electron-updater` 6.8 与 builder 26 配套；`channel` 显式设置为 `latest` |
| 用户数据兼容 | `%APPDATA%\AI-ERP` 路径未变，升级不迁移、不删除 |
| 已安装用户升级路径 | 1.1.0（Electron 22）→ 1.2.0（Electron 45）通过同一 `latest.yml` 通道升级 |

> 注意：从 1.1.0 升级到 1.2.0 时，安装包本身会替换 Electron 运行时；
> 安装前 `updater.js` 会先调用 `backupData()` 备份数据库与上传文件。

## 4. 未执行项

| 项目 | 原因 |
|---|---|
| Windows 10 / 11 真机完整业务回归（安装→登录→采购→销售→库存→财务→AI） | 本机为 Windows 11，可做冒烟但未覆盖全部模块；正式结论需在测试机执行 |
| Playwright E2E 全量 | 依赖浏览器与后端联调，本轮未在 CI 中启用 |
| 安装/覆盖升级的真实执行 | 需要在测试机运行安装包 |

上述项目在最终验收报告中列为"未通过/未执行"，不以 CI 构建成功替代。

## 5. 本机冒烟记录（Windows 11 26300）

| 项目 | 结果 |
|---|---|
| `platform.describe()` | `{"flavor":"modern","os":"Windows 11 10.0.26300","arch":"x64","channel":"latest"}` |
| 误装检测 `unsupportedReason()` | 空（主版本在 Win11 正常） |
| `npm run build:win7` | 成功，113 个产物 |
| `check-build-target.mjs` / `check-runtime-config.mjs` | 通过 |
| `makensis` 编译两个安装脚本 | 通过 |
