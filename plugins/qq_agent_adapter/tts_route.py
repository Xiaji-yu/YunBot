"""TTS skill 路由：条件注册、ACL 硬闸与 OneBot 发送编排。"""

from __future__ import annotations

import logging
import random

from agentcore.music.sender import http_configured
from agentcore.music.silk import silk_available
from agentcore.tts import get_tts_service, load_config
from agentcore.tts.turn import mark_tts_used, tts_used_this_turn

from .acl import is_superuser_id

logger = logging.getLogger(__name__)

SKILL_NAME = "text_to_speech"
_BUILTIN_MARKER = "_yunbot_builtin_tts"


def is_builtin_tts_skill(skill) -> bool:
    return bool(
        skill is not None
        and getattr(skill, "name", None) == SKILL_NAME
        and getattr(skill.handler, _BUILTIN_MARKER, False)
    )


def tts_enabled() -> bool:
    return load_config().enabled


def _skill_description() -> str:
    return (
        "把一段文字合成为 QQ 语音并发送到当前会话。"
        "当用户明确要求“把这段文字读出来/发语音/用语音说”时调用。"
        "text 只填需要朗读的正文，不要填模型、音色、速度或指令。"
        "发送由本 skill 完成；成功后只简短确认“已发送”，"
        "绝对不要复述正文，也不要把正文再发一遍。"
        "失败或结果不确定时只转述返回状态，不要声称已经发送。"
    )


def _missing_deps() -> list[str]:
    missing: list[str] = []
    ok, reason = silk_available()
    if not ok:
        missing.append(reason)
    if not http_configured():
        missing.append("NAPCAT_HTTP_URL 未配置（OneBot HTTP 发送不可用）")
    config = load_config()
    if not config.provider_ready:
        missing.append("TTS provider 配置不完整（需要 OpenAI 兼容 endpoint 与 key）")
    return missing


def register_tts_skill(registry) -> bool:
    """默认关闭；依赖缺失或同名技能已存在时不注册、不覆盖。

    返回是否由本模块成功注册，调用方只在这种情况下授予 TTS 群白名单，
    避免同名自定义技能借走内置 TTS 的权限。
    """
    config = load_config()
    if not config.enabled:
        logger.info("TTS skill 未注册：AGENT_TTS_ENABLED 未开启")
        return False
    missing = _missing_deps()
    if missing:
        logger.info("TTS skill 未注册：%s", "；".join(missing))
        return False
    if registry.skills.get(SKILL_NAME) is not None:
        logger.warning(
            "TTS skill 未注册：%s 已被其它实现占用（可能是自定义技能），不覆盖",
            SKILL_NAME,
        )
        return False

    @registry.register(
        SKILL_NAME,
        _skill_description(),
        {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "需要朗读的纯文本正文；不要包含模型/音色/速度指令",
                }
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        permission="restricted",
        sessions="all",
        platforms=frozenset({"qq"}),
    )
    async def text_to_speech_skill(
        text: str = "",
        user_id: str = "",
        group_id: str = "",
    ) -> str:
        mark_tts_used()
        cfg = load_config()
        if not cfg.enabled:
            return "rejected: 语音合成已关闭。"
        if str(user_id or "").startswith("cron:"):
            return "rejected: 定时任务不能调用语音合成。"

        gid = str(group_id or "")
        if gid:
            if not gid.isascii() or not gid.isdigit() or gid not in cfg.allowed_groups:
                logger.info("TTS 拒绝：群 %s 不在独立白名单", gid)
                return "rejected: 这个群没有开放语音合成。"
        elif not is_superuser_id(str(user_id or "")):
            logger.info("TTS 拒绝：私聊非 superuser %s", user_id)
            return "rejected: 私聊没有开放语音合成。"

        result = await get_tts_service().speak(
            text,
            user_id=str(user_id or ""),
            group_id=gid or None,
            config=cfg,
        )
        return result.tool_text()

    setattr(text_to_speech_skill, _BUILTIN_MARKER, True)
    return True


def unregister_tts_skill(registry) -> bool:
    """只卸载本模块注册的技能，绝不删除同名自定义实现。"""
    skill = registry.skills.get(SKILL_NAME)
    if not is_builtin_tts_skill(skill):
        return False
    del registry.skills[SKILL_NAME]
    return True


def _reply_allowed(config, payload: dict) -> bool:
    uid = str(payload.get("user_id") or "")
    gid = str(payload.get("group_id") or "")
    if str(uid).startswith("cron:"):
        return False
    if gid:
        return gid.isascii() and gid.isdigit() and gid in config.allowed_groups
    return is_superuser_id(uid)


async def maybe_speak_reply(payload: dict, reply: str):
    """按概率把普通聊天回复改为语音；返回结果或 None（继续文字投递）。"""
    if tts_used_this_turn():
        return None
    config = load_config()
    probability = config.voice_probability
    if not config.enabled or probability <= 0:
        return None
    text = str(reply or "").strip()
    if not text or text.startswith("[echo]") or len(text) > config.max_chars:
        return None
    if not _reply_allowed(config, payload):
        return None
    if random.random() * 100 >= probability:
        return None
    if _missing_deps():
        # 依赖缺失时静默保持文字，避免每次聊天重复探测与告警。
        return None
    result = await get_tts_service().speak(
        text,
        user_id=str(payload.get("user_id") or ""),
        group_id=str(payload.get("group_id") or "") or None,
        config=config,
    )
    return result
