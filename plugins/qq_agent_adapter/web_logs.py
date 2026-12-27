"""Log file listing, parsing, and window reads."""

from __future__ import annotations

import errno
import hashlib
import os
import re
import stat
import time
from pathlib import Path
from typing import Any

_LOG_FILE_RE = re.compile(r"^agent\.log(\.\d{4}-\d{2}-\d{2})?$")

_LOG_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) ([A-Z]+) ([\w.]+): (.*)$",
    re.DOTALL,
)

_LOG_WINDOW_DEFAULT = 64 * 1024

_LOG_WINDOW_MAX = 256 * 1024

_LOG_DOWNLOAD_MAX = 200 * 1024 * 1024

_LOG_GREP_MAX = 100

_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

# M59：增量读取时单行最大字节数；超限整行跳过并推进游标（标记 truncated），
# 避免一行超长把增量游标永久卡在行首。
_LOG_LINE_MAX = 1024 * 1024
_LOG_READ_CHUNK = 64 * 1024
_LOG_GENERATION_PREFIX_MAX = 4096


def _log_dir() -> Path:
    """与 agentcore.logging_setup.DIR_ENV 同源（复制常量避免 import 期耦合）。"""
    return Path(os.getenv("AGENT_LOG_DIR", "data/logs"))


def _safe_log_name(name: str) -> str | None:
    """日志文件名白名单：只允许 agent.log 与其轮转名，其余（含任何路径分隔
    符、编码绕行）一律 None——目录本身钉死在 AGENT_LOG_DIR，文件名不得携带
    任何路径成分。"""
    name = str(name or "")
    return name if _LOG_FILE_RE.fullmatch(name) else None


def open_log_fd(path: str | os.PathLike[str]) -> tuple[int, os.stat_result]:
    """以 O_RDONLY|O_NOFOLLOW 打开普通日志文件并返回同一 fd 的 fstat 结果。

    M51：先 lstat 要求 S_ISREG（拒绝 symlink），open 带 O_NOFOLLOW，随后
    fstat 复核 dev/ino 与 lstat 一致，避免检查与打开之间被替换。
    """
    p = Path(path)
    lst = os.lstat(p)
    if not stat.S_ISREG(lst.st_mode):
        raise OSError(errno.ELOOP, "log path is not a regular file", str(p))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(p, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != (
            lst.st_dev,
            lst.st_ino,
        ):
            raise OSError(errno.ESTALE, "log file changed while opening", str(p))
    except BaseException:
        os.close(fd)
        raise
    return fd, st


def _log_generation(fd: int, st: os.stat_result) -> str:
    """稳定文件代际标识：轮转/截断重写会变化，正常追加保持稳定。

    只用 dev/ino（POSIX）或创建时间（Windows）加上**首行**摘要——不包含
    mtime/ctime/size，因为追加写入会改变它们；轮转或 truncate 重写会改变
    首行与 inode。
    """
    prefix = b""
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        while len(prefix) < _LOG_GENERATION_PREFIX_MAX:
            chunk = os.read(fd, _LOG_GENERATION_PREFIX_MAX - len(prefix))
            if not chunk:
                break
            nl = chunk.find(b"\n")
            if nl != -1:
                prefix += chunk[: nl + 1]
                break
            prefix += chunk
        os.lseek(fd, 0, os.SEEK_SET)
    except OSError:
        prefix = b""
    digest = hashlib.sha256(prefix).hexdigest()[:16]
    base = f"{st.st_dev}:{st.st_ino}"
    if os.name == "nt":
        base += f":{getattr(st, 'st_ctime_ns', 0)}"
    return f"{base}:{digest}"


def list_log_files() -> dict:
    """可查看的日志文件清单（最新在前）。任何失败返回空清单不抛。"""
    out: dict[str, Any] = {"generated_at": time.time(), "files": [], "errors": []}
    try:
        d = _log_dir()
        files = []
        for p in d.iterdir():
            if not _LOG_FILE_RE.fullmatch(p.name):
                continue
            try:
                st = p.lstat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                # M51：符号链接/目录等一律不列，防止日志下载变为任意文件读取
                continue
            files.append(
                {
                    "name": p.name,
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                    "current": p.name == "agent.log",
                }
            )
        files.sort(key=lambda x: x["mtime"], reverse=True)
        out["files"] = files
    except Exception as e:
        out["errors"].append(f"list: {type(e).__name__}")
    return out


def _parse_log_lines(text: str) -> list[dict]:
    """按 ``logging`` 格式拆结构化字段；异常栈等续行归并进上一条。"""
    entries: list[dict] = []
    for line in text.split("\n"):
        if line.endswith("\r"):
            line = line[:-1]
        if not line:
            continue
        m = _LOG_LINE_RE.match(line)
        if m:
            entries.append(
                {
                    "ts": m.group(1),
                    "level": m.group(2),
                    "logger": m.group(3),
                    "msg": m.group(4),
                }
            )
        elif entries:
            entries[-1]["msg"] += "\n" + line
        # 无前导条目的残行：行对齐后理论上不出现，丢弃
    return entries


class _LineReader:
    """从偏移量读取完整行（不消费末尾半行），支持超长行跳过。"""

    def __init__(self, fh, start: int, size: int, max_line: int):
        self.fh = fh
        self.pos = start
        self.size = size
        self.buf = b""
        self.buf_start = start
        self.max_line = max_line

    def _read_more(self) -> bool:
        if self.pos >= self.size:
            return False
        chunk = self.fh.read(min(_LOG_READ_CHUNK, self.size - self.pos))
        if not chunk:
            return False
        self.pos += len(chunk)
        self.buf += chunk
        return True

    def next_line(self) -> tuple[str, bytes, int, int]:
        """返回 (status, line, start, end)。

        status: ``line`` 完整行；``oversize`` 超长行（已定位到换行后或 EOF）；
        ``eof_partial`` 末尾无换行的半行（游标不应越过它）。
        """
        while True:
            idx = self.buf.find(b"\n")
            if idx != -1:
                line = self.buf[:idx]
                start = self.buf_start
                end = start + idx + 1
                self.buf = self.buf[idx + 1 :]
                self.buf_start = end
                if len(line) > self.max_line:
                    return ("oversize", b"", start, end)
                return ("line", line, start, end)
            if len(self.buf) > self.max_line:
                start = self.buf_start
                self.buf = b""
                while self.pos < self.size:
                    chunk = self.fh.read(min(_LOG_READ_CHUNK, self.size - self.pos))
                    if not chunk:
                        break
                    self.pos += len(chunk)
                    nl = chunk.find(b"\n")
                    if nl != -1:
                        end = self.pos - len(chunk) + nl + 1
                        self.buf = chunk[nl + 1 :]
                        self.buf_start = end
                        return ("oversize", b"", start, end)
                self.buf_start = self.pos
                return ("oversize", b"", start, self.pos)
            if not self._read_more():
                return ("eof_partial", b"", self.buf_start, self.buf_start)


def read_log_window(
    name: str,
    *,
    window: int = _LOG_WINDOW_DEFAULT,
    after: int = 0,
    levels: tuple[str, ...] = (),
    module: str = "",
    grep: str = "",
    generation: str = "",
    file_identity: str = "",
    identity: str = "",
) -> dict:
    """tail 读取一个日志窗口，结构化返回。

    - ``after`` 增量游标：从上次 ``end_offset`` 续读；游标超过当前大小、文件
      代际变化（轮转/截断重写）或游标不在行首时置 ``reset`` 回到尾部窗口
    - 行对齐：尾部窗口切在半行上时丢弃首残行；增量窗口等待末尾未换行的半行
      （不推进游标）——任何路径下页面都不会出现半个时间戳
    - M59：增量遇到超长行（> _LOG_LINE_MAX）跳过整行并推进 ``end_offset``、
      标记 ``truncated``，绝不原地停滞
    - L06：所有响应始终包含 ``returned``（含空/错误路径）
    """
    out: dict[str, Any] = {
        "file": name,
        "lines": [],
        "errors": [],
        "generated_at": time.time(),
        "returned": 0,
        "reset": False,
        "truncated": False,
    }
    safe = _safe_log_name(name)
    if safe is None:
        out["errors"].append("file: invalid_name")
        return out
    path = _log_dir() / safe
    try:
        fd, st = open_log_fd(path)
    except OSError as e:
        out["errors"].append(f"stat: {type(e).__name__}")
        return out
    try:
        size = st.st_size
        out["size"] = size
        gen = _log_generation(fd, st)
        out["generation"] = gen
        out["file_identity"] = gen
        out["identity"] = gen
        with os.fdopen(fd, "rb") as f:
            fd = -1
            after = max(0, int(after))
            window = max(1024, min(int(window), _LOG_WINDOW_MAX))
            reset = False
            supplied_generation = generation or file_identity or identity
            if after > 0:
                if after > size:
                    reset = True
                elif supplied_generation and supplied_generation != gen:
                    reset = True
                else:
                    try:
                        f.seek(after - 1)
                        prev = f.read(1)
                    except OSError:
                        prev = b""
                    if prev != b"\n":
                        reset = True
            if reset:
                after = 0
            out["reset"] = reset
            errors: list[str] = out["errors"]
            truncated = False
            if after:
                out["start_offset"] = after
                f.seek(after)
                reader = _LineReader(f, after, size, _LOG_LINE_MAX)
                end_offset = after
                raw_lines: list[bytes] = []
                used = 0
                while used < window:
                    status, line, _start, end = reader.next_line()
                    if status == "eof_partial":
                        break
                    if status == "oversize":
                        end_offset = end
                        truncated = True
                        if "line_truncated" not in errors:
                            errors.append("line_truncated")
                        break
                    end_offset = end
                    raw_lines.append(line)
                    used += len(line) + 1
                out["end_offset"] = end_offset
                out["truncated"] = truncated
                chunk_text = (
                    b"\n".join(raw_lines).decode("utf-8", errors="replace")
                    if raw_lines
                    else ""
                )
            else:
                window_start = max(0, size - window)
                f.seek(window_start)
                chunk = f.read(window)
                if size > window:
                    nl = chunk.find(b"\n")
                    dropped = nl + 1 if nl != -1 else len(chunk)
                    truncated = True
                else:
                    dropped = 0
                    truncated = False
                data = chunk[dropped:]
                out["start_offset"] = window_start + dropped
                out["end_offset"] = size
                out["truncated"] = truncated
                chunk_text = data.decode("utf-8", errors="replace")
            lines = _parse_log_lines(chunk_text)
            if levels:
                lines = [x for x in lines if x["level"] in levels]
            if module:
                lines = [x for x in lines if x["logger"].startswith(module)]
            if grep:
                # 字面量子串匹配整行原文（含时间戳），不做正则——免 ReDoS 面
                lines = [
                    x
                    for x in lines
                    if grep in f"{x['ts']} {x['level']} {x['logger']}: {x['msg']}"
                ]
            out["lines"] = lines
            out["returned"] = len(lines)
            return out
    except OSError as e:
        out["errors"].append(f"read: {type(e).__name__}")
        out["returned"] = 0
        return out
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
