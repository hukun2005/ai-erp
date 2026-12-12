# AI-ERP 2.1 最终验收报告

- 基线：`main` @ `fb8a1b3`（PR #21 已合并）
- 交付分支：`codex/ai-erp-21-tenant-security`、`codex/ai-erp-21-document-print-center`、`codex/ai-erp-21-performance`
- 合并结果：PR #22 / #23 / #24 均已按分支保护流程 squash 合并，未直接 push main，未强制合并。
- 报告原则：只写已经落地且有证据的内容；未完成项单独列出，不做「全部通过」式表述。

## 一、交付清单与 CI 结果

| PR | 分支 | 合并提交 | CI（5 个 job） |
| --- | --- | --- | --- |
| #22 AI 任务租户隔离、超时回收、死信与健康监控 | `codex/ai-erp-21-tenant-security` | `af6ff17` | 全部通过：后端 9m50s、Win7 3.8 关键路径 25m59s、前端 28s、Win7 前端 31s、桌面配置 10s |
| #23 模板统一视图/迁移草案、标签批量、详情分组编辑 | `codex/ai-erp-21-document-print-center` | `e834fdb` | 全部通过：后端 6m45s、Win7 3.8 关键路径 17m6s、前端 30s、Win7 前端 30s、桌面配置 11s |
| #24 十万级性能实测与报告 | `codex/ai-erp-21-performance` | `fced15c` | 全部通过：后端 5m44s、Win7 3.8 关键路径 21m52s、前端 33s、Win7 前端 23s、桌面配置 9s |

CI 运行记录可在对应 PR 的 Actions 页面复核（run id：48989847655、48990628144、48990881990）。

## 二、逐项验收

### P0 企业数据隔离与权限安全

**已完成：**

- AI 自动化任务、Outbox、指标全部带上 `tenant_id`；任务列表、详情、Outbox、异常、指标、健康接口按当前用户租户过滤。
- 跨租户读取任务详情返回 404，不泄露「是否存在」。
- 非默认租户的幂等键自动加租户前缀，避免两个租户使用同一业务键互相覆盖。
- 新增 11 项用例覆盖租户隔离、跨租户 404、Outbox 隔离与幂等键命名空间（`backend/tests/test_autonomous_reliability.py`）。
- 字段注册表、四级视图、打印模板/历史/快照、业务标签原有租户过滤保持不变，CI 全量用例通过。

**已知边界：**

- 业务表（订单、库存）与旧 `DocumentTemplate` 没有 `tenant_id`，本产品以单企业独立部署为主，本轮不伪造「业务数据已多租户隔离」。
- 字段「修改权限」已落库但尚未接入写接口，本轮未扩大改动范围。

### P0 AI 自动工作中心后台任务可靠性

**已完成：**

- 任务最大执行时长回收（`AUTONOMOUS_TASK_TIMEOUT_SECONDS`，默认 3600 秒）：即使执行者仍在续租，超过时长也会回收为 RETRYING/FAILED，不会永久卡在 RUNNING。
- 租约过期回收保持原语义，两种回收都在事件流留痕（`lease_expired` / `task_timeout`）。
- 新增 `/api/autonomous/dead-letters`：失败/阻塞任务 + 投递失败的 Outbox 事件；`/api/autonomous/health`：队列积压、最老排队时长、活跃执行者、失联执行者、死信与 Outbox 积压。
- Outbox 连续失败 5 次进入 failed 并有真实用例验证，不再无限重试。
- 幂等入队、步骤留痕、重试退避、人工重试/接管/取消均有既有用例 + 本轮新增用例覆盖。

**未完成：**

- 没有多进程/多 Worker 压力测试与断网、磁盘满等故障注入；本轮只做逻辑级可靠性验证。

### P1 智能单据模板中心与打印中心统一

**已完成：**

- 新增 `/api/template-center/templates`：两套模板统一只读列表，标注来源、模块、单据类型、版本、启用状态、是否可迁移。
- 新增迁移草案：按旧模板解析出的字段标签与字段注册表匹配，匹配不上进入 `unmatched`，不猜测、不补造字段。
- 新增转换接口：用户确认字段后，调用打印配置中心既有 `save_template` 新建字段级模板，并在 options 中记录来源模板；**旧模板不删除、不改写**。
- 打印字段权限、打印快照、SHA-256 数据哈希、草稿标记均为既有能力，本轮复用未重写。

**已知边界：**

- 报价单、对账单、收付款单、发票、库存调整单没有对应字段注册表模块，不生成字段级模板，统一列表中明确标注「仅保留原始版式」。
- 未新增可视化自由画布式打印设计器；现有打印配置器已支持字段选择、顺序、纸张、字号、页眉页脚、签字栏与模板版本。

### P1 动态字段全面接入

**已完成：**

- 配置器新增详情页分组编辑：新增/删除分组、改名、默认折叠、分组排序、字段分配与组内排序。
- 补齐保存链路：`DynamicTableView` 与 `ViewConfigCenter` 现在会把 `detail.groups` 提交给 `/api/view-config`（此前后端支持但前端从未提交）。
- 四级视图继承、锁定字段、字段权限过滤、字段目录（16 模块 290 字段）沿用 V2 能力，无重复建设。

**销售订单字段核实（按真实注册表）：**

销售订单模块共登记 **43 个字段**：

- 表头 36 个：`order_no`、`order_date`、`customer_name`、`product_name`、`quantity`、`required_delivery_date`、`status`、`order_type`、`priority`、`customer_code`、`customer_level`、`customer_phone`、`customer_contact`、`product_sku`、`product_spec`、`planned_ship_date`、`total_amount`、`unreceived_amount`、`avg_unit_price`、`shipped_at`、`received_amount`、`sales_owner`、`created_by`、`approver`、`customer_order_no`、`customer_address`、`shipped_qty`、`unshipped_qty`、`tax_rate`、`discount_amount`、`approval_required`、`approval_approved`、`approved_at`、`created_at`、`updated_at`、`remark`。
- 明细 7 个：`item.product_sku`、`item.product_name`、`item.product_spec`、`item.unit`、`item.quantity`、`item.unit_price`、`item.amount`。

**说明：** 本轮没有凭空新增字段；注册表里 `status=pending` 的字段不会出现在页面、打印或导出中。任务书文本中未能取得「销售 24 字段」的逐条清单，因此**不做「24/24 全覆盖」结论**，需要时可按清单逐项对照补充。

### P1 业务标签与批量标签管理

**已完成：**

- 新增 `/api/business-tags/batch`：add / remove / replace 三种批量操作，单次最多 500 条单据、20 个标签。
- 系统标准标签禁止手工勾选（403）；停用标签、他人私有标签、跨租户标签均被拒绝。
- 批量操作写审计日志（操作人、模块、标签、单据数、新增/移除数）。
- 修复中文标签编码问题：此前多个中文标签会退化成同一个 `custom_` key 直接冲突，现在退化为时间戳键。
- 配置中心标签页新增批量操作面板。

**未完成：**

- 「规则型标签草稿」（用户自定义判断规则后生成标签）未实现；现有系统标签仍由代码规则计算。

### P1 全系统性能与稳定性

**已完成：**

- 新增 `backend/scripts/bench_perf_2_1.py`，默认 15 万行业务数据，每接口采样 10 次。
- 本机实测（Windows 11 / Python 3.13.15 / SQLite，20.1MB 库）：
  - 销售订单列表 53.7ms 中位 / 70.5ms P95
  - 动态视图列表 18.5ms / 106.3ms
  - 打印数据预览 9.0ms / 10.7ms
  - 经营总览 1593.1ms / 1681.5ms（复杂统计目标 3s 内）
- 完整数据与解释见 [`docs/PERFORMANCE_REPORT_2_1.md`](PERFORMANCE_REPORT_2_1.md)。
- `tests/test_concurrency.py` 本机 2 passed / 12.44s。

**未完成：**

- 多进程并发压测、故障注入（断网、锁冲突、磁盘满）、浏览器端渲染耗时均未做。
- P95 仅 10 个样本，已按最近秩计算并如实标注样本量限制。

### P1 Windows 兼容性验收

**已完成：**

- CI `backend-win7`（Python 3.8 关键路径 + `check_py38_compat.py`）在三个 PR 上全部通过。
- CI `frontend-win7`（Chromium 108 构建）在三个 PR 上全部通过。
- 桌面端双运行环境配置检查通过。

**未完成 / 必须如实说明：**

- **没有 Windows 7 实机运行记录**，因此不能声称「Win7 实机验收通过」。
- **未发布任何安装包**（按任务书要求本轮不发布）。

### P2 全业务回归

**已完成：**

- 三个 PR 的 Linux job 均执行全量 `pytest`（含销售、采购、库存、生产、财务闭环与 E2E 用例）并全部通过。
- 本轮新增用例 20 项（11 + 9）均已纳入 CI，并全部加入 Win7 关键路径文件列表。

**未完成：**

- 没有逐模块人工点检与真实客户数据回归；以自动化用例为准。

## 三、数据库与回滚

- 本轮**未新增表、未新增列**，所有改动集中在服务、路由、前端组件与测试。
- `legacy_template_id` 等迁移来源信息写入打印模板 `options_json`，不改变表结构。
- 回滚方式：按合并提交回退（`git revert af6ff17 e834fdb fced15c`），无破坏性数据迁移，不需要数据库降级脚本。

## 四、未完成项汇总

1. Windows 7 实机验收：未完成（无实机）。
2. 安装包发布：按要求未发布。
3. 多进程压测、故障注入、浏览器渲染耗时：未完成。
4. 旧 `DocumentTemplate` 与业务表的租户隔离：结构上不具备，未在本轮改表。
5. 字段「修改权限」接入写接口：未完成。
6. 标签规则草稿：未完成。
7. 「销售 24 字段」逐条清单对照：未取得清单，未做 24/24 结论。
8. 可视化自由画布打印设计器：未实现（现有字段选择/排序/版式参数可满足配置需求）。

## 五、本机验证命令与结果

```bash
cd backend
python -m pytest -q tests/test_autonomous_reliability.py          # 11 passed / 60.60s
python -m pytest -q tests/test_autonomous_engine.py \
  tests/test_autonomous_security.py                              # 20 passed / 110.16s
python -m pytest -q tests/test_template_bridge.py \
  tests/test_business_tags_batch.py                              # 9 passed / 49.66s
python -m pytest -q tests/test_dynamic_view.py \
  tests/test_dynamic_field_center.py                             # 22 passed / 122.57s
python -m pytest -q tests/test_concurrency.py                    # 2 passed / 12.44s
python scripts/check_py38_compat.py                              # 2231 个文件通过
python scripts/bench_perf_2_1.py                                 # 见性能报告
```

```bash
cd frontend
npm run build                                                    # 通过（10.95s）
```
