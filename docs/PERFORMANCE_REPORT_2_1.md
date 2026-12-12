# AI-ERP 2.1 十万级数据性能实测报告

- 分支：`codex/ai-erp-21-performance`（基线 `origin/main` @ `fb8a1b3`）
- 执行机器：Windows 11（10.0.26300）、Python 3.13.15、SQLite
- 采集脚本：`backend/scripts/bench_perf_2_1.py`
- 采样方式：每个接口连续 10 次，报告**中位数、P95（最近秩）与最大值**；不推算、不填充目标值。

## 一、数据集

| 项目 | 数量 |
| --- | --- |
| 商品 | 2,000 |
| 客户 | 1,000 |
| 供应商 | 300 |
| 销售订单 | 30,000 |
| 销售订单明细 | 60,000 |
| 采购订单 | 20,000 |
| 采购订单明细 | 40,000 |
| **业务行合计** | **150,000** |
| 建库耗时 | 9.5 秒 |
| 数据库文件 | 20.1 MB |

复现命令：

```bash
cd backend
python scripts/bench_perf_2_1.py
```

## 二、接口实测

| 接口 | 中位 | P95 | 最大 | 响应体 | 状态 |
| --- | --- | --- | --- | --- | --- |
| `GET /api/sales-orders?page=1&page_size=50` | 53.7 ms | 70.5 ms | 70.5 ms | 51,594 B | 达标（< 1s） |
| `GET /api/dynamic-view/sales_order?page=1&page_size=50` | 18.5 ms | 106.3 ms | 106.3 ms | 82,423 B | 达标（< 1s） |
| `GET /api/dynamic-view/sales_order/preview` | 8.9 ms | 12.0 ms | 12.0 ms | 1,906 B | 达标（< 1s） |
| `GET /api/dynamic-view/sales_order?keyword=SO-000500...` | 23.4 ms | 26.0 ms | 26.0 ms | 15,575 B | 达标（< 1s） |
| `GET /api/print-center/data?module_key=sales_order&biz_id=1` | 9.0 ms | 10.7 ms | 10.7 ms | 5,036 B | 达标（< 1s） |
| `GET /api/decision/overview?range=30d` | 1,593.1 ms | 1,681.5 ms | 1,681.5 ms | 8,293 B | 达标（复杂统计 < 3s），但明显慢于列表接口 |

## 三、结论与解释

1. **列表类接口在 15 万行业务数据下都在 110ms 以内**，动态视图列表（18.5ms 中位）快于旧列表接口（53.7ms 中位），因为动态视图只序列化当前视图选中的字段，并复用注册表缓存。
2. **打印数据预览 9ms**：打印按单据重新读取业务数据，但没有全表扫描，说明「打印独立取数」不会成为性能瓶颈。
3. **经营总览 1.59s 是当前最慢接口**：`/api/decision/overview` 需要跨销售、采购、库存、应收应付做多段聚合。相对 2.0 报告（5 万明细时 670ms）在 3 倍数据量下耗时 2.4 倍，属于可解释增长，但仍建议后续拆分为按模块懒加载；本轮不做口径变更。
4. **P95 与最大值相同**是因为只有 10 个样本，最近秩法下 P95 落在最大值上；这是样本量限制，不把它包装成「稳定 P95」。

## 四、并发与故障相关

- `backend/tests/test_concurrency.py` 本机真实执行：**2 passed / 12.44s**（并发库存扣减与幂等校验）。
- 任务可靠性（超时回收、死信、Outbox 重试）由 `tests/test_autonomous_reliability.py` 覆盖，本机 11 passed；该用例只验证逻辑正确性，不等同于压力测试。
- 本轮**没有**做多进程压测、断网故障注入与浏览器端渲染耗时测量，属于未完成项，最终验收报告中如实列出。

## 五、环境限制

- SQLite 单机、单进程 TestClient 调用，不代表生产多用户并发吞吐。
- 数据为合成数据，字段真实、业务规则不参与运算；统计接口只反映查询与聚合成本。
- 未在 Windows 7 实机运行；Windows 兼容性结论仅以 CI 的 Python 3.8 关键路径与 Chromium 108 构建为准。
