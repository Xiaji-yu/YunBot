"""媒体技能逐目标投递回执（H8）的最小结构化旁路。

保持技能返回值与 sink 的 ``str`` 契约不变：多目标文件/图片在真正发送前登记
目标，发送后登记三态。cron runner 在执行轮次内收集回执，与文字 sink 的真实
结果合并；不依赖 LLM 把 JSON 摘要原样带回（它完全可以改写或截断）。

ContextVar 按 asyncio 任务传播，不会泄漏到其它会话；runner 在进入轮次时安装，
离开时清空（``__exit__`` 也会在异常/取消时执行）。``allowed`` 返回 False
表示目标已被撤销，技能必须零投递并登记
blocked（M2）。回执不携带正文、异常原文或凭据。
"""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar

_session: ContextVar[DeliverySession | None] = ContextVar(
    "cron_delivery_session", default=None
)


class DeliverySession:
    """一轮 cron 的收集器；targets 限定可接收回执的目标集合。"""

    def __init__(self, targets: list[str], before_send: Callable[[str], bool]):
        self.targets = frozenset(targets)
        self._before_send = before_send
        self.receipts: dict[str, dict] = {}
        self._token = _session.set(self)

    @staticmethod
    def allowed(target: str) -> bool:
        """发送前复核；无收集器时保持旧行为（非 cron 调用不受影响）。"""
        session = _session.get()
        return session is None or bool(session._before_send(target))

    def record(self, target: str, status: str, error_type: str = "") -> None:
        if target not in self.targets:
            return
        if status not in {"sent", "failed", "uncertain", "blocked"}:
            status = "uncertain"
        entry: dict = {"status": status}
        if error_type:
            entry["errorType"] = error_type
        self.receipts[target] = entry

    def collect(self) -> dict[str, dict]:
        return dict(self.receipts)

    def __enter__(self) -> DeliverySession:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        _session.reset(self._token)


def delivery_allowed(target: str) -> bool:
    """发送前闸：运行中撤目标返回 False；非 cron 调用恒 True。"""
    return DeliverySession.allowed(target)


def record_delivery(target: str, status: str, error_type: str = "") -> None:
    """在 skills/file_sender.py 等发送侧调用；无 cron 收集器时无操作。"""
    if session := _session.get():
        session.record(target, status, error_type)
