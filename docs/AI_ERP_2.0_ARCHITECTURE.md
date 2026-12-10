# AI-ERP 2.0 系统架构设计

## 一、总体结构

```
┌────────────────────────────────────────────────────────────┐
│ 前端 Vue 3 + Element Plus + ECharts (frontend/)            │
│  经营驾驶舱 / AI 智能中心 / 业务单据 / 财务报表            │
└───────────────────────────┬────────────────────────────────┘
                            │ HTTP / JSON（JWT）
┌───────────────────────────▼────────────────────────────────┐
│ FastAPI 接口层 (backend/app/routers/)                       │
│  鉴权 → 权限校验 → 数据范围 → 业务校验 → 调用服务          │
└───────────────────────────┬────────────────────────────────┘
                            │
┌───────────────────────────▼────────────────────────────────┐
│ 领域服务层 (backend/app/services/)                          │
│  业务单据：sales / purchase / inventory / production ...   │
│  财务：finance_calc / gl / receivables / payables / period │
│  智能：decision_center / cashflow / customer_intel /       │
│        supplier_intel / demand_forecast / ai_service       │
│  安全：permissions / scoping / ai_audit                    │
└───────────────────────────┬────────────────────────────────┘
                            │ SQLAlchemy ORM
┌───────────────────────────▼────────────────────────────────┐
│ SQLite（桌面版）/ 可替换数据库（backend/app/models.py）     │
└────────────────────────────────────────────────────────────┘
```

Electron 桌面版把前端静态资源与 PyInstaller 打包的后端一起分发，后端同源托管
`web/`，用户无需单独安装 Python。

## 二、代码目录

| 路径 | 职责 |
| --- | --- |
| `backend/app/main.py` | 应用装配、路由注册、启动迁移、静态资源托管 |
| `backend/app/models.py` | 全部 ORM 模型（含本次新增 3 张 AI 表） |
| `backend/app/permissions.py` | 角色、权限、数据范围、字段级成本权限 |
| `backend/app/scoping.py` | 按角色生成查询过滤条件 |
| `backend/app/routers/` | 接口层，一资源一路由 |
| `backend/app/services/` | 领域逻辑，路由不直接写复杂计算 |
| `backend/app/ai/tools/` | AI 可调用工具，统一注册与参数校验 |
| `backend/tests/` | pytest 接口与单元测试 |
| `frontend/src/views/` | 业务页面 |
| `frontend/src/api/index.js` | 前端接口封装，按领域分组 |
| `desktop/` | Electron 主进程、安装包配置、构建脚本 |
| `.github/workflows/` | CI 与 Windows 安装包流水线 |

## 三、关键设计决策

### 1. 规则算数，模型解释

健康评分、异常、现金流、需求预测全部由确定性代码计算。大模型只读取结构化结果，
负责解释原因、生成建议文案，禁止让模型输出未经计算的金额或分数。

原因：经营数字一旦被模型“编”，无法审计、无法复现，也无法在客户质疑时给出依据。

### 2. 金额只走一个引擎

`finance_calc.py` 是唯一金额计算入口：
- Decimal 计算，避免浮点误差；
- 统一 2 位小数、ROUND_HALF_UP；
- 价税分离、订单合计、销货成本、毛利、增长率、百分比全部在此实现。

新增报表如果绕过它，测试与对账口径就会分叉。

### 3. 权限三层校验

1. 路由依赖 `require_perm("xxx")`：能否进入该功能；
2. 服务层 `owner=scope_owner(user)`：只能看本人数据；
3. 字段级：`can_view_cost` / `include_finance` 控制成本、毛利、资金等敏感字段是否返回。

前端隐藏菜单只是体验优化，不构成安全边界。

### 4. AI 操作分级

`ai_audit.py` 把动作分为 L1 只读、L2 草稿、L3 高风险。L3 调用直接返回
`pending_approval`，业务侧不会执行；审批通过后才由原业务接口继续。
相同 `idempotency_key` 24 小时内只允许一次成功操作。

### 5. 服务层可测试

所有计算服务只依赖 `Session` 和基础参数，不依赖 FastAPI 请求对象，
因此可以单测，也可以被定时任务、AI 工具、命令行脚本复用。

## 四、数据流示例：每日经营报告

```
GET /api/decision/report/daily
  → require_perm("finance:view")
  → decision_center.daily_report(db, day, owner=None, include_finance=True)
      → core_metrics()：销售/采购/库存/应收应付/资金
      → detect_anomalies()：12 类规则
      → 生成 sections / priorities / confidence
  → 返回 JSON（含数据来源、口径、置信度）
```

## 五、扩展点

| 需求 | 扩展位置 |
| --- | --- |
| 新增经营指标 | `decision_center.core_metrics` + 健康维度 |
| 新增异常规则 | `decision_center.detect_anomalies` + `TYPE_LABELS` |
| 新增预测模型 | `demand_forecast.MODEL_VERSION` 与新算法函数，保留留痕 |
| 新增 AI 工具 | `app/ai/tools/` 注册，自动继承权限与数据范围 |
| 新增角色 | `permissions.ROLE_DEFINITIONS`，同时在测试补权限矩阵 |
| 替换数据库 | 修改 `DATABASE_URL`，注意 SQLite 专有 `func.date` 用法 |

## 六、非功能约束

- 单次分析查询按 180 天窗口限制，避免全表扫描；
- 列表接口必须分页，上限 200；
- 预测接口只允许 7/30/90 天，防止无意义的长周期外推；
- 日志与审计保留操作前后数据，敏感字段（密码、密钥）不得写入。
