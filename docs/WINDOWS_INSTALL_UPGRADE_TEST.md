# Windows 安装 / 升级 / 卸载测试

> 状态：CI 已构建两套 NSIS 安装包（run 48742961690）；**真实安装/升级/卸载尚未在 Windows 7、10、11 测试机上执行**。

## 1. 安装包一览

| 安装包 | 适用系统 | Electron | 更新元数据 | 更新目录 |
|---|---|---|---|---|
| `AI-ERP-Setup-Win10-11-x64.exe` | Windows 10 / 11 x64 | 45.7.0 | `latest.yml` | `https://updates.example.com/ai-erp/` |
| `AI-ERP-Setup-Win7-x64.exe` | Windows 7 SP1 x64 | 22.3.27 | `win7.yml` | `https://updates.example.com/ai-erp/win7/` |
| `AI-ERP-Setup-Win7-x86.exe` | 32 位 Windows 7 | — | — | **不提供**（未验证，不声明支持） |

## 2. 安装前系统检测（已实现）

### 2.1 主版本（`installer/modern.nsh`）

| 检测 | 行为 |
|---|---|
| 非 64 位 | 阻断，提示仅提供 64 位安装包 |
| 无 `CurrentMajorVersionNumber` 且 `CurrentVersion=6.1` | 阻断，提示改用 `AI-ERP-Setup-Win7-x64.exe` |
| 无 `CurrentMajorVersionNumber` 且为 8/8.1 | 阻断，提示升级系统 |
| `CurrentMajorVersionNumber>=10` | 正常安装（Windows 10/11；旧写法会把该值误判为 6.3） |
| 已安装 Win7 兼容版（`HKCU\Software\AI-ERP\Flavor=win7`） | 提示"将替换程序文件，用户数据保留"，可继续 |

### 2.2 Win7 兼容版（`installer/win7.nsh`）

| 检测 | 行为 |
|---|---|
| 非 64 位 | 阻断（32 位未验证） |
| `CurrentMajorVersionNumber>=10`（Win10/11） | **阻断**，提示使用主版本安装包 |
| `CurrentVersion != "6.1"`（Win8/8.1） | **阻断**，提示不在支持范围 |
| Windows 7 但 `CSDVersion` 为空（未装 SP1） | **阻断**，要求先安装 SP1 |
| 已安装主版本（`Flavor=modern`） | **阻断**，不允许兼容版覆盖主版本 |
| 其他（Win7 SP1 x64） | 正常安装 |

安装/卸载会写入 `HKCU\Software\AI-ERP`：`Flavor`（modern/win7）、`Channel`、`Version`，用于后续覆盖保护与技术支持定位。

## 3. 数据保护

| 项目 | 行为 |
|---|---|
| 用户数据位置 | `%APPDATA%\AI-ERP\data`（数据库、上传文件、日志、.env） |
| 卸载 | `deleteAppDataOnUninstall=false`，卸载只删程序文件 |
| 安装新版本 | 覆盖程序目录，不动 `%APPDATA%` |
| 自动更新前 | `updater.js` 先 `backupData()` 生成 zip 备份 |
| 数据库升级前 | 后端 `backup_before_upgrade()` 生成 `data/backups/erp-preupgrade-<version>-<时间>.db` |

## 4. 升级路径矩阵

| 从 | 到 | 路径 | 状态 |
|---|---|---|---|
| 1.1.0（Electron 22） | 1.2.0 主版本（Electron 45） | 同一 `latest` 通道自动更新 | 代码支持，未真机执行 |
| 1.2.0 主版本 | 1.2.x 主版本 | `latest` 通道 | 代码支持 |
| 1.1.0 | 1.2.0 Win7 兼容版 | `win7` 通道（需手动指向） | 代码支持，未真机执行 |
| Win7 兼容版 | 主版本 | 安装包需人工确认（NSIS 提示） | 代码支持 |
| 主版本 | Win7 兼容版 | **禁止**（NSIS 阻断） | 代码支持 |

## 5. 已执行的验证

| 验证 | 方法 | 结果 |
|---|---|---|
| 安装包配置一致性 | `node desktop/scripts/check-runtime-config.mjs` | ✅ 通过 |
| Electron 版本隔离 | 同上（22.3.27 vs 45.7.0） | ✅ 通过 |
| 产物命名不冲突 | 同上 | ✅ 通过 |
| 更新通道分离 | 同上（`win7` vs `latest`，URL 不同） | ✅ 通过 |
| NSIS 脚本语法 | `makensis 3.0.4.1` 编译两个 `.nsh` | ✅ 通过 |
| Electron 22/45 解包构建 | `build-flavor.mjs <flavor> --dir` | ✅ 两个 flavor 均通过 |
| 完整 NSIS 安装包（本机） | `electron-builder --win nsis` | ❌ 生成 uninstaller 的中间安装包 exit 2 |
| 完整 NSIS 安装包（CI） | `Build Desktop` 工作流（modern / win7 两个 job） | ✅ run 48742961690：两套 exe + `latest.yml` / `win7.yml` 均产出 |
| 安装包真实安装/卸载 | — | ❌ 未在测试机执行 |
| Win7 真机安装/卸载 | — | ❌ 未执行 |

## 6. 真机验收步骤（待执行）

```
1. 准备 Windows 7 SP1 x64（已装 SP1、根证书更新、TLS 1.2 可用）
2. 运行 AI-ERP-Setup-Win7-x64.exe
   - 期望：正常进入安装向导，安装目录可改，创建桌面/开始菜单快捷方式
3. 启动应用
   - 期望：出现启动画面 → 主窗口 → 登录页；无"系统不受支持"弹窗
4. 登录 admin/admin123，检查菜单包含采购/销售/库存/财务/AI 全部模块
5. 卸载（控制面板）
   - 期望：程序文件删除，%APPDATA%\AI-ERP\data\erp.db 保留
6. 重新安装并启动
   - 期望：直接读取原数据库，业务数据完整
7. 覆盖安装（先装 Win7 版，再尝试主版本安装包）
   - 期望：主版本提示"Windows 7 无法运行"，阻断
8. 反向：先装主版本，再运行 Win7 安装包
   - 期望：阻断并提示已安装主版本
```

每一步需截图 + 记录 `%APPDATA%\AI-ERP\logs` 日志；失败项写入最终验收报告，不得跳过。
