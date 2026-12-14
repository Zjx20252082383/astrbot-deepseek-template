"""识海委派层：派单 → 执行 → 收集 → 验收 → 记账。

最小用法：
    from shihai_delegation import service
    service.dispatch("整理这篇笔记", deliver="text", executor="handoff")
"""
from .service import dispatch, handle_http, selfcheck, status  # noqa: F401
from .queue import enqueue, progress, start as start_workers, job  # noqa: F401
from .pipeline import run_pipeline, submit  # noqa: F401
