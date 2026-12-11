# Windows 10 / Windows 11 回归报告

> 原则：Windows 7 兼容不得以降低主版本的安全性、依赖或体验为代价。
> 本报告只记录**实际执行**的回归证据。

## 1. 主版本变化

| 项目 | 变更前 | 变更后 | 说明 |
|---|---|---|---|
| Electron | 22.3.27（EOL） | **45.7.0** | 受支持主版本，Chromium 156.0.8078.129 |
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
| 后端单元/集成测试（Python 3.13.15，195 项） | ✅ 通过 | 本机复审 |
| 后端测试（Python 3.8.10，195 项） | ✅ 通过 | 本机复审 + CI `backend-win7` |
| 前端生产构建 | ✅ 通过 | 本机 + CI `frontend` job |
| 前端 Win7 目标构建 | ✅ 通过（114 个文件） | 本机 + CI `frontend-win7` job |
| 桌面端双环境配置检查 | ✅ 通过 | 本机 + CI `desktop-config` job |
| 主进程语法检查（`node --check`） | ✅ 通过 | 同上 |
| 三系统功能一致性守护测试 | ✅ 通过 | `tests/test_feature_parity.py` |
| 升级前数据库备份测试 | ✅ 通过 | `tests/test_upgrade_backup.py` |
| 老库结构迁移测试 | ✅ 通过 | `tests/test_schema_migration.py` |
| Electron 45 解包构建 | ✅ 通过 | 本机 `modern-unpacked` |
| Electron 45 解包应用启动 | ✅ 通过 | 主窗口显示，`/api/health=ok` |
| Playwright E2E | ✅ 2 passed | 登录 + 经营驾驶舱真实数据 |
| 完整 NSIS 安装包 | ✅ CI / ❌ 本机 | CI run 48742961690 产出两套 exe 与 yml；本机 exit 2 |

## 3. Electron 22 → 45 升级影响评估

| 关注点 | 结论 |
|---|---|
| 主进程 API | 无破坏性变更（未使用 `remote`、`enableRemoteModule` 等已移除能力） |
| 渲染进程 | 业务页面通过 HTTP 加载，不依赖 Node 集成；`contextIsolation`/`sandbox` 保持开启 |
| 本地后端启动 | `spawn` + 健康检查逻辑与 Electron 版本无关 |
| 自动更新 | `electron-updater` 6.8 与 builder 26 配套；`channel` 显式设置为 `latest` |
| 用户数据兼容 | `%APPDATA%\AI-ERP` 路径未变，升级不迁移、不删除 |
| 已安装用户升级路径 | 1.1.0（Electron 22）→ 1.2.0（Electron 45）设计上走同一 `latest.yml` 通道；**未真机执行** |

> 注意：从 1.1.0 升级到 1.2.0 时，安装包本身会替换 Electron 运行时；
> 安装前 `updater.js` 会先调用 `backupData()` 备份数据库与上传文件。
> Electron 大版本切换属于高风险升级，必须先在测试机验证 `latest.yml` 下载、安装与数据保留。

## 4. 未执行项

| 项目 | 原因 |
|---|---|
| Windows 10 / 11 真机完整业务回归（安装→登录→采购→销售→库存→财务→AI） | 本机为 Windows 11，完成打包应用启动与核心自动化；未覆盖全部业务模块，正式结论需在测试机执行 |
| Playwright E2E 全量 | 本轮未跑全量；现只有 1 个决策中心 E2E 用例 |
| 安装/覆盖升级的真实执行 | 完整 NSIS 安装包在本机生成 uninstaller 阶段被系统拦截；需在测试机复验 |
| 真实大模型 API | 本机无 Key；只验证了未配置 Key 的规则引擎降级 |

上述项目在最终验收报告中列为"未通过/未执行"，不以 CI 构建成功替代。

## 5. 本机冒烟记录（Windows 11 26300）

| 项目 | 结果 |
|---|---|
| `platform.describe()` | `{"flavor":"modern","os":"Windows 11 10.0.26300","arch":"x64","channel":"latest"}` |
| 误装检测 `unsupportedReason()` | 空（主版本在 Win11 正常） |
| `npm run build:win7` | 成功，114 个构建文件 |
| `check-build-target.mjs` / `check-runtime-config.mjs` | 通过 |
| `makensis` 编译两个安装脚本 | 通过 |
| Electron 45 解包应用 | 主窗口显示；日志 `Electron=45.7.0 Chromium=156.0.8078.129`；`/api/health=ok` |
| Electron 22 解包应用（在 Win11 上） | 主窗口显示；日志 `Electron=22.3.27 Chromium=108.0.5359.215`，出现“建议改用主版本”提示；`/api/health=ok` |
| 关闭主窗口后的后端 | 两个 flavor 均验证：正常关闭主窗口后无 `AI-ERP` / `erp-server` 残留进程 |
