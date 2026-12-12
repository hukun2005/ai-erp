"""自动化任务处理器注册入口。

模块导入即完成注册；业务处理器都只是调用既有服务，不在这里写业务逻辑。
"""
from __future__ import annotations

from . import engine
from . import notifications  # noqa: F401  导入即注册 Outbox 通知主题
from . import planner  # noqa: F401  导入即注册 AI 计划执行处理器
from . import sales_workflow  # noqa: F401  导入即注册销售订单推进处理器


@engine.register_handler("order.intake.extract")
def _order_intake_extract(db, task):
    """客户订单文件识别：解析 → 匹配 → 校验 → 生成待确认订单。"""
    from ..order_intake import service as intake_service

    payload = engine._loads(task.payload_json, {})
    file_id = int(payload.get("file_id") or 0)
    if not file_id:
        raise engine.BlockedError("识别任务缺少文件标识")
    return intake_service.process_extract(
        db,
        file_id,
        int(payload.get("previous_id") or 0),
        int(payload.get("version") or 0),
    )
