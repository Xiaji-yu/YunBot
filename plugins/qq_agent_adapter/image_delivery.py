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
        return summarize_image_results(results) + note

    # M7：单目标与多目标同一纪律——发送前过闸、发送后记回执。cron 运行中撤
    # 目标时零投递（不再把已渲染的图发给已撤权目标）；正文为空时 agent_turn
    # 也能凭回执结算，不会把已送达的媒体改写成 failed/empty_output 后重跑。
    target = f"group:{group_id}" if group_id else f"private:{user_id}"
    if not delivery_allowed(target):
        record_delivery(target, "blocked", "target_revoked")
        logger.warning("%s目标已撤销，零投递：target=%s", label, target)
        return f"{IMAGE_SEND_FAILED_PREFIX} 图片未发送：目标已撤销（{target}）"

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
            record_delivery(target, "uncertain", "delivery_uncertain")
            return f"{IMAGE_SEND_UNCERTAIN_PREFIX} 图片发送结果未确认：{exc}"
        logger.warning("%s发送失败：%s", label, exc, exc_info=True)
        record_delivery(target, "failed")
        base = f"图片发送失败：{exc}"
        return f"{base}\n{fallback_text}" if fallback_text else base

    record_delivery(target, "sent")
    return f"{IMAGE_SEND_OK_PREFIX} 图片已发送（{len(png)} bytes）{note}"
