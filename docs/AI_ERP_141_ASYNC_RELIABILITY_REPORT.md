# AI-ERP 1.4.1 异步任务可靠性报告（PR-F · 审计）

## 结论
现有一致性异步任务基于**进程内后台线程**，只能保证单实例安全；多进程/多实例部署存在任务不可见、重复执行、重启丢失等问题。本报告给出限制与最小改造建议，**本轮未实施**数据库任务认领/租约。

## 1. 实现现状
- `services/consistency.py`：
  - `start_async_check` 创建 `ConsistencyCheck(status="queued")` 后 `threading.Thread(daemon=True)` 执行；
  - `_run_worker` 在独立 `SessionLocal` 中逐模块推进并提交进度；
  - 同范围进行中任务复用（`active_check`），防前端重复创建；
  - 超时/异常落 `failed` + `error_message`，可 `retry`。
- 序列化已补充 `error_message`（PR-A）。

## 2. 单实例限制
1. 线程只存在于创建任务的进程；多 worker（gunicorn/uvicorn 多进程）下其他进程无法获知或恢复该任务。
2. 服务重启会丢失排队/执行中的任务（状态停留在 queued/running）。
3. 没有数据库级任务锁，多个实例同时扫描 `queued` 会重复执行。
4. 没有租约/心跳，无法判断「执行者已死」。

## 3. 最小改造方案（建议，未实施）
1. 任务表加 `claimed_by / lease_expires_at / heartbeat_at`；领取用原子 `UPDATE ... SET claimed_by=:id WHERE status='queued' AND (claimed_by IS NULL OR lease_expires_at < now)`，按影响行数判定领取成功。
2. 工作进程定时心跳续租；超时任务由守护逻辑回收为 `queued` 并 `retry_count+1`。
3. 失败重试设上限与退避，超限转 `failed` 并告警。
4. 任务审计：记录创建人、领取实例、开始/结束时间、耗时、错误。
5. 不引入 Redis/Celery 等外部依赖，先用数据库表完成「认领 + 租约 + 恢复」。

## 4. 本轮已做
- 前端改为异步轮询真实进度（PR-A），不再依赖同步长请求。
- 失败原因可展示，支持重试。

## 5. 未执行项（明确标注）
- 未实现数据库任务认领、租约、超时回收、多实例防重复。
- 未进行多进程/多实例部署验证。
- 未编写任务中断恢复测试。

在完成上述改造前，生产部署应保持**单实例**运行异步任务，或接受重启后任务需人工重试的现状。
