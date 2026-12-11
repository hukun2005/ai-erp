# 跨平台功能一致性（Feature Parity）

> 目标：Windows 7 / 10 / 11 用户看到的功能、权限、接口、数据结构完全一致；
> 允许差异只存在于"底层运行时"（Electron 二进制、Python 版本、浏览器内核）。

## 1. 一致性是如何保证的

| 层面 | 是否共用 | 机制 |
|---|---|---|
| 业务代码 | ✅ 同一份 | 两个安装包从**同一 commit** 打包 |
| API 定义 | ✅ 同一份 | FastAPI 路由，无分支代码 |
| 数据库模型 | ✅ 同一份 | `app/models.py`，同一套 `ensure_schema()` |
| 权限体系 | ✅ 同一份 | `permissions.py` + `scoping.py` |
| AI 工具 | ✅ 同一份 | `app/ai/tools/*` |
| 报表/计算 | ✅ 同一份 | `app/services/*` |
| 前端页面 | ✅ 同一份 | 仅构建目标不同（`chrome108` vs `modules`） |
| 桌面壳 | ✅ 同一份 | `desktop/electron/*`，差异收敛在 `platform.js` |
| Electron 二进制 | ❌ 不同 | 22.3.27 vs 45.7.0 |
| Python 运行时 | ❌ 不同 | 3.8.10 vs 3.11（CI）/ 3.13（本机复审） |
| 依赖小版本 | ❌ 部分不同 | `requirements-win7.txt` 的 6 个包降级 |
| 更新通道 | ❌ 不同 | `win7.yml` vs `latest.yml` |

**不存在**：两套业务实现、两套权限逻辑、Win7 专用功能删减。
**不存在**：页面里散落的 `if (isWindows7)` 判断（系统差异只在 `platform.js` 与安装包脚本中）。

## 2. 功能清单与验收状态

| 业务域 | 模块 | 接口前缀 | 结构一致 | 运行时验证（Win10/11） | 运行时验证（Win7） |
|---|---|---|---|---|---|
| 基础 | 登录/用户/角色 | `/api/auth` `/api/users` | ✅ | ✅ 单元/集成 | ❌ 待真机 |
| 基础 | 系统配置 | `/api/settings` | ✅ | ✅ | ❌ 待真机 |
| 基础 | 消息通知 | `/api/inbox` `/api/notifications` | ✅ | ✅ | ❌ 待真机 |
| 采购 | 采购申请/询价/订单 | `/api/purchase-requisitions` `/api/purchase-inquiries` `/api/purchase-orders` | ✅ | ✅ | ❌ 待真机 |
| 采购 | 采购入库 | `/api/inbounds` | ✅ | ✅ | ❌ 待真机 |
| 销售 | 报价/订单 | `/api/quotations` `/api/sales-orders` | ✅ | ✅ | ❌ 待真机 |
| 销售 | 销售出库 | `/api/outbounds` | ✅ | ✅ | ❌ 待真机 |
| 销售/采购 | 退货 | `/api/returns` | ✅ | ✅ | ❌ 待真机 |
| 仓储 | 商品/仓库/库存 | `/api/products` `/api/warehouses` `/api/inventory` | ✅ | ✅ | ❌ 待真机 |
| 仓储 | 盘点/调拨/调整 | `/api/stocktakes` `/api/transfers` `/api/stock-adjustments` | ✅ | ✅ | ❌ 待真机 |
| 财务 | 应收应付/收付款 | `/api/finance` | ✅ | ✅ | ❌ 待真机 |
| 财务 | 银行对账/对账总览 | `/api/bank` `/api/reconciliation` | ✅ | ✅ | ❌ 待真机 |
| 财务 | 总账/会计期间 | `/api/ledger` `/api/period` | ✅ | ✅ | ❌ 待真机 |
| 财务 | 报表/税务 | `/api/reports` `/api/tax` | ✅ | ✅ | ❌ 待真机 |
| AI | 智能中心（NL 查询/工具调用） | `/api/ai` | ✅ | ✅（含工具链测试） | ❌ 待真机 |
| AI | 经营决策中心 | `/api/decision` | ✅ | ✅ | ❌ 待真机 |
| AI | 现金流预测 v2 | `/api/decision/cashflow*` | ✅ | ✅ | ❌ 待真机 |
| AI | 客户/供应商智能 | `/api/decision/customers` `/suppliers` | ✅ | ✅ | ❌ 待真机 |
| AI | 需求预测 | `/api/decision/demand*` | ✅ | ✅ | ❌ 待真机 |
| AI | 图片识别（OCR） | `/api/vision` | ✅ | ✅（含 33 项测试） | ❌ 待真机 |
| AI | 自动化规则/审批规则 | `/api/automations` `/api/approval-rules` | ✅ | ✅ | ❌ 待真机 |
| 数据 | 导入导出 | `/api/data-exchange` | ✅ | ✅ | ❌ 待真机 |
| 数据 | 备份恢复 | `/api/backups` | ✅ | ✅ | ❌ 待真机 |
| 数据 | 打印/模板 | `/api/print` `/api/templates` | ✅ | ✅ | ❌ 待真机 |

> 「运行时验证（Win10/11）」指在 Python 3.11 与 Electron 45 构建链路上通过自动化测试；
> 真机全模块回归仍需在测试机执行，见 `WINDOWS10_WINDOWS11_REGRESSION_REPORT.md`。

## 3. 自动化守护

`backend/tests/test_feature_parity.py`：

1. 按上表断言每个业务域的接口前缀仍存在于 OpenAPI；
2. 断言 OpenAPI 能正常生成且路径数量 > 100。

由于两个安装包从同一 commit 打包，只要 CI 通过，**"Win7 版少了某个模块"在结构上不可能发生**；
剩下唯一的变量是运行时（Win7 真机），必须单独验收。

## 4. 允许的差异（已评审）

| 差异 | 是否影响功能 | 说明 |
|---|---|---|
| Electron 22 vs 45 | 否 | API 签名一致，未使用已移除能力 |
| Chromium 108 vs 156 | 否 | 前端未使用 108 不支持的 API，构建目标已锁定 |
| Python 3.8 vs 3.11 | 否 | 后端全量测试在两个版本均通过 |
| 6 个依赖小版本降级 | 否 | 仅 Win7 构建使用，主版本不降级 |
| 更新通道不同 | 否（预期） | 防止两个运行时互相覆盖 |
