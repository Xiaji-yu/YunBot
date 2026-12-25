"""跨平台图片渲染共用的并发闸门与大小上限。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TypeVar

MAX_PNG_BYTES = 5 * 1024 * 1024
RENDER_SEMAPHORE = asyncio.Semaphore(2)
_RenderT = TypeVar("_RenderT")


async def render_with_gate(
    render_fn: Callable[[], _RenderT],
    *,
    timeout_s: float,
    semaphore: asyncio.Semaphore = RENDER_SEMAPHORE,
) -> _RenderT:
    """在共享并发闸门内渲染；总超时覆盖排队与执行。

    线程无法被取消：超时/取消后槽位不立即释放，而是挂到线程 future 的完成
    回调上，避免连续超时把活动渲染线程堆到闸门上限之外。
    """
    loop = asyncio.get_running_loop()
    started = loop.time()
    await asyncio.wait_for(semaphore.acquire(), timeout_s)
    remaining = max(0.0, timeout_s - (loop.time() - started))
    released = False

    def release(_future: asyncio.Future | None = None) -> None:
        nonlocal released
        if not released:
            released = True
            semaphore.release()

    try:
        future = loop.run_in_executor(None, render_fn)
    except BaseException:
        release()
        raise
    future.add_done_callback(release)
    return await asyncio.wait_for(asyncio.shield(future), remaining)
