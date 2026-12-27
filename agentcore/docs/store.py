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

from agentcore.logging_setup import log_text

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


def _contained_path(path: Path) -> Path:
    root = doc_root().resolve()
    resolved = path.resolve()
    if resolved == root or root not in resolved.parents:
        raise ValueError("document path escapes doc root")
    return resolved


def _atomic_write(path: Path, data: bytes) -> None:
    path = _contained_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_name(path.name + ".part")
    fd = os.open(
        tmp,
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        fchmod = getattr(os, "fchmod", None)
        if fchmod is not None:
            fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _scope_dir(scope: str) -> Path:
    return doc_root() / _safe_scope(scope)


def _meta_path(entry: DocEntry) -> Path:
    return _contained_path(
        doc_root() / entry.rel_dir / (entry.file_name + _META_SUFFIX)
    )


def _pages_path(entry: DocEntry) -> Path:
    return _contained_path(
        doc_root() / entry.rel_dir / (entry.file_name + _PAGES_SUFFIX)
    )


def _read_meta(path: Path, expected_scope: str | None = None) -> DocEntry | None:
    try:
        path = _contained_path(path)
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None
    try:
        entry = DocEntry.from_dict(raw)
    except Exception:
        return None
    required = ("id", "scope", "name", "uploader", "rel_dir", "file_name")
    if not all(isinstance(raw.get(key), str) for key in required):
        return None
    if not re.fullmatch(r"[0-9a-f]{16}", entry.id):
        return None
    if entry.rel_dir != _safe_scope(entry.scope):
        return None
    if expected_scope is not None and entry.rel_dir != expected_scope:
        return None
    if entry.file_name != _file_name(entry.uploader, entry.name, entry.id):
        return None
    if not all(
        isinstance(value, (int, float)) and not isinstance(value, bool)
        for value in (entry.created_at, entry.expires_at)
    ):
        return None
    return entry


def _write_meta(entry: DocEntry) -> None:
    _atomic_write(
        _meta_path(entry),
        json.dumps(entry.to_dict(), ensure_ascii=False, indent=1).encode("utf-8"),
    )


def _entry_files(entry: DocEntry) -> list[Path]:
    base = _contained_path(doc_root() / entry.rel_dir / entry.file_name)
    return [base, base.with_name(base.name + _PAGES_SUFFIX), _meta_path(entry)]


def _entry_size(entry: DocEntry) -> int:
    try:
        paths = _entry_files(entry)
    except ValueError:
        return 0
    total = 0
    for path in paths:
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return total


def _remove_entry(entry: DocEntry) -> bool:
    """删除条目的全部落盘文件；**全部成功才返回 True**。

    被路径遏制拒删（``_entry_files`` 抛 ValueError）或任一 ``unlink`` 失败
    （OSError）时返回 False：调用方靠返回值决定是否计入「已删除」，否则
    purge/prune 的计数与日志会虚报（磁盘上文件其实还在）。
    """
    try:
        paths = _entry_files(entry)
    except ValueError:
        logger.warning(
            "doc remove rejected unsafe entry: %s", log_text(entry.file_name)
        )
        return False
    ok = True
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("doc remove failed: %s", log_text(str(path)), exc_info=True)
            ok = False
    return ok


def _iter_entries(root: Path):
    if not root.is_dir():
        return
    for meta in root.glob(f"*/*{_META_SUFFIX}"):
        entry = _read_meta(meta, expected_scope=meta.parent.name)
        if entry is not None:
            yield entry


def purge_expired(now: float | None = None) -> int:
    """删除过期条目（源文件 + 逐页文本 + sidecar），返回删除条数。"""
    now = time.time() if now is None else now
    removed = 0
    for entry in list(_iter_entries(doc_root())):
        if entry.expires_at <= now:
            if _remove_entry(entry):
                removed += 1
    if removed:
        logger.info("doc cache purged: %d expired entries", removed)
    return removed


def maintenance(now: float | None = None) -> int:
    """周期维护入口（供调度器调用）；当前执行 TTL 清理。"""
    return purge_expired(now)


def _prune_for_incoming(incoming: int, scope: str) -> None:
    """全局总大小超配额时，先淘汰 incoming scope 最旧，再淘汰全局最旧。

    这样保持“临时区总上限”语义，同时避免新 scope 的第一份大文件立刻挤掉
    其他会话的文档。
    """
    limit = quota_bytes()
    if limit <= 0:
        return
    entries = list(_iter_entries(doc_root()))
    total = sum(_entry_size(entry) for entry in entries)
    if total + incoming <= limit:
        return
    safe_scope = _safe_scope(scope)
    same_scope = sorted(
        (entry for entry in entries if _safe_scope(entry.scope) == safe_scope),
        key=lambda entry: entry.created_at,
    )
    global_order = sorted(entries, key=lambda entry: entry.created_at)
    removed: set[str] = set()
    for entry in [*same_scope, *global_order]:
        if total + incoming <= limit:
            break
        if entry.id in removed:
            continue
        total -= _entry_size(entry)
        removed.add(entry.id)
        if _remove_entry(entry):
            logger.info(
                "doc quota prune: removed %s (%s)",
                log_text(entry.file_name),
                entry.scope,
            )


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
    moved_source: Path | None = None
    source_error = ""
    if keep_source and source_path is not None:
        _prune_for_incoming(size, scope)
        dest: Path | None = None
        try:
            scope_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(scope_dir, 0o700)
            dest = scope_dir / file_name
            os.replace(source_path, dest)
            moved_source = source_path
            os.chmod(dest, 0o600)
        except OSError:
            logger.warning(
                "doc source move failed: %s", log_text(str(source_path)), exc_info=True
            )
            # replace 已成功但后续 chmod 失败时，把源文件搬回临时区；搬回失败
            # 也必须清掉 dest，不能留下没有 sidecar 的孤儿文件。
            if moved_source is not None and dest is not None:
                try:
                    os.replace(dest, moved_source)
                except OSError:
                    try:
                        dest.unlink(missing_ok=True)
                    except OSError:
                        logger.exception(
                            "doc orphan cleanup failed: %s", log_text(str(dest))
                        )
            keep_source = False
            state = "failed"
            source_error = "源文件保存失败，请重新发送"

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
        reason=reason or source_error,
        created_at=now,
        expires_at=now + keep_days() * 86400,
        rel_dir=_safe_scope(scope),
        message_id=message_id,
        file_id=file_id,
        file_name=file_name,
    )

    def _cache_write_failed(where: str) -> DocEntry:
        logger.warning(
            "doc %s write failed: %s", where, log_text(entry.file_name), exc_info=True
        )
        for path in (_pages_path(entry), _meta_path(entry)):
            try:
                path.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass
        dest = scope_dir / file_name
        if moved_source is not None and dest.exists():
            try:
                os.replace(dest, moved_source)
            except OSError:
                dest.unlink(missing_ok=True)
        entry.state = "failed"
        entry.reason = "文档缓存写入失败，请重新发送"
        return entry

    if keep_source:
        try:
            _atomic_write(
                _pages_path(entry),
                json.dumps(texts, ensure_ascii=False).encode("utf-8"),
            )
        except Exception:
            return _cache_write_failed("pages")
    try:
        _write_meta(entry)
    except Exception:
        return _cache_write_failed("meta")
    return entry


def _find_by_id(scope_dir: Path, entry_id: str) -> DocEntry | None:
    if not scope_dir.is_dir():
        return None
    for meta in scope_dir.glob(f"*{_META_SUFFIX}"):
        entry = _read_meta(meta, expected_scope=scope_dir.name)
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
    # 没有新上传时也要靠访问路径清理，避免过期文件永久占用磁盘。
    purge_expired(now)
    scope_dir = _scope_dir(scope)
    if not scope_dir.is_dir():
        return []
    rows: list[DocEntry] = []
    for meta in scope_dir.glob(f"*{_META_SUFFIX}"):
        entry = _read_meta(meta, expected_scope=scope_dir.name)
        if entry is not None and entry.expires_at > now:
            rows.append(entry)
    rows.sort(key=lambda e: e.created_at, reverse=True)
    if limit is not None and limit <= 0:
        return []
    return rows[: (5 if limit is None else limit)]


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
    try:
        path = _pages_path(entry)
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
