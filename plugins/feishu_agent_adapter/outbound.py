"""飞书文本/图片出站：三态判定与 outbox 记账（不存正文、不确定绝不重发）。"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from agentcore import outbox

logger = logging.getLogger(__name__)

FEISHU_SEND_TIMEOUT_SECONDS = 30.0

_EXPLICIT_REJECTION_CODES = {
    "format_error",
    "permission_denied",
    "target_revoked",
    "rate_limited",
    "invalid",
    "rejected",
}


@dataclass
class SendOutcome:
    target: str
    outcome: str
    ref: str = ""
    detail: str = ""
    result: Any = None

    @property
    def sent(self) -> bool:
        return self.outcome == outbox.OUTCOME_SENT

    @property
    def failed(self) -> bool:
        return self.outcome == outbox.OUTCOME_FAILED

    @property
    def uncertain(self) -> bool:
        return self.outcome == outbox.OUTCOME_UNCERTAIN


def _strip_prefix(value: str, prefix: str) -> str:
    text = str(value or "").strip()
    return text[len(prefix) :] if text.startswith(prefix) else text


def target_for(user_id: str | None, group_id: str | None) -> tuple[str, str, str]:
    """返回 (outbox target, receive_id, receive_id_type)。"""
    if group_id:
        chat_id = _strip_prefix(group_id, "feishu-group:")
        return f"feishu-group:{chat_id}", chat_id, "chat_id"
    open_id = _strip_prefix(str(user_id or ""), "feishu:")
    return f"feishu-private:{open_id}", open_id, "open_id"


def _error_code(error: Any) -> str:
    code = getattr(error, "code", None)
    if code is None:
        return ""
    value = getattr(code, "value", code)
    return str(getattr(value, "value", value) or "").lower()


def _classify_result(result: Any, *, multi_chunk: bool = False) -> tuple[str, str, str]:
    """返回 (outcome, ref, detail)；detail 只含错误码/标签，绝不含正文。"""
    success = bool(getattr(result, "success", False))
    message_id = getattr(result, "message_id", None)
    chunk_ids = getattr(result, "chunk_ids", None)
    if success:
        if chunk_ids is not None:
            chunks = list(chunk_ids)
            if not chunks or any(not isinstance(c, str) or not c for c in chunks):
                ref = ",".join(str(c) for c in chunks if c)
                return outbox.OUTCOME_UNCERTAIN, ref, "partial_chunks"
            refs = chunks
        else:
            refs = [str(message_id)] if message_id else []
        return outbox.OUTCOME_SENT, ",".join(refs), ""

    # 失败结果若已带回部分 message_id/分块 ID，说明可能有分块已送达。
    partial: list[str] = []
    if message_id:
        partial.append(str(message_id))
    if chunk_ids:
        partial.extend(str(c) for c in chunk_ids if c)
    if partial:
        return outbox.OUTCOME_UNCERTAIN, ",".join(partial), "partial_chunks"
    if multi_chunk:
        # SDK 分块发送中途失败时不会回传已成功的前序 chunk_ids；长文本发送
        # 失败按保守口径记 uncertain（宁可人工确认，也不自动重发）。
        return outbox.OUTCOME_UNCERTAIN, "", "partial_chunks_unknown"

    error = getattr(result, "error", None)
    if error is None:
        return outbox.OUTCOME_UNCERTAIN, "", "send_result_failed"
    code = _error_code(error)
    retryable = getattr(error, "retryable", None)
    if code in _EXPLICIT_REJECTION_CODES or retryable is False:
        return outbox.OUTCOME_FAILED, "", f"rejected:{code or 'unknown'}"
    return outbox.OUTCOME_UNCERTAIN, "", f"uncertain:{code or 'unknown'}"


def _record(outcome: SendOutcome) -> None:
    try:
        outbox.record(
            outcome.target,
            outcome.outcome,
            ref=outcome.ref,
            detail=outcome.detail[:200],
        )
    except Exception:
        logger.warning("飞书出站 outbox 记账失败（%s）", outcome.outcome)


async def send_image(
    channel: Any,
    *,
    user_id: str | None = None,
    group_id: str | None = None,
    image: bytes,
    reply_to: str | None = None,
    record: bool = True,
) -> SendOutcome:
    """发送单张图片（SDK 内部上传）；一次调用只发送一次，绝不自动重发。"""
    target, receive_id, receive_id_type = target_for(user_id, group_id)

    def _finish(outcome: str, ref: str = "", detail: str = "", result=None):
        out = SendOutcome(target, outcome, ref=ref, detail=detail, result=result)
        if record:
            _record(out)
        return out

    if channel is None:
        return _finish(outbox.OUTCOME_FAILED, detail="channel_unavailable")
    if not receive_id:
        return _finish(outbox.OUTCOME_FAILED, detail="invalid_target")
    if not isinstance(image, (bytes, bytearray)) or not image:
        return _finish(outbox.OUTCOME_FAILED, detail="empty_image")

    try:
        from lark_oapi.channel import MediaSource, OutboundImage, SendOpts

        message = OutboundImage(source=MediaSource(kind="buffer", buffer=bytes(image)))
        opts = SendOpts(
            receive_id_type=receive_id_type,
            reply_to=reply_to or None,
            reply_target_gone="fresh",
        )
    except Exception as exc:
        logger.warning("飞书出站图片对象构造失败（%s）", type(exc).__name__)
        return _finish(outbox.OUTCOME_FAILED, detail="message_build_failed")

    try:
        result = await asyncio.wait_for(
            channel.send(receive_id, message, opts),
            timeout=FEISHU_SEND_TIMEOUT_SECONDS,
        )
    except (ValueError, TypeError) as exc:
        logger.warning("飞书出站图片确定性校验失败（%s）", type(exc).__name__)
        return _finish(outbox.OUTCOME_FAILED, detail=f"validation:{type(exc).__name__}")
    except Exception as exc:
        logger.warning("飞书出站图片结果不确定（%s）", type(exc).__name__)
        return _finish(
            outbox.OUTCOME_UNCERTAIN, detail=f"exception:{type(exc).__name__}"
        )

    outcome, ref, detail = _classify_result(result)
    return _finish(outcome, ref=ref, detail=detail, result=result)


async def send_text(
    channel: Any,
    *,
    user_id: str | None = None,
    group_id: str | None = None,
    text: str,
    reply_to: str | None = None,
    record: bool = True,
) -> SendOutcome:
    """发送单条纯文本（SDK 负责分块）；一次调用只发送一次，绝不自动重发。"""
    target, receive_id, receive_id_type = target_for(user_id, group_id)

    def _finish(outcome: str, ref: str = "", detail: str = "", result=None):
        out = SendOutcome(target, outcome, ref=ref, detail=detail, result=result)
        if record:
            _record(out)
        return out

    if channel is None:
        return _finish(outbox.OUTCOME_FAILED, detail="channel_unavailable")
    if not receive_id:
        return _finish(outbox.OUTCOME_FAILED, detail="invalid_target")
    if not isinstance(text, str) or not text.strip():
        return _finish(outbox.OUTCOME_FAILED, detail="empty_text")

    try:
        from lark_oapi.channel import OutboundText, SendOpts

        message = OutboundText(text=text)
        opts = SendOpts(
            receive_id_type=receive_id_type,
            reply_to=reply_to or None,
            reply_target_gone="fresh",
        )
    except Exception as exc:
        logger.warning("飞书出站消息对象构造失败（%s）", type(exc).__name__)
        return _finish(outbox.OUTCOME_FAILED, detail="message_build_failed")

    try:
        result = await asyncio.wait_for(
            channel.send(receive_id, message, opts),
            timeout=FEISHU_SEND_TIMEOUT_SECONDS,
        )
    except (ValueError, TypeError) as exc:
        logger.warning("飞书出站确定性校验失败（%s）", type(exc).__name__)
        return _finish(outbox.OUTCOME_FAILED, detail=f"validation:{type(exc).__name__}")
    except Exception as exc:
        # 网络/超时/未知异常：无法确认对方是否收到，按 uncertain 处理且不重发。
        logger.warning("飞书出站结果不确定（%s）", type(exc).__name__)
        return _finish(
            outbox.OUTCOME_UNCERTAIN, detail=f"exception:{type(exc).__name__}"
        )

    # SDK OutboundConfig.text_chunk_limit 默认 3500；超过该长度的失败结果
    # 无法排除前序分块已送达，按 uncertain 处理。
    outcome, ref, detail = _classify_result(result, multi_chunk=len(text) > 3500)
    return _finish(outcome, ref=ref, detail=detail, result=result)
