"""Log file listing, parsing, and window reads."""

from __future__ import annotations

import os
import re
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


def _log_dir() -> Path:
    """与 agentcore.logging_setup.DIR_ENV 同源（复制常量避免 import 期耦合）。"""
    return Path(os.getenv("AGENT_LOG_DIR", "data/logs"))


def _safe_log_name(name: str) -> str | None:
    """日志文件名白名单：只允许 agent.log 与其轮转名，其余（含任何路径分隔
    符、编码绕行）一律 None——目录本身钉死在 AGENT_LOG_DIR，文件名不得携带
    任何路径成分。"""
    name = str(name or "")
    return name if _LOG_FILE_RE.fullmatch(name) else None


def list_log_files() -> dict:
    """可查看的日志文件清单（最新在前）。任何失败返回空清单不抛。"""
    out: dict[str, Any] = {"generated_at": time.time(), "files": [], "errors": []}
    try:
        d = _log_dir()
        files = []
        for p in d.iterdir():
            if not _LOG_FILE_RE.fullmatch(p.name):
                continue
            st = p.stat()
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


def read_log_window(
    name: str,
    *,
    window: int = _LOG_WINDOW_DEFAULT,
    after: int = 0,
    levels: tuple[str, ...] = (),
    module: str = "",
    grep: str = "",
) -> dict:
    """tail 读取一个日志窗口，结构化返回。

    - ``after`` 增量游标：从上次 ``end_offset`` 续读；游标超过当前大小（轮转/
      截断）时置 ``reset`` 回到尾部窗口
    - 行对齐：尾部窗口切在半行上时丢弃首残行；增量窗口切在半行上时丢弃**尾**
      残行并回退 ``end_offset``——任何路径下页面都不会出现半个时间戳
    - 过滤三条件 AND，只作用于本窗口（增量模式下被滤掉的行不追补，口径见 README）
    """
    out: dict[str, Any] = {
        "file": name,
        "lines": [],
        "errors": [],
        "generated_at": time.time(),
    }
    safe = _safe_log_name(name)
    if safe is None:
        out["errors"].append("file: invalid_name")
        return out
    path = _log_dir() / safe
    try:
        size = path.stat().st_size
    except OSError as e:
        out["errors"].append(f"stat: {type(e).__name__}")
        return out
    out["size"] = size
    after = max(0, int(after))
    window = max(1024, min(int(window), _LOG_WINDOW_MAX))
    reset = after > size
    if reset:
        after = 0
    try:
        with path.open("rb") as f:
            if after:
                f.seek(after)
                chunk = f.read(window)
                out["start_offset"] = after
                # 尾残行回退：最后一个 \n 之后不算完整行
                last_nl = chunk.rfind(b"\n")
                if last_nl == -1:
                    out["end_offset"] = after  # 窗口内没有完整行，游标原地等下一条
                    out["truncated"] = False
                    out["reset"] = reset
                    return out
                chunk = chunk[: last_nl + 1]
                end_offset = after + last_nl + 1
            else:
                window_start = max(0, size - window)
                f.seek(window_start)
                chunk = f.read(window)
                text = chunk.decode("utf-8", errors="replace")
                dropped = text.find("\n") + 1 if size > window else 0
                text = text[dropped:]
                out["start_offset"] = window_start + dropped
                end_offset = size
                out["truncated"] = size > window
    except OSError as e:
        out["errors"].append(f"read: {type(e).__name__}")
        return out
    lines = _parse_log_lines(chunk.decode("utf-8", errors="replace"))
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
    out["end_offset"] = end_offset
    out["reset"] = reset
    out["truncated"] = out.get("truncated", False)
    return out
