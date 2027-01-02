"""NoneBot 管理能力：轮次身份绑定、消息撤回、群文件与空间探测。

安全边界
--------
- 所有工具从当前轮 :class:`RoundContext` 取 bot 与会话，**不接受模型提供
  bot/group_id**；没有上下文或 bot 的 self_id 不匹配一律 denied。
- 自身消息只能撤回本进程成功投递台账内、同 self_id 同会话的 message_id。
- 群成员消息撤回还要求当前群在 ``ALLOWED_GROUPS``，且操作者必须是 superuser；
  ``get_msg`` 回查通过后才允许 delete。
- 撤回、下载超时/断连返回 uncertain，绝不重试。
- 群文件下载 URL 视为不可信，直接复用 ``agentcore.docs.fetch`` 的 SSRF、
  DNS pinning、大小与总时限防护；不在这里另写一套 HTTP 客户端。
- QQ 空间通过当前 bot 的 OneBot 自定义 action 真实读写；图片只接受工作区
  ``media/`` 下的受控本地文件（拒绝路径穿越、符号链接与非图片），
  写操作超时/断连返回 uncertain 且不重试，未知 action 返回 unsupported。
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import secrets
import stat as stat_module
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from agentcore.docs import config as doc_config
from agentcore.docs import fetch
from agentcore.safety import fence_untrusted, ip_literal_is_safe

from . import acl
from .outbound import self_message_ledger

logger = logging.getLogger(__name__)

PRIVILEGES = frozenset({"high_readonly", "medium", "high", "private"})
MAX_GROUP_FILE_LIMIT = 50
_MAX_KNOWN_GROUP_FILES = 2048


@dataclass(frozen=True)
class RoundContext:
    """一个引擎轮次的稳定身份；bot 是触发事件的实例，不是 driver 里的任意账号。"""

    self_id: str
    user_id: str
    group_id: str | None
    bot: Any
    privilege: str = "medium"


_turn_context: ContextVar[RoundContext | None] = ContextVar(
    "qq_agent_round_context", default=None
)
# 每次安装轮次身份时生成的新序号：用于识别「确认码签发轮」与「确认轮」，
# 阻止模型在同一轮内 prepare→confirm 自确认（REVIEW-25cf3de..dae2db8 M5）。
_turn_seq: ContextVar[str] = ContextVar("qq_agent_turn_seq", default="")


def turn_context_var() -> ContextVar[RoundContext | None]:
    return _turn_context


def current_context() -> RoundContext | None:
    return _turn_context.get()


@contextmanager
def turn_context(context: RoundContext) -> Iterator[None]:
    """安装本轮回合身份；退出（含异常）时恢复原值，任务间由 ContextVar 隔离。"""
    if not isinstance(context, RoundContext):
        raise TypeError("context must be RoundContext")
    for name in ("self_id", "user_id"):
        value = str(getattr(context, name) or "")
        if not value.isascii() or not value.isdigit():
            raise ValueError(f"invalid {name}")
    if context.group_id is not None:
        group = str(context.group_id)
        if not group.isascii() or not group.isdigit():
            raise ValueError("invalid group_id")
    if context.privilege not in PRIVILEGES:
        raise ValueError(f"unknown privilege: {context.privilege}")
    bot_self_id = str(getattr(context.bot, "self_id", "") or "")
    if not bot_self_id or bot_self_id != str(context.self_id):
        raise ValueError("bot self_id does not match round context")
    token = _turn_context.set(context)
    seq_token = _turn_seq.set(secrets.token_hex(8))
    try:
        yield
    finally:
        _turn_seq.reset(seq_token)
        _turn_context.reset(token)


def _ok(**fields) -> dict:
    return {"status": "ok", **fields}


def _denied(reason: str, **fields) -> dict:
    return {"status": "denied", "reason": reason, **fields}


def _not_found(reason: str, **fields) -> dict:
    return {"status": "not_found", "reason": reason, **fields}


def _uncertain(reason: str, **fields) -> dict:
    return {"status": "uncertain", "reason": reason, **fields}


def _unsupported(reason: str, **fields) -> dict:
    return {"status": "unsupported", "reason": reason, **fields}


def _is_uncertain(err: BaseException) -> bool:
    from agentcore.outbound_errors import is_uncertain_send_error

    return is_uncertain_send_error(err)


def _message_id(value) -> str:
    text = str(value or "").strip()
    return text if re.fullmatch(r"-?[0-9]+", text) else ""


def _field(value, name: str):
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)


def _sender_id(message) -> str:
    sender = _field(message, "sender")
    return str(_field(sender, "user_id") or "")


def _group_bound_context() -> tuple[RoundContext | None, dict | None]:
    context = current_context()
    if context is None:
        return None, _denied("no_current_turn")
    if context.group_id is None:
        return None, _denied("private_unsupported")
    if not acl.group_allowed(context.group_id):
        return None, _denied("group_not_allowed")
    return context, None


async def _delete_one(bot, message_id: str) -> dict:
    try:
        await bot.call_api("delete_msg", message_id=int(message_id))
    except Exception as e:  # noqa: BLE001 - 管理面统一折成结构化回执
        if _is_uncertain(e):
            return _uncertain("delete_unconfirmed", retryable=False)
        text = str(e).lower()
        if "not found" in text or "不存在" in text:
            return _not_found("message_expired_or_missing")
        # 无法证明没删成时按 uncertain，禁止调用方重试。
        return _uncertain("delete_failed", retryable=False)
    return _ok()


async def recall_own_message(message_id: str) -> dict:
    """只撤回当前 self_id + 当前会话台账内的自身消息。"""
    mid = _message_id(message_id)
    if not mid:
        return _denied("invalid_message_id")
    context = current_context()
    if context is None:
        return _denied("no_current_turn")
    target = (
        f"group:{context.group_id}"
        if context.group_id
        else f"private:{context.user_id}"
    )
    entry = self_message_ledger().lookup(context.self_id, target, mid)
    if entry is None:
        return _not_found("unknown_or_expired_self_message")
    return await _delete_one(context.bot, mid)


async def recall_group_member_message(message_id: str) -> dict:
    """仅 superuser 撤回当前白名单群里的普通群成员消息。"""
    mid = _message_id(message_id)
    if not mid:
        return _denied("invalid_message_id")
    context, error = _group_bound_context()
    if error is not None:
        return error
    assert context is not None
    if not acl.is_superuser_id(context.user_id):
        return _denied("not_superuser")

    try:
        message = await context.bot.call_api("get_msg", message_id=int(mid))
    except Exception as e:  # noqa: BLE001
        if _is_uncertain(e):
            return _uncertain("get_msg_unconfirmed", retryable=False)
        text = str(e).lower()
        if "not found" in text or "不存在" in text:
            return _not_found("message_expired_or_missing")
        return _uncertain("get_msg_failed", retryable=False)

    if str(_field(message, "message_type") or "") != "group":
        return _denied("not_group_message")
    if str(_field(message, "group_id") or "") != str(context.group_id):
        return _denied("cross_group")
    sender = _sender_id(message)
    if not sender or sender == str(context.self_id):
        return _denied("not_group_member")
    return await _delete_one(context.bot, mid)


# ---------------------------------------------------------------------------
# 群成员管理：禁言/解禁、踢人/封禁/解封
# ---------------------------------------------------------------------------
# 有副作用的动作一律两段式：prepare 只校验并签发一次性确认码，confirm 才调用
# 协议端。确认码绑定 (bot, 群, 操作者, 动作, 目标)，换会话/超时/重放均拒绝。
GROUP_ACTION_TTL_SECONDS = 180
MAX_MUTE_SECONDS = 30 * 24 * 3600
_GROUP_ACTION_TIMEOUT_SECONDS = 8.0
_MAX_PENDING_GROUP_ACTIONS = 32

_pending_group_actions: dict[str, dict] = {}
# 同一 (bot, 群, 操作者, 动作, 目标) 上一次结果不确定时，TTL 内拒绝重新签发
# 确认码，避免模型换码重放同一副作用（REVIEW-25cf3de..dae2db8 M4）。
_uncertain_group_actions: dict[tuple[str, str, str, str, str], float] = {}
_MAX_UNCERTAIN_GROUP_ACTIONS = 64


def _uncertain_key(
    context: RoundContext, action: str, target: str
) -> tuple[str, str, str, str, str]:
    return (
        str(context.self_id),
        str(context.group_id),
        str(context.user_id),
        action,
        target,
    )


def _remember_uncertain_group_action(key: tuple[str, str, str, str, str]) -> None:
    now = time.monotonic()
    for stale in [k for k, expires in _uncertain_group_actions.items() if expires <= now]:
        _uncertain_group_actions.pop(stale, None)
    _uncertain_group_actions[key] = now + GROUP_ACTION_TTL_SECONDS
    while len(_uncertain_group_actions) > _MAX_UNCERTAIN_GROUP_ACTIONS:
        _uncertain_group_actions.pop(next(iter(_uncertain_group_actions)))


def _user_id(value) -> str:
    """规范化目标 QQ：只接受 ASCII 数字，去掉前导零后再比较与执行。

    前导零会让字符串保护比较与 `int()` 指向不同对象（"000900" != "900"
    但 `int` 相同），必须先规范化再校验受保护目标
    （REVIEW-25cf3de..dae2db8 M3）。
    """
    text = str(value or "").strip()
    if not (text.isascii() and text.isdigit()) or len(text) > 20:
        return ""
    canonical = str(int(text))
    return canonical if canonical != "0" else ""


def _audit_group_action(action: str, status: str, **fields) -> None:
    """结构化留痕：只有标识符与状态，不包含昵称、群名或消息正文。"""
    # 进程内 diagnostics 环形缓冲会丢事件且重启即失，同时写一条持久日志行
    # （仅标识符与状态），满足危险操作可追溯（REVIEW-25cf3de..dae2db8 L4）。
    detail = " ".join(f"{key}={value}" for key, value in sorted(fields.items()))
    logger.warning("group admin action=%s status=%s %s", action, status, detail)
    try:
        from agentcore import diagnostics

        diagnostics.record(f"qq_group_{action}", status=status, **fields)
    except Exception:
        logger.warning("group admin audit failed: %s", action, exc_info=True)


def _group_action_context(
    action: str, user_id, duration: int = 0
) -> tuple[RoundContext | None, dict | None]:
    context, error = _group_bound_context()
    if error is not None:
        return None, error
    assert context is not None
    if not acl.is_superuser_id(context.user_id):
        return None, _denied("not_superuser")
    target = _user_id(user_id)
    if not target:
        return None, _denied("invalid_user_id")
    protected = {_user_id(context.self_id), _user_id(context.user_id)}
    if target in protected or acl.is_superuser_id(target):
        return None, _denied("protected_target")
    if action == "mute":
        if (
            isinstance(duration, bool)
            or not isinstance(duration, int)
            or not 1 <= duration <= MAX_MUTE_SECONDS
        ):
            return None, _denied("invalid_duration")
    elif duration:
        return None, _denied("duration_not_supported")
    return context, None


async def _call_group_action(
    context: RoundContext, action: str, target: str, duration: int
) -> dict:
    api = {
        "mute": "set_group_mute",
        "unmute": "set_group_unmute",
        "kick": "set_group_kick",
        "ban": "set_group_ban",
        "unban": "set_group_unban",
    }[action]
    # 群号必须显式传给协议端：只带 user_id 时协议端无从判断作用到哪个群
    # （REVIEW-25cf3de..dae2db8 M1）。动作名沿用协议端自定义 action，
    # 不支持时由下方 action_unsupported 分支如实回报。
    params: dict[str, Any] = {
        "group_id": int(context.group_id),
        "user_id": int(target),
    }
    if action == "mute":
        params["duration"] = duration
    try:
        response = await asyncio.wait_for(
            context.bot.call_api(api, **params), timeout=_GROUP_ACTION_TIMEOUT_SECONDS
        )
    except TimeoutError:
        return _uncertain("group_action_timeout", action=api, retryable=False)
    except Exception as e:  # noqa: BLE001
        if _is_uncertain(e):
            return _uncertain("group_action_unconfirmed", action=api, retryable=False)
        text = str(e).lower()
        if "not found" in text or "不存在" in text or "不在" in text:
            return _not_found("member_not_found", action=api)
        if "permission" in text or "权限" in text or "admin" in text:
            return _denied("bot_not_group_admin", action=api)
        if "unsupported" in text or "unknown action" in text:
            return _unsupported("action_unsupported", action=api)
        return _uncertain("group_action_failed", action=api, retryable=False)
    if response is None:
        # 无返回体的写动作（OneBot v11 常见形态）以「无异常即成功」判定，
        # 与 _delete_one 口径一致；把 None 当 uncertain 会把已成功的操作
        # 误报成不确定并诱发重放（REVIEW-25cf3de..dae2db8 M2）。
        return _ok()
    if not isinstance(response, dict):
        return _uncertain("invalid_group_action_response", action=api, retryable=False)
    status = str(response.get("status") or "").lower()
    retcode = response.get("retcode")
    if status in {"failed", "error"} or (
        isinstance(retcode, int) and not isinstance(retcode, bool) and retcode != 0
    ):
        # 协议端也可能在正常响应里携带失败状态，不能把非零 retcode 当成功。
        text = f"{status} {retcode}".lower()
        if retcode == 1404 or any(marker in text for marker in _UNSUPPORTED_MARKERS):
            return _unsupported("action_unsupported", action=api)
        if retcode == 1202 or "not found" in text or "不存在" in text or "不在" in text:
            return _not_found("member_not_found", action=api)
        if retcode == 555 or "permission" in text or "权限" in text or "admin" in text:
            return _denied("bot_not_group_admin", action=api)
        return _uncertain("group_action_failed", action=api, retryable=False)
    return _ok()


def _prepare_group_action(action: str, user_id, duration: int = 0) -> dict:
    context, error = _group_action_context(action, user_id, duration)
    if error is not None:
        return error
    assert context is not None
    target = _user_id(user_id)
    key = _uncertain_key(context, action, target)
    blocked_until = _uncertain_group_actions.get(key)
    if blocked_until is not None:
        if time.monotonic() < blocked_until:
            return _denied("previous_result_uncertain", action=action, target=target)
        _uncertain_group_actions.pop(key, None)
    code = secrets.token_urlsafe(24)
    entry = {
        "code": code,
        "action": action,
        "target": target,
        "duration": duration,
        "self_id": context.self_id,
        "group_id": context.group_id,
        "user_id": context.user_id,
        "turn_seq": _turn_seq.get(),
        "expires": time.monotonic() + GROUP_ACTION_TTL_SECONDS,
    }
    while len(_pending_group_actions) >= _MAX_PENDING_GROUP_ACTIONS:
        del _pending_group_actions[next(iter(_pending_group_actions))]
    _pending_group_actions[code] = entry
    preview = f"在群 {context.group_id} 对 QQ {entry['target']} "
    if action == "mute":
        preview += f"禁言 {duration} 秒"
    else:
        preview += {"unmute": "解禁", "kick": "踢出", "ban": "封禁", "unban": "解封"}[
            action
        ]
    return _ok(
        confirmation_code=code,
        preview=preview,
        expires_in=GROUP_ACTION_TTL_SECONDS,
        next_step=(
            "把预览发给操作者确认；确认码只在本轮可见，必须由操作者在之后的"
            "群消息里原文回传后才能调用 qq_group_confirm，不要在同一轮自确认，"
            "也不要在回复里展示确认码。"
        ),
    )


async def confirm_group_action(confirmation_code: str, user_message: str = "") -> dict:
    """执行同一 bot/群/操作者签发、尚未使用的确认码；不确定结果也不重放。

    ``user_message`` 是引擎注入的**本轮用户原文**（模型不可控）：确认码必须
    由操作者在签发之后的群消息里回传，模型不能在同一轮自确认
    （REVIEW-25cf3de..dae2db8 M5）。
    """
    code = str(confirmation_code or "").strip()
    entry = _pending_group_actions.get(code)
    # 无论后续校验成败都消费确认码，避免同一个码在异常后还能再次尝试。
    _pending_group_actions.pop(code, None)
    if not code or entry is None:
        return _denied("invalid_confirmation_code")
    if time.monotonic() >= entry["expires"]:
        return _denied("confirmation_expired")
    if entry.get("turn_seq") and entry["turn_seq"] == _turn_seq.get():
        _audit_group_action(
            entry["action"],
            "denied",
            reason="same_turn_confirmation",
            group_id=entry["group_id"],
            operator=entry["user_id"],
            target=entry["target"],
        )
        return _denied("same_turn_confirmation")
    if code not in str(user_message or ""):
        _audit_group_action(
            entry["action"],
            "denied",
            reason="code_not_in_user_message",
            group_id=entry["group_id"],
            operator=entry["user_id"],
            target=entry["target"],
        )
        return _denied("confirmation_code_not_in_user_message")
    context, error = _group_action_context(
        entry["action"], entry["target"], entry["duration"]
    )
    if error is not None:
        return error
    assert context is not None
    if (
        context.self_id != entry["self_id"]
        or context.group_id != entry["group_id"]
        or context.user_id != entry["user_id"]
    ):
        return _denied("confirmation_context_mismatch")
    _audit_group_action(
        entry["action"],
        "submitted",
        group_id=context.group_id,
        operator=context.user_id,
        target=entry["target"],
    )
    result = await _call_group_action(
        context, entry["action"], entry["target"], entry["duration"]
    )
    _audit_group_action(
        entry["action"],
        result["status"],
        group_id=context.group_id,
        operator=context.user_id,
        target=entry["target"],
    )
    if result["status"] == "uncertain":
        _remember_uncertain_group_action(
            _uncertain_key(context, entry["action"], entry["target"])
        )
    if result["status"] == "ok":
        result.update(group_id=context.group_id, target=entry["target"])
    return result


async def mute_group_member(user_id, duration_seconds: int) -> dict:
    return _prepare_group_action("mute", user_id, duration_seconds)


async def unmute_group_member(user_id) -> dict:
    return _prepare_group_action("unmute", user_id)


async def kick_group_member(user_id) -> dict:
    return _prepare_group_action("kick", user_id)


async def ban_group_member(user_id) -> dict:
    return _prepare_group_action("ban", user_id)


async def unban_group_member(user_id) -> dict:
    return _prepare_group_action("unban", user_id)


# (self_id, file_id) -> {group_id, name, size}。仅用于「已在本群列举过」的文件做
# 跨群硬拒绝与安全文件名；不同 bot 可能返回相同 file_id，归属不得跨实例串用。
# 新进程没有本地记录时仍由当前群 get_group_file_url 限定作用域。
_known_group_files: dict[tuple[str, str], dict] = {}


def _safe_file_id(value) -> str:
    text = str(value or "").strip()
    if not text or len(text) > 128 or not text.isascii():
        return ""
    # file_id 会原样返回给模型并参与文件名兜底，只接受无歧义的 ASCII 标识符。
    if not all(c.isalnum() or c in "_-." for c in text):
        return ""
    return text


def _safe_filename(name: str, file_id: str) -> str | None:
    text = str(name or "").strip()
    if not text:
        return f"{file_id}.bin"
    if text in {".", ".."} or "/" in text or "\\" in text:
        return None
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        return None
    return text[:160]


def _remember_file(self_id: str, file_id: str, group_id: str, entry: dict) -> None:
    _known_group_files[(str(self_id), file_id)] = {"group_id": group_id, **entry}
    while len(_known_group_files) > _MAX_KNOWN_GROUP_FILES:
        del _known_group_files[next(iter(_known_group_files))]


def _fenced_file(entry: dict) -> str:
    # 文件名/上传者都是协议端提供的不可信文本，给模型的只有围栏后的摘要。
    return fence_untrusted(
        "群文件元数据",
        f"文件名：{entry.get('name') or '(未提供)'}；大小：{entry.get('size', '未知')}；"
        f"上传者：{entry.get('uploader') or '未知'}",
        "群文件与群成员",
    )


def _public_file(entry: dict) -> dict:
    return {
        "file_id": entry.get("file_id", ""),
        "size": entry.get("size"),
        "metadata": _fenced_file(entry),
    }


def _url_from_response(response) -> str:
    value = _field(response, "url")
    if not value:
        value = _field(_field(response, "data"), "url")
    return str(value or "").strip()


async def _fetch_group_file_entries(
    context: RoundContext, limit: int
) -> tuple[list[dict], dict | None]:
    """调用当前群列表 API，并把返回文件登记到本地群归属表。

    SnowLuma 1.14.15 没有标准 ``get_group_file_list``，仅在明确 unknown/
    unsupported 时回退根目录动作；超时/断连等不确定结果不自动重试。
    """
    params = {"group_id": int(context.group_id), "limit": limit}
    result = await _call_onebot(context.bot, "get_group_file_list", params)
    if result.get("status") == "unsupported":
        result = await _call_onebot(
            context.bot, "get_group_root_files", {"group_id": int(context.group_id)}
        )
    if result.get("status") != "ok":
        return [], result
    response = result["data"]
    raw_files = _field(response, "files")
    if not isinstance(raw_files, list):
        return [], _uncertain("invalid_list_response", retryable=False)
    entries: list[dict] = []
    for raw in raw_files[:limit]:
        if not isinstance(raw, dict):
            continue
        file_id = _safe_file_id(raw.get("file_id"))
        if not file_id:
            continue
        entry = {
            "file_id": file_id,
            "name": str(raw.get("file_name") or raw.get("name") or ""),
            "size": raw.get("file_size")
            if raw.get("file_size") is not None
            else raw.get("size"),
            "uploader": str(raw.get("uploader") or ""),
        }
        _remember_file(context.self_id, file_id, str(context.group_id), entry)
        entries.append(entry)
    return entries, None


async def list_group_files(limit: int = 20) -> dict:
    """列举当前白名单群的文件（只读，可进并行只读名单）。"""
    context, error = _group_bound_context()
    if error is not None:
        return error
    assert context is not None
    try:
        count = max(1, min(MAX_GROUP_FILE_LIMIT, int(limit)))
    except (TypeError, ValueError):
        return _denied("invalid_limit")
    entries, error = await _fetch_group_file_entries(context, count)
    if error is not None:
        return error
    return _ok(files=[_public_file(entry) for entry in entries], count=len(entries))


async def get_group_file(file_id: str, *, include_url: bool = False) -> dict:
    """获取当前群文件信息/下载地址；不接受跨群 file_id。"""
    context, error = _group_bound_context()
    if error is not None:
        return error
    assert context is not None
    fid = _safe_file_id(file_id)
    if not fid:
        return _denied("invalid_file_id")
    known = _known_group_files.get((context.self_id, fid))
    if known is not None and known["group_id"] != str(context.group_id):
        return _denied("cross_group")
    if known is None:
        # 本地未知 file_id 先用当前群列表确认，避免把跨群/不存在 ID 直接交给
        # 协议端 URL API。列表有硬上限，不翻页、不无限拉取。
        entries, error = await _fetch_group_file_entries(context, MAX_GROUP_FILE_LIMIT)
        if error is not None:
            return error
        known = next((entry for entry in entries if entry["file_id"] == fid), None)
        if known is None:
            return _not_found("file_not_in_current_group")
    try:
        response = await context.bot.call_api(
            "get_group_file_url", group_id=int(context.group_id), file_id=fid
        )
    except Exception as e:  # noqa: BLE001
        if _is_uncertain(e):
            return _uncertain("get_url_unconfirmed", retryable=False)
        return _not_found("file_not_in_current_group")
    url = _url_from_response(response)
    if not url:
        return _not_found("download_url_missing")
    entry = dict(known or {})
    entry.setdefault("file_id", fid)
    entry.setdefault("name", "")
    _remember_file(context.self_id, fid, str(context.group_id), entry)
    result = _ok(**_public_file(entry))
    if include_url:
        result["url"] = url
    return result


def _literal_url_is_safe(url: str) -> bool:
    try:
        parsed = httpx.URL(url)
    except Exception:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.host:
        return False
    try:
        literal = ipaddress.ip_address(parsed.host)
    except ValueError:
        # 域名/IPv6 的 DNS 校验与 pinning 由 download_document 统一完成。
        return True
    return ip_literal_is_safe(str(literal)) is True


async def download_group_file(
    file_id: str,
    *,
    dest_dir: Path | None = None,
) -> dict:
    """下载当前群文件到受控目录；URL 一律按不可信内容处理。

    ``dest_dir`` 仅供适配层/测试注入，skill 参数schema 不得暴露它。默认落在
    ``AGENT_DOC_DIR/group-files/<group_id>/``，避免不同群同名文件互相覆盖；
    下载仍由 doc fetch 做 DNS pinning 与大小/超时限制。失败不重试。
    """
    context, error = _group_bound_context()
    if error is not None:
        return error
    assert context is not None
    fid = _safe_file_id(file_id)
    if not fid:
        return _denied("invalid_file_id")
    known = _known_group_files.get((context.self_id, fid))
    if known is not None and known["group_id"] != str(context.group_id):
        return _denied("cross_group")

    info = await get_group_file(fid, include_url=True)
    if info.get("status") != "ok":
        return info
    # 未知 file_id 时 get_group_file 会从当前群列表补齐本地元数据。
    known = _known_group_files.get((context.self_id, fid)) or known
    url = str(info.get("url") or "")
    if not _literal_url_is_safe(url):
        return _denied("unsafe_url")
    filename = _safe_filename(str(known.get("name") or "") if known else "", fid)
    if filename is None:
        return _denied("unsafe_filename")
    root = (
        Path(dest_dir)
        if dest_dir is not None
        else doc_config.doc_root() / "group-files"
    ) / str(context.group_id)
    try:
        path, size = await fetch.download_document(
            url, root, filename, max_bytes=doc_config.max_bytes()
        )
    except fetch.DocTooLarge:
        return _denied("too_large")
    except fetch.DocFetchError as e:
        text = str(e)
        if "内网" in text or "保留" in text or "只允许" in text or "无法解析" in text:
            return _denied("unsafe_url")
        if "超时" in text:
            return _uncertain("download_unconfirmed", retryable=False)
        return _uncertain("download_failed", retryable=False)
    except Exception as e:  # noqa: BLE001
        logger.warning("group file download failed: %s", type(e).__name__)
        return _uncertain("download_failed", retryable=False)
    return _ok(path=str(path), filename=filename, size=size)


_QZONE_UGC_RIGHTS = frozenset({1, 4, 16, 64, 128})
_UNSUPPORTED_MARKERS = (
    "unknown action",
    "unknown api",
    "unsupported action",
    "unsupported api",
    "not supported",
    "not implemented",
    "action not found",
    "不支持",
    "未知动作",
    "未实现",
)


def _onebot_error_result(action: str, err: BaseException) -> dict:
    """把协议端异常折成结构化回执；日志只记 action 与异常类型，不记参数/正文。"""
    text = str(err).lower()
    if (
        getattr(err, "code", None) == 1404
        or any(marker in text for marker in _UNSUPPORTED_MARKERS)
        or isinstance(err, NotImplementedError)
    ):
        return _unsupported("onebot_action_unsupported", action=action)
    if "not found" in text or "不存在" in text:
        return _not_found("onebot_target_missing", action=action)
    if _is_uncertain(err):
        logger.warning("onebot action uncertain: %s (%s)", action, type(err).__name__)
        return _uncertain("onebot_unconfirmed", action=action, retryable=False)
    logger.warning("onebot action failed: %s (%s)", action, type(err).__name__)
    return _uncertain("onebot_call_failed", action=action, retryable=False)


async def _call_onebot(bot, action: str, params: dict) -> dict:
    """统一调用当前 bot 的 OneBot action，只调用一次，绝不重试。

    未知 action/不支持返回 unsupported；超时、断连等无法确认结果的情况返回
    uncertain（写操作也不重试）。``bot.call_api`` 返回的是协议端 data 负载，
    成功时归一为 ``{"status": "ok", "data": response}``。
    """
    try:
        response = await bot.call_api(action, **params)
    except Exception as err:  # noqa: BLE001 - 管理面统一折成结构化回执
        return _onebot_error_result(action, err)
    if not isinstance(response, dict):
        return _uncertain("invalid_onebot_response", action=action, retryable=False)
    # 正常返回的是 data 负载（如 {"tid": ..., "time": ...}），不能要求它
    # 带 HTTP 层 status=ok。仅当 data 自身明确声明失败/非零 retcode 时才降级。
    status = str(response.get("status") or "").lower()
    retcode = response.get("retcode")
    if status in {"failed", "error"} or (
        isinstance(retcode, int) and not isinstance(retcode, bool) and retcode != 0
    ):
        text = f"{status} {retcode}".lower()
        if any(marker in text for marker in _UNSUPPORTED_MARKERS):
            return _unsupported("onebot_action_unsupported", action=action)
        if "not found" in text or "不存在" in text:
            return _not_found("onebot_target_missing", action=action)
        return _uncertain("onebot_call_failed", action=action, retryable=False)
    return _ok(data=response)


def _superuser_bot() -> tuple[RoundContext | None, dict | None]:
    context = current_context()
    if context is None:
        return None, _denied("no_current_turn")
    if not acl.is_superuser_id(context.user_id):
        return None, _denied("not_superuser")
    if context.group_id is not None and not acl.group_allowed(context.group_id):
        return None, _denied("group_not_allowed")
    return context, None


def _qzone_int(value, minimum: int, maximum: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if minimum <= value <= maximum else None


async def probe_qzone() -> dict:
    """用最小只读列表真实探测当前 bot 的 QQ 空间能力。"""
    context, error = _superuser_bot()
    if error is not None:
        return error
    assert context is not None
    # SnowLuma 1.14.15-node 不支持 get_qzone_profile；用最小只读列表探测。
    result = await _call_onebot(context.bot, "get_qzone_msg_list", {"pos": 0, "num": 1})
    if result.get("status") == "ok":
        return _ok(supported=True)
    return {**result, "supported": False}


async def list_qzone_messages(pos: int = 0, num: int = 20) -> dict:
    """列举当前 bot 的 QQ 空间消息（只读）。"""
    context, error = _superuser_bot()
    if error is not None:
        return error
    assert context is not None
    start = _qzone_int(pos, 0, 2**31 - 1)
    count = _qzone_int(num, 1, 100)
    if start is None or count is None:
        return _denied("invalid_qzone_list_params")
    result = await _call_onebot(
        context.bot, "get_qzone_msg_list", {"pos": start, "num": count}
    )
    if result.get("status") == "ok":
        return _ok(data=result["data"])
    return result


def _qzone_image_payloads(images) -> list[str] | None:
    """把工作区 media/ 相对路径读成 base64:// payload；任一非法则整体拒绝。

    只开放 media/ 直属普通文件，拒绝绝对路径、URL、路径穿越、嵌套目录、
    符号链接（含指向 media/ 内的链接）、非图片与超限文件。校验和读取在发布前
    完成，避免部分图片已上传却因后续非法项而失败。YunBot 与 SnowLuma 是不同
    容器，主机 file:// 路径对协议端不可见，因此传 base64:// 而非本地路径。
    """
    import base64
    import os

    from agentcore.workspace.utils import workspace_root

    from .media import MAX_BYTES, sniff_image_type

    if images is None:
        return []
    if not isinstance(images, list) or len(images) > 3:
        return None
    media_dir = workspace_root() / "media"
    payloads: list[str] = []
    for value in images:
        if not isinstance(value, str) or not value or "\x00" in value:
            return None
        parts = value.split("/")
        if len(parts) != 2 or parts[0] != "media" or parts[1] in {"", ".", ".."}:
            return None
        if (
            "\\" in value
            or Path(parts[1]).name != parts[1]
            or Path(parts[1]).suffix.lower()
            not in {".jpg", ".jpeg", ".png", ".gif", ".webp"}
        ):
            return None
        path = media_dir / parts[1]
        try:
            resolved = path.resolve()
            if resolved.parent != media_dir.resolve():
                return None
            # O_NOFOLLOW 关闭“检查后、打开前”被替换成符号链接的窗口。
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as handle:
                info = os.fstat(handle.fileno())
                if not stat_module.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                    return None
                data = handle.read(MAX_BYTES + 1)
        except OSError:
            return None
        if len(data) > MAX_BYTES or not sniff_image_type(data[:12]):
            return None
        payloads.append("base64://" + base64.b64encode(data).decode("ascii"))
    return payloads


async def send_qzone_message(
    content: str, ugc_right: int = 64, images: list[str] | None = None
) -> dict:
    """发布 QQ 空间消息（可选受控图片）；默认仅自己可见，失败不重试。"""
    context, error = _superuser_bot()
    if error is not None:
        return error
    assert context is not None
    if not isinstance(content, str) or not content.strip():
        return _denied("invalid_content")
    if (
        isinstance(ugc_right, bool)
        or not isinstance(ugc_right, int)
        or ugc_right not in _QZONE_UGC_RIGHTS
    ):
        return _denied("invalid_ugc_right")
    image_payloads = _qzone_image_payloads(images)
    if image_payloads is None:
        return _denied("invalid_qzone_images")
    params = {"content": content, "ugc_right": int(ugc_right)}
    if image_payloads:
        params["images"] = image_payloads
    result = await _call_onebot(context.bot, "send_qzone_msg", params)
    if result.get("status") != "ok":
        return result
    data = result.get("data")
    data = data if isinstance(data, dict) else result
    tid, time = data.get("tid"), data.get("time")
    if tid is None or time is None:
        return _uncertain(
            "send_response_missing_fields", action="send_qzone_msg", retryable=False
        )
    return _ok(tid=tid, time=time)


async def delete_qzone_message(tid: str) -> dict:
    """删除指定 QQ 空间消息，用于测试清理/管理；失败不重试。"""
    context, error = _superuser_bot()
    if error is not None:
        return error
    assert context is not None
    if not isinstance(tid, str) or not tid.strip():
        return _denied("invalid_tid")
    result = await _call_onebot(context.bot, "delete_qzone_msg", {"tid": tid})
    if result.get("status") == "ok":
        return _ok()
    return result


# ---------------------------------------------------------------------------
# Skill 注册
# ---------------------------------------------------------------------------
def _json_result(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False)


def _id_schema(description: str) -> dict:
    return {
        "type": "object",
        "properties": {
            "message_id": {"type": "string", "description": description},
        },
        "required": ["message_id"],
        "additionalProperties": False,
    }


def _target_user_schema(description: str) -> dict:
    return {
        "type": "object",
        "properties": {
            "target_user_id": {"type": "string", "description": description}
        },
        "required": ["target_user_id"],
        "additionalProperties": False,
    }


def _file_id_schema(description: str) -> dict:
    return {
        "type": "object",
        "properties": {
            "file_id": {"type": "string", "description": description},
        },
        "required": ["file_id"],
        "additionalProperties": False,
    }


def register_management_skills(registry) -> list[str]:
    """注册 NoneBot 管理工具，返回注册名。

    所有 handler 只接受 schema 声明的参数；bot/self_id/group_id 一律从当前轮
    ``RoundContext`` 取。所有工具均为 superuser 技能；写/副作用工具显式要求
    ``min_level="medium"``，群文件列举/获取与无副作用的 QQ 空间探测显式要求
    ``min_level="low"`` 并声明只读；QQ 空间发送/删除声明 ``min_level="medium"``。
    真正授权仍由 handler 内的 superuser 校验承担。
    """

    async def recall_own(message_id: str) -> str:
        return _json_result(await recall_own_message(message_id))

    async def recall_group_member(message_id: str) -> str:
        return _json_result(await recall_group_member_message(message_id))

    async def mute_member(target_user_id: str, duration_seconds: int) -> str:
        return _json_result(await mute_group_member(target_user_id, duration_seconds))

    async def unmute_member(target_user_id: str) -> str:
        return _json_result(await unmute_group_member(target_user_id))

    async def kick_member(target_user_id: str) -> str:
        return _json_result(await kick_group_member(target_user_id))

    async def ban_member(target_user_id: str) -> str:
        return _json_result(await ban_group_member(target_user_id))

    async def unban_member(target_user_id: str) -> str:
        return _json_result(await unban_group_member(target_user_id))

    async def confirm_action(confirmation_code: str, user_message: str = "") -> str:
        return _json_result(await confirm_group_action(confirmation_code, user_message))

    async def list_files(limit: int = 20) -> str:
        return _json_result(await list_group_files(limit))

    async def get_file(file_id: str) -> str:
        return _json_result(await get_group_file(file_id))

    async def download_file(file_id: str) -> str:
        return _json_result(await download_group_file(file_id))

    async def zone_probe() -> str:
        return _json_result(await probe_qzone())

    async def zone_list(pos: int = 0, num: int = 20) -> str:
        return _json_result(await list_qzone_messages(pos, num))

    async def zone_send(
        content: str, ugc_right: int = 64, images: list[str] | None = None
    ) -> str:
        return _json_result(await send_qzone_message(content, ugc_right, images))

    async def zone_delete(tid: str) -> str:
        return _json_result(await delete_qzone_message(tid))

    specs = [
        (
            "qq_recall_own",
            "撤回当前会话里 bot 自己刚发出的消息；只接受本轮回合台账内已登记的 "
            "message_id。未登记的消息（含兜底/降级直发）不支持撤回。",
            _id_schema("要撤回的 bot 自身消息 ID。"),
            False,
            "medium",
            recall_own,
        ),
        (
            "qq_recall_group_member",
            "撤回当前白名单群里的普通群成员消息；仅 superuser 可用。",
            _id_schema("要撤回的群成员消息 ID。"),
            False,
            "medium",
            recall_group_member,
        ),
        (
            "qq_group_mute",
            "禁言当前白名单群的目标成员；返回一次性确认码，必须再由 "
            "qq_group_confirm 确认后才执行。duration_seconds 为 1–2592000 秒。",
            {
                "type": "object",
                "properties": {
                    "target_user_id": {
                        "type": "string",
                        "description": "目标群成员 QQ 号（纯数字）。",
                    },
                    "duration_seconds": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_MUTE_SECONDS,
                        "description": "禁言时长（秒），最长 30 天。",
                    },
                },
                "required": ["target_user_id", "duration_seconds"],
                "additionalProperties": False,
            },
            False,
            "medium",
            mute_member,
        ),
        (
            "qq_group_unmute",
            "解除当前白名单群目标成员的禁言；需 qq_group_confirm 二次确认。",
            _target_user_schema("要解禁的群成员 QQ 号。"),
            False,
            "medium",
            unmute_member,
        ),
        (
            "qq_group_kick",
            "踢出当前白名单群的目标成员；需 qq_group_confirm 二次确认。",
            _target_user_schema("要踢出的群成员 QQ 号。"),
            False,
            "medium",
            kick_member,
        ),
        (
            "qq_group_ban",
            "封禁当前白名单群的目标成员；需 qq_group_confirm 二次确认。",
            _target_user_schema("要封禁的群成员 QQ 号。"),
            False,
            "medium",
            ban_member,
        ),
        (
            "qq_group_unban",
            "解除当前白名单群目标成员的封禁；需 qq_group_confirm 二次确认。",
            _target_user_schema("要解封的群成员 QQ 号。"),
            False,
            "medium",
            unban_member,
        ),
        (
            "qq_group_confirm",
            "执行群管理一次性确认码（禁言/解禁/踢出/封禁/解封）；确认码 180 秒内"
            "有效且只能使用一次，且必须由操作者在签发之后的群消息里原文回传——"
            "签发当轮不能自确认。",
            {
                "type": "object",
                "properties": {
                    "confirmation_code": {
                        "type": "string",
                        "minLength": 1,
                        "description": "群管理工具返回的 confirmation_code，原样提交。",
                    },
                },
                "required": ["confirmation_code"],
                "additionalProperties": False,
            },
            False,
            "medium",
            confirm_action,
        ),
        (
            "qq_group_file_list",
            "列举当前会话所在白名单群的文件。",
            {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_GROUP_FILE_LIMIT,
                        "default": 20,
                        "description": "最多返回多少个文件。",
                    },
                },
                "additionalProperties": False,
            },
            True,
            "low",
            list_files,
        ),
        (
            "qq_group_file_get",
            "获取当前白名单群中指定文件的信息。",
            _file_id_schema("从群文件列举结果取得的 file_id。"),
            True,
            "low",
            get_file,
        ),
        (
            "qq_group_file_download",
            "下载当前白名单群中的文件到受控目录并返回本地路径。",
            _file_id_schema("从群文件列举结果取得的 file_id。"),
            False,
            "medium",
            download_file,
        ),
        (
            "qq_zone_probe",
            "通过最小只读列表探测当前 bot 的 QQ 空间能力。",
            {"type": "object", "properties": {}, "additionalProperties": False},
            True,
            "low",
            zone_probe,
        ),
        (
            "qq_zone_list",
            "列举当前 bot 的 QQ 空间消息（只读）。",
            {
                "type": "object",
                "properties": {
                    "pos": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "分页起始位置。",
                    },
                    "num": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 100,
                        "default": 20,
                        "description": "返回条数，最多 100。",
                    },
                },
                "additionalProperties": False,
            },
            True,
            "low",
            zone_list,
        ),
        (
            "qq_zone_send",
            "发布 QQ 空间消息（可选图片）；默认仅自己可见，失败不重试。",
            {
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "minLength": 1,
                        "description": "说说文字内容。",
                    },
                    "images": {
                        "type": "array",
                        "maxItems": 3,
                        "items": {"type": "string", "minLength": 1},
                        "description": "可选图片路径列表，必须是工作区 media/ 下的相对路径"
                        "（如 media/abc123.jpg），不接受 URL、绝对路径或嵌套目录。",
                    },
                    "ugc_right": {
                        "type": "integer",
                        "enum": [1, 4, 16, 64, 128],
                        "default": 64,
                        "description": "空间可见权限；64=仅自己可见（安全默认）。",
                    },
                },
                "required": ["content"],
                "additionalProperties": False,
            },
            False,
            "medium",
            zone_send,
        ),
        (
            "qq_zone_delete",
            "删除指定 QQ 空间消息，用于测试清理/管理；失败不重试。",
            {
                "type": "object",
                "properties": {
                    "tid": {
                        "type": "string",
                        "minLength": 1,
                        "description": "要删除的空间消息 tid。",
                    },
                },
                "required": ["tid"],
                "additionalProperties": False,
            },
            False,
            "medium",
            zone_delete,
        ),
    ]
    names: list[str] = []
    for name, description, params_schema, read_only, min_level, handler in specs:
        registry.register(
            name,
            description,
            params_schema,
            permission="superuser",
            read_only=read_only,
            min_level=min_level,
        )(handler)
        names.append(name)
    return names


__all__ = [
    "PRIVILEGES",
    "RoundContext",
    "ban_group_member",
    "confirm_group_action",
    "current_context",
    "delete_qzone_message",
    "download_group_file",
    "get_group_file",
    "kick_group_member",
    "list_group_files",
    "mute_group_member",
    "list_qzone_messages",
    "probe_qzone",
    "send_qzone_message",
    "register_management_skills",
    "recall_group_member_message",
    "recall_own_message",
    "turn_context",
    "unban_group_member",
    "unmute_group_member",
    "turn_context_var",
]
