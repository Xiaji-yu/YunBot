"""把 QQ 消息里的 file 段登记到文档缓存（下载 → 抽取 → 索引）。

为什么要「收到就下载」而不是等模型调用 doc_read 再下：
QQ 文件通道给的是**带签名时效**的 URL，过期就再也取不到；而 7 天追问需要
原文。代价是文件消息到达时会多一次下载耗时（防抖窗口内完成）。

群聊的登记入口有两个：
- ``handle_group_record``：未被 @ 的群文件消息（「先发文件、再 @ 总结」）；
- ``pipeline._build``：本条消息本身带 @ 且含文件段。
两处都调本模块，store 按 (scope, message_id, file_id, name) 幂等去重；下载前
再判一次重，避免同一份文件被两处各下载一遍。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from agentcore.docs import config, extract, fetch, store
from agentcore.logging_setup import log_text
from agentcore.safety import fence_untrusted
from agentcore.tz import fmt_ts

from . import acl
from .media import _seg_info

logger = logging.getLogger(__name__)

MAX_INGEST_PER_MESSAGE = 3
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_RUN_RE = re.compile(r"[-=*_]{2,}")
_PDF_MAGIC = b"%PDF-"
# 同一份文件只允许一个下载/登记流程在跑（group_recorder 与 pipeline 会同时
# 看到带 @ 的文件消息）；不同文件/会话不得被一把全局锁串行化。
_INGEST_LOCKS: dict[str, list] = {}
_TMP_MAX_AGE = 86400


@asynccontextmanager
async def _ingest_lock(key: str):
    entry = _INGEST_LOCKS.setdefault(key, [asyncio.Lock(), 0])
    entry[1] += 1
    try:
        async with entry[0]:
            yield
    finally:
        entry[1] -= 1
        # 没有持有者/等待者时才淘汰，避免孤儿锁竞态。
        if entry[1] == 0:
            _INGEST_LOCKS.pop(key, None)


def ingest_allowed(user_id: str, group_id: str | None) -> bool:
    """文档准入与主 ACL 同口径：superuser 直接允许，其余再过黑名单/群白名单。"""
    uid = str(user_id or "")
    if acl.is_superuser_id(uid):
        return True
    if uid and uid in acl.BLOCKED_USERS:
        return False
    if group_id:
        return acl.group_allowed(str(group_id))
    return False


def _seg_name(data: dict) -> str:
    for key in ("name", "file_name", "file"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return Path(value.strip()).name
    return ""


def _clean(text: str, limit: int = 80) -> str:
    # M-2（REVIEW-4aa677a..7553fa1）：这些短字段（文件名/上传者）进的是 hint
    # 围栏，行中 ``----- … -----`` 不被 safety 的整行锚定打散——与
    # _quoted_sender_desc / _current_sender_card 同口径折叠连串。
    return _RUN_RE.sub("_", _CONTROL_RE.sub(" ", text or "")).strip()[:limit]


def _suffix(name: str) -> str:
    return Path(name).suffix.lower()


def file_items(segs) -> list[dict]:
    """消息段里的文档类 file 段（跳过图片型 file 段）。"""
    out: list[dict] = []
    for seg in segs or []:
        stype, data = _seg_info(seg)
        if stype != "file" or not isinstance(data, dict):
            continue
        name = _seg_name(data)
        if not name or _suffix(name) not in config.DOC_EXTS:
            continue
        out.append(data)
        if len(out) >= MAX_INGEST_PER_MESSAGE:
            break
    return out


def _int_size(data: dict) -> int:
    for key in ("file_size", "size"):
        try:
            value = int(data.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return 0


def _file_id(data: dict) -> str:
    for key in ("file_id", "id", "file"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _looks_like_pdf(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(5) == _PDF_MAGIC
    except OSError:
        return False


def _parse_url_response(resp) -> str:
    if isinstance(resp, str):
        return resp.strip()
    if isinstance(resp, dict):
        for key in ("url", "file_url", "download_url"):
            value = resp.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        nested = resp.get("data")
        if isinstance(nested, dict):
            return _parse_url_response(nested)
    return ""


async def _resolve_url(bot, data: dict, user_id: str, group_id: str | None) -> str:
    """优先用段里的 url；没有就按 OneBot v11 文件 URL API 尝试。"""
    url = str(data.get("url") or "").strip()
    if url:
        return url
    file_id = _file_id(data)
    if not file_id or bot is None:
        return ""
    attempts: list[tuple[str, dict]] = []
    if group_id:
        try:
            attempts.append(
                ("get_group_file_url", {"group_id": int(group_id), "file_id": file_id})
            )
        except ValueError:
            pass
    else:
        attempts.append(("get_private_file_url", {"file_id": file_id}))
        if user_id.isascii() and user_id.isdigit():
            attempts.append(
                ("get_private_file_url", {"user_id": int(user_id), "file_id": file_id})
            )
    for api, kwargs in attempts:
        try:
            resp = await bot.call_api(api, **kwargs)
        except Exception:  # noqa: BLE001 - API 不支持/参数不符都继续试
            continue
        found = _parse_url_response(resp)
        if found:
            return found
    return ""


def recent_documents_hint(scope: str, limit: int | None = None) -> str:
    """给模型的一行提示：本会话最近上传了什么（不注入正文）。"""
    rows = store.recent(scope, limit)
    if not rows:
        return ""
    parts: list[str] = []
    for index, entry in enumerate(rows, 1):
        pages = f"{entry.pages} 页" if entry.pages else "未解析"
        state = "" if entry.state == "ok" else f"，{entry.reason or entry.state}"
        parts.append(
            f"{index}) {_clean(entry.name, 40)}（{pages}，"
            f"{_clean(entry.uploader_name or entry.uploader or '未知', 20)}，"
            f"{fmt_ts(entry.created_at)}{state}）"
        )
    metadata = "本会话最近上传的文档（7 天内，1 = 最新）：" + "；".join(parts)
    return (
        fence_untrusted("最近文档元数据", metadata, "群成员上传的文件名与昵称")
        + "。用户要求总结/分析/回答其中内容时调用 doc_read；与当前问题无关则忽略"
    )


def _tmp_path(name: str, file_id: str) -> Path:
    digest = hashlib.sha1(
        f"{name}|{file_id}".encode("utf-8", errors="ignore")
    ).hexdigest()[:16]
    suffix = _suffix(name) or ".bin"
    return config.doc_root() / ".tmp" / f"{digest}{suffix}"


def _cleanup_tmp() -> None:
    """清理一天前残留的临时文件（正常路径会 replace/删除，这里兜异常中断）。"""
    tmp = config.doc_root() / ".tmp"
    if not tmp.is_dir():
        return
    now = time.time()
    for path in tmp.iterdir():
        try:
            if path.is_file() and now - path.stat().st_mtime > _TMP_MAX_AGE:
                path.unlink()
        except OSError:
            continue


def _register_failure(
    *,
    scope: str,
    name: str,
    uploader: str,
    uploader_name: str,
    message_id: str,
    file_id: str,
    kind: str,
    size: int,
    state: str,
    reason: str,
) -> store.DocEntry:
    return store.add_entry(
        scope=scope,
        name=name,
        uploader=uploader,
        uploader_name=uploader_name,
        message_id=message_id,
        file_id=file_id,
        kind=kind,
        source_path=None,
        page_texts=None,
        pages=0,
        size=size,
        state=state,
        reason=reason,
    )


async def _ingest_one(
    *,
    data: dict,
    scope: str,
    user_id: str,
    group_id: str | None,
    uploader_name: str,
    message_id: str,
    file_id: str,
    name: str,
    size: int,
    kind: str,
    bot,
) -> str:
    """处理单个文件，返回给模型/用户看的一行结果。"""
    if size and size > config.max_bytes():
        limit_mb = config.max_bytes() // (1024 * 1024)
        _register_failure(
            scope=scope,
            name=name,
            uploader=user_id,
            uploader_name=uploader_name,
            message_id=message_id,
            file_id=file_id,
            kind=kind,
            size=size,
            state="too_large",
            reason=f"文件 {size / 1024 / 1024:.1f}MB，超过 {limit_mb}MB 上限",
        )
        return f"[文件「{_clean(name)}」超过 {limit_mb}MB 上限，未读取]"

    url = await _resolve_url(bot, data, user_id, group_id)
    if not url:
        _register_failure(
            scope=scope,
            name=name,
            uploader=user_id,
            uploader_name=uploader_name,
            message_id=message_id,
            file_id=file_id,
            kind=kind,
            size=size,
            state="no_url",
            reason="协议端没有提供可下载地址",
        )
        return f"[文件「{_clean(name)}」拿不到下载地址，未读取]"

    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        scheme = parts.scheme or ""
        port = parts.port or ""
    except Exception:
        host = scheme = ""
        port = ""
    logger.info(
        "[doc] fetch start: name=%s scheme=%s host=%s port=%s size=%s",
        log_text(_clean(name, 40), 40),
        scheme,
        host,
        port,
        size,
    )

    tmp = _tmp_path(name, file_id)
    try:
        path, real_size = await fetch.download_document(
            url, tmp.parent, tmp.name, config.max_bytes()
        )
    except fetch.DocTooLarge:
        limit_mb = config.max_bytes() // (1024 * 1024)
        _register_failure(
            scope=scope,
            name=name,
            uploader=user_id,
            uploader_name=uploader_name,
            message_id=message_id,
            file_id=file_id,
            kind=kind,
            size=size or config.max_bytes() + 1,
            state="too_large",
            reason=f"文件超过 {limit_mb}MB 上限",
        )
        return f"[文件「{_clean(name)}」超过 {limit_mb}MB 上限，未读取]"
    except fetch.DocFetchError as e:
        _register_failure(
            scope=scope,
            name=name,
            uploader=user_id,
            uploader_name=uploader_name,
            message_id=message_id,
            file_id=file_id,
            kind=kind,
            size=size,
            state="failed",
            reason=f"下载失败：{e}",
        )
        return f"[文件「{_clean(name)}」下载失败：{e}]"

    if kind == "pdf" and not _looks_like_pdf(path):
        path.unlink(missing_ok=True)
        _register_failure(
            scope=scope,
            name=name,
            uploader=user_id,
            uploader_name=uploader_name,
            message_id=message_id,
            file_id=file_id,
            kind=kind,
            size=real_size,
            state="failed",
            reason="文件内容不是有效的 PDF",
        )
        return f"[文件「{_clean(name)}」不是有效的 PDF，未读取]"

    result = await asyncio.to_thread(extract.extract, path, config.max_pages())
    if result.error and not result.scanned:
        path.unlink(missing_ok=True)
        state = "failed"
        if "超过" in result.error:
            state = "too_many_pages"
        _register_failure(
            scope=scope,
            name=name,
            uploader=user_id,
            uploader_name=uploader_name,
            message_id=message_id,
            file_id=file_id,
            kind=kind,
            size=real_size,
            state=state,
            reason=result.error,
        )
        return f"[文件「{_clean(name)}」无法读取：{result.error}]"

    entry = store.add_entry(
        scope=scope,
        name=name,
        uploader=user_id,
        uploader_name=uploader_name,
        message_id=message_id,
        file_id=file_id,
        kind=kind,
        source_path=path,
        page_texts=result.page_texts,
        pages=result.pages,
        size=real_size,
        state="scanned" if result.scanned else "ok",
        reason=result.error if result.scanned else "",
    )
    if entry.state == "ok":
        return (
            f"[文件「{_clean(name)}」已登记（{entry.pages} 页）；"
            "需要时调用 doc_read 读取内容]"
        )
    return f"[文件「{_clean(name)}」暂不可读：{entry.reason}]"


async def ingest_documents(
    *,
    segs,
    user_id: str,
    group_id: str | None,
    uploader_name: str,
    message_id: str,
    bot=None,
) -> list[str]:
    """下载并登记消息里的文档，返回给用户/模型看的短结果列表。"""
    if not config.enabled() or not ingest_allowed(user_id, group_id):
        return []
    items = file_items(segs)
    if not items:
        return []
    _cleanup_tmp()
    scope = config.scope_key(user_id, group_id)
    results: list[str] = []
    for data in items:
        name = _seg_name(data)
        size = _int_size(data)
        file_id = _file_id(data)
        kind = "pdf" if _suffix(name) == ".pdf" else "text"
        lock_key = f"{scope}:{message_id}:{file_id}:{name}"
        async with _ingest_lock(lock_key):
            if store.exists(scope, message_id, file_id, name):
                continue
            line = await _ingest_one(
                data=data,
                scope=scope,
                user_id=user_id,
                group_id=group_id,
                uploader_name=uploader_name,
                message_id=message_id,
                file_id=file_id,
                name=name,
                size=size,
                kind=kind,
                bot=bot,
            )
        if line:
            results.append(fence_untrusted("文档处理结果", line, "文件消息元数据"))
    return results
