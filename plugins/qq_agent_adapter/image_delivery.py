"""图片技能共用的投递纪律与渲染闸门。

文字卡片（``text_image``）和透视报告（``pivot_image``）共用同一套：
- 结果三态：``IMAGE_OK`` / ``IMAGE_UNCERTAIN`` / ``IMAGE_PARTIAL`` / ``IMAGE_FAILED``；
- 结果不确定（超时/断连）绝不重发；
- 多目标按目标核销，撤销目标跳过；多目标只渲染一次、逐目标发送并汇总；
- 渲染并发闸门共享（每进程 2 个），避免 public 技能把默认线程池打满。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TypeVar

from nonebot import get_driver

from agentcore.skills.delivery_receipts import delivery_allowed, record_delivery
from agentcore.skills.file_sender import (
    _safe_group_id,
    _safe_user_id,
    is_uncertain_send_error,
    split_delivery_target,
)

from .outbound import OutboundThrottle, _send_image

logger = logging.getLogger(__name__)

IMAGE_SEND_OK_PREFIX = "IMAGE_OK:"
IMAGE_SEND_UNCERTAIN_PREFIX = "IMAGE_UNCERTAIN:"
IMAGE_SEND_PARTIAL_PREFIX = "IMAGE_PARTIAL:"
IMAGE_SEND_FAILED_PREFIX = "IMAGE_FAILED:"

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


def parse_delivery_targets(
    targets: list[str] | None,
) -> tuple[list[tuple[str, str, str]] | None, str | None]:
    """校验并解析多目标参数；返回 ``(parsed, error_message)``。"""
    if targets is None:
        return None, None
    if not isinstance(targets, list) or not targets:
        return None, "Error: targets 必须是非空数组"
    parsed: list[tuple[str, str, str]] = []
    for target in targets:
        try:
            kind, ident = split_delivery_target(target)
        except ValueError as exc:
            return None, f"Error: {exc}"
        parsed.append((target, kind, ident))
    return parsed, None


def summarize_image_results(results: list[tuple[str, str, str]]) -> str:
    states = [state for _target, state, _error in results]
    sent = states.count("sent")
    uncertain = states.count("uncertain")
    details = "；".join(
        f"{target}={state}" + (f"({error[:120]})" if error else "")
        for target, state, error in results
    )
    if sent == len(results):
        return f"{IMAGE_SEND_OK_PREFIX} 图片已发送到 {sent} 个目标（{details}）"
    if sent:
        return (
            f"{IMAGE_SEND_PARTIAL_PREFIX} {sent}/{len(results)} 个目标确认成功"
            f"（{details}）"
        )
    if uncertain:
        return (
            f"{IMAGE_SEND_UNCERTAIN_PREFIX} 0/{len(results)} 个目标确认成功，"
            f"结果不确定不重发（{details}）"
        )
    return f"{IMAGE_SEND_FAILED_PREFIX} 0/{len(results)} 个目标发送成功（{details}）"


def first_bot():
    try:
        driver = get_driver()
    except Exception:
        return None
    if not driver.bots:
        return None
    return next(iter(driver.bots.values()))


async def deliver_image(
    bot,
    png: bytes,
    *,
    user_id: str,
    group_id: str | None = None,
    parsed_targets: list[tuple[str, str, str]] | None = None,
    throttle: OutboundThrottle | None = None,
    mode: str,
    label: str,
    note: str = "",
    fallback_text: str = "",
) -> str:
    """发送已渲染 PNG，返回可直接作为 skill 结果的回执。"""
    if parsed_targets is not None:
        results: list[tuple[str, str, str]] = []
        for target, kind, ident in parsed_targets:
            # H8/M2：逐目标真实回执；撤目标时不再发送这张已经渲染好的图。
            if not delivery_allowed(target):
                results.append((target, "blocked", "target_revoked"))
                record_delivery(target, "blocked", "target_revoked")
                continue
            try:
                await _send_image(
                    bot,
                    kind,
                    _safe_group_id(ident) if kind == "group" else _safe_user_id(ident),
                    png,
                    throttle,
                    mode=mode,
                )
            except Exception as exc:
                if is_uncertain_send_error(exc):
                    logger.error(
                        "%s多目标投递结果未确认（不重发）：target=%s err=%s",
                        label,
                        target,
                        exc,
                        exc_info=True,
                    )
                    results.append((target, "uncertain", str(exc)))
                else:
                    logger.warning(
                        "%s多目标投递失败：target=%s err=%s",
                        label,
                        target,
                        exc,
                        exc_info=True,
                    )
                    results.append((target, "failed", str(exc)))
            else:
                results.append((target, "sent", ""))
            record_delivery(
                target,
                results[-1][1],
                "delivery_uncertain" if results[-1][1] == "uncertain" else "",
            )
        result_text = summarize_image_results(results) + note
        if fallback_text and not any(
            state in {"sent", "uncertain"} for _target, state, _error in results
        ):
            # 没有任何目标确认成功/结果未知：全部确定失败（或被撤销）时，
            # 保留可读文本降级；部分成功/不确定不附，避免误以为全都未发。
            result_text += f"\n{fallback_text}"
        return result_text

    try:
        if group_id:
            await _send_image(
                bot,
                "group",
                _safe_group_id(group_id),
                png,
                throttle,
                mode=mode,
            )
        else:
            await _send_image(
                bot,
                "private",
                _safe_user_id(user_id),
                png,
                throttle,
                mode=mode,
            )
    except Exception as exc:
        if is_uncertain_send_error(exc):
            logger.error(
                "%s发送结果未确认（可能已发送，不再重发）：%s",
                label,
                exc,
                exc_info=True,
            )
            return f"{IMAGE_SEND_UNCERTAIN_PREFIX} 图片发送结果未确认：{exc}"
        logger.warning("%s发送失败：%s", label, exc, exc_info=True)
        base = f"图片发送失败：{exc}"
        return f"{base}\n{fallback_text}" if fallback_text else base

    return f"{IMAGE_SEND_OK_PREFIX} 图片已发送（{len(png)} bytes）{note}"
