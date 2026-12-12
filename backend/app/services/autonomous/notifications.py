"""自动工作中心的通知投递处理器。

通知走 Outbox：业务事务提交后再投递，失败只影响投递本身，可重试，
绝不会因为飞书不可用而回滚已经确认的销售订单。
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import Customer, SalesOrder, User
from .. import feishu, inbox, notify_config
from . import engine


def _users_by_names(db: Session, names) -> list:
    values = [name for name in (names or []) if name]
    if not values:
        return []
    return list(db.scalars(select(User).where(User.username.in_(values)).where(User.is_active == True)).all())  # noqa: E712


def _send_feishu(db: Session, title: str, lines: list) -> bool:
    cfg = notify_config.effective(db)
    if not notify_config.ready(cfg):
        return False
    card = feishu.build_card(title=title, template="blue", lines=lines, footer="AI 自动工作中心")
    feishu.send_card(card, cfg["webhook_url"], cfg["secret"])
    return True


@engine.register_topic("sales.order.confirmed")
def notify_order_confirmed(db: Session, row) -> None:
    """客户订单确认后通知销售负责人：站内消息 + 飞书（已配置时）。"""
    payload = engine._loads(row.payload_json, {})
    order = db.get(SalesOrder, int(payload.get("sales_order_id") or 0))
    if order is None:
        return
    customer = db.get(Customer, order.customer_id)
    users = _users_by_names(db, [order.created_by, customer.owner if customer else ""])
    title = "客户订单已确认：%s" % order.order_no
    body = "客户 %s，金额 %.2f，已进入跨模块自动推进" % (
        customer.name if customer else "",
        float(order.total_amount or 0),
    )
    if users:
        inbox.push(db, users, category="销售订单", title=title, body=body, ref_type="sales_order", ref_id=order.id)
    _send_feishu(db, title, [body, "客户订单号：%s" % (order.customer_order_no or "-")])


@engine.register_topic("sales.order.followup.done")
def notify_followup_done(db: Session, row) -> None:
    """跨模块推进完成后汇总告知销售与采购：缺货补货需要人工核对。"""
    payload = engine._loads(row.payload_json, {})
    order = db.get(SalesOrder, int(payload.get("sales_order_id") or 0))
    if order is None:
        return
    customer = db.get(Customer, order.customer_id)
    users = _users_by_names(db, [order.created_by, customer.owner if customer else ""])
    if payload.get("purchase"):
        users.extend(inbox.users_by_permission(db, "purchase:manage"))
    lines = ["订单 %s（%s）自动推进完成" % (order.order_no, customer.name if customer else "")]
    for action in payload.get("plan") or []:
        lines.append("- %s：%s" % (action.get("name"), action.get("reason")))
    if payload.get("outbound"):
        lines.append("已生成出库草稿：%s" % payload["outbound"].get("outbound_no"))
    if payload.get("purchase"):
        lines.append("已生成采购草稿：%s" % "、".join(item.get("order_no", "") for item in payload["purchase"]))
    if payload.get("production"):
        lines.append("已安排生产：%s" % "、".join(item.get("order_no", "") for item in payload["production"]))
    if payload.get("transfer_tasks"):
        lines.append("调拨建议 %d 条，待人工确认" % len(payload["transfer_tasks"]))
    title = "销售订单 %s 自动推进完成" % order.order_no
    if users:
        inbox.push(
            db,
            users,
            category="自动工作中心",
            title=title,
            body="\n".join(lines)[:1000],
            ref_type="sales_order",
            ref_id=order.id,
        )
    _send_feishu(db, title, lines[:12])
