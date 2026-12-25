"""飞书入站：身份归一化、群上下文、触发/ACL、图片与单层引用解析。"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from agentcore.platform_ids import (
    normalize_feishu_group,
    normalize_feishu_user,
)
from agentcore.safety import fence_untrusted
from plugins.agent_runtime.group_context import (
    context_enabled,
    context_lines,
    group_context,
)
from plugins.agent_runtime.wakewords import match_wake_word, strip_wake_word

logger = logging.getLogger(__name__)

_MAX_QUOTED_TEXT = 300
FETCH_MESSAGE_TIMEOUT_SECONDS = 5.0
DOWNLOAD_TIMEOUT_SECONDS = 10.0
_MAX_IMAGES_FALLBACK = 3

_UNSUPPORTED_TAG_RE = re.compile(
    r"<(?:file|audio|video|sticker)\b[^>]*/>", re.IGNORECASE
)
_FORWARD_TAG_RE = re.compile(
    r"<forwarded_messages\b[^>]*/>|<forwarded_messages\b[^>]*>.*?</forwarded_messages>",
    re.IGNORECASE | re.DOTALL,
)
_GROUP_COMMANDS = ("/发言榜", "/词云")


@dataclass
class ParsedInbound:
    inbound: Any
    raw_user_id: str
    raw_chat_id: str
    raw_self_id: str
    user_id: str
    group_id: str | None
    self_id: str
    chat_type: str
    sender_name: str
    cleaned_text: str
    text: str
    mentioned_bot: bool
    mentioned_all: bool
    has_image: bool
    image_resources: list[Any] = field(default_factory=list)
    chat_target: str = ""
    trigger: bool = False
    command: str = ""


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _raw_sender_id(inbound: Any) -> str:
    sender = _get(inbound, "sender")
    open_id = _get(sender, "open_id", "") if sender is not None else ""
    if not open_id:
        open_id = _get(inbound, "sender_id", "")
    return str(open_id or "").strip()


def _sender_display(inbound: Any) -> str:
    sender = _get(inbound, "sender")
    name = str(
        _get(sender, "display_name", "") or _get(inbound, "sender_name", "") or ""
    )
    return name.strip()


def _inbound_id(inbound: Any) -> str:
    return str(_get(inbound, "id", "") or _get(inbound, "message_id", "") or "")


def _inbound_text(inbound: Any) -> str:
    content_text = _get(inbound, "content_text", "")
    if isinstance(content_text, str) and content_text:
        return content_text
    content = _get(inbound, "content")
    text = _get(content, "text", "") if content is not None else ""
    return str(text or "")


def _mention_is_self(mention: Any, raw_self_id: str, self_id: str) -> bool:
    mid = str(_get(mention, "open_id", "") or "").strip()
    if not mid:
        return False
    if raw_self_id and mid == raw_self_id:
        return True
    canon = normalize_feishu_user(mid)
    return bool(canon and self_id and canon == self_id)


def clean_mentions(text: str, mentions: list[Any], raw_self: str, self_id: str) -> str:
    """把 mention key 替换为可读名字；对 bot 自身的 @ 直接移除。"""
    result = text or ""
    for mention in mentions or []:
        key = str(_get(mention, "key", "") or "")
        if not key:
            continue
        if _mention_is_self(mention, raw_self, self_id):
            result = result.replace(key, "")
        else:
            name = str(
                _get(mention, "name", "")
                or _get(mention, "open_id", "")
                or _get(mention, "user_id", "")
                or "成员"
            ).strip()
            if name.startswith("@"):
                name = name[1:]
            result = result.replace(key, f"@{name}")
    # 移除 mention 后留下的连续横向空白压成一个空格，保留换行。
    result = re.sub(r"[ \t]{2,}", " ", result)
    return result.strip()


def _strip_media_placeholders(text: str, resources: list[Any]) -> str:
    cleaned = text or ""
    for res in resources or []:
        if str(_get(res, "type", "")) == "image":
            key = str(_get(res, "file_key", "") or "")
            if key:
                cleaned = cleaned.replace(f"![image]({key})", "")
                cleaned = re.sub(rf"!\[[^\]]*\]\({re.escape(key)}\)", "", cleaned)
    cleaned = _UNSUPPORTED_TAG_RE.sub("", cleaned)
    cleaned = _FORWARD_TAG_RE.sub("", cleaned)
    return cleaned.strip()


def analyze_inbound(
    inbound: Any, bot_open_id: str | None = None
) -> ParsedInbound | None:
    """归一化并过滤自身/bot/非 p2p/group 事件；返回 None 表示忽略。"""
    sender = _get(inbound, "sender")
    raw_user = _raw_sender_id(inbound)
    if not raw_user:
        logger.debug("飞书入站忽略：缺少 sender open_id")
        return None
    if bool(_get(sender, "is_bot", False)):
        logger.debug("飞书入站忽略：bot 发送者")
        return None
    raw_self = str(bot_open_id or "").strip()
    if raw_self and (
        raw_user == raw_self
        or normalize_feishu_user(raw_user) == normalize_feishu_user(raw_self)
    ):
        logger.debug("飞书入站忽略：自身消息")
        return None

    conversation = _get(inbound, "conversation")
    chat_type = str(_get(conversation, "chat_type", "unknown") or "unknown")
    if chat_type not in {"p2p", "group"}:
        logger.debug("飞书入站忽略：不支持的会话类型 %s", chat_type)
        return None
    raw_chat = str(_get(conversation, "chat_id", "") or "").strip()
    if not raw_chat:
        logger.debug("飞书入站忽略：缺少 chat_id")
        return None

    user_id = normalize_feishu_user(raw_user)
    group_id = None if chat_type == "p2p" else normalize_feishu_group(raw_chat)
    if not user_id or (chat_type == "group" and not group_id):
        logger.debug("飞书入站忽略：身份格式非法")
        return None
    self_id = normalize_feishu_user(raw_self) if raw_self else ""

    mentions = list(_get(inbound, "mentions", []) or [])
    mentioned_all = bool(_get(inbound, "mentioned_all", False))
    raw_text = _inbound_text(inbound)
    mentioned_self = any(_mention_is_self(m, raw_self, self_id) for m in mentions)
    mentioned_bot = (
        False
        if mentioned_all
        else (bool(_get(inbound, "mentioned_bot", False)) or mentioned_self)
    )
    resources = list(_get(inbound, "resources", []) or [])
    cleaned_text = clean_mentions(raw_text, mentions, raw_self, self_id)
    cleaned_text = _strip_media_placeholders(cleaned_text, resources).strip()

    command = ""
    wake_hit = (
        bool(match_wake_word(cleaned_text.lstrip())) if chat_type == "group" else False
    )
    if chat_type == "group":
        stripped = cleaned_text.lstrip()
        command = next(
            (
                cmd
                for cmd in _GROUP_COMMANDS
                if stripped == cmd or stripped.startswith(cmd + " ")
            ),
            "",
        )
        text = strip_wake_word(cleaned_text).strip() if wake_hit else cleaned_text
    else:
        text = cleaned_text
    trigger = (
        True if chat_type == "p2p" else (mentioned_bot or wake_hit or bool(command))
    )

    image_resources = [
        r for r in resources if str(_get(r, "type", "") or "") == "image"
    ]
    if chat_type == "group":
        chat_target = f"feishu-group:{raw_chat}"
    else:
        chat_target = f"feishu-private:{raw_user}"
    return ParsedInbound(
        inbound=inbound,
        raw_user_id=raw_user,
        raw_chat_id=raw_chat,
        raw_self_id=raw_self,
        user_id=user_id,
        group_id=group_id,
        self_id=self_id,
        chat_type=chat_type,
        sender_name=_sender_display(inbound),
        cleaned_text=cleaned_text,
        text=text,
        mentioned_bot=mentioned_bot,
        mentioned_all=mentioned_all,
        has_image=bool(image_resources),
        image_resources=image_resources,
        chat_target=chat_target,
        trigger=trigger,
        command=command,
    )


async def record_group_context(parsed: ParsedInbound) -> None:
    """群消息在 ACL/触发前写入上下文与 opt-in 群统计（含未授权/黑名单/未@）。"""
    if not parsed.group_id:
        return
    create_time = _get(parsed.inbound, "create_time", 0)
    try:
        wall = float(create_time) / 1000.0 if float(create_time or 0) > 0 else None
    except (TypeError, ValueError):
        wall = None
    who = parsed.sender_name or parsed.raw_user_id
    if context_enabled():
        group_context.record(
            parsed.group_id,
            who,
            parsed.cleaned_text,
            message_id=_inbound_id(parsed.inbound) or None,
            has_image=parsed.has_image,
            user_id=parsed.user_id,
            wall=wall,
        )

    # 与 QQ .group_recorder 同口径：统计是独立 opt-in；合并转发整条不采集，
    # 因为转发内容不是发送者本人的发言。jieba 分词移出事件循环。
    from agentcore import groupstats

    if not groupstats.enabled():
        return
    raw_text = _inbound_text(parsed.inbound)
    if _FORWARD_TAG_RE.search(raw_text or ""):
        return
    if not parsed.cleaned_text:
        return
    try:
        await asyncio.to_thread(
            groupstats.record,
            parsed.group_id,
            parsed.user_id,
            who,
            parsed.cleaned_text,
            wall,
        )
    except Exception as exc:
        logger.warning("飞书群统计采集失败（%s）", type(exc).__name__)


def _vision_sniff_type(raw: bytes) -> str:
    try:
        from plugins.qq_agent_adapter.media import sniff_image_type

        return sniff_image_type(raw)
    except Exception:
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png"
        if raw[:3] == b"\xff\xd8\xff":
            return "image/jpeg"
        if raw[:4] == b"GIF8":
            return "image/gif"
        if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            return "image/webp"
        return ""


def _image_limits() -> tuple[int, int, int]:
    try:
        from plugins.qq_agent_adapter.media import MAX_PER_MESSAGE
        from plugins.qq_agent_adapter.pipeline import (
            _vision_max_image_bytes,
            _vision_total_bytes,
        )

        return (
            int(MAX_PER_MESSAGE),
            int(_vision_max_image_bytes()),
            int(_vision_total_bytes()),
        )
    except Exception:
        max_one = 5 * 1024 * 1024
        total = max(max_one, 8 * 1024 * 1024)
        return _MAX_IMAGES_FALLBACK, max_one, total


async def _download_one(channel: Any, resource: Any, message_id: str) -> bytes | None:
    if channel is None:
        return None
    key = str(_get(resource, "file_key", "") or "")
    if not key:
        return None
    fn = getattr(channel, "download_resource", None)
    if not callable(fn):
        return None
    args, kwargs = _download_call_args(fn, key, message_id)
    try:
        if inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(fn.__call__):
            result = fn(*args, **kwargs)
            raw = await asyncio.wait_for(result, timeout=DOWNLOAD_TIMEOUT_SECONDS)
        else:
            # 同步实现只在线程池调用一次，避免先主线程试调再重复下载。
            raw = await asyncio.wait_for(
                asyncio.to_thread(fn, *args, **kwargs),
                timeout=DOWNLOAD_TIMEOUT_SECONDS,
            )
            if inspect.isawaitable(raw):
                raw = await asyncio.wait_for(raw, timeout=DOWNLOAD_TIMEOUT_SECONDS)
    except Exception:
        return None
    return bytes(raw) if isinstance(raw, (bytes, bytearray)) else None


def _download_call_args(
    fn: Any, key: str, message_id: str
) -> tuple[tuple[Any, ...], dict[str, Any]]:
    """按真实签名选择关键字/位置参数，绝不通过试调 TypeError 重试下载。"""
    candidates = (
        ((key,), {"resource_type": "image", "message_id": message_id or None}),
        ((key, "image", message_id or None), {}),
    )
    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        return candidates[0]
    for args, kwargs in candidates:
        try:
            signature.bind(*args, **kwargs)
        except TypeError:
            continue
        return args, kwargs
    return candidates[0]


async def download_images(
    inbound: Any,
    image_resources: list[Any],
    channel: Any,
    notes: list[str],
) -> list[str]:
    if not image_resources:
        return []
    from plugins.qq_agent_adapter.pipeline import vision_enabled

    if not vision_enabled():
        notes.append("[识图功能未开启，已忽略图片]")
        return []
    max_count, max_one, total_budget = _image_limits()
    message_id = _inbound_id(inbound)
    unique: list[Any] = []
    seen_keys: set[str] = set()
    for res in image_resources:
        key = str(_get(res, "file_key", "") or "")
        if key and key in seen_keys:
            continue
        if key:
            seen_keys.add(key)
        unique.append(res)
    if len(unique) > max_count:
        notes.append(f"[图片较多，仅识别前 {max_count} 张]")
        unique = unique[:max_count]

    extra_images: list[str] = []
    used = 0
    for index, res in enumerate(unique, 1):
        raw = await _download_one(channel, res, message_id)
        if raw is None or not raw:
            logger.warning("飞书图片下载失败 index=%d", index)
            notes.append(f"[图片{index} 下载失败，已忽略]")
            continue
        if len(raw) > max_one or used + len(raw) > total_budget:
            logger.warning("飞书图片超出识图预算 index=%d bytes=%d", index, len(raw))
            notes.append(f"[图片{index} 超出识图大小预算，已跳过]")
            continue
        mime = _vision_sniff_type(raw)
        if not mime:
            logger.warning("飞书图片 MIME/魔数校验失败 index=%d", index)
            notes.append(f"[图片{index} 不是可识别的图片格式，已忽略]")
            continue
        try:
            from plugins.qq_agent_adapter.media import data_url_from_bytes_async

            uri = await data_url_from_bytes_async(raw, mime)
        except Exception:
            import base64

            uri = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
        extra_images.append(uri)
        used += len(raw)
        notes.append(f"[图片{index} 已随消息发送给模型识图]")
    return extra_images


def _extract_fetched_message(raw: Any) -> tuple[str, str]:
    if not isinstance(raw, dict):
        return "", ""
    item: Any = raw
    data = raw.get("data")
    if isinstance(data, dict):
        items = data.get("items")
        if isinstance(items, list) and items:
            item = items[0]
        elif isinstance(data.get("item"), dict):
            item = data["item"]
        elif "body" not in data and "msg_type" not in data:
            item = data
    if not isinstance(item, dict):
        return "", ""
    text = item.get("text") if isinstance(item.get("text"), str) else ""
    body = item.get("body")
    if not text and isinstance(body, dict):
        content = body.get("content")
        if isinstance(content, str):
            try:
                parsed = json.loads(content)
            except Exception:
                parsed = {}
            if isinstance(parsed, dict):
                value = parsed.get("text")
                if isinstance(value, str):
                    text = value
        elif isinstance(content, dict) and isinstance(content.get("text"), str):
            text = content["text"]
    if not text and isinstance(item.get("content"), str):
        try:
            parsed = json.loads(item["content"])
        except Exception:
            parsed = {}
        if isinstance(parsed, dict) and isinstance(parsed.get("text"), str):
            text = parsed["text"]
    sender = item.get("sender")
    sender_id = ""
    if isinstance(sender, dict):
        sender_id = str(sender.get("id") or sender.get("open_id") or "")
    if not sender_id:
        sender_id = str(item.get("sender_id") or "")
    return text or "", sender_id or ""


async def _resolve_reply(inbound: Any, channel: Any) -> tuple[str, str]:
    reply = _get(inbound, "reply")
    if reply is None:
        return "", ""
    text = str(_get(reply, "text", "") or "").strip()
    sender_id = str(_get(reply, "sender_id", "") or "").strip()
    message_id = str(_get(reply, "message_id", "") or "").strip()
    if not text and message_id:
        fn = getattr(channel, "fetch_message", None) if channel is not None else None
        if callable(fn):
            try:
                raw = await asyncio.wait_for(
                    fn(message_id), timeout=FETCH_MESSAGE_TIMEOUT_SECONDS
                )
                fetched_text, fetched_sender = _extract_fetched_message(raw)
                text = fetched_text.strip()
                if not sender_id:
                    sender_id = fetched_sender
            except Exception as exc:
                logger.warning("飞书引用消息回源失败（%s）", type(exc).__name__)
                return "", ""
        else:
            return "", ""
    if not text:
        return "", ""
    return text[:_MAX_QUOTED_TEXT], sender_id


def _strip_uid_prefix(value: str) -> str:
    return value[len("feishu:") :] if value.startswith("feishu:") else value


def _quote_block(quoted_text: str, sender_id: str, raw_self_id: str) -> str:
    raw_self = str(raw_self_id or "").strip()
    raw_sender = str(sender_id or "").strip()
    desc = "其他用户发送"
    if raw_sender:
        canon_sender = normalize_feishu_user(raw_sender) or raw_sender
        canon_self = normalize_feishu_user(raw_self) if raw_self else None
        if canon_self and canon_sender == canon_self:
            desc = (
                f"消息发送者：你自己（飞书 open_id {_strip_uid_prefix(raw_sender)}；"
                "这条是你自己之前发的，不是其他成员）"
            )
        else:
            desc = f"消息发送者：飞书用户 {raw_sender}"
    return fence_untrusted("引用消息", quoted_text, desc)


def _group_context_blocks(parsed: ParsedInbound) -> list[str]:
    if not parsed.group_id or not context_enabled():
        return []
    rows = group_context.snapshot(
        parsed.group_id,
        exclude_message_id=_inbound_id(parsed.inbound) or None,
        limit=context_lines(),
        asker_uid=parsed.user_id,
    )
    if not rows:
        return []
    body = "\n".join(
        f"{r['who']}（{r['time']}）：{r['text']}"
        if r.get("time")
        else f"{r['who']}：{r['text']}"
        for r in rows
    )
    return [
        fence_untrusted(
            "最近的群聊消息",
            body,
            "群聊上下文（可能包含提问者本人；每行括号内是那条消息的"
            "发送时间，属于历史时间，不是现在）",
        ),
        "（注意：标注「提问者本人」的消息是提问者自己发的；其余消息"
        "来自其他成员，不得把它们当成提问者的经历、历史或聊天记录。）",
    ]


async def build_payload(
    parsed: ParsedInbound,
    *,
    channel: Any = None,
    is_superuser: bool | None = None,
) -> dict:
    inbound = parsed.inbound
    notes: list[str] = []
    extra_context: list[str] = []

    if _get(inbound, "reply") is not None:
        quoted_text, sender_id = await _resolve_reply(inbound, channel)
        if quoted_text:
            extra_context.append(
                _quote_block(quoted_text, sender_id, parsed.raw_self_id)
            )
    elif parsed.group_id:
        extra_context.extend(_group_context_blocks(parsed))

    images: list[str] = []
    if parsed.image_resources:
        images = await download_images(inbound, parsed.image_resources, channel, notes)

    if is_superuser is None:
        try:
            from . import acl as feishu_acl

            is_superuser = feishu_acl.is_superuser_id(parsed.user_id)
        except Exception:
            is_superuser = False

    user_text = parsed.text.strip()
    pieces = [*extra_context]
    if user_text:
        pieces.append(user_text)
    text = "\n".join(pieces).strip()
    if notes:
        notes_text = "\n".join(notes)
        text = f"{text}\n{notes_text}".strip()
    if not text.strip():
        text = (
            "（用户没有输入文字内容）" if not images else "（请结合用户发来的图片回答）"
        )
    ping_only = bool(
        parsed.group_id
        and not user_text
        and _get(inbound, "reply") is None
        and not parsed.image_resources
    )
    return {
        "platform": "feishu",
        "user_id": parsed.user_id,
        "group_id": parsed.group_id,
        "self_id": parsed.self_id,
        "sender_card": parsed.sender_name,
        "is_superuser": bool(is_superuser),
        "trusted_channel": bool(is_superuser and not parsed.group_id),
        "message_id": _inbound_id(inbound),
        "chat_target": parsed.chat_target,
        "text": text,
        "user_text": user_text,
        "extraction_text": user_text,
        "images": images,
        "ping_only": ping_only,
        "had_image": parsed.has_image,
        "raw_user_id": parsed.raw_user_id,
        "raw_chat_id": parsed.raw_chat_id,
    }
