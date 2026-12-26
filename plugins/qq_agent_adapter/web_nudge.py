"""Nudge configuration and status assembly."""

from __future__ import annotations

import os
from pathlib import Path

from plugins.qq_agent_adapter.web_common import HTTPException, _boot_config


def _nudge_config_path(default: str | Path) -> Path:
    """Web 只写 CWD/data 内的 nudge 配置，拒绝借环境变量覆盖任意文件。"""
    raw = (os.getenv("AGENT_NUDGE_CONFIG") or "").strip() or str(default)
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    root = (Path.cwd() / "data").resolve()
    resolved = path.resolve()
    if path.is_symlink() or resolved == root or root not in resolved.parents:
        raise HTTPException(status_code=422, detail="nudge_config_outside_data")
    return path


def _nudge_service():
    """启动期注入的主动联系服务；未配置/未启用时为 None。"""
    try:
        from nonebot import get_driver

        return getattr(get_driver(), "_agent_nudge", None)
    except Exception:
        return None


_NUDGE_CONFIG_KEYS = (
    "enabled",
    "targets",
    "quiet_start",
    "quiet_end",
    "late_night_after",
    "late_night_extra_seconds",
    "min_idle_seconds",
    "first_min_seconds",
    "first_max_seconds",
    "second_delay_seconds",
    "goodbye_after_days",
    "max_unanswered",
    "busy_pause_seconds",
    "daily_cap_normal",
    "max_daily_total",
    "max_chars",
    "nickname",
    "tick_seconds",
    "retry_delay_seconds",
    "max_retry_delay_seconds",
    "max_failures",
    "hot_topics",
    "hot_poll_hours",
    "hot_tech_queries",
    "hot_general_queries",
    "hot_domain_terms",
    "hot_major_terms",
    "hot_banned_terms",
    "hot_source_blacklist",
    "hot_break_score",
    "hot_candidate_score",
    "hot_override_score",
    "breaking_override_cap",
    "hot_candidate_ttl_hours",
    "hot_dedupe_days",
    "hot_break_dedupe_hours",
    "hot_max_results",
    "hot_max_polls_per_day",
    "hot_tech_weight",
    "hot_general_weight",
    "memory_events",
    "event_lookahead_days",
    "event_max_pending",
    "event_followup_hours",
    "event_words",
)


def _nudge_config_payload(cfg) -> dict:
    """配置快照（无凭据；targets 是管理员自己的 QQ，与 provider endpoint 同口径）。"""
    return {key: getattr(cfg, key) for key in _NUDGE_CONFIG_KEYS}


async def build_nudge() -> dict:
    """主动联系页数据：配置 + 每目标状态 + 热点候选池 + 待问事件。"""
    from agentcore.scheduler.nudge import load_nudge_config
    from agentcore.scheduler.nudge_config import config_revision

    svc = _nudge_service()
    try:
        seed = _boot_config()
    except Exception:
        seed = None
    cfg = load_nudge_config(config=seed)
    rows = await svc.status() if svc is not None else []
    events = await svc.events_all() if svc is not None else []
    return {
        "available": svc is not None,
        "config": _nudge_config_payload(cfg),
        "revision": config_revision(cfg),
        "targets": rows,
        "hotspot": svc.hotspot_status() if svc is not None else {},
        "events": events,
    }
