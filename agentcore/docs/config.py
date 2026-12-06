"""文档读取的配置与共享常量（所有开关都从 env 动态读）。"""

from __future__ import annotations

import os
from pathlib import Path

from agentcore.boolenv import env_bool

# 一期支持的扩展名（与方案一致：PDF + 纯文本类）
DOC_EXTS = frozenset({".pdf", ".txt", ".md", ".markdown", ".csv", ".json"})
TEXT_EXTS = frozenset({".txt", ".md", ".markdown", ".csv", ".json"})

# 群聊「带意图才读」的词表。只用于决定是否把「最近文件」提示注入当轮
# prompt，不决定模型能否调用 doc_read——技能始终可按需调用。
INTENT_WORDS = (
    "总结",
    "概括",
    "摘要",
    "归纳",
    "看看",
    "看一下",
    "看一下这个",
    "读一下",
    "读读",
    "讲什么",
    "说了什么",
    "内容",
    "分析",
    "这个文件",
    "这份文件",
    "这文件",
    "这份文档",
    "这文档",
    "这篇",
)


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


def enabled() -> bool:
    """总开关，默认开。**

    默认开的原因：线上私聊已出现真实 PDF 总结需求（2026-12-07 00:03，
    「对大模型的理解更新（中国篇）.pdf」），关着会让 bot 继续答「读不了」。
    """
    return env_bool("AGENT_DOC_ENABLED", True)


def max_bytes() -> int:
    return _env_int("AGENT_DOC_MAX_MB", 20, 1) * 1024 * 1024


def max_pages() -> int:
    return _env_int("AGENT_DOC_MAX_PAGES", 200, 1)


def keep_days() -> int:
    return _env_int("AGENT_DOC_KEEP_DAYS", 7, 1)


def group_daily() -> int:
    """群聊每天解析次数上限（按群计，0 = 不限）。"""
    return _env_int("AGENT_DOC_GROUP_DAILY", 10, 0)


def recent_limit() -> int:
    return _env_int("AGENT_DOC_RECENT", 5, 1)


def max_chars() -> int:
    """单次交给模型的正文上限（本地压缩后的字符数）。"""
    return _env_int("AGENT_DOC_MAX_CHARS", 20000, 1000)


def quota_bytes() -> int:
    """文档临时区总大小上限（默认 500MB；0 = 不限）。"""
    return _env_int("AGENT_DOC_QUOTA_MB", 500, 0) * 1024 * 1024


def doc_root() -> Path:
    """文档临时区：默认跟随工作区，放 ``workspace/files/``。

    ``AGENT_DOC_DIR`` 显式设置时优先；否则跟随 ``WORKSPACE_DIR``（容器/自定义
    工作区部署不必再配一遍）。与图片的 ``workspace/media/`` 分开配额，避免
    几份 PDF 把图片预算挤光。
    """
    raw = (os.getenv("AGENT_DOC_DIR") or "").strip()
    if raw:
        return Path(raw)
    from agentcore.workspace.utils import workspace_root

    return workspace_root() / "files"


def quota_path() -> Path:
    return Path(os.getenv("AGENT_DOC_QUOTA", "data/state/doc_quota.json"))


def scope_key(user_id: str, group_id: str | None) -> str:
    """文档作用域：群聊按群（不区分上传人，方案已定），私聊按用户。"""
    return f"g:{group_id}" if group_id else f"p:{user_id}"


def has_intent(text: str) -> bool:
    plain = (text or "").strip()
    if not plain:
        return False
    return any(word in plain for word in INTENT_WORDS)
