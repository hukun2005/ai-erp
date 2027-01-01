"""进程内定时任务调度器。

没有它，库存预警只在「有人动了库存」的那一刻触发：某个商品卖到安全线以下后
再没人操作，系统就永远不会提醒。调度器补上这半拍——按固定周期主动巡检，
顺便把自动化规则也跑了。

实现上刻意保持轻量：一个 asyncio 后台任务 + 每任务独立的数据库会话，
不引入额外依赖，也不和业务请求共享事务。
"""
from __future__ import annotations
from typing import List, Optional

import asyncio
import logging
from contextlib import suppress
from datetime import datetime, timedelta

from .config import settings
from .database import SessionLocal

logger = logging.getLogger(__name__)


class Scheduler:
    """极简周期调度器：注册任务 → start() → stop()。"""

    def __init__(self) -> None:
        self._jobs: List[dict] = []
        self._task: Optional[asyncio.Task] = None
        self._stopping = False

    def every(self, name: str, minutes: int, handler) -> None:
        """注册一个按分钟周期执行的任务。"""
        if minutes <= 0:
            raise ValueError(f"任务「{name}」的周期必须大于 0 分钟")
        self._jobs.append(
            {
                "name": name,
                "interval": timedelta(minutes=minutes),
                "handler": handler,
                "next_run": datetime.now(),
            }
        )

    @property
    def jobs(self) -> List[str]:
        return [job["name"] for job in self._jobs]

    def start(self) -> None:
        """在事件循环内启动；重复调用是安全的。"""
        if not settings.SCHEDULER_ENABLED:
            logger.info("定时调度器已禁用（SCHEDULER_ENABLED=0）")
            return
        if self._task is not None or not self._jobs:
            return
        self._stopping = False
        self._task = asyncio.create_task(self._loop())
        logger.info("定时调度器已启动：%s", "、".join(self.jobs))

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stopping = True
        self._task.cancel()
        with suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _loop(self) -> None:
        tick = max(settings.SCHEDULER_TICK_SECONDS, 5)
        while not self._stopping:
            await asyncio.sleep(tick)
            now = datetime.now()
            for job in self._jobs:
                if job["next_run"] > now:
                    continue
                job["next_run"] = now + job["interval"]
                # 数据库操作是同步的，放到线程里跑，避免阻塞请求处理
                await asyncio.to_thread(self._run, job)

    def _run(self, job: dict) -> None:
        db = SessionLocal()
        try:
            job["handler"](db)
        except Exception:  # noqa: BLE001 单个任务失败不能拖垮调度器
            logger.exception("定时任务执行失败：%s", job["name"])
            try:
                db.rollback()
            except Exception:  # noqa: BLE001 回滚失败只需记录
                logger.exception("定时任务回滚失败：%s", job["name"])
        finally:
            db.close()


def _stock_alert_scan(db) -> None:
    """定时巡检库存：把低于安全线的商品交给预警服务（冷却去重由它负责）。"""
    from .services import alerts, analytics

    products = analytics.low_stock_products(db)
    if not products:
        return
    alerts.check_and_notify(
        db,
        [product.id for product in products],
        username="系统巡检",
        scene="定时库存巡检",
    )


def _expiry_alert_scan(db) -> None:
    """定时巡检效期：把临期/过期批次交给效期预警服务（冷却去重由它负责）。"""
    from .services import alerts

    alerts.check_expiry_and_notify(db, username="系统巡检", scene="定时效期巡检")


def _automation_scan(db) -> None:
    from .services import automation

    results = automation.run_due(db)
    if results:
        logger.info(
            "自动化规则执行 %d 条：%s",
            len(results),
            "、".join(f"{row['rule_name']}({row['status']})" for row in results),
        )


def _approval_sla_scan(db) -> None:
    """审批超时巡检：到点提醒或升级，避免单据卡在待审批没人管。"""
    from .services import approval_sla

    result = approval_sla.scan(db)
    if result["reminded"] or result["escalated"]:
        logger.info(
            "审批超时巡检：待审批 %d 条，提醒 %d 条，升级 %d 条",
            result["checked"],
            result["reminded"],
            result["escalated"],
        )


def _auto_backup(db) -> None:
    """按配置周期自动备份；距上次备份不足周期则跳过，避免启动即重复备份。

    PostgreSQL 正式环境使用 pg_dump 自定义格式备份，SQLite 开发环境沿用原 zip 备份。
    """
    from .config import is_postgres_url
    from .services import backup, pg_backup

    interval = timedelta(hours=max(settings.BACKUP_AUTO_INTERVAL_HOURS, 1))
    if is_postgres_url():
        last = pg_backup.last_pg_backup_at()
        if last is not None and datetime.now() - last < interval:
            return
        pg_backup.create_pg_backup(note="定时自动备份")
        logger.info("PostgreSQL 数据自动备份完成")
        return
    last = backup.last_backup_at()
    if last is not None and datetime.now() - last < interval:
        return
    backup.create_backup()
    logger.info("数据自动备份完成")


def _autonomous_tick(db) -> None:
    """自动工作中心 tick：回收失联任务、投递 Outbox、执行到期任务、固化当日指标。

    任务状态全部落库，所以进程重启后这里能接着跑；单次失败只影响当前任务，
    不会阻塞其他任务（引擎内部已按任务隔离失败）。
    """
    from .services.autonomous import engine

    if not settings.AUTONOMOUS_ENABLED:
        return
    recovered = engine.recover_stale(db)
    engine.dispatch(db, settings.AUTONOMOUS_MAX_OUTBOX_PER_TICK)
    outcomes = engine.run_due(db, limit=settings.AUTONOMOUS_MAX_TASKS_PER_TICK)
    engine.snapshot_metrics(db)
    db.commit()
    if recovered or outcomes:
        logger.info(
            "自动化任务 tick：回收 %d 条，执行 %d 条（%s）",
            recovered,
            len(outcomes),
            "、".join("%s=%s" % (row["task_no"], row["status"]) for row in outcomes),
        )


def _consistency_scan(db) -> None:
    """定时全量一致性检测：复用异步任务，重复触发由 active_check 去重。"""
    from .services import consistency

    result = consistency.start_async_check(db, "all", "", username="scheduler")
    logger.info(
        "一致性定时检测：任务 %s（复用=%s）",
        result["check"]["id"],
        result["reused"],
    )


def _webhook_retry(db) -> None:
    """Webhook 失败重试：按退避时间推进，超过上限进死信，避免无限重试。"""
    from .services import webhooks

    result = webhooks.deliver_pending(db, limit=20)
    if result["checked"]:
        logger.info(
            "Webhook 重试：检查 %d 条，成功 %d，失败 %d",
            result["checked"],
            result["success"],
            result["failed"],
        )


def build_scheduler() -> Scheduler:
    """装配默认任务；周期都来自配置，部署时可改 .env 调整。"""
    scheduler = Scheduler()
    scheduler.every("库存定时巡检", settings.ALERT_SCAN_MINUTES, _stock_alert_scan)
    scheduler.every("效期定时巡检", settings.EXPIRY_SCAN_MINUTES, _expiry_alert_scan)
    scheduler.every("自动化规则求值", settings.AUTOMATION_INTERVAL_MINUTES, _automation_scan)
    scheduler.every("审批超时巡检", max(settings.APPROVAL_SLA_SCAN_MINUTES, 5), _approval_sla_scan)
    scheduler.every("Webhook 投递重试", 1, _webhook_retry)
    if settings.AUTONOMOUS_ENABLED:
        # 引擎按分钟巡检；租约与退避都在引擎内部按秒计算
        scheduler.every(
            "自动化任务引擎", max(int(settings.AUTONOMOUS_TICK_SECONDS), 60) // 60, _autonomous_tick
        )
    if settings.BACKUP_AUTO_ENABLED:
        scheduler.every(
            "数据自动备份", max(settings.BACKUP_AUTO_INTERVAL_HOURS, 1) * 60, _auto_backup
        )
    if settings.CONSISTENCY_SCAN_MINUTES > 0:
        scheduler.every("一致性定时检测", settings.CONSISTENCY_SCAN_MINUTES, _consistency_scan)
    return scheduler


scheduler = build_scheduler()
