"""AI 自动工作中心服务包。

`engine` 是持久化任务引擎；业务处理器按模块注册到 `engine.HANDLERS`，
避免把跨模块编排塞进 HTTP 层。
"""
from . import engine  # noqa: F401
from . import handlers  # noqa: F401  导入即注册业务处理器

__all__ = ["engine"]
