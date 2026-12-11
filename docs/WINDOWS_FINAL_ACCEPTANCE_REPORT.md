# Windows 三系统兼容最终验收报告

> 报告时间：2026-12-11（复审）
> 分支：`feature/win-compat-a` ~ `feature/win-compat-e`（PR #9 ~ #13）
> **结论：代码层、依赖层、前端构建、两套 Electron 解包与 Windows 11 启动冒烟通过；
> Windows 7 真机验收未完成，完整 NSIS 安装包在本机生成 uninstaller 阶段被系统拦截，
> 因此本专项不能标记为"已完成"。**

## 1. 交付物

| 交付 | 位置 |
|---|---|
| 双运行环境打包配置 | `desktop/configs/{base,electron.modern,electron.win7}.json` |
| 运行环境适配层 | `desktop/electron/platform.js` |
| 构建脚本 | `desktop/scripts/build-flavor.mjs`、`desktop/scripts/build.ps1 -Flavor` |
| 安装包系统检测 | `desktop/installer/{modern,win7}.nsh` |
| 后端 Win7 依赖锁定 | `backend/requirements-win7.txt`、`requirements-dev-win7.txt` |
| Python 3.8 兼容检查 | `backend/scripts/check_py38_compat.py` |
| 前端 Win7 构建 | `frontend`（`npm run build:win7`） |
| CI 构建矩阵 | `.github/workflows/ci.yml`、`release.yml` |
| 升级前数据库备份 | `backend/app/database.py: backup_before_upgrade()` |
| 一致性守护测试 | `backend/tests/test_feature_parity.py` |
| 验收文档 | `docs/WINDOWS_*.md`、`docs/CROSS_PLATFORM_FEATURE_PARITY.md` |

## 2. 版本矩阵

| 项目 | Windows 7 | Windows 10 | Windows 11 |
|---|---|---|---|
| 安装包 | `AI-ERP-Setup-Win7-x64.exe` | `AI-ERP-Setup-Win10-11-x64.exe` | 同 Win10 |
| Electron | 22.3.27 | 45.7.0 | 45.7.0 |
| Chromium | 108.0.5359.215 | 156.0.8078.129 | 156.0.8078.129 |
| Python | 3.8.10（本机实测） | 3.11（CI）/ 3.13.15（本机） | 3.11（CI）/ 3.13.15（本机） |
| FastAPI | 0.115.4 | 0.115.4 | 0.115.4 |
| pydantic | 2.7.4 | 2.9.2 | 2.9.2 |
| SQLAlchemy | 2.0.36 | 2.0.36 | 2.0.36 |
| Pillow | 10.4.0 | 13.0.0 | 13.0.0 |
| 前端 | chrome108 目标 | modules 目标 | modules 目标 |
| 更新通道 | `win7.yml` | `latest.yml` | `latest.yml` |
| 支持功能 | **全部业务模块** | 全部 | 全部 |

## 3. 实际测试结果

### 3.1 已通过

| 测试 | 环境 | 结果 |
|---|---|---|
| 后端全量测试（现代） | Python 3.13.15 / Windows 11 | **195 passed** |
| 后端全量测试（Win7 依赖） | Python **3.8.10** / Windows x64 | **195 passed**（327.61s） |
| Python 3.8 静态兼容检查 | 165 个文件 | 通过 |
| 依赖轮子安装 | cp38 win_amd64 全量 wheel + `pip check` | 通过（无本机编译） |
| 前端主版本构建 | Node 24 / Vite 5.4 | 通过 |
| 前端 Win7 构建（chrome108） | Node 24 | 通过，114 个构建文件 |
| 构建目标锁定检查 | Node | 通过 |
| 双环境配置一致性检查 | Node | 通过 |
| Electron 主进程语法 | Node | 通过 |
| 安装包 NSIS include 编译 | makensis 3.0.4.1 | 通过（两个脚本） |
| Electron 45 解包构建 + 启动 | Windows 11 26300 | 通过：主窗口、`/api/health=ok`、Electron 45.7.0 / Chromium 156 |
| Electron 22 + Python 3.8 解包构建 + 启动 | Windows 11 26300 | 通过：主窗口、`/api/health=ok`、Electron 22.3.27 / Chromium 108；正常关闭无残留；**非 Win7 真机** |
| 完整 NSIS 安装包（两套） | Windows 11 本机 | ❌ 生成 uninstaller 的中间安装包 exit 2；未通过 |
| 升级前数据库备份 | 自动化用例 | 通过（3 项） |
| 老库结构迁移 | `test_schema_migration.py` | 通过（2 项） |
| 三系统功能一致性 | OpenAPI 断言 | 通过 |

### 3.2 未通过 / 未执行（不得以其它系统结果替代）

| 项目 | 状态 | 原因 |
|---|---|---|
| Windows 7 SP1 真机安装 | ❌ 未执行 | 无可用 Win7 虚拟机 |
| Windows 7 启动 / 登录 | ❌ 未执行 | 同上 |
| Windows 7 Chromium 108 渲染/中文输入法 | ❌ 未执行 | 同上 |
| Windows 7 Excel/PDF/打印 | ❌ 未执行 | 同上 |
| Windows 7 AI 联网（TLS/根证书） | ❌ 未执行 | 同上 |
| Windows 7 自动更新（win7 通道） | ❌ 未执行 | 同上 |
| Windows 10 真机全模块回归 | ⚠️ 未执行 | 本机为 Win11 |
| Windows 11 真机全模块回归 | ⚠️ 仅启动冒烟 | 未覆盖全部业务模块 |
| 完整 NSIS 安装/覆盖升级真实执行 | ❌ 未执行 | 本机安装包生成被拦截；需干净测试机 |
| 10 万行级数据库备份/迁移压测 | ❌ 未执行 | 未安排 |
| 真实大模型 API 请求 | ❌ 未执行 | 本机无 `LLM_API_KEY` |

## 4. 安装包

| 产物 | 状态 | 说明 |
|---|---|---|
| `desktop/release/modern-unpacked/` | ✅ 本机构建 | Electron 45.7.0，已启动冒烟 |
| `desktop/release/win7-unpacked/` | ✅ 本机构建 | Electron 22.3.27，已在 Win11 启动冒烟（非 Win7） |
| `desktop/release/AI-ERP-Setup-Win10-11-x64.exe` | ❌ 本机未完成 | NSIS uninstaller 生成阶段 exit 2；需干净 runner |
| `desktop/release/AI-ERP-Setup-Win7-x64.exe` | ❌ 本机未完成 | 同上 |
| `win7.yml` / `latest.yml` | ❌ 未生成 | 依赖完整 NSIS 构建 |

> 更新源当前为占位地址 `https://updates.example.com/ai-erp/`，正式发布前必须替换为客户实际目录，
> 并按 `latest.yml` / `win7.yml` 分目录上传。**占位地址不能视为自动更新已可用。**

## 5. 安全风险

1. **Electron 22 已停止安全维护**：Win7 兼容版不再获得 Chromium 安全补丁，仅作为"旧系统可用"的过渡方案；
   安装向导与文档必须持续提示该风险。
2. **Python 3.8 已 EOL**：同样不再获得安全更新，仅用于 Win7 后端运行时。
3. **TLS 环境依赖**：Win7 能否访问 AI 服务取决于系统补丁与根证书，代码侧不会关闭证书校验。
4. 未签名安装包：未配置代码签名证书，Windows 可能提示"未知发布者"；正式发布前需签名。

## 6. 后续必须完成（按优先级）

1. 在干净的 Windows runner 或关闭 SmartScreen/安全软件的测试机复验完整 NSIS 构建；本机 exit 2 的根因未定位到代码；
2. 在 Windows 7 SP1 x64 虚拟机执行 `WINDOWS_INSTALL_UPGRADE_TEST.md` 第 6 节全部步骤，记录日志与截图；
3. 在 Win7 上用真实 Key 验证 AI 请求（含超时/重试/异常提示）；
4. 若 PyInstaller 冻结后端在 Win7 启动失败，切换到"Python 3.8 嵌入式运行时 + 源码"分发方案；
5. 在 Windows 10 / 11 测试机做完整业务回归（安装→登录→采购→销售→库存→财务→AI→导入导出）；
6. 配置代码签名与真实更新源，按通道发布 `latest.yml` / `win7.yml`；
7. 补充 10 万行级数据的备份/迁移性能测试。

## 7. PR 记录

| PR | 内容 | 状态 |
|---|---|---|
| #9 | 双运行环境架构（Electron 22 / 45，配置、适配层、更新通道） | 已合并 |
| #10 | Python 3.8 / Windows 7 后端兼容修复 + 静态检查 + CI job | OPEN（CI 全绿） |
| #11 | 前端 Win7 构建目标锁定 + 双环境配置校验 + CI job | 已合并 |
| #12 | 安装包构建矩阵 + 更新通道分离 + build.ps1 双环境 | 已合并 |
| #13 | 一致性守护测试 + 升级前数据库备份 + 8 份验收文档 | OPEN（本分支，复审修复后待 CI） |

CI 结果以 GitHub Actions 为准；构建成功不等于 Windows 7 兼容成功。
