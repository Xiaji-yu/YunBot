"""文档临时区：`workspace/files/` + 每文件 sidecar（7 天 TTL + 总大小配额）。

布局::

    workspace/files/
      <scope>/                                  # p_<uid> / g_<gid>
        <uid>_<原名>_<id前8位>.<ext>            # 原文件（用户发来的）
        <uid>_<原名>_<id前8位>.<ext>.pages.json # 逐页文本（doc_read 用）
        <uid>_<原名>_<id前8位>.<ext>.meta.json  # 元信息（上传者/页数/状态/过期）

为什么不再用全局 JSON 索引：
- 文件本身就是事实源，sidecar 跟着文件走，手工排查/删除都直观；
- 不会出现「索引里有、盘上没有」或反之的漂移；
- 清理按目录扫描即可，TTL 与总大小配额互不干扰。

安全约束：
- 目录 0700、文件 0600；文件名由「uid + 清洗后的原名 + id 前 8 位」组成，
  清洗会剥掉路径分隔符/控制字符/首尾点，杜绝路径穿越；
- 原名只用于可读与关联，不参与任何路径拼接（目录固定为 scope）；
- 过期条目连同源文件、逐页文本、sidecar 一起删除。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import doc_root, keep_days, quota_bytes

logger = logging.getLogger(__name__)

_OK_STATES = {"ok", "scanned"}
_META_SUFFIX = ".meta.json"
_PAGES_SUFFIX = ".pages.json"
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_UNSAFE_NAME_RE = re.compile(r"[\\/]+")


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
    file_name: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return self.state == "ok"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> DocEntry:
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in raw.items() if k in known})


def _safe_scope(scope: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", scope or "") or "unknown"


def _safe_stem(name: str, limit: int = 50) -> tuple[str, str]:
    """原名 → (清洗后的主名, 扩展名)。只用于可读，不参与路径拼接。"""
    base = _UNSAFE_NAME_RE.sub("_", Path(name or "file").name)
    base = _CONTROL_RE.sub("_", base).strip(" .")
    if not base:
        base = "file"
    stem, suffix = os.path.splitext(base)
    stem = stem.strip(" .") or "file"
    stem = stem[:limit]
    suffix = re.sub(r"[^A-Za-z0-9.]", "", suffix)[:10]
    return stem, suffix


def _safe_uid(uploader: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "_", uploader or "")[:20] or "anon"


def _new_id(scope: str, message_id: str, file_id: str, name: str) -> str:
    raw = f"{scope}\n{message_id}\n{file_id}\n{name}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _file_name(uploader: str, name: str, entry_id: str) -> str:
    stem, suffix = _safe_stem(name)
    return f"{_safe_uid(uploader)}_{stem}_{entry_id[:8]}{suffix}"


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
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


def _scope_dir(scope: str) -> Path:
    return doc_root() / _safe_scope(scope)


def _meta_path(entry: DocEntry) -> Path:
    return doc_root() / entry.rel_dir / (entry.file_name + _META_SUFFIX)


def _pages_path(entry: DocEntry) -> Path:
    return doc_root() / entry.rel_dir / (entry.file_name + _PAGES_SUFFIX)


def _read_meta(path: Path) -> DocEntry | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None
    try:
        return DocEntry.from_dict(raw)
    except Exception:
        return None


def _write_meta(entry: DocEntry) -> None:
    _atomic_write(
        _meta_path(entry),
        json.dumps(entry.to_dict(), ensure_ascii=False, indent=1).encode("utf-8"),
    )


def _entry_files(entry: DocEntry) -> list[Path]:
    base = doc_root() / entry.rel_dir / entry.file_name
    return [base, base.with_name(base.name + _PAGES_SUFFIX), _meta_path(entry)]


def _entry_size(entry: DocEntry) -> int:
    total = 0
    for path in _entry_files(entry):
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return total


def _remove_entry(entry: DocEntry) -> None:
    for path in _entry_files(entry):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("doc remove failed: %s", path, exc_info=True)


def _iter_entries(root: Path):
    if not root.is_dir():
        return
    for meta in root.glob(f"*/*{_META_SUFFIX}"):
        entry = _read_meta(meta)
        if entry is not None:
            yield entry


def purge_expired(now: float | None = None) -> int:
    """删除过期条目（源文件 + 逐页文本 + sidecar），返回删除条数。"""
    now = time.time() if now is None else now
    removed = 0
    for entry in list(_iter_entries(doc_root())):
        if entry.expires_at <= now:
            _remove_entry(entry)
            removed += 1
    if removed:
        logger.info("doc cache purged: %d expired entries", removed)
    return removed


def _prune_for_incoming(incoming: int) -> None:
    """总大小超配额时按创建时间最旧优先删除整组文件。"""
    limit = quota_bytes()
    if limit <= 0:
        return
    entries = list(_iter_entries(doc_root()))
    total = sum(_entry_size(e) for e in entries)
    if total + incoming <= limit:
        return
    for entry in sorted(entries, key=lambda e: e.created_at):
        if total + incoming <= limit:
            break
        total -= _entry_size(entry)
        _remove_entry(entry)
        logger.info("doc quota prune: removed %s (%s)", entry.file_name, entry.scope)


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
    """登记一条文档；同一 (scope, message_id, file_id, name) 幂等。"""
    purge_expired()
    scope_dir = _scope_dir(scope)
    entry_id = _new_id(scope, message_id, file_id, name)
    existing = _find_by_id(scope_dir, entry_id)
    if existing is not None:
        return existing

    now = time.time()
    file_name = _file_name(uploader, name, entry_id)
    texts = page_texts or []
    keep_source = state in _OK_STATES and source_path is not None
    if keep_source and source_path is not None:
        _prune_for_incoming(size)
        try:
            scope_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(scope_dir, 0o700)
            dest = scope_dir / file_name
            os.replace(source_path, dest)
            os.chmod(dest, 0o600)
        except OSError:
            logger.warning("doc source move failed: %s", source_path, exc_info=True)
            keep_source = False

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
        rel_dir=_safe_scope(scope),
        message_id=message_id,
        file_id=file_id,
        file_name=file_name,
    )
    if keep_source:
        try:
            _atomic_write(
                _pages_path(entry),
                json.dumps(texts, ensure_ascii=False).encode("utf-8"),
            )
        except Exception:
            logger.warning(
                "doc pages write failed: %s", _pages_path(entry), exc_info=True
            )
    try:
        _write_meta(entry)
    except Exception:
        logger.warning("doc meta write failed: %s", entry.file_name, exc_info=True)
    return entry


def _find_by_id(scope_dir: Path, entry_id: str) -> DocEntry | None:
    if not scope_dir.is_dir():
        return None
    for meta in scope_dir.glob(f"*{_META_SUFFIX}"):
        entry = _read_meta(meta)
        if entry is not None and entry.id == entry_id:
            return entry
    return None


def exists(scope: str, message_id: str, file_id: str, name: str) -> bool:
    """同一 (scope, message_id, file_id, name) 是否已登记（下载前判重用）。"""
    return (
        _find_by_id(_scope_dir(scope), _new_id(scope, message_id, file_id, name))
        is not None
    )


def recent(
    scope: str, limit: int | None = None, now: float | None = None
) -> list[DocEntry]:
    """当前作用域最近上传的条目（最新优先，已过期的不返回）。"""
    now = time.time() if now is None else now
    scope_dir = _scope_dir(scope)
    if not scope_dir.is_dir():
        return []
    rows: list[DocEntry] = []
    for meta in scope_dir.glob(f"*{_META_SUFFIX}"):
        entry = _read_meta(meta)
        if entry is not None and entry.expires_at > now:
            rows.append(entry)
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
    path = _pages_path(entry)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(raw, list):
        return []
    return [str(x) for x in raw]


def delete_entry(entry: DocEntry) -> None:
    _remove_entry(entry)


def root_size() -> int:
    """当前临时区总字节数（排查/运维用）。"""
    return sum(_entry_size(e) for e in _iter_entries(doc_root()))
