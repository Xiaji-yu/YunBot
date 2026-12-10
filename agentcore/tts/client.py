"""OpenAI 兼容 ``/v1/audio/speech`` 客户端（不跟随重定向、不自动重试）。"""

from __future__ import annotations

import logging

import httpx

from .config import TTSConfig

logger = logging.getLogger(__name__)

_AUDIO_TYPES = {
    "audio/mpeg",
    "audio/mp3",
    "audio/x-mpeg",
    "application/octet-stream",
}


class TTSClientError(RuntimeError):
    """合成失败；``definitely_not_synthesized`` 才允许返还字符配额。"""

    def __init__(self, message: str, *, definitely_not_synthesized: bool = False):
        super().__init__(message)
        self.definitely_not_synthesized = definitely_not_synthesized


def _is_mp3(data: bytes) -> bool:
    if data.startswith(b"ID3"):
        return True
    return len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0


async def synthesize(config: TTSConfig, text: str) -> bytes:
    """合成 MP3；任何网络/响应异常都不重试，避免重复计费与不确定投递。"""
    headers = {
        "Authorization": f"Bearer {config.api_key}",
        "Content-Type": "application/json",
        "Accept": "audio/mpeg, audio/mp3, application/octet-stream",
    }
    payload = {
        "model": config.model,
        "voice": config.voice,
        "input": text,
        "response_format": "mp3",
    }
    try:
        async with httpx.AsyncClient(
            timeout=config.provider_timeout, follow_redirects=False
        ) as client:
            async with client.stream(
                "POST", config.speech_url, json=payload, headers=headers
            ) as response:
                status = response.status_code
                if 400 <= status < 500:
                    # 只有明确表示“请求未被接受/处理”的状态才可返还配额。
                    # 408（请求超时）等可能已在服务端进入处理，按结果不确定保留配额。
                    definite_statuses = {400, 401, 403, 404, 405, 413, 415, 422, 429}
                    definite = status in definite_statuses
                    logger.warning("TTS provider 拒绝请求：HTTP %d", status)
                    raise TTSClientError(
                        "语音服务拒绝了本次请求",
                        definitely_not_synthesized=definite,
                    )
                if not 200 <= status < 300:
                    logger.warning("TTS provider 返回异常状态：HTTP %d", status)
                    raise TTSClientError("语音服务返回异常状态")
                content_type = (
                    response.headers.get("content-type", "")
                    .split(";", 1)[0]
                    .strip()
                    .lower()
                )
                if content_type not in _AUDIO_TYPES:
                    logger.warning(
                        "TTS provider 返回了非音频内容：%s", content_type or "空"
                    )
                    raise TTSClientError("语音服务返回了非音频内容")
                declared = response.headers.get("content-length")
                if declared and declared.isascii() and declared.isdigit():
                    if int(declared) > config.max_audio_bytes:
                        raise TTSClientError("语音服务返回的音频超过上限")
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > config.max_audio_bytes:
                        raise TTSClientError("语音服务返回的音频超过上限")
                    chunks.append(chunk)
                data = b"".join(chunks)
    except TTSClientError:
        raise
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        logger.warning("TTS provider 网络结果未确认：%s", type(exc).__name__)
        raise TTSClientError("语音服务网络结果未确认") from exc
    except Exception as exc:
        logger.warning("TTS provider 调用失败：%s", type(exc).__name__)
        raise TTSClientError("语音服务调用失败") from exc

    if not data:
        raise TTSClientError("语音服务返回了空音频")
    if not _is_mp3(data):
        raise TTSClientError("语音服务返回的音频格式不是 MP3")
    return data
