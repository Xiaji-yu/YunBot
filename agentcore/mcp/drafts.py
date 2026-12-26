"""MCP 长正文一次性草稿：0600 落盘、句柄引用、TTL 与单次消费。"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import stat
import time
from pathlib import Path

logger = logging.getLogger(__name__)

_HANDLE_RE = re.compile(r"^d_[0-9a-f]{32}$")


class DraftStore:
    def __init__(
        self,
        root: str | Path = "data/state/mcp-drafts",
        *,
        ttl: float = 1800.0,
        max_bytes: int = 2 * 1024 * 1024,
        max_entries: int = 32,
    ) -> None:
        self.root = Path(root)
        self.ttl = ttl
        self.max_bytes = max_bytes
        self.max_entries = max_entries

    def _path(self, handle: str) -> Path:
        if not _HANDLE_RE.fullmatch(handle or ""):
            raise ValueError("草稿句柄非法")
        return self.root / f"{handle}.bin"

    def _prepare(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            logger.warning("MCP draft dir chmod 0700 failed", exc_info=True)

    def _cleanup_sync(self, now: float | None = None) -> None:
        if not self.root.is_dir():
            return
        now = time.time() if now is None else now
        entries: list[tuple[float, Path]] = []
        for p in self.root.iterdir():
            if not p.is_file() or p.is_symlink():
                continue
            try:
                info = p.stat()
            except OSError:
                continue
            if now - info.st_mtime > self.ttl:
                p.unlink(missing_ok=True)
            else:
                entries.append((info.st_mtime, p))
        # 超量时淘汰最旧；并发下 unlink 的 FileNotFound 可忽略。
        for _mtime, p in sorted(entries)[: max(0, len(entries) - self.max_entries)]:
            p.unlink(missing_ok=True)

    async def put(self, content: str | bytes) -> str:
        data = content.encode("utf-8") if isinstance(content, str) else content
        if len(data) > self.max_bytes:
            raise ValueError(f"草稿超过 {self.max_bytes} 字节上限")
        return await asyncio.to_thread(self._put_sync, data)

    def _put_sync(self, data: bytes) -> str:
        self._prepare()
        self._cleanup_sync()
        handle = f"d_{secrets.token_hex(16)}"
        path = self._path(handle)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return handle

    async def read(self, handle: str) -> bytes:
        return await asyncio.to_thread(self._read_sync, handle)

    def _read_sync(self, handle: str) -> bytes:
        path = self._path(handle)
        try:
            info = path.lstat()
        except FileNotFoundError as exc:
            raise ValueError("草稿不存在或已过期") from exc
        if not stat.S_ISREG(info.st_mode) or path.is_symlink():
            raise ValueError("草稿句柄非法")
        if time.time() - info.st_mtime > self.ttl:
            path.unlink(missing_ok=True)
            raise ValueError("草稿不存在或已过期")
        if info.st_size > self.max_bytes:
            raise ValueError(f"草稿超过 {self.max_bytes} 字节上限")
        fd = os.open(path, os.O_RDONLY)
        with os.fdopen(fd, "rb") as fh:
            data = fh.read(self.max_bytes + 1)
        if len(data) > self.max_bytes:
            raise ValueError(f"草稿超过 {self.max_bytes} 字节上限")
        return data

    async def consume(self, handle: str) -> bytes:
        return await asyncio.to_thread(self._consume_sync, handle)

    def _consume_sync(self, handle: str) -> bytes:
        data = self._read_sync(handle)
        self._path(handle).unlink(missing_ok=True)
        return data

    async def discard(self, handle: str) -> None:
        await asyncio.to_thread(self._path(handle).unlink, missing_ok=True)

    async def cleanup(self) -> None:
        await asyncio.to_thread(self._cleanup_sync)
