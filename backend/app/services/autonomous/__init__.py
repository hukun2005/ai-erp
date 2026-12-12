"""AI 自动工作中心服务包。

`engine` 是持久化任务引擎；业务处理器按模块注册到 `engine.HANDLERS`，
避免把跨模块编排塞进 HTTP 层。
"""
from . import engine  # noqa: F401

__all__ = ["engine"]
