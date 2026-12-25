"""平台扩展注册表：插件 import 阶段登记能力，不执行网络请求。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

ExtensionHook = Callable[[Any], Awaitable[None] | None] | None


@dataclass
class PlatformExtension:
    name: str
    order: int = 100
    # 核心构建前调用：只做本地模块装载/服务登记，不得发起网络请求。
    prepare: ExtensionHook = None
    # LLM/记忆/统计就绪后注册本平台专属技能（共享 SkillRegistry）。
    register_skills: ExtensionHook = None
    # 调度器启动前注册本平台 jobs（QQ 的提醒/push/nudge/cron/backup 等）。
    register_jobs: ExtensionHook = None
    # 共享 Web 只读/写面板挂载回调；返回是否成功挂载。
    mount_web: Callable[[], bool] | None = None
    # embedding 批量进度回调（QQ admin 进度面板等）。
    embedding_progress: Callable[[int, int], None] | None = None


_EXTENSIONS: dict[str, PlatformExtension] = {}


def register_extension(extension: PlatformExtension) -> None:
    """按平台名幂等登记（模块重载不会重复注册）。"""
    _EXTENSIONS[extension.name] = extension


def unregister_extension(name: str) -> None:
    _EXTENSIONS.pop(name, None)


def get_extensions() -> list[PlatformExtension]:
    return sorted(_EXTENSIONS.values(), key=lambda e: (e.order, e.name))


def clear_extensions() -> None:
    """仅供测试隔离使用。"""
    _EXTENSIONS.clear()
