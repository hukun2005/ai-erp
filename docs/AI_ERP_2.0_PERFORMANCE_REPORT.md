# AI-ERP 2.0 性能与并发测试报告

- 分支/版本：`test/e2e-perf-concurrency`（基于 `main` @ `41467fb`）
- 执行机器：Windows 11（10.0.26300）、Python 3.13.15、SQLite
- 数据规模：商品 1,000、客户 500、供应商 200、销售订单 5,000、采购订单 5,000、订单明细 50,000、库文件 6.0MB（建库耗时 6.0 秒）
- 采集方式：`backend/scripts/bench_perf.py`，每项接口连续 3 次取**中位数与最大值**（样本小，不等同于统计意义上的 P95，下面按真实样本报告）
- 结论：常规查询与复杂经营统计均在目标内；需求预测全量接口最慢（1.40s 中位 / 1.53s 最大），仍在 3 秒目标内；发现的性能问题已修复一项（现金流 90 天响应体 3.9MB → 0.2MB）。

## 一、接口实测

| 接口 | 中位耗时 | 最大耗时 | 响应体 | 目标 | 结论 |
|---|---|---|---|---|---|
| `GET /api/decision/overview?range=30d` | 670 ms | 1,019 ms | 8 KB | 复杂统计 ≤ 3s | 达标（最大刚过 1s） |
| `GET /api/decision/customers/segments` | 141 ms | 145 ms | 153 KB | ≤ 1s | 达标 |
| `GET /api/decision/suppliers/scores` | 261 ms | 310 ms | 186 KB | ≤ 1s | 达标 |
| `GET /api/decision/cashflow?days=90` | 217 ms | 232 ms | 201 KB | ≤ 1s | 达标 |
| `GET /api/decision/demand?horizon=30` | 1,399 ms | 1,528 ms | 87 KB | 复杂统计 ≤ 3s | 达标（全量 1000 商品逐商品建模） |
| `GET /api/receivables` | 35 ms | 64 ms | 89 KB | ≤ 1s | 达标 |
| `GET /api/sales-orders?page=1&page_size=50` | 93 ms | 101 ms | 78 KB | ≤ 1s | 达标 |
| `POST /api/ai/tools/run`（search_customers） | 32 ms | 78 ms | 4 KB | ≤ 1s | 达标 |

复现命令：

```bash
cd backend
python scripts/bench_perf.py            # 默认规模
python scripts/bench_perf.py --sales 2000 --purchases 2000
```

## 二、本次发现并修复的性能问题

| 问题 | 证据 | 处理 |
|---|---|---|
| 现金流 90 天预测把全部未结单据明细一次性返回，响应体 3,973,288 字节（3.9MB） | 首轮基线：`GET /api/decision/cashflow?days=90` → 519.8ms / 3.9MB | 明细截断为 200 条，新增 `item_count` 与 `items_truncated`；分桶与总额仍为全量口径。复测：216.9ms / 201KB |
| 需求预测按商品逐个建模（N 次查询） | `demand?horizon=30` 1.4s | 未改逻辑（保证口径正确），记录为后续优化项：可改为一次聚合查询 + 内存建模 |

## 三、并发测试

`backend/tests/test_concurrency.py`（本机真实执行，2 项通过，11.8s）：

| 用例 | 并发度 | 验证点 | 结果 |
|---|---|---|---|
| 多用户并发读取客户分层 + AI 工具 | 6 线程 × 12 次请求（销售 A / 销售 B 交替） | 每个响应只包含本人客户；AI 工具返回不含他人客户；无 4xx/5xx | 通过 |
| 管理员并发访问驾驶舱/现金流/异常 | 8 线程 × 24 次请求 | 全部 200，无异常、无跨用户数据污染 | 通过 |

说明：
- 每个请求使用独立 SQLAlchemy Session，连接参数 `timeout=30`，不共享 ORM 对象；
- 权限与数据范围每请求实时计算，不经过缓存，不存在"缓存失效导致越权"的路径；
- 未覆盖并发写单（多用户同时提交销售/采购/付款）：SQLite 单写锁场景下的重复单号由 `gen_order_no` 与唯一约束保证，但缺少并发压测证据，**不宣称通过**。

## 四、数据库与索引观察

| 项目 | 观察 |
|---|---|
| 全表扫描 | 现金流/决策中心按时间与状态过滤，1 万单量级下仍 < 1s；数据量再上一个量级需要复合索引 |
| N+1 查询 | 需求预测为"每商品一次聚合"，属于已知 N+1，已记录 |
| 列表限制 | 销售订单分页上限 200；现金流明细上限 200；客户/供应商评分按全量返回（500/200 条规模可控） |
| 迁移 | 本次仅新增 `prediction_snapshots.owner/detail` 两列，通过 `database.py` 启动时 `ALTER TABLE` 幂等迁移，未改既有列 |

## 五、环境限制

- 单机 SQLite、无并发写压测工具（如 locust/k6），并发结论仅覆盖读路径；
- 机器为开发笔记本，未在专用压测环境复测，绝对耗时会随硬件变化；
- 所有数字均为本机真实执行结果，未做任何"目标值填充"。
