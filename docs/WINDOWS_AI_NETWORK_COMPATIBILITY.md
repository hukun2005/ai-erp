# Windows AI 与网络兼容性报告

> 目标：AI 功能在三个系统上都能真实工作，且**不得通过关闭 HTTPS 证书校验**伪造连通。
> 状态：代码/配置层面已确认；Windows 7 真实 TLS 连通性**未验证**。

## 1. AI 链路结构

```text
Electron 渲染进程 → 本地 FastAPI（127.0.0.1:8790） → httpx → 大模型 API（HTTPS）
```

- 前端不直连模型服务，统一由后端调用；
- 模型配置来自 `%APPDATA%\AI-ERP\data\.env`（`LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`）；
- 未配置 Key 时自动降级为内置规则引擎，AI 菜单不可用时不会导致其他模块异常。

## 2. 与运行环境相关的兼容点

| 关注点 | 实现 | Win7 风险 |
|---|---|---|
| HTTPS 客户端 | Python `httpx` + `certifi` 证书包 | 低：证书包随包分发，不依赖系统证书库 |
| TLS 协议 | Python 3.8 `ssl` 默认 TLS 1.2+ | **高**：Win7 需 SP1 + 根证书更新 + 启用 TLS 1.2（KB3140245 等） |
| 证书校验 | **始终开启**（未使用 `verify=False`） | 不降级、不豁免 |
| 超时/重试 | `LLM_TIMEOUT_SECONDS=45`，工具轮次 `LLM_MAX_TOOL_ROUNDS=6`，调用上限 12 | 一致 |
| 视觉模型（OCR） | `VISION_TIMEOUT_SECONDS=60`，图片本地压缩至 2000px | 一致 |
| 流式输出 | 后端 SSE（`/api/ai/...stream`），浏览器 `fetch` + `ReadableStream` | Chromium 108 支持 |
| 前端网络 | `axios` + `fetch`，无 Edge/IE 专有 API | 一致 |
| 代理 | 遵循 `HTTP_PROXY`/`HTTPS_PROXY`（httpx 默认行为） | 需真机确认企业代理场景 |

## 3. 已执行的验证

| 项目 | 方法 | 结果 |
|---|---|---|
| 未配置 Key 时降级 | 自动化测试（AI 路由） | ✅ 通过 |
| AI 工具调用与权限 | `tests/` 中工具链测试 | ✅ 通过 |
| 超时/异常回退 | 服务层测试 | ✅ 通过 |
| 图片识别链路 | `tests/test_inbound_recognize.py`（33 项，含假模型） | ✅ 通过 |
| 证书校验是否被关闭 | 代码扫描：无 `verify=False`、无 `SSL_CERT_NONE` | ✅ 通过 |
| Win7 真实 HTTPS 请求 | — | ❌ 未执行 |

## 4. Windows 7 TLS 前置条件（部署检查表）

Win7 默认不带现代根证书，且可能未启用 TLS 1.2。部署前需确认：

1. 已安装 **SP1**；
2. 已安装根证书更新（`KB931125` 根证书更新 / 微软根证书计划）；
3. 已启用 TLS 1.2（`KB3140245` + 注册表 `SecureProtocols` 或 `DefaultSecureProtocols`）；
4. 系统时间正确（证书有效期校验）；
5. 若走企业代理，代理本身支持 TLS 1.2 且能访问模型域名。

检查脚本（在 Win7 上执行）：

```powershell
# 查看系统版本与 SP
systeminfo | Select-String "OS Name","OS Version","System Type"

# 测试 TLS 1.2 连通性（PowerShell 5.1+）
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Invoke-WebRequest -Uri "https://api.openai.com/v1/models" -UseBasicParsing -TimeoutSec 10

# 或使用打包内的证书包做 Python 侧验证
& "$env:LOCALAPPDATA\Programs\AI-ERP\resources\backend\erp-server.exe" --version
```

## 5. 失败时的正确处理（禁止事项）

| 现象 | 禁止做法 | 正确做法 |
|---|---|---|
| TLS 握手失败 | 关闭证书校验 `verify=False` | 补齐系统根证书/TLS 1.2，或改用支持旧系统的网关代理 |
| 证书过期 | 跳过校验 | 校正系统时间，更新根证书 |
| 模型接口不通 | 伪造成功提示 | 界面明确提示"AI 服务不可用 + 具体错误码"，其他功能不受影响 |
| 代理环境不通 | 写死直连 | 在 `.env` 配置代理，并记录在诊断包 |

以上要求已写入代码审查约定：AI 调用层不允许出现关闭校验的分支。

## 6. 未解决

1. Windows 7 真实 TLS 连通性、根证书状态未验证；
2. 企业代理/防火墙场景未验证；
3. 大模型服务端对旧 TLS 客户端的兼容性取决于服务商，需在真机用实际 Key 测试；
4. 未在 Win7 上测试流式输出（SSE）与长连接断开后的重连表现。
