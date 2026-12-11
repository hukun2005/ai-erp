# Windows 7 兼容性报告

> 目标：Windows 7 SP1 x64 用户可以使用与 Windows 10/11 **完全相同**的业务功能，而不是功能缩水版。
> 结论先行：**构建链路与后端兼容已验证；Windows 7 真机安装/运行尚未验证**（无可用 Win7 虚拟机），
> 因此本报告不声明"Windows 7 兼容已完成"。

## 1. 运行环境定义

| 项目 | Windows 7 兼容版 | Windows 10/11 主版本 |
|---|---|---|
| 安装包 | `AI-ERP-Setup-Win7-x64.exe` | `AI-ERP-Setup-Win10-11-x64.exe` |
| Electron | **22.3.27**（最后支持 Win7 的版本） | **45.7.0** |
| Chromium | 108.0.5359.215 | 156.0.8078.129 |
| Python | **3.8.10** | 3.11（CI） |
| 依赖锁定 | `backend/requirements-win7.txt` | `backend/requirements.txt` |
| 前端构建目标 | `chrome108` | `modules`（Vite 默认） |
| 更新通道 | `win7.yml` | `latest.yml` |
| 业务代码 | 同一份 | 同一份 |
| 数据库结构 | 同一份 `models.py` | 同一份 `models.py` |

两套环境**只在打包/运行时层面分离**，不存在两份业务实现。

## 2. 已完成的兼容工作

### 2.1 Electron 22 运行环境

- `desktop/configs/electron.win7.json`：固定 `electronVersion: 22.3.27`，不改动主版本依赖；
- `desktop/electron/platform.js`：运行环境适配层，提供 flavor、系统识别、更新通道、误装提示；
- Electron 22 与 45 的 API 差异审计：主进程使用的 API 在两个版本签名一致，**无需在业务代码中分叉**；
- `desktop/installer/win7.nsh`：安装前检测位数/系统版本/已装主版本。

### 2.2 Python 3.8 后端

实测环境：CPython **3.8.10** + Windows x64，独立 venv，只安装 `requirements-dev-win7.txt`。

**依赖轮子验证**（`pip download --only-binary=:all: --python-version 38 --abi cp38 --platform win_amd64`）：
全部依赖均可解析到 cp38 / py3-none-any 轮子，无需本机编译器，包括
`pydantic_core-2.18.4-cp38-win_amd64`、`pillow-10.4.0-cp38-win_amd64`、`lxml-6.2.1-cp38-win_amd64`、
`greenlet-3.1.1-cp38-win_amd64`、`SQLAlchemy-2.0.36-cp38-win_amd64`。

**代码修复**（对应审计报告 3.2 的 5 类问题）：

| 文件 | 修复 |
|---|---|
| `app/models.py` | `Mapped[float \| None]` 等 11 处 → `Mapped[Optional[...]]` |
| `app/routers/decision.py` | Pydantic/FastAPI 注解 → `Optional[...]` |
| `app/routers/ai.py` | 同上 |
| `app/services/invoice_matching.py` | 补 `from __future__ import annotations` |
| `tests/test_inbound_recognize.py` | `removeprefix` → 等价实现 |
| `desktop_entry.py` | 补 future import，修复 `list[logging.Handler]` 在 3.8 的 def 阶段 `TypeError`（打包后端的真实入口） |
| `scripts/check_sms.py` | 补 future import，修复 `dict[str, str]` 同类问题 |

**回归结果**：`pytest` 全量通过（包含 OCR、财务、权限、AI 工具、现金流等 **195 项**；
Python 3.8.10 实测 327.61 秒；现代 Python 3.13.15 同样 195 项）。

**防回退**：`backend/scripts/check_py38_compat.py` 三道检查（3.8 语法、运行期注解、3.9+ 标准库），
默认扫描整个 backend（165 个 py 文件），由 `tests/test_py38_compat.py` 与 CI `backend-win7` job 强制执行。

### 2.3 前端（Chromium 108）

- `vite.config.js` 增加 `win7` 模式，`build.target = 'chrome108'`；
- 实测 `npm run build:win7` 成功（114 个构建文件）；
- 源码扫描未发现 Chromium 108 不支持的 API，**不需要 Polyfill**，也没有删除任何页面功能；
- `check-build-target.mjs` 与 CI `frontend-win7` job 锁定该目标。

### 2.4 安装包与更新

- 安装包命名区分两个环境，互不覆盖；
- 安装包检测使用 `CurrentMajorVersionNumber` 而不是 `CurrentVersion`（Windows 10/11 的
  `CurrentVersion` 仍是 6.3，旧写法会把主版本误判成 Windows 8.1 并拒绝安装）；
- Win7 安装包检测：64 位、Windows 7（6.1）、SP1、已装主版本拦截；
- 更新通道 `win7` 与 `latest` 分离，Win7 不会收到主版本更新，反之亦然；
- `autoUpdater.allowDowngrade = false`，安装前自动备份数据（原有能力保留）。

> 更新源仍是占位地址，自动更新未做真实拉取；不能把“通道已分离”当成“更新已验证”。

## 3. 已验证 / 未验证清单

| 验收项 | 状态 | 依据 |
|---|---|---|
| Python 3.8 安装全部依赖 | ✅ 已验证 | 本机 3.8.10 venv + `pip check` |
| Python 3.8 下后端全量测试 | ✅ 已验证 | 本机 195 passed |
| 前端 Chromium 108 目标构建 | ✅ 已验证 | 本机 + CI job |
| Electron 22 解包构建 | ✅ 已验证 | `win7-unpacked` 生成，日志 Electron 22.3.27 / Chromium 108.0.5359.215 |
| Python 3.8 冻结后端 | ✅ 已验证（Win11） | PyInstaller 6.11.1 产物 `/api/health=ok`，自动建库/WAL/日志正常 |
| Electron 22 + Python 3.8 解包应用启动 | ✅ 仅在 Windows 11 上冒烟 | 主窗口显示、后端健康、正常关闭无残留；**不等于 Win7 启动** |
| 安装包 NSIS 脚本可编译 | ✅ 已验证 | makensis 3.0.4.1 编译通过 |
| 完整 NSIS 安装包构建 | ✅ CI / ❌ 本机 | GitHub windows-latest 构建成功（run 48742961690，`AI-ERP-Setup-Win7-x64.exe` 97,013,704 bytes）；本机生成 uninstaller 的中间安装包被系统拦截（exit 2） |
| 安装包在 Win7 真实安装 | ❌ **未验证** | 无 Win7 环境 |
| 应用在 Win7 启动/登录 | ❌ **未验证** | 同上 |
| Win7 下 Chromium 108 渲染/输入法/打印 | ❌ **未验证** | 同上 |
| Win7 下 AI 联网（TLS/根证书） | ❌ **未验证** | 同上 |
| Win7 下 Excel/PDF 导入导出 | ❌ **未验证** | 同上 |
| Win7 下自动更新拉取 `win7.yml` | ❌ **未验证** | 同上 |

## 4. 已知技术风险（如实记录）

1. **PyInstaller**：6.x 官方支持范围是 Windows 8+，但其 bootloader 以 `_WIN32_WINNT=0x0601`
   （Windows 7 特性级别）编译。冻结后的 `erp-server.exe` 能否在 Win7 启动需真机确认。
   - 替代方案（若真机失败）：Win7 包改用 **Python 3.8 嵌入式运行时 + 源码** 方式分发，
     由 Electron 直接 `spawn python.exe desktop_entry.py`，彻底绕开 bootloader 的 OS 限制；
     该方案不影响 Win10/11 主版本。
2. **TLS/证书**：后端 `httpx` 使用 Python 3.8 自带的 OpenSSL 1.1.1k 和 `certifi` CA 包，
   不使用 Windows SChannel 的证书库；因此系统根证书更新对 AI HTTP 客户端不是硬依赖。
   但 Electron/Chromium 自身的 HTTPS、企业代理/杀毒软件的 TLS 中间人、以及目标服务端是否
   接受旧客户端仍受 Windows 7 环境影响。必须在 Win7 真机用实际端点验证，**不得关闭证书校验**。
3. **Electron 22 已 EOL**：不再有安全更新。Win7 兼容版必须提示安全风险，不得宣称与主版本同等安全。

## 5. 复现方法（供后续真机验收）

```powershell
# 1. 构建 Win7 兼容版（需本机 py -3.8 可用）
powershell -ExecutionPolicy Bypass -File desktop\scripts\build.ps1 -Flavor win7

# 2. 产物
#    desktop\release\AI-ERP-Setup-Win7-x64.exe
#    desktop\release\win7.yml
#
# 只验证 Electron 解包（不生成 NSIS 安装包）：
node desktop\scripts\build-flavor.mjs win7 --dir

# 3. 在 Windows 7 SP1 x64 上安装后检查
#    %APPDATA%\AI-ERP\logs\main.log        Electron 主进程日志（含 flavor/Electron/Chromium）
#    %APPDATA%\AI-ERP\data\logs\backend.log 后端日志
#    %APPDATA%\AI-ERP\data\erp.db          数据库
#    菜单「数据 → 一键发送诊断」可导出环境信息
```

验收时必须记录真实截图/日志；不得通过修改系统版本或跳过测试获得"通过"。
