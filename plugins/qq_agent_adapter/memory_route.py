"""/memory 长期记忆自助管理：查看 / 删除 / 清空**自己的**事实。

隐私闭环（M4-1）：Agent 会把对话蒸馏成长期事实并注入后续 prompt，用户需要
一个能看见、能删除的出口。本模块只暴露"自己的数据"——任何指令都带
``user_id`` 约束，没有管理员全局查看/删除入口（跨用户越权由存储层再兜一层）。

- ``/memory [页码]`` 列出**当前会话**的长期记忆（每页 20 条，id + 保留档位 +
  来源 + 摘要）；第 21 条起必须翻页才能看到并删除，否则等于删不掉
- ``/memory forget <id>`` 删除当前会话的一条
- ``/memory clear`` 两段确认后清空自己的全部事实（跨会话）

列表/删除按当前会话（用户 + 群/私聊）作用域：群里的回显不得带出私聊或其他群的
事实正文，删除也只能落在当前会话内。`clear` 是本人主动触发的清空（不回显内容），
保留跨会话语义——这是用户行使「删除我的数据」的出口，若也收窄到当前会话，
换一个群就得重来一遍。

删除是**硬删除**（不保留回收站）：facts 上有 (user_id, session, content) 唯一
索引，软删会让同一句话再也存不回去，也会与启动时的重复合并互相打架。

每次 forget / clear 都写一条结构化审计（``agentcore.diagnostics``）：只记用户
短哈希标签、事实 id、是否命中、清空条数——**不记事实正文、QQ 号或 session_id**。

``clear`` 的确认码走内存 + 2 分钟 TTL：清空是破坏性操作，但与 web 写面/工作区
删除不同，不落盘审计也不占用 workspace confirm gate（那是文件路径语义）。
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import string
import time

from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageEvent
from nonebot.exception import FinishedException

from agentcore.memory.decay import age_days as _age_days
from agentcore.memory.decay import tier as _retention_tier

from . import _get_driver
from .acl import deny, is_allowed
from .command_levels import MEDIUM, on_command

logger = logging.getLogger(__name__)

_MAX_LIST = 20
# 页码上限：offset 最大 (1000-1)*20，挡住「/memory 999999999」这类把 OFFSET
# 推到全表扫描的输入（越界页由存储层返回空，不会报错，但也不该让它跑）。
_MAX_PAGE = 1000
_CONTENT_PREVIEW = 60
_CLEAR_TTL = 120.0
# 逐页保存游标，避免机器人持续写入/删除时 offset 翻页漂移。
_LIST_CURSOR_TTL = 600.0

# 保留率分档的中文标签（与 agentcore.memory.decay.tier 的键一一对应）。
# 只用于让用户理解「这条还在不在召回池」，不代表删除——冷档仍可查看与删除。
_TIER_LABELS = {"hot": "热", "warm": "温", "cold": "冷"}

# user_id → (确认码, 过期 monotonic)
_pending_clear: dict[str, tuple[str, float]] = {}
# 同一用户的确认校验 + 删除 + 消费必须在同一临界区，避免同一码并发执行两次。
_clear_locks: dict[str, asyncio.Lock] = {}
# (user_id, session_id, page) → (本页最后一条 id, 过期 monotonic)
_list_cursors: dict[tuple[str, str, int], tuple[int, float]] = {}
# 审计随机标签：同进程稳定、不可从 QQ 号枚举；重启变化（与 diagnostics 生命周期一致）。
_user_labels: dict[str, str] = {}

_USAGE = (
    "记忆指令：\n"
    "/memory [页码]       查看本会话的长期记忆（每页 20 条）\n"
    "/memory forget <id>  删除本会话的一条\n"
    "/memory clear        清空自己的全部长期记忆（跨全部会话，需二次确认）"
)


def _not_self_message(event: MessageEvent) -> bool:
    self_id = str(getattr(event, "self_id", "") or "")
    return not (self_id and str(event.get_user_id()) == self_id)


memory_cmd = on_command(
    "memory",
    aliases={"记忆"},
    priority=5,
    block=True,
    rule=_not_self_message,
    min_level=MEDIUM,
    read_only=False,
)


def _get_store():
    return getattr(_get_driver(), "_agent_memory", None)


def _event_group_id(event: MessageEvent) -> str | None:
    # 与 matcher/admin 同口径：OneBot 私聊事件也带 group_id 属性（值 None），
    # 用 isinstance 判定而不是 hasattr，避免把 "None" 当群号。
    if isinstance(event, GroupMessageEvent):
        return str(event.group_id)
    return None


async def _current_session(store, event: MessageEvent) -> str:
    return await store.resolve_session(str(event.get_user_id()), _event_group_id(event))


def parse_memory_cmd(raw: str) -> tuple[str, str]:
    """解析 /memory 子命令，返回 (action, argument)。

    裸数字按页码处理（``/memory 2`` 等价 ``/memory list 2``）；多余参数原样带进
    参数串，由页码校验拒绝，避免「/memory 2 3」被悄悄当成第 2 页。
    """
    text = re.sub(r"^[/!！]?(memory|记忆)[\s/]*", "", (raw or "").strip(), flags=re.I)
    text = text.strip()
    if not text:
        return "list", ""
    parts = text.split(maxsplit=1)
    action = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    aliases = {"ls": "list", "rm": "forget", "del": "forget", "delete": "forget"}
    action = aliases.get(action, action)
    if action.isascii() and action.isdigit():
        return "list", f"{action} {arg}".strip()
    return action, arg


def _user_label(user_id: str) -> str:
    """随机进程内标签：审计里不出现 QQ 号，也不能离线枚举反推。

    24 位字母约 142 bit；只用字母是为了避免标签里出现 QQ 号数字片段而让
    “不含 QQ 号”的审计测试产生偶然误判。重启后标签变化，不承诺持久匿名化。
    """
    uid = str(user_id)
    label = _user_labels.get(uid)
    if label is None:
        label = "用户 #" + "".join(
            secrets.choice(string.ascii_letters) for _ in range(24)
        )
        _user_labels[uid] = label
    return label


def _audit(kind: str, **fields) -> None:
    """写结构化审计；失败只告警，不影响用户的删除结果。"""
    try:
        from agentcore import diagnostics

        diagnostics.record(kind, **fields)
    except Exception:
        logger.warning("memory audit failed: %s", kind, exc_info=True)


def _preview(text: str) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= _CONTENT_PREVIEW else text[:_CONTENT_PREVIEW] + "…"


def _tier_label(created_at, now: float) -> str:
    """保留率分档标签（热/温/冷）。缺时间戳的旧数据按中性显示为「热」。"""
    return _TIER_LABELS.get(_retention_tier(_age_days(created_at, now)), "热")


async def _list_facts(
    matcher, event: MessageEvent, store, session_id: str, arg: str = ""
) -> None:
    raw = arg.strip()
    page = 1
    if raw:
        if not (raw.isascii() and raw.isdigit()) or int(raw) < 1:
            await matcher.finish(f"用法：/memory [页码]（页码为正整数）\n\n{_USAGE}")
        page = int(raw)
        if page > _MAX_PAGE:
            await matcher.finish(f"页码 {page} 超出范围（最多支持 {_MAX_PAGE} 页）。")

    clock = time.monotonic()
    key = (str(event.get_user_id()), session_id)
    cursor_key = (key[0], key[1], page)
    cursor = _list_cursors.get(cursor_key)
    if cursor is not None and cursor[1] <= clock:
        _list_cursors.pop(cursor_key, None)
        cursor = None
    if page == 1:
        # 顺带清理其它过期游标，避免字典随会话/页码数无限增长。
        for old_key, entry in list(_list_cursors.items()):
            if entry[1] <= clock:
                _list_cursors.pop(old_key, None)

    # 多取 1 条判断是否还有下一页；作用域始终是当前会话，翻页不越界。
    # 有本页游标时用 id < before_id，不受并发新写入/删除影响；直接跳页无游标则
    # 退回兼容的 offset（保持 `/memory 2` 等既有用法）。
    items = await store.list_facts_detailed(
        str(event.get_user_id()),
        limit=_MAX_LIST + 1,
        session_id=session_id,
        offset=0 if cursor is not None else (page - 1) * _MAX_LIST,
        before_id=cursor[0] if cursor is not None else None,
    )
    has_more = len(items) > _MAX_LIST
    items = items[:_MAX_LIST]
    if items:
        _list_cursors[(key[0], key[1], page + 1)] = (
            int(items[-1]["id"]),
            clock + _LIST_CURSOR_TTL,
        )
    if not items:
        if page == 1:
            await matcher.finish(
                "本会话还没有长期记忆。\n"
                "提示：对话里明确说过的偏好/事实会被自动记住；用 /memory forget <id> 删除。"
            )
        await matcher.finish(
            f"第 {page} 页没有记忆。\n回到第一页：/memory 1（或直接 /memory）"
        )
    if page == 1:
        lines = [f"本会话的长期记忆（最近 {len(items)} 条）："]
    else:
        lines = [f"本会话的长期记忆（第 {page} 页，{len(items)} 条）："]
    now = time.time()
    for it in items:
        src = f"[{it['source']}] " if it.get("source") else ""
        label = _tier_label(it.get("created_at"), now)
        lines.append(f"#{it['id']} [{label}] {src}{_preview(it['content'])}")
    lines.append("删除：/memory forget <id>；清空全部会话：/memory clear")
    if has_more and page < _MAX_PAGE:
        lines.append(f"下一页：/memory {page + 1}")
    if page > 1:
        lines.append(f"上一页：/memory {page - 1}")
    await matcher.finish("\n".join(lines))


async def _forget_fact(
    matcher, event: MessageEvent, store, arg: str, session_id: str
) -> None:
    raw = arg.strip()
    if not (raw.isascii() and raw.isdigit()):
        await matcher.finish(
            f"用法：/memory forget <id>（id 来自 /memory 列表）\n\n{_USAGE}"
        )
    user_id = str(event.get_user_id())
    deleted = await store.delete_fact(user_id, int(raw), session_id=session_id)
    # 命中与未命中都留痕：未命中可能是跨会话/跨用户尝试，也可能是重复删除。
    _audit(
        "memory_forget",
        user_label=_user_label(user_id),
        fact_id=int(raw),
        hit=bool(deleted),
        scope="session",
    )
    if deleted:
        await matcher.finish(f"已删除记忆 #{int(raw)}。")
    await matcher.finish(f"没有找到记忆 #{int(raw)}（可能已删除，或不在本会话）。")


async def _clear_facts(matcher, event: MessageEvent, store, arg: str) -> None:
    user_id = str(event.get_user_id())
    lock = _clear_locks.setdefault(user_id, asyncio.Lock())
    async with lock:
        code = arg.strip().upper()
        now = time.monotonic()

        if not code:
            # 第一段：发确认码，不执行任何删除；顺手清掉过期的待确认项
            for uid in [k for k, v in _pending_clear.items() if v[1] < now]:
                _pending_clear.pop(uid, None)
            pending = secrets.token_hex(3).upper()
            _pending_clear[user_id] = (pending, now + _CLEAR_TTL)
            await matcher.finish(
                f"这会清空你的**全部**长期记忆（{_CLEAR_TTL:.0f} 秒内有效）。\n"
                f"确认请发送：/memory clear {pending}\n"
                "（不想清空就不回复，直接忽略本条消息）\n"
                "注意：清空的是执行那一刻之前的记忆；正在处理中的对话稍后可能写入新记忆，"
                "需要的话再清一次。"
            )
            return

        entry = _pending_clear.get(user_id)
        if entry is None or entry[0] != code:
            await matcher.finish("确认码无效，未执行清空。")
        if entry[1] < now:
            _pending_clear.pop(user_id, None)
            await matcher.finish("确认码已过期，未执行清空。")
        # L11：确认码在存储失败时保留（TTL 内可重试），成功后再消费。
        # 校验、删除、消费都在同一 per-user 锁内，避免同一码被两个协程同时消费。
        removed = await store.clear_facts(user_id)
        _pending_clear.pop(user_id, None)
        logger.info("memory clear: uid=%s removed=%d", user_id, removed)
        _audit(
            "memory_clear",
            user_label=_user_label(user_id),
            removed=int(removed),
            scope="all",
        )
        await matcher.finish(
            f"已清空 {removed} 条长期记忆。" if removed else "没有可清空的长期记忆。"
        )


@memory_cmd.handle()
async def handle_memory(event: MessageEvent):
    if not is_allowed(event):
        await deny(memory_cmd, event, "无权限")
    store = _get_store()
    if store is None:
        await memory_cmd.finish("记忆功能未初始化。")

    action, arg = parse_memory_cmd(str(event.get_message()))
    try:
        if action == "list":
            await _list_facts(
                memory_cmd,
                event,
                store,
                await _current_session(store, event),
                arg,
            )
        if action == "forget":
            await _forget_fact(
                memory_cmd,
                event,
                store,
                arg,
                await _current_session(store, event),
            )
        if action == "clear":
            await _clear_facts(memory_cmd, event, store, arg)
        await memory_cmd.finish(_USAGE)
    except FinishedException:
        raise
    except Exception:
        # finish 抛 FinishedException 会被 NoneBot 正常处理；这里只兜真正异常，
        # 不能让记忆管理故障污染普通聊天链路
        logger.exception("memory command failed")
        await memory_cmd.finish("操作失败，请稍后再试。")
