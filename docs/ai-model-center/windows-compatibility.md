# Windows 兼容性说明

目标平台：Windows 7 SP1 x64、Windows 10、Windows 11（沿用仓库既有打包架构：Electron + PyInstaller）。

## 一、依赖审计

| 项 | 结论 |
|---|---|
| 新增 Python 依赖 | **无**。加密用标准库 `hashlib/hmac/secrets/base64`，SSRF 校验用 `ipaddress/socket/urllib.parse` |
| HTTP 客户端 | 复用已有 `httpx==0.27.2`（requirements 未变） |
| TLS / 证书 | 沿用 httpx 默认 `certifi` 行为，未引入自定义证书链 |
| Electron / PyInstaller | 未改动打包配置；新代码全部在 `backend/app` 与 `frontend/src` 内 |
| 原生 DLL 收集 | 未新增，`cryptography`/OpenSSL 一类原生依赖被刻意避开 |
| Windows API | 未调用；密钥文件写入使用 `pathlib`，`chmod` 失败被忽略（Windows 语义不同） |
| 前端语法 | 新页面仅用 Vue 3 组合式 API + Element Plus，已被现有 `chrome108` 构建目标覆盖 |

## 二、数据目录与密钥文件

- 数据目录沿用 `AI_ERP_DATA_DIR`（桌面端由 Electron 指向 `%APPDATA%\AI-ERP\data`）。
- 主密钥文件：`<DATA_DIR>/ai_keys/master.key`（首次启动自动生成）。
- 桌面端升级安装只替换程序文件，数据目录保留，因此升级后旧密文仍可解密。
- 若客户清理了数据目录但保留了数据库，密钥文件丢失会导致解密失败 → 界面提示重新填写 Key，
  不会静默降级。

## 三、网络与代理

- 桌面端常见系统代理：传输层 `trust_env=False`，避免环境变量把请求导向未知代理（同时也是 SSRF 防护的一部分）。
- 企业内网自建模型需显式设置 `AI_ALLOW_PRIVATE_ENDPOINTS=1` 与 `AI_ALLOWED_PORTS`。
- 长耗时接口（能力探测）前端超时单独放宽到 120s，避免 20s 默认超时误报失败。

## 四、验证情况（如实说明）

- 已完成：Python 3.8 兼容写法（未使用 `X | None`、`list[str]` 等 3.9+ 语法在运行期求值的形式）、
  后端全量测试在开发机（Windows 10/11）通过、前端 `npm run build` 通过、业务页面浏览器验收通过。
- **未完成：Windows 7 SP1 实机验收**。当前环境没有 Win7 设备，CI 中的 Win7 构建 job 结果见 PR。
  因此本报告不宣称「已通过 Win7 实机验收」，只提供静态审计与自动化测试结论。
