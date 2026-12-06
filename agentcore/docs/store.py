"""文档缓存与索引（7 天留存，到期自动清理）。

存储布局::

    data/docs/<scope>/<id>/source.pdf|source.txt
                          pages.json   # 逐页文本，按页读取用
                          meta.json    # 单条元信息（排查用）
    data/state/doc_index.json           # 汇总索引（0600，原子写）

安全约束：
- 目录 0700、文件 0600；文件名不取自用户输入（固定 source.ext），杜绝路径穿越；
- 索引只存相对目录名，不存绝对路径；过期条目连同目录一起删；
- 单进程单事件循环下读写都在同步临界区完成（无 await），不需要锁。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import doc_root, index_path, keep_days

logger = logging.getLogger(__name__)

INDEX_VERSION = 1
_OK_STATES = {"ok", "scanned"}


@dataclass
class DocEntry:
    id: str
    scope: str
    name: str
    uploader: str
    uploader_name: str
    size: int
    pages: int
    chars: int
    kind: str  # pdf | text
    state: (
        str  # ok | scanned | encrypted | too_large | too_many_pages | failed | no_url
    )
    reason: str
    created_at: float
    expires_at: float
    rel_dir: str
    message_id: str = ""
    file_id: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        """有正文可读（扫描件没有文本层，但条目仍可告知用户原因）。"""
        return self.state == "ok"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> DocEntry:
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in raw.items() if k in known})


def _safe_scope(scope: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", scope) or "unknown"


def _new_id(scope, message_id, file_id, name) -> str:
    """幂等键：同一消息里的同一个文件只登记一次。

    **不含 size**：协议端 size 可能为 0，而下载后才知道真实大小；若把 size
    放进 id，下载前判重永远命中不了已登记条目，同一文件会被下载两遍。
    """
    raw = f"{scope}\n{message_id}\n{file_id}\n{name}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def exists(scope: str, message_id: str, file_id: str, name: str) -> bool:
    """同一 (scope, message_id, file_id, name) 是否已登记。

    供适配层在**下载前**判重：群聊文件消息会同时被 group_recorder 与
    pipeline 看到，若不先判重就会把同一份 20MB 文件下载两遍。
    """
    entry_id = _new_id(scope, message_id, file_id, name)
    return any(e.id == entry_id and e.scope == scope for e in _load_index())


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _load_index() -> list[DocEntry]:
    path = index_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except Exception:
        logger.warning("doc index 读取失败，按空索引处理: %s", path, exc_info=True)
        return []
    if not isinstance(raw, dict) or raw.get("version") != INDEX_VERSION:
        return []
    entries = raw.get("entries")
    if not isinstance(entries, list):
        return []
    out = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        try:
            out.append(DocEntry.from_dict(item))
        except Exception:
            continue
    return out


def _save_index(entries: list[DocEntry]) -> None:
    payload = {
        "version": INDEX_VERSION,
        "entries": [e.to_dict() for e in entries],
    }
    _atomic_write(
        index_path(),
        json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8"),
    )


def purge_expired(now: float | None = None) -> int:
    """删除过期条目与目录，返回删除条数。"""
    now = time.time() if now is None else now
    entries = _load_index()
    kept: list[DocEntry] = []
    removed = 0
    for entry in entries:
        if entry.expires_at > now:
            kept.append(entry)
            continue
        removed += 1
        try:
            shutil.rmtree(doc_root() / entry.rel_dir, ignore_errors=True)
        except Exception:
            logger.warning("doc purge failed: %s", entry.rel_dir, exc_info=True)
    if removed:
        _save_index(kept)
        logger.info("doc cache purged: %d expired entries", removed)
    return removed


def add_entry(
    *,
    scope: str,
    name: str,
    uploader: str,
    uploader_name: str,
    message_id: str,
    file_id: str,
    kind: str,
    source_path: Path | None,
    page_texts: list[str] | None,
    pages: int,
    size: int,
    state: str,
    reason: str = "",
) -> DocEntry:
    """登记一条文档。同一 (scope, message_id, file_id, name, size) 幂等。"""
    purge_expired()
    entries = _load_index()
    entry_id = _new_id(scope, message_id, file_id, name)
    for existing in entries:
        if existing.id == entry_id and existing.scope == scope:
            return existing

    now = time.time()
    rel_dir = f"{_safe_scope(scope)}/{entry_id}"
    dest_dir = doc_root() / rel_dir
    dest_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(dest_dir.parent, 0o700)
    os.chmod(dest_dir, 0o700)

    texts = page_texts or []
    keep_source = state in _OK_STATES and source_path is not None
    if keep_source and source_path is not None:
        suffix = ".pdf" if kind == "pdf" else ".txt"
        try:
            os.replace(source_path, dest_dir / f"source{suffix}")
            os.chmod(dest_dir / f"source{suffix}", 0o600)
        except OSError:
            logger.warning("doc source move failed: %s", source_path, exc_info=True)
            keep_source = False
    if keep_source:
        try:
            _atomic_write(
                dest_dir / "pages.json",
                json.dumps(texts, ensure_ascii=False).encode("utf-8"),
            )
        except Exception:
            logger.warning("doc pages write failed: %s", dest_dir, exc_info=True)

    entry = DocEntry(
        id=entry_id,
        scope=scope,
        name=name,
        uploader=uploader,
        uploader_name=uploader_name,
        size=size,
        pages=pages,
        chars=sum(len(t) for t in texts),
        kind=kind,
        state=state,
        reason=reason,
        created_at=now,
        expires_at=now + keep_days() * 86400,
        rel_dir=rel_dir,
        message_id=message_id,
        file_id=file_id,
    )
    if keep_source:
        try:
            _atomic_write(
                dest_dir / "meta.json",
                json.dumps(entry.to_dict(), ensure_ascii=False, indent=1).encode(
                    "utf-8"
                ),
            )
        except Exception:
            logger.warning("doc meta write failed: %s", dest_dir, exc_info=True)
    else:
        shutil.rmtree(dest_dir, ignore_errors=True)

    entries.append(entry)
    _save_index(entries)
    return entry


def recent(
    scope: str, limit: int | None = None, now: float | None = None
) -> list[DocEntry]:
    """当前作用域最近上传的条目（最新优先，已过期的不返回）。"""
    now = time.time() if now is None else now
    rows = [e for e in _load_index() if e.scope == scope and e.expires_at > now]
    rows.sort(key=lambda e: e.created_at, reverse=True)
    return rows[: (limit or 5)]


def find(scope: str, ref: str, now: float | None = None) -> DocEntry | None:
    """按序号（1 = 最新）、id 前缀或文件名找条目。"""
    rows = recent(scope, limit=1000, now=now)
    if not rows:
        return None
    text = str(ref or "").strip()
    if text.isascii() and text.isdigit():
        idx = int(text)
        if 1 <= idx <= len(rows):
            return rows[idx - 1]
        return None
    for entry in rows:
        if entry.id == text or entry.id.startswith(text):
            return entry
    exact = [e for e in rows if e.name == text]
    if exact:
        return exact[0]
    fuzzy = [e for e in rows if text and text in e.name]
    return fuzzy[0] if fuzzy else None


def read_pages(entry: DocEntry) -> list[str]:
    """读取逐页文本；文件缺失/损坏返回空列表。"""
    path = doc_root() / entry.rel_dir / "pages.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(raw, list):
        return []
    return [str(x) for x in raw]


def delete_entry(entry: DocEntry) -> None:
    entries = [e for e in _load_index() if e.id != entry.id]
    _save_index(entries)
    shutil.rmtree(doc_root() / entry.rel_dir, ignore_errors=True)
