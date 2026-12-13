"""TTS 编排：校验 → 配额预留 → 合成 → SILK → OneBot 发送。"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from agentcore.music.sender import (
    SEND_FAILED,
    SEND_OK,
    SEND_UNCERTAIN,
    send_group_voice,
    send_private_voice,
)
from agentcore.music.silk import encode_to_silk

from .client import TTSClientError, synthesize
from .config import TTSConfig, load_config
from .limits import LimitError, Reservation, UsageError, UsageStore
from .text import PreparedText, TextValidationError, prepare_text

logger = logging.getLogger(__name__)

STATUS_OK = "ok"
STATUS_FAILED = "failed"
STATUS_UNCERTAIN = "uncertain"
STATUS_REJECTED = "rejected"


@dataclass(frozen=True)
class TTSResult:
    status: str
    message: str

    def tool_text(self) -> str:
        return f"{self.status}: {self.message}"


def _ascii_id(value: object) -> str:
    text = str(value or "")
    if not text or not text.isascii() or not text.isdigit():
        return ""
    return text


class TTSService:
    def __init__(
        self,
        *,
        usage_file: str | Path | None = None,
        client: Callable[[TTSConfig, str], Awaitable[bytes]] | None = None,
        encoder: Callable[[Path], Awaitable[bytes]] | None = None,
        group_sender: Callable[..., Awaitable[str]] | None = None,
        private_sender: Callable[..., Awaitable[str]] | None = None,
    ):
        self._usage_file = usage_file
        self._client = client or synthesize
        self._encoder = encoder or encode_to_silk
        self._group_sender = group_sender or send_group_voice
        self._private_sender = private_sender or send_private_voice
        self._lock = asyncio.Lock()

    def _store(self, config: TTSConfig) -> UsageStore:
        return UsageStore(self._usage_file or config.usage_file)

    @staticmethod
    def _session(user_id: str, group_id: str) -> str:
        return f"g:{group_id}:{user_id}" if group_id else f"p:{user_id}"

    def _log(
        self,
        prepared: PreparedText,
        status: str,
        *,
        user_id: str,
        group_id: str,
        audio_bytes: int = 0,
    ) -> None:
        if status == STATUS_UNCERTAIN:
            logger.warning(
                "TTS_SEND_UNCERTAIN 语音发送失败：结果不确定，未补发、未重发 "
                "| chars=%d sha256=%s audio=%d session=%s",
                prepared.chars,
                prepared.sha256[:12],
                audio_bytes,
                self._session(user_id, group_id),
            )
        elif status == STATUS_FAILED:
            logger.warning(
                "TTS_SEND_FAILED 语音发送失败 | chars=%d sha256=%s audio=%d session=%s",
                prepared.chars,
                prepared.sha256[:12],
                audio_bytes,
                self._session(user_id, group_id),
            )
        else:
            logger.info(
                "TTS 完成：status=%s chars=%d sha256=%s audio=%d session=%s",
                status,
                prepared.chars,
                prepared.sha256[:12],
                audio_bytes,
                self._session(user_id, group_id),
            )

    async def speak(
        self,
        text: object,
        *,
        user_id: str,
        group_id: str | None = None,
        config: TTSConfig | None = None,
    ) -> TTSResult:
        cfg = config or load_config()
        if not cfg.enabled:
            return TTSResult(STATUS_REJECTED, "语音合成已关闭。")
        if not cfg.provider_ready:
            return TTSResult(STATUS_REJECTED, "语音服务配置不完整。")

        uid = _ascii_id(user_id)
        gid = _ascii_id(group_id)
        if not uid or (group_id and not gid):
            return TTSResult(STATUS_REJECTED, "会话标识无效。")

        try:
            prepared = prepare_text(text, cfg.max_chars)
        except TextValidationError as exc:
            return TTSResult(STATUS_REJECTED, str(exc))

        if self._lock.locked():
            return TTSResult(STATUS_REJECTED, "已有一条语音正在合成，请稍后再试。")

        async with self._lock:
            reservation: Reservation | None = None
            audio_bytes = 0
            try:
                # 配额预留不可被 deadline 中途取消：线程会继续写盘，而调用方
                # 丢失 Reservation 就无法回滚。同步实现原本也不可中断。
                try:
                    reservation = await self._store(cfg).reserve_async(
                        prepared.chars,
                        user_id=uid,
                        group_id=gid,
                        account_cooldown=cfg.account_cooldown,
                        user_cooldown=cfg.user_cooldown,
                        group_daily_chars=cfg.group_daily_chars,
                        global_daily_chars=cfg.global_daily_chars,
                    )
                except LimitError as exc:
                    if exc.reason == "account_cooldown":
                        message = f"账号语音冷却中，约 {exc.retry_after}s 后再试。"
                    elif exc.reason == "user_cooldown":
                        message = f"你的语音冷却中，约 {exc.retry_after}s 后再试。"
                    elif exc.reason == "group_daily_chars":
                        message = "本群今日语音字数已用完。"
                    else:
                        message = "今日语音字数已用完。"
                    result = TTSResult(STATUS_REJECTED, message)
                    self._log(prepared, result.status, user_id=uid, group_id=gid)
                    return result
                except UsageError:
                    logger.warning("TTS 用量记录不可用，已 fail-closed")
                    result = TTSResult(
                        STATUS_REJECTED, "语音用量记录不可用，已拒绝合成。"
                    )
                    self._log(prepared, result.status, user_id=uid, group_id=gid)
                    return result
                async with asyncio.timeout(cfg.deadline):
                    try:
                        audio = await self._client(cfg, prepared.text)
                        audio_bytes = len(audio)
                        if audio_bytes > cfg.max_audio_bytes:
                            raise TTSClientError("语音服务返回的音频超过上限")
                    except TTSClientError as exc:
                        if exc.definitely_not_synthesized and reservation is not None:
                            try:
                                await reservation.store.release_async(reservation)
                            except UsageError:
                                logger.warning("TTS 配额回滚失败")
                        status = (
                            STATUS_FAILED
                            if exc.definitely_not_synthesized
                            else STATUS_UNCERTAIN
                        )
                        message = (
                            "语音服务拒绝了本次请求。"
                            if exc.definitely_not_synthesized
                            else "语音合成结果未确认，没有重发。"
                        )
                        result = TTSResult(status, message)
                        self._log(prepared, result.status, user_id=uid, group_id=gid)
                        return result
                    except Exception as exc:
                        logger.warning("TTS 合成出现未分类异常：%s", type(exc).__name__)
                        result = TTSResult(
                            STATUS_UNCERTAIN, "语音合成结果未确认，没有重发。"
                        )
                        self._log(prepared, result.status, user_id=uid, group_id=gid)
                        return result

                    try:
                        with tempfile.TemporaryDirectory(prefix="yunbot-tts-") as tmp:
                            mp3 = Path(tmp) / "speech.mp3"
                            fd = os.open(
                                mp3,
                                os.O_WRONLY
                                | os.O_CREAT
                                | os.O_EXCL
                                | getattr(os, "O_NOFOLLOW", 0),
                                0o600,
                            )
                            with os.fdopen(fd, "wb") as handle:
                                handle.write(audio)
                            silk = await self._encoder(mp3)
                    except Exception as exc:
                        logger.warning("TTS 转码失败：%s", type(exc).__name__)
                        result = TTSResult(STATUS_FAILED, "语音合成成功但转码失败。")
                        self._log(
                            prepared,
                            result.status,
                            user_id=uid,
                            group_id=gid,
                            audio_bytes=audio_bytes,
                        )
                        return result

                    try:
                        if gid:
                            send_status = await self._group_sender(
                                int(gid), silk, label="TTS"
                            )
                        else:
                            send_status = await self._private_sender(
                                int(uid), silk, label="TTS"
                            )
                    except Exception as exc:
                        logger.warning("TTS 发送出现未分类异常：%s", type(exc).__name__)
                        result = TTSResult(
                            STATUS_UNCERTAIN, "语音发送结果未确认，没有重发。"
                        )
                        self._log(
                            prepared,
                            result.status,
                            user_id=uid,
                            group_id=gid,
                            audio_bytes=audio_bytes,
                        )
                        return result

                    if send_status == SEND_OK:
                        result = TTSResult(STATUS_OK, "语音已发送。")
                    elif send_status == SEND_UNCERTAIN:
                        result = TTSResult(
                            STATUS_UNCERTAIN, "语音发送结果未确认，没有重发。"
                        )
                    elif send_status == SEND_FAILED:
                        result = TTSResult(STATUS_FAILED, "语音发送失败。")
                    else:
                        result = TTSResult(
                            STATUS_UNCERTAIN, "语音发送结果未确认，没有重发。"
                        )
                    self._log(
                        prepared,
                        result.status,
                        user_id=uid,
                        group_id=gid,
                        audio_bytes=audio_bytes,
                    )
                    return result
            except TimeoutError:
                result = TTSResult(
                    STATUS_UNCERTAIN, "语音处理超时，结果未确认；没有重发。"
                )
                self._log(
                    prepared,
                    result.status,
                    user_id=uid,
                    group_id=gid,
                    audio_bytes=audio_bytes,
                )
                return result


_service: TTSService | None = None


def get_tts_service() -> TTSService:
    global _service
    if _service is None:
        _service = TTSService()
    return _service
