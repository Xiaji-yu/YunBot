"""QQ ``/tts``：查看与运行期调整语音合成开关及每轮语音概率。

命令只负责权限、解析和编排；``.env`` 写入复用 web 写面的
``config_write``，技能注册/注销复用包级 TTS 路由。两个配置键一起落盘，
任一写入或运行态同步失败都恢复到本次操作前的文件与进程环境。
"""

from __future__ import annotations

import importlib
import logging
import os
import re
from collections.abc import Callable

from nonebot.adapters.onebot.v11 import MessageEvent

from agentcore.workspace.utils import is_superuser

from . import config_write as cw
from .acl import deny, is_allowed
from .admin import _not_self_message
from .command_levels import MEDIUM, on_command

logger = logging.getLogger(__name__)

ENABLED_KEY = "AGENT_TTS_ENABLED"
PROBABILITY_KEY = "AGENT_TTS_VOICE_PROBABILITY"
SKILL_NAME = "text_to_speech"

USAGE = (
    "用法：/tts（查看状态）· /tts on · /tts off · /tts <0-100> · "
    "/tts 温度 <0-100>（等价 temp）\n"
    "概率 0=关闭，100=每轮语音。"
)

tts_cmd = on_command(
    "tts",
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=MEDIUM,
    read_only=False,
)

_COMMAND_PREFIX = re.compile(r"^/?tts(?:\s+|$)", re.IGNORECASE)
_INTEGER = re.compile(r"[0-9]{1,3}")
_TEMPERATURE = re.compile(r"(?:温度|temp)\s+([0-9]{1,3})", re.IGNORECASE)


class TTSCommandError(RuntimeError):
    """面向命令调用方的预期失败；消息可直接回复给管理员。"""


def parse_tts_cmd(raw: str) -> int | None:
    """解析为概率；``None`` 表示无参查看，非法参数抛 ``ValueError``。

    NoneBot 的 ``on_command`` 通常已经剥掉命令词，直接调用 handler 的测试则
    可能传完整 ``/tts ...``，因此两种形态都接受。
    """
    text = str(raw or "").strip()
    text = _COMMAND_PREFIX.sub("", text, count=1).strip()
    if not text:
        return None
    lowered = text.lower()
    if lowered == "on":
        return 100
    if lowered == "off":
        return 0
    match = _TEMPERATURE.fullmatch(text)
    if match:
        return _bounded_probability(int(match.group(1)))
    if _INTEGER.fullmatch(text):
        return _bounded_probability(int(text))
    raise ValueError("invalid tts argument")


def _bounded_probability(value: int) -> int:
    if not 0 <= value <= 100:
        raise ValueError("probability out of range")
    return value


def describe_status() -> str:
    """只回开关与概率，不回显 endpoint、key 或其它配置。"""
    from agentcore.tts import load_config

    config = load_config()
    state = "开启" if config.enabled else "关闭"
    return (
        f"TTS 状态：{state}\n"
        f"语音概率：{config.voice_probability}（0=关闭，100=每轮语音）\n"
        f"{USAGE}"
    )


def _get_driver():
    from . import _get_driver as get_driver

    return get_driver()


def _live_registry():
    """优先取启动时注入的真实 registry，回落模块级单例。"""
    engine = getattr(_get_driver(), "_agent_engine", None)
    if engine is not None and getattr(engine, "skills", None) is not None:
        return engine.skills
    return importlib.import_module("agentcore.skills.registry").registry


def _package():
    return importlib.import_module("plugins.qq_agent_adapter")


def _load_tts_route():
    package = _package()
    if package.tts_route is None:
        try:
            package.tts_route = importlib.import_module(
                "plugins.qq_agent_adapter.tts_route"
            )
        except Exception as exc:
            logger.exception("TTS 路由加载失败")
            raise TTSCommandError("语音合成模块加载失败，未改动配置。") from exc
    return package, package.tts_route


def _runtime_for(enabled: bool):
    registry = _live_registry()
    checker = getattr(registry, "permission_checker", None)
    if checker is None:
        raise TTSCommandError("技能权限系统未初始化，未改动配置。")

    package = _package()
    route = package.tts_route
    if enabled and route is None:
        package, route = _load_tts_route()

    existing = registry.skills.get(SKILL_NAME)
    if enabled:
        missing = list(route._missing_deps() or [])
        if missing:
            raise TTSCommandError(
                "无法开启语音合成（未改动配置）：" + "；".join(missing)
            )
        if existing is not None and not route.is_builtin_tts_skill(existing):
            raise TTSCommandError(
                f"无法开启语音合成：{SKILL_NAME} 已被非内置技能占用，未改动配置。"
            )
    return package, route, registry, checker, existing


def _preflight_env_keys(keys: tuple[str, ...]) -> None:
    """在两键落盘前拒绝 symlink、缺文件和重复键，避免只写一半再回滚。"""
    path = cw.env_file_path()
    if path.is_symlink():
        raise cw.ValueValidationError("env_file_is_symlink")
    if not path.exists():
        raise cw.EnvWriteError("env_file_missing")
    try:
        text = cw.read_env_text(path)
    except OSError as exc:
        raise cw.EnvWriteError(f"env_read: {type(exc).__name__}") from exc
    for key in keys:
        if cw.locate_env_key(text, key) == -2:
            raise cw.ValueValidationError("duplicate_key_lines")


def _audit(kind: str, **fields) -> None:
    from agentcore.diagnostics import record

    record(kind, **fields)


def _persist_tts_values(
    enabled: bool, probability: int, *, by_uid: str
) -> Callable[[], bool]:
    """原子地写两个配置键并同步运行态，返回可重入的回滚函数。"""
    validated = [
        cw.validate_value(ENABLED_KEY, "true" if enabled else "false"),
        cw.validate_value(PROBABILITY_KEY, probability),
    ]
    _preflight_env_keys(tuple(item[0].key for item in validated))

    previous_env = {key: os.environ.get(key) for key in (ENABLED_KEY, PROBABILITY_KEY)}
    writes: list[cw.WriteResult] = []
    effective: list[str] = []
    rolled_back = False

    def rollback() -> bool:
        nonlocal rolled_back
        if rolled_back:
            return True
        rolled_back = True
        restored = True
        if writes:
            try:
                # 第一次写入前的整文件快照同时覆盖两键；此时没有 await，
                # web 写面或另一个命令不可能插进这两次同步写入之间。
                cw.restore_file(writes[0].backup, cw.env_file_path())
            except Exception:
                restored = False
                logger.exception("TTS 两键写入回滚失败")
        for key, value in previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        return restored

    try:
        for spec, _normalized, file_text in validated:
            writes.append(cw.write_env_key(spec, file_text))
        for spec, normalized, file_text in validated:
            effective.append(cw.apply_runtime(spec, normalized, file_text))
    except Exception as exc:
        if not rollback():
            raise TTSCommandError(
                "写入失败且自动还原失败，请检查 .env 与进程环境。"
            ) from exc
        if writes:
            _audit(
                "config_write_rollback",
                key=",".join(item[0].key for item in validated),
                by=f"qq:{by_uid}",
                mode="qq-tts",
            )
        raise

    for result, (_spec, _normalized, file_text), mode in zip(
        writes, validated, effective, strict=True
    ):
        _audit(
            "config_write",
            key=result.key,
            old=cw.masked(result.old),
            new=cw.masked(file_text),
            backup=result.backup.name,
            effective=mode,
            by=f"qq:{by_uid}",
            mode="qq-tts",
        )
    return rollback


def _snapshot_grants(checker) -> dict[str, set[str]]:
    return {group: set(skills) for group, skills in checker.group_skills.items()}


def _restore_runtime(route, registry, checker, existing, grants) -> None:
    """动态注册/授权异常时尽力恢复原技能与授权表。"""
    if route is not None:
        current = registry.skills.get(SKILL_NAME)
        if existing is None:
            if current is not None and route.is_builtin_tts_skill(current):
                registry.skills.pop(SKILL_NAME, None)
        else:
            registry.skills[SKILL_NAME] = existing
    checker.group_skills = grants


def set_probability(probability: int, *, by_uid: str) -> str:
    """设置开关与概率；成功返回回执，预期失败抛 ``TTSCommandError``。"""
    try:
        probability = _bounded_probability(int(probability))
    except (TypeError, ValueError) as exc:
        raise TTSCommandError(USAGE) from exc

    enabled = probability > 0
    package, route, registry, checker, existing = _runtime_for(enabled)
    grants = _snapshot_grants(checker)
    try:
        rollback = _persist_tts_values(enabled, probability, by_uid=by_uid)
    except TTSCommandError:
        raise
    except (cw.ValueValidationError, cw.EnvWriteError) as exc:
        raise TTSCommandError(f"写入失败：{exc}（未改动）") from exc
    except Exception as exc:
        logger.exception("TTS 配置写入失败 by=%s", by_uid)
        raise TTSCommandError("写入失败，未改动配置。") from exc

    try:
        if enabled:
            current = registry.skills.get(SKILL_NAME)
            if current is None or not route.is_builtin_tts_skill(current):
                registered = package._register_tts_with_group_grants(registry, checker)
                if not registered:
                    raise TTSCommandError("语音合成技能注册失败，未改动配置。")
            else:
                # 已是内置技能时注册函数会拒绝重复；授权仍需跟随当前配置。
                checker.group_skills = package._merge_tts_group_grants(
                    checker.group_skills
                )
        else:
            removed_builtin = bool(
                route is not None and route.unregister_tts_skill(registry)
            )
            # 同名自定义技能可能先拥有群授权；只有内置技能确实被移除，
            # 或技能已不存在（清理遗留授权）时才能撤销该名字的授权。
            if removed_builtin or registry.skills.get(SKILL_NAME) is None:
                package._revoke_tts_group_grants(checker)
    except Exception as exc:
        _restore_runtime(route, registry, checker, existing, grants)
        if not rollback():
            raise TTSCommandError("操作失败且配置自动还原失败，请检查 .env。") from exc
        if isinstance(exc, TTSCommandError):
            raise
        logger.exception("TTS 技能注册状态变更失败 by=%s", by_uid)
        raise TTSCommandError("技能注册状态变更失败，未改动配置。") from exc

    if enabled:
        return f"已开启语音合成，概率 {probability}%（0=关闭，100=每轮语音）。"
    return "已关闭语音合成，概率 0%（重新开启可用 /tts on）。"


@tts_cmd.handle()
async def handle_tts_cmd(event: MessageEvent):
    if not is_allowed(event):
        await deny(tts_cmd, event, "无权限")
        return
    user_id = str(event.get_user_id())
    if not is_superuser(user_id):
        await tts_cmd.finish("仅管理员可管理语音合成。")

    try:
        probability = parse_tts_cmd(str(event.get_message()))
    except ValueError:
        await tts_cmd.finish(USAGE)
        return
    if probability is None:
        await tts_cmd.finish(describe_status())

    try:
        message = set_probability(probability, by_uid=user_id)
    except TTSCommandError as exc:
        await tts_cmd.finish(str(exc))
        return
    except Exception:
        logger.exception("TTS 命令执行失败 by=%s", user_id)
        await tts_cmd.finish("语音合成操作失败，请稍后重试。")
        return
    await tts_cmd.finish(message)
