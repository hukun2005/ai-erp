# AI-ERP 2.0 发布说明

发布分支：`feature/ai-erp-2.0`
发布日期：2026-12-10
兼容性：数据库向后兼容，不删除、不重命名既有字段；新增 3 张表由 `create_all` 自动创建。

## 一、本次新增

### 1. 经营决策中心

- 经营驾驶舱：销售额、毛利、采购、库存资金、应收、应付一屏汇总；
- 企业经营健康评分：9 维度、权重、公式、证据、扣分项、覆盖率；
- 经营异常检测：12 类规则，支持按严重程度排序；
- 每日经营报告：当日 vs 昨日、数据来源、置信度、数据不足提示；
- 统计区间：今日/7/30/90 天/本月/本季度/本年度/自定义。

### 2. 现金流预测

- 7/30/90 天滚动预测；
- 严格区分实际资金、已确认收付款、预计收付款；
- 资金缺口、回款延迟、应付集中、现金流恶化、采购超支五类风险；
- 只生成建议，不执行付款或转账。

### 3. 客户与供应商智能

- 客户画像：交易、付款习惯、退货、应收、常用商品；
- 六类分层：高价值、稳定、潜力、普通、沉睡、高风险；
- 流失预警：按历史采购周期判断，给出回访时间与推荐内容；
- 销售机会：复购、交叉销售、沉睡唤醒；
- 供应商五维评分：质量、交付、价格、合作、响应；
- 商品价格趋势与智能采购建议（叠加供应商评分）。

### 4. 商品需求预测

- 加权移动平均 + 趋势阻尼 + 星期季节性；
- 置信度与数据不足提示；
- 预测留痕表 `prediction_snapshots`，到期回填真实销量并计算准确率。

### 5. AI 操作安全

- L1 只读 / L2 草稿 / L3 高风险三级；
- L3 强制人工审批，未知动作默认 L3；
- 幂等键防重复建单；
- `ai_action_logs` 审计：用户、角色、模型、工具、参数、前后数据、审批状态。

### 6. 前端

- 新增「经营驾驶舱」`/decision-center`（`finance:view`）；
- 新增「AI 智能中心」`/ai-center`（`ai:insight`，Tab 按权限显示）；
- 新增 `decisionApi` 接口封装。

### 7. 工程化

- `.github/workflows/ci.yml`：后端 147 项测试 + 前端构建；
- `.github/workflows/release.yml`：手动或 `v*` 标签构建 Windows 安装包；
- `backend/requirements-dev.txt`：测试依赖与生产依赖分离。

## 二、修复的问题

| 问题 | 影响 | 处理 |
| --- | --- | --- |
| `matching.py` 被三单匹配覆盖 | OCR/入库识别运行时崩溃，13 项测试失败 | 恢复识别匹配，三单匹配拆到 `invoice_matching.py` |
| 月末结账被未核销应收/应付阻断 | 客户未付款就无法结账 | 应收/应付/进项改为 warning，仅草稿凭证与负库存阻断 |
| 审批日志测试与接口契约不一致 | 2 项测试失败 | 修正测试断言，保留 `{total, items}` 契约 |

## 三、新增数据表

| 表 | 用途 |
| --- | --- |
| `decision_records` | 经营建议、采纳、执行、复盘与准确率 |
| `ai_action_logs` | AI 操作审计、分级、审批、幂等 |
| `prediction_snapshots` | 预测留痕、真实值回填、误差统计 |

初始化方式：应用启动时 `Base.metadata.create_all` 自动建表，无需手工执行 SQL。
已有数据库升级后首次启动会自动补表，不影响原数据。

## 四、新增接口

| 方法 | 路径 | 权限 |
| --- | --- | --- |
| GET | `/api/decision/overview` | finance:view |
| GET | `/api/decision/health` | finance:view |
| GET | `/api/decision/report/daily` | finance:view |
| GET | `/api/decision/anomalies` | ai:insight |
| GET | `/api/decision/cashflow` | finance:view |
| GET | `/api/decision/cashflow/risks` | finance:view |
| GET | `/api/decision/suppliers/scores` | purchase:view |
| GET | `/api/decision/customers/segments` | customer:view |
| GET | `/api/decision/demand` | ai:forecast |
| GET/POST/PATCH | `/api/decision/decisions*` | ai:insight |
| GET | `/api/ai/actions` | audit:view |
| POST | `/api/ai/actions` | ai:assist |
| POST | `/api/ai/actions/{id}/decide` | 登录 + 管理范围 |

## 五、升级步骤

```bash
git pull
cd backend
pip install -r requirements.txt
# 启动应用，自动创建 3 张新表
python -m uvicorn app.main:app --reload

cd ../frontend
npm ci && npm run build
```

桌面版：重新执行 `desktop/scripts/build.ps1`，或使用 CI 产物安装包。

## 六、验证清单

- [x] 后端 147 项测试通过
- [x] 前端生产构建通过
- [x] 新增页面路由与菜单权限正确
- [x] 销售角色无法访问经营驾驶舱（403）
- [x] 销售无法读取他人客户画像（403）
- [x] L3 操作未经审批不执行
- [x] 相同幂等键不重复建单
- [x] 结账不再被未收款阻断
- [ ] Windows 安装包在 CI 完整构建（需推送后验证）
- [ ] 生产数据量下的性能压测

## 七、注意事项

1. 健康评分与预测依赖成本、库存、应收应付数据完整性，基础数据缺失会显示“数据不足”；
2. 现金流到期日为历史周期近似值，接入合同账期后才能作为资金计划依据；
3. AI 生成的建议不构成财务决策，L3 操作必须人工复核；
4. 新增接口不改变原有接口返回结构，前端可灰度发布。

## 八、回滚方案

- 代码回滚：`git revert` 本次合并提交；
- 数据回滚：新增表与既有业务表无外键耦合，可直接删除 3 张新表；
- 行为回滚：结账 preflight 的 warning 分级不影响既有数据，仅影响提示文案。
