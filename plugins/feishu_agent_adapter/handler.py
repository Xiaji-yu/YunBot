"""飞书消息处理：防抖合并、主 loop 引擎调用、纯文本出站。"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Callable
from typing import Any

from plugins.agent_runtime.debounce import Debouncer

from . import outbound
from .group_stats import handle_command as handle_group_stats_command
from .inbound import ParsedInbound, analyze_inbound, build_payload, record_group_context
from .outbound_queue import OutboundQueue, OutboundQueueFull
from .presence import Presence

logger = logging.getLogger(__name__)

PING_REPLY = "在的，想问什么？"
EMPTY_REPLY = "（没收到文字或图片）想说什么直接讲，我在。"


def _env_float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("%s=%r 不是数字，回退 %s", name, raw, default)
        return default
    if value < 0 or value != value or value in (float("inf"), float("-inf")):
        logger.warning("%s=%r 非法，回退 %s", name, raw, default)
        return default
    return value


def _debounce_seconds() -> float:
    return _env_float("AGENT_DEBOUNCE", 3.0)


def _debounce_max_parts() -> int:
    raw = (os.getenv("AGENT_DEBOUNCE_MAX_PARTS") or "").strip()
    if not raw:
        return 20
    try:
        return max(1, int(raw))
    except ValueError:
        logger.warning("AGENT_DEBOUNCE_MAX_PARTS=%r 不是整数，回退 20", raw)
        return 20


def _turn_timeout_seconds() -> float:
    return _env_float("AGENT_TURN_TIMEOUT", 180.0)


def _max_concurrent_turns() -> int:
    raw = (os.getenv("AGENT_MAX_CONCURRENT_TURNS") or "").strip()
    if not raw:
        return 4
    try:
        return max(1, int(raw))
    except ValueError:
        return 4


def chat_key(user_id: str, group_id: str | None) -> str:
    if group_id:
        return f"feishu:g:{group_id}:{user_id}"
    return f"feishu:p:{user_id}"


def _image_cap() -> int:
    try:
        from plugins.qq_agent_adapter.media import MAX_PER_MESSAGE

        return int(MAX_PER_MESSAGE)
    except Exception:
        return 3


class FeishuMessageHandler:
    def __init__(
        self,
        runtime: Any = None,
        *,
        engine: Any = None,
        channel: Any = None,
        channel_getter: Callable[[], Any] | None = None,
        transport: Any = None,
        bot_open_id_getter: Callable[[], str | None] | None = None,
        debouncer: Debouncer | None = None,
        reply_anchor: bool = True,
        outbound_queue: OutboundQueue | None = None,
        presence: Presence | None = None,
    ):
        self.runtime = runtime
        self._engine_override = engine
        self._channel = channel
        self._channel_getter = channel_getter
        self._transport = transport
        self._bot_open_id_getter = bot_open_id_getter
        self._reply_anchor = reply_anchor
        self.outbound_queue = outbound_queue or OutboundQueue()
        self.presence = presence or Presence(channel, channel_getter=channel_getter)
        self.debouncer = debouncer or Debouncer(
            _debounce_seconds(), _debounce_max_parts()
        )
        self._debounce_signature = (
            _debounce_seconds(),
            _debounce_max_parts(),
        )
        self._semaphores: dict[int, asyncio.Semaphore] = {}

    # ---- 依赖解析 ----
    def _engine(self) -> Any:
        if self._engine_override is not None:
            return self._engine_override
        return getattr(self.runtime, "engine", None)

    def _channel_obj(self) -> Any:
        if self._channel is not None:
            return self._channel
        if self._channel_getter is not None:
            try:
                return self._channel_getter()
            except Exception:
                return None
        if self._transport is not None:
            return getattr(self._transport, "channel", None)
        return None

    def _bot_open_id(self) -> str | None:
        if self._bot_open_id_getter is not None:
            try:
                return self._bot_open_id_getter()
            except Exception:
                return None
        if self._transport is not None:
            try:
                return getattr(self._transport, "bot_open_id", None)
            except Exception:
                return None
        channel = self._channel_obj()
        if channel is not None:
            identity = getattr(channel, "bot_identity", None)
            value = getattr(identity, "open_id", None) if identity else None
            if value:
                return str(value)
            raw = getattr(channel, "_bot_open_id", None)
            if raw:
                return str(raw)
        return None

    def get_debouncer(self) -> Debouncer:
        return self.debouncer

    async def _ensure_debouncer(self) -> Debouncer:
        signature = (_debounce_seconds(), _debounce_max_parts())
        if signature != self._debounce_signature:
            new = Debouncer(signature[0], signature[1])
            await new.adopt_pending(self.debouncer)
            self.debouncer = new
            self._debounce_signature = signature
        return self.debouncer

    def _semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        key = id(loop)
        sem = self._semaphores.get(key)
        if sem is None:
            sem = asyncio.Semaphore(_max_concurrent_turns())
            self._semaphores[key] = sem
        return sem

    # ---- 入站 ----
    async def handle_message(self, inbound: Any) -> None:
        parsed = analyze_inbound(inbound, self._bot_open_id())
        if parsed is None:
            return
        if parsed.group_id:
            await record_group_context(parsed)
            if not parsed.trigger:
                return
        from . import acl as feishu_acl

        if not feishu_acl.is_allowed(parsed.user_id, parsed.group_id):
            await feishu_acl.deny(
                lambda text: self._send_plain(parsed, text),
                parsed.user_id,
                parsed.group_id,
            )
            return

        if parsed.group_id and parsed.command:
            store = getattr(self.runtime, "stats_store", None)
            text = await handle_group_stats_command(
                parsed,
                channel=self._channel_obj(),
                store=store,
                outbound_queue=self.outbound_queue,
            )
            if text:
                await self._send_plain(parsed, text)
            return

        payload = await build_payload(
            parsed,
            channel=self._channel_obj(),
            is_superuser=feishu_acl.is_superuser_id(parsed.user_id),
        )
        if (
            not parsed.group_id
            and not payload["user_text"].strip()
            and not payload["images"]
            and not payload.get("had_image")
        ):
            await self._send_reply(payload, EMPTY_REPLY)
            return
        key = chat_key(parsed.user_id, parsed.group_id)
        if not self.outbound_queue.has_capacity(key):
            logger.warning("飞书会话出站队列已满，跳过引擎调用 chat=%s", key)
            return
        debouncer = await self._ensure_debouncer()
        await debouncer.push(key, payload, self._answer)

    # ---- 出站 ----
    async def _send_once(
        self,
        *,
        user_id: str | None,
        group_id: str | None,
        text: str,
        reply_to: str | None,
    ):
        try:
            return await outbound.send_text(
                self._channel_obj(),
                user_id=user_id,
                group_id=group_id,
                text=text,
                reply_to=reply_to or None,
            )
        except asyncio.CancelledError:
            # 停机 drain 超时：无法确认是否送达，记账 uncertain，绝不重发。
            target, _, _ = outbound.target_for(user_id, group_id)
            try:
                outbound.outbox.record(
                    target,
                    outbound.outbox.OUTCOME_UNCERTAIN,
                    detail="shutdown_cancelled",
                )
            except Exception:
                logger.warning("飞书取消投递的 outbox 记账失败")
            raise

    async def _send_plain(self, parsed: ParsedInbound, text: str):
        key = chat_key(parsed.user_id, parsed.group_id)
        try:
            return await self.outbound_queue.submit(
                key,
                lambda: self._send_once(
                    user_id=parsed.user_id,
                    group_id=parsed.group_id,
                    text=text,
                    reply_to=None,
                ),
            )
        except OutboundQueueFull:
            logger.warning("飞书出站队列不可用，跳过发送 chat=%s", key)
            return None

    async def _send_reply(self, payload: dict, text: str):
        reply_to = payload.get("message_id") if self._reply_anchor else None
        key = chat_key(payload.get("user_id"), payload.get("group_id"))
        try:
            outcome = await self.outbound_queue.submit(
                key,
                lambda: self._send_once(
                    user_id=payload.get("user_id"),
                    group_id=payload.get("group_id"),
                    text=text,
                    reply_to=reply_to,
                ),
            )
        except OutboundQueueFull:
            logger.warning("飞书出站队列已满/关闭，跳过回复 chat=%s", key)
            target, _, _ = outbound.target_for(
                payload.get("user_id"), payload.get("group_id")
            )
            try:
                outbound.outbox.record(
                    target, outbound.outbox.OUTCOME_FAILED, detail="outbox_queue_full"
                )
            except Exception:
                logger.warning("飞书队列拒绝的 outbox 记账失败")
            return None
        logger.info(
            "飞书回复投递完成 outcome=%s chat=%s ref=%s",
            outcome.outcome,
            payload.get("chat_target", "-"),
            outcome.ref or "-",
        )
        return outcome

    # ---- 防抖结算 ----
    @staticmethod
    def _merge_parts(parts: list[dict]) -> tuple[str, list[str], str]:
        texts: list[str] = []
        extracted: list[str] = []
        images: list[str] = []
        seen_images: set[str] = set()
        cap = _image_cap()
        for payload in parts:
            text = str(payload.get("text") or "").strip()
            if text:
                texts.append(text)
            extraction = payload.get("extraction_text")
            if isinstance(extraction, str) and extraction.strip():
                extracted.append(extraction.strip())
            for image in payload.get("images") or []:
                if not isinstance(image, str) or image in seen_images:
                    continue
                if len(images) >= cap:
                    break
                seen_images.add(image)
                images.append(image)
        return "\n".join(texts), images, "\n".join(extracted)

    async def _answer(self, parts: list[dict]) -> None:
        if not parts:
            return
        if all(p.get("ping_only") for p in parts):
            await self._send_reply(parts[0], PING_REPLY)
            return
        parts = [p for p in parts if not p.get("ping_only")]
        if not parts:
            return
        text, images, extraction_text = self._merge_parts(parts)
        payload = dict(parts[-1])
        if not self.outbound_queue.has_capacity(
            chat_key(payload.get("user_id"), payload.get("group_id"))
        ):
            logger.warning("飞书会话出站队列已满，跳过引擎调用")
            return
        payload["text"] = text
        payload["images"] = images
        payload["extraction_text"] = extraction_text

        timeout = _turn_timeout_seconds()
        started = time.monotonic()
        try:
            if timeout > 0:
                reply = await asyncio.wait_for(
                    self._run_turn_locked(payload, text, images, extraction_text),
                    timeout=timeout,
                )
            else:
                reply = await self._run_turn_locked(
                    payload, text, images, extraction_text
                )
        except TimeoutError:
            logger.error("飞书回合总超时（%.1fs）", timeout)
            reply = None
        except Exception as exc:
            logger.warning("飞书回合执行失败（%s）", type(exc).__name__)
            reply = None
        if not reply:
            reply = f"[echo] {text}" if text else "（没有收到有效内容）"
        await self._send_reply(payload, str(reply))
        logger.info(
            "飞书回合完成 chat=%s elapsed=%.2fs chars=%d images=%d",
            payload.get("chat_target", "-"),
            time.monotonic() - started,
            len(str(reply)),
            len(images),
        )

    async def close(self, timeout: float | None = 30.0) -> bool:
        """停止引擎派发并 drain 表情清理/出站；超时取消且记账，不重发。"""
        loop = asyncio.get_running_loop()
        deadline = None if timeout is None else loop.time() + max(0.0, timeout)

        def remaining() -> float | None:
            if deadline is None:
                return None
            return max(0.0, deadline - loop.time())

        flushed, abandoned = await self.debouncer.flush_all(deadline=remaining())
        if abandoned:
            logger.warning(
                "飞书停机放弃 %d 个防抖窗口（已执行 %d 个）", abandoned, flushed
            )
        await self.presence.drain(timeout=remaining())
        return await self.outbound_queue.close(timeout=remaining())

    async def _run_turn_locked(
        self, payload: dict, text: str, images: list[str], extraction_text: str
    ) -> str:
        async with self._semaphore():
            return await self._run_and_format(payload, text, images, extraction_text)

    async def _run_and_format(
        self,
        payload: dict,
        text: str,
        images: list[str],
        extraction_text: str | None,
    ) -> str:
        context = {
            "platform": "feishu",
            "user_id": payload.get("user_id"),
            "group_id": payload.get("group_id"),
            "self_id": payload.get("self_id") or "",
            "sender_card": payload.get("sender_card") or "",
            "is_superuser": bool(payload.get("is_superuser")),
            "trusted_channel": bool(payload.get("trusted_channel")),
        }
        engine = self._engine()
        if engine is None:
            raise RuntimeError("feishu engine unavailable")
        timeout = _turn_timeout_seconds()
        self.presence.anchor(payload.get("message_id"))
        try:
            async with self.presence.mark():
                run = engine.run(
                    context,
                    text,
                    extra_images=images or None,
                    extraction_text=extraction_text,
                )
                if timeout > 0:
                    reply = await asyncio.wait_for(run, timeout=timeout)
                else:
                    reply = await run
        except TimeoutError:
            logger.error("飞书引擎回合超时（%.1fs）", timeout)
            reply = None
        except Exception as exc:
            logger.warning("飞书引擎调用异常（%s）", type(exc).__name__)
            reply = None
        if not reply:
            reply = f"[echo] {text}" if text else "（没有收到有效内容）"
        return str(reply).strip() or "（回复内容为空）"
