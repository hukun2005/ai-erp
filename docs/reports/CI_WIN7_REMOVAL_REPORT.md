# AI-ERP Windows 7 / Chromium 108 专项清理报告

本次按要求仅清理 Windows 7 / Chromium 108 专项检查，不删除通用业务测试或安全测试。

## CI 变更

- `.github/workflows/ci.yml`
  - 移除 `backend-win7`（Python 3.8 / Win7 兼容关键路径）任务。
  - 移除 `frontend-win7`（Win7 / Chromium 108 构建）任务。
  - 保留 `backend`（Python 3.11 全量 pytest）。
  - 保留 `frontend`（现代生产构建）。
  - 保留 `desktop-config`（桌面端现代配置检查，改名为“桌面端配置检查”）。
  - 保留 `e2e`（Playwright + 真实后端全量 E2E）。
- `.github/workflows/release.yml`
  - 移除 `win7` 兼容版安装包 job。
  - `release` job 只依赖 `modern`，只下载/发布现代 Windows 10/11 产物。
  - 保留 `modern` Windows 10/11 安装包构建。

## 前端构建目标

- `frontend/package.json` 移除 `build:win7`、`check:win7` 脚本。
- `frontend/vite.config.js` 移除 `win7`/`chrome108` 分支，始终使用现代 `modules` target，构建标识为 `modern`。
- 未修改任何业务页面或通用构建逻辑。

## 桌面端配置检查

- `desktop/scripts/check-runtime-config.mjs` 改为只校验现代 Electron 45.7.0 配置：
  - 产品标识/卸载保留用户数据；
  - 使用手册存在；
  - 安装包命名/更新通道；
  - NSIS 的 `customInit` / `RunningX64` / Win10/11 `CurrentMajorVersionNumber`；
  - 主进程平台适配层提供更新通道与系统匹配性检查。
- 不再要求 Win7 Electron 22.3.27、Win7 更新通道或 Win7 NSIS 脚本。
- 历史配置/脚本文件如仍留在仓库，仅作为历史资料，不参与任何 CI 任务或本次验收。

## 保留的通用质量门禁

- 后端全量 pytest。
- 前端生产构建。
- 桌面端现代配置检查与主进程语法检查。
- Playwright + 真实后端 E2E。
- 后端启发式置信度单测、权限矩阵测试、数据库迁移相关既有测试均未被删除。

## 验证

- `node desktop/scripts/check-runtime-config.mjs`：通过（Electron 45.7.0 / modern latest）。
- 前端 `npm run build`：通过。
- 未等待/未要求 Windows 7 或 Chromium 108 专项检查。
