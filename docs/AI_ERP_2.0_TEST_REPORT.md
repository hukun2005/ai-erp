# AI-ERP 2.0 测试报告

测试日期：2026-12-10
测试环境：Windows / Python 3.11 / SQLite / Node 20
执行方式：

```bash
cd backend
set SCHEDULER_ENABLED=0
python -m pytest -q
```

## 一、总体结果

| 指标 | 数值 |
| --- | --- |
| 测试总数 | 147 |
| 通过 | 147 |
| 失败 | 0 |
| 跳过 | 0 |
| 警告 | 2 |
| 本次新增用例 | 27 |
| 原有回归用例 | 120 |

前端：

```bash
cd frontend
npm ci
npm run build
```

结果：构建成功，新增 `DecisionCenter.vue`、`AiCenter.vue` 均正常产出 chunk。

## 二、新增测试

### 1. `tests/test_finance_calc.py`（12 项）

- 金额四舍五入（ROUND_HALF_UP）；
- 行金额精度；
- 价税分离（含税 1130 / 13% → 1000 + 130）；
- 折扣后订单合计；
- 销货成本与毛利率；
- 增长率为 0、负数、上期为 0 的边界。

### 2. `tests/test_decision_center.py`（11 项）

- 驾驶舱权限：销售访问 403，管理员 200；
- 健康评分可解释：公式、证据、总分、等级；
- 无数据时维度标记 `insufficient`，不伪造分数；
- 异常检测：订单停滞、缺货；
- 每日报告：数据来源、置信度、销售额；
- 现金流：分桶、已确认/预计拆分、非法周期 400；
- 供应商评分与价格趋势；
- 客户分层与画像；
- 销售 `own` 范围访问他人客户返回 403；
- 需求预测、预测留痕与评估。

### 3. `tests/test_ai_security.py`（6 项）

- L1/L2/L3 分级说明；
- L1 自动执行并写审计；
- L3 必须审批，销售无权审批，管理员通过后才允许；
- 未知动作默认 L3；
- 幂等键重复请求被阻断；
- 审计日志仅 `audit:view` 可读；
- 决策记录完整生命周期与准确率。

## 三、回归修复验证

修复前 15 项失败，分为三类：

1. **识别匹配模块缺失**：`test_document_recognize.py`、`test_inbound_recognize.py` 共 13 项；
2. **结账被应收阻断**：`test_period_close_carries_profit_and_reopen_voids_it`；
3. **审批日志契约**：`test_v108_sla_adjust.py` 2 项。

修复后全部通过，且未修改前端消费的接口结构。

## 四、覆盖范围

| 模块 | 覆盖方式 |
| --- | --- |
| 财务口径 | 单元测试 + 既有凭证税额测试 |
| 决策中心 | 接口测试 + 直接落库构造真实订单 |
| 现金流 | 接口测试，校验金额与分桶 |
| 客户/供应商/需求 | 接口测试，构造 180 天历史 |
| AI 安全 | 权限、审批、幂等、审计 |
| 原有业务 | 120 项回归（销售、采购、库存、财务、审批、识别等） |

## 五、未覆盖与风险

1. 前端只有构建验证，没有组件单测与 E2E；
2. 未做并发与大数据的性能测试；
3. 现金流预测按账龄近似到期日，测试只验证结构，未与真实合同账期比对；
4. OCR 复杂表格无自动化用例；
5. Windows 安装包流水线未在本地完整跑通（依赖 CI 环境）。

## 六、已知警告

- SQLAlchemy 2.0 提示 `gl.py` 中仍有旧式 `Query` 传给 `session.scalar`，属于既有代码，计划在引入 Alembic 时一并清理；
- FastAPI `on_event` 启动钩子在未来版本会弃用，建议迁移到 lifespan。

## 七、复现命令

```bash
# 后端
cd backend
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q

# 前端
cd ../frontend
npm ci
npm run build
```

CI 配置：`.github/workflows/ci.yml`，push / PR 自动执行以上两步。
