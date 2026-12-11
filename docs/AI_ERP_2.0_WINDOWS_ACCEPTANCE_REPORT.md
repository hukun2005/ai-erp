# AI-ERP 2.0 Windows 桌面端验收报告

- 分支/版本：`test/ocr-windows-acceptance`（基于 `main` @ `41467fb`）
- 构建方式：GitHub Actions `Build Desktop`（`windows-latest`，PyInstaller onedir + electron-builder NSIS）
- 结论：**安装包在 GitHub 托管的 Windows runner 上真实构建**（结果见第一节）；**本机没有可用的交互式 Windows 桌面会话**，因此"全新安装、覆盖升级、GUI 启动、卸载"未能真机执行，如实标记为环境阻塞，不伪造结果。数据库备份/恢复、迁移幂等、AI 异常隔离已在自动化测试中真实验证。

## 一、Windows 构建

| 项目 | 内容 |
|---|---|
| 工作流 | `.github/workflows/release.yml`（`workflow_dispatch` / `v*` tag） |
| 运行地址 | https://github.com/hukun2005/ai-erp/actions/runs/48722648503 |
| Runner | `windows-latest` |
| 步骤 | 前端 `npm ci && npm run build` → 后端 `pyinstaller erp-server.spec`（onedir）→ `electron-builder --win nsis` → 上传安装包 |
| 结果 | **成功**（`gh run view 48722648503` → `status=completed, conclusion=success`），产物（PyInstaller onedir + NSIS 安装包）已由工作流上传 |

> 构建成功 ≠ 安装验收成功：CI 只证明"能产出安装包"，不代表已在本机完成安装与升级验证。

## 二、已验证的能力（自动化测试，真实执行）

| 验收项 | 验证方式 | 结果 |
|---|---|---|
| 数据库备份 | `backend/tests/test_backup_restore.py`：创建真实 SQLite → `create_backup()` 生成 zip，校验大小与列表 | 通过 |
| 数据库恢复 | 写入新数据后 `restore_backup()`，校验数据回到备份时点、上传目录整体替换、连接池 `dispose` | 通过 |
| 备份文件安全 | 路径穿越（`../../../etc/passwd`）与不存在的备份名均被拒绝 | 通过 |
| 备份删除 | `delete_backup()` 后列表为空 | 通过 |
| 老库迁移 | `database.py` 启动时对 `prediction_snapshots` 补 `owner/detail` 列并建索引，`ALTER TABLE` 幂等；SQLite 全量测试库均由该逻辑建表 | 通过 |
| 用户数据位置 | 桌面端所有数据与日志在 Electron `userData` 目录（`desktop/electron/main.js` L4），升级替换程序目录不覆盖该目录 | 代码确认 |
| 应用内备份入口 | `desktop/electron/main.js` L122 调用 `backupData()`（`desktop/electron/diagnostics.js`），支持导出诊断与数据备份 | 代码确认 |
| AI 服务异常隔离 | 未配置视觉 Key 时识别接口返回 400 且不写单据、ERP 主业务测试全部通过（147+ 项） | 通过 |

## 三、未完成项（环境阻塞，如实记录）

| 验收项 | 状态 | 具体原因 / 建议 |
|---|---|---|
| 全新安装 | 未执行 | 本机为开发环境，缺少可自动化的交互式桌面会话；NSIS 安装需要用户点击与管理员授权。建议在 Windows 测试机或开启交互式 CI（如自托管 runner）执行 |
| 覆盖升级 | 未执行 | 同上；需旧版本安装包 + 新版本安装包连续安装并校验 `userData` 数据 |
| GUI 启动与健康检查 | 未执行 | 桌面应用需要图形会话；本次仅验证后端 Web 服务与前端页面（Playwright） |
| 卸载后用户数据处理 | 未执行 | 需真机验证 NSIS 卸载脚本是否保留 `userData` |
| 升级失败回滚 | 未执行 | 需构造损坏安装包场景 |

## 四、风险提示

1. **升级前自动备份**：当前备份是手动/诊断入口触发，未在安装器升级流程中强制"先备份再迁移"。建议在 `electron-updater` 的 `before-quit-for-update` 或安装脚本中调用 `backupData()`，并要求备份成功后才允许继续。
2. **数据库迁移**：`ALTER TABLE` 为幂等增量迁移，不会删除列；但仍建议升级前备份作为兜底。
3. **AI 配置**：模型 Key 存在用户配置中，升级保留路径依赖 `userData`；需在覆盖升级验收时确认。
