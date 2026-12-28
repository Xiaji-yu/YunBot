"""兼容 facade：保持旧的 admin 导入路径并集中加载所有命令 matcher。

域模块按旧 admin.py 中 matcher 的创建顺序导入；NoneBot 在模块导入时注册 matcher。
"""

# Isort order here is intentional: import order is the matcher registration order.
# ruff: noqa: I001
from __future__ import annotations

import asyncio
import base64
import difflib
import logging
import os
import re
import secrets
import time
from dataclasses import replace
from pathlib import Path

from nonebot import on_command, on_message
from nonebot.adapters.onebot.v11 import MessageEvent
from nonebot.exception import FinishedException
from nonebot.rule import Rule

from agentcore import totp, tz
from agentcore.personas.backup import (
    atomic_copy_0600,
    persona_backup_path,
    prune_persona_backups,
)
from agentcore.skills.catalog import CATALOG
from agentcore.skills.installer import SkillInstaller
from agentcore.skills.market import download_skill, parse_skill_cmd
from agentcore.workspace.utils import is_superuser

from . import _get_driver, help_menu
from .acl import deny, is_allowed
from .persona_utils import parse_persona_cmd

from .admin_common import (
    _live_registry as _live_registry,
    _not_self_message as _not_self_message,
    _skill_arg as _skill_arg,
    logger as logger,
)
from .admin_general import (
    reset as reset,
    handle_reset as handle_reset,
    twofa_cmd as twofa_cmd,
    handle_2fa as handle_2fa,
    webunlock_cmd as webunlock_cmd,
    handle_webunlock as handle_webunlock,
    help_cmd as help_cmd,
    _HELP_TEXT as _HELP_TEXT,
    handle_help as handle_help,
    status as status,
    _build_status_lines as _build_status_lines,
    handle_status as handle_status,
)
from .admin_skills import (
    DEFAULT_SKILLS_DIR as DEFAULT_SKILLS_DIR,
    skills_cmd as skills_cmd,
    handle_skills as handle_skills,
    market_cmd as market_cmd,
    handle_market as handle_market,
    catalog_cmd as catalog_cmd,
    handle_catalog as handle_catalog,
    install_cmd as install_cmd,
    handle_install as handle_install,
    uninstall_cmd as uninstall_cmd,
    handle_uninstall as handle_uninstall,
    info_cmd as info_cmd,
    handle_info as handle_info,
    _get_installer as _get_installer,
    list_cmd as list_cmd,
    handle_list as handle_list,
)
from .admin_kb import (
    kb_cmd as kb_cmd,
    _KB_USAGE as _KB_USAGE,
    _get_kb as _get_kb,
    _KB_ACTIONS as _KB_ACTIONS,
    parse_kb_cmd as parse_kb_cmd,
    _suggest_kb_action as _suggest_kb_action,
    _kb_search_miss_message as _kb_search_miss_message,
    _PROJECT_ROOT as _PROJECT_ROOT,
    KB_SAMPLES_DIR as KB_SAMPLES_DIR,
    _SAMPLES_LOCK as _SAMPLES_LOCK,
    _SAMPLES_STATE as _SAMPLES_STATE,
    _SAMPLES_CONFIRM_WORDS as _SAMPLES_CONFIRM_WORDS,
    _samples_confirm_gate as _samples_confirm_gate,
    _plan_samples as _plan_samples,
    _samples_progress as _samples_progress,
    _EMBED_PROGRESS_MIN_TOTAL as _EMBED_PROGRESS_MIN_TOTAL,
    note_embedding_progress as note_embedding_progress,
    _oversized_note as _oversized_note,
    _samples_summary as _samples_summary,
    _run_samples_job as _run_samples_job,
    _start_samples_job as _start_samples_job,
    _start_samples_import as _start_samples_import,
    handle_kb as handle_kb,
    _truncate as _truncate,
    _exc_brief as _exc_brief,
)
from .admin_persona import (
    _persona_pending as _persona_pending,
    persona_cmd as persona_cmd,
    _record as _record,
    _persona_objs as _persona_objs,
    _persona_list_lines as _persona_list_lines,
    handle_persona as handle_persona,
    _CONFIRM_PATTERN as _CONFIRM_PATTERN,
    _confirm_delete_rule as _confirm_delete_rule,
    _confirm_matcher as _confirm_matcher,
    handle_confirm_delete as handle_confirm_delete,
)
from .admin_growth import (
    _GROWTH_CONFIRM_PATTERN as _GROWTH_CONFIRM_PATTERN,
    growth as growth,
    _growth_confirm_rule as _growth_confirm_rule,
    _growth_confirm_matcher as _growth_confirm_matcher,
    handle_growth_confirm as handle_growth_confirm,
    _GROWTH_CMD_PATTERN as _GROWTH_CMD_PATTERN,
    _growth_cmd_rule as _growth_cmd_rule,
    growth_cmd as growth_cmd,
    handle_growth_cmd as handle_growth_cmd,
)
from .admin_model import (
    _MODEL_CMD_PATTERN as _MODEL_CMD_PATTERN,
    _model_cmd_rule as _model_cmd_rule,
    model_cmd as model_cmd,
    handle_model_cmd as handle_model_cmd,
)
from .admin_usage import (
    usage_cmd as usage_cmd,
    _render_usage_table as _render_usage_table,
    _breakdown_rows as _breakdown_rows,
    _mask_route as _mask_route,
    handle_usage as handle_usage,
)
from .admin_push import (
    push_cmd as push_cmd,
    _PUSH_USAGE as _PUSH_USAGE,
    _PUSH_ACTIONS as _PUSH_ACTIONS,
    _get_push as _get_push,
    parse_push_cmd as parse_push_cmd,
    _fmt_push_ts as _fmt_push_ts,
    _push_row_line as _push_row_line,
    handle_push as handle_push,
)
from .admin_nudge import (
    nudge_cmd as nudge_cmd,
    _NUDGE_USAGE as _NUDGE_USAGE,
    _NUDGE_ACTIONS as _NUDGE_ACTIONS,
    _get_nudge as _get_nudge,
    parse_nudge_cmd as parse_nudge_cmd,
    _fmt_nudge_ts as _fmt_nudge_ts,
    _nudge_row_line as _nudge_row_line,
    handle_nudge as handle_nudge,
)

from . import admin_growth as _growth_module


def set_growth(instance) -> None:
    """向成长命令模块注入启动期创建的 GrowthManager。"""
    global growth
    growth = instance
    _growth_module.growth = instance


__all__ = [
    "asyncio",
    "base64",
    "difflib",
    "logging",
    "os",
    "re",
    "secrets",
    "time",
    "replace",
    "Path",
    "on_command",
    "on_message",
    "MessageEvent",
    "FinishedException",
    "Rule",
    "totp",
    "tz",
    "atomic_copy_0600",
    "persona_backup_path",
    "prune_persona_backups",
    "CATALOG",
    "SkillInstaller",
    "download_skill",
    "parse_skill_cmd",
    "is_superuser",
    "_get_driver",
    "help_menu",
    "deny",
    "is_allowed",
    "parse_persona_cmd",
    "_live_registry",
    "_not_self_message",
    "_skill_arg",
    "logger",
    "reset",
    "handle_reset",
    "twofa_cmd",
    "handle_2fa",
    "webunlock_cmd",
    "handle_webunlock",
    "help_cmd",
    "_HELP_TEXT",
    "handle_help",
    "status",
    "_build_status_lines",
    "handle_status",
    "DEFAULT_SKILLS_DIR",
    "skills_cmd",
    "handle_skills",
    "market_cmd",
    "handle_market",
    "catalog_cmd",
    "handle_catalog",
    "install_cmd",
    "handle_install",
    "uninstall_cmd",
    "handle_uninstall",
    "info_cmd",
    "handle_info",
    "_get_installer",
    "list_cmd",
    "handle_list",
    "kb_cmd",
    "_KB_USAGE",
    "_get_kb",
    "_KB_ACTIONS",
    "parse_kb_cmd",
    "_suggest_kb_action",
    "_kb_search_miss_message",
    "_PROJECT_ROOT",
    "KB_SAMPLES_DIR",
    "_SAMPLES_LOCK",
    "_SAMPLES_STATE",
    "_SAMPLES_CONFIRM_WORDS",
    "_samples_confirm_gate",
    "_plan_samples",
    "_samples_progress",
    "_EMBED_PROGRESS_MIN_TOTAL",
    "note_embedding_progress",
    "_oversized_note",
    "_samples_summary",
    "_run_samples_job",
    "_start_samples_job",
    "_start_samples_import",
    "handle_kb",
    "_truncate",
    "_exc_brief",
    "_persona_pending",
    "persona_cmd",
    "_record",
    "_persona_objs",
    "_persona_list_lines",
    "handle_persona",
    "_CONFIRM_PATTERN",
    "_confirm_delete_rule",
    "_confirm_matcher",
    "handle_confirm_delete",
    "_GROWTH_CONFIRM_PATTERN",
    "growth",
    "_growth_confirm_rule",
    "_growth_confirm_matcher",
    "handle_growth_confirm",
    "_GROWTH_CMD_PATTERN",
    "_growth_cmd_rule",
    "growth_cmd",
    "handle_growth_cmd",
    "_MODEL_CMD_PATTERN",
    "_model_cmd_rule",
    "model_cmd",
    "handle_model_cmd",
    "usage_cmd",
    "_render_usage_table",
    "_breakdown_rows",
    "_mask_route",
    "handle_usage",
    "push_cmd",
    "_PUSH_USAGE",
    "_PUSH_ACTIONS",
    "_get_push",
    "parse_push_cmd",
    "_fmt_push_ts",
    "_push_row_line",
    "handle_push",
    "nudge_cmd",
    "_NUDGE_USAGE",
    "_NUDGE_ACTIONS",
    "_get_nudge",
    "parse_nudge_cmd",
    "_fmt_nudge_ts",
    "_nudge_row_line",
    "handle_nudge",
    "set_growth",
]
