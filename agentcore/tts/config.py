"""TTS 配置：复用活跃 OpenAI provider，允许独立 endpoint/key 覆盖。"""

from __future__ import annotations

import logging
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from agentcore.boolenv import env_flag

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "stepaudio-2.5-tts"
DEFAULT_VOICE = "wenrounvsheng"
DEFAULT_USAGE_FILE = "data/state/tts-usage.json"


@dataclass(frozen=True)
class TTSConfig:
    enabled: bool
    base_url: str
    api_key: str
    model: str
    voice: str
    voice_probability: int
    max_chars: int
    account_cooldown: float
    user_cooldown: float
    group_daily_chars: int
    global_daily_chars: int
    provider_timeout: float
    deadline: float
    max_audio_bytes: int
    allowed_groups: frozenset[str]
    usage_file: str

    @property
    def speech_url(self) -> str:
        base = self.base_url.strip().rstrip("/")
        if base.endswith("/audio/speech"):
            return base
        if base.endswith("/v1"):
            return f"{base}/audio/speech"
        return f"{base}/v1/audio/speech"

    @property
    def provider_ready(self) -> bool:
        if not self.base_url or not self.api_key or not self.model or not self.voice:
            return False
        try:
            parsed = urlsplit(self.base_url)
        except ValueError:
            return False
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _raw(env: Mapping[str, str], key: str, default: str = "") -> str:
    value = env.get(key)
    if value is None:
        return default
    text = str(value).strip()
    return text or default


def _bounded_int(
    env: Mapping[str, str], key: str, default: int, minimum: int, maximum: int
) -> int:
    raw = _raw(env, key)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r 不是整数，回退 %d", key, raw, default)
        return default
    if not minimum <= value <= maximum:
        logger.warning(
            "%s=%r 超出 [%d, %d]，回退 %d", key, raw, minimum, maximum, default
        )
        return default
    return value


def _bounded_float(
    env: Mapping[str, str], key: str, default: float, minimum: float, maximum: float
) -> float:
    raw = _raw(env, key)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("%s=%r 不是数字，回退 %s", key, raw, default)
        return default
    if not math.isfinite(value) or not minimum <= value <= maximum:
        logger.warning(
            "%s=%r 超出 [%s, %s]，回退 %s", key, raw, minimum, maximum, default
        )
        return default
    return value


def _allowed_groups(env: Mapping[str, str]) -> frozenset[str]:
    out: set[str] = set()
    for item in _raw(env, "AGENT_TTS_ALLOWED_GROUPS").split(","):
        group = item.strip()
        if not group:
            continue
        if not group.isascii() or not group.isdigit():
            logger.warning(
                "AGENT_TTS_ALLOWED_GROUPS 含非 ASCII 数字群号，已跳过：%r", group
            )
            continue
        out.add(group)
    return frozenset(out)


def _active_openai_provider():
    """读取当前活跃 provider；文件缺失/损坏时静默回落 env。"""
    try:
        from agentcore.llm.providers import load

        cfg = load()
        provider = cfg.by_id(cfg.active)
        if provider and provider.enabled and provider.protocol == "openai":
            return provider
    except Exception:
        logger.warning("TTS 读取 LLM providers 失败，回落 env 配置", exc_info=True)
    return None


def load_config(env: Mapping[str, str] | None = None) -> TTSConfig:
    """每次调用重读配置，使 web 可写的限额/模型/音色即时生效。"""
    source: Mapping[str, str] = os.environ if env is None else env
    provider = _active_openai_provider()
    tts_base_url = _raw(source, "AGENT_TTS_BASE_URL")
    tts_api_key = _raw(source, "AGENT_TTS_API_KEY")
    provider_base_url = str(getattr(provider, "base_url", "") or "").strip()
    provider_api_key = str(getattr(provider, "api_key", "") or "").strip()
    provider_pair = (
        (provider_base_url, provider_api_key)
        if provider_base_url and provider_api_key
        else None
    )
    llm_base_url = _raw(source, "LLM_BASE_URL")
    llm_api_key = _raw(source, "LLM_API_KEY")
    llm_pair = (llm_base_url, llm_api_key) if llm_base_url and llm_api_key else None

    # endpoint 与 key 必须成对选择：显式换到第三方 endpoint 时，绝不能把
    # 原 LLM provider 的凭据一起带过去。仅覆盖 key 时则沿用默认 endpoint。
    if tts_base_url:
        base_url, api_key = tts_base_url, tts_api_key
    elif tts_api_key:
        base_url = (provider_pair or llm_pair or ("", ""))[0]
        api_key = tts_api_key
    else:
        base_url, api_key = provider_pair or llm_pair or ("", "")
    base_url = base_url.rstrip("/")
    max_audio_mb = _bounded_float(source, "AGENT_TTS_MAX_AUDIO_MB", 5.0, 0.1, 50.0)
    return TTSConfig(
        enabled=env_flag("AGENT_TTS_ENABLED", source.get("AGENT_TTS_ENABLED"), False),
        base_url=base_url,
        api_key=api_key,
        model=_raw(source, "AGENT_TTS_MODEL", DEFAULT_MODEL),
        voice=_raw(source, "AGENT_TTS_VOICE", DEFAULT_VOICE),
        voice_probability=_bounded_int(
            source, "AGENT_TTS_VOICE_PROBABILITY", 0, 0, 100
        ),
        max_chars=_bounded_int(source, "AGENT_TTS_MAX_CHARS", 300, 1, 2000),
        account_cooldown=_bounded_float(
            source, "AGENT_TTS_ACCOUNT_COOLDOWN", 10.0, 0.0, 86400.0
        ),
        user_cooldown=_bounded_float(
            source, "AGENT_TTS_USER_COOLDOWN", 30.0, 0.0, 86400.0
        ),
        group_daily_chars=_bounded_int(
            source, "AGENT_TTS_GROUP_DAILY_CHARS", 3000, 0, 10_000_000
        ),
        global_daily_chars=_bounded_int(
            source, "AGENT_TTS_GLOBAL_DAILY_CHARS", 10000, 0, 100_000_000
        ),
        provider_timeout=_bounded_float(
            source, "AGENT_TTS_PROVIDER_TIMEOUT", 30.0, 0.1, 300.0
        ),
        deadline=_bounded_float(source, "AGENT_TTS_DEADLINE", 60.0, 0.1, 600.0),
        max_audio_bytes=int(max_audio_mb * 1024 * 1024),
        allowed_groups=_allowed_groups(source),
        usage_file=_raw(source, "AGENT_TTS_USAGE_FILE", DEFAULT_USAGE_FILE),
    )
