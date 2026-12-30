"""人格改前备份的共用落点（web 写面与 QQ 命令通道共用，M7 抽取）。

从 plugins/qq_agent_adapter/web.py 原样下沉：人格域逻辑本就该在 agentcore
（分层铁律），且 QQ 通道（REVIEW-63f9444..858afcc M7）此前完全没有改前备份、
回执却谎称有——两个通道必须同一套备份语义（唯一名 / 0600 / 滚动保留）。
"""

from __future__ import annotations

import contextlib
import errno
import os
import tempfile
import time
from pathlib import Path

PERSONA_BAK_KEEP = 5
_bak_seq = 0

# 同目录临时文件前缀/后缀：以 .tmp 结尾、不含 .bak，任何轮转 glob（persona 的
# ``{name}.md.*.bak``、mcp 的 ``mcp-servers-*.json``、nudge 的 ``nudge-*.json``）
# 都匹配不到 → 未发布的半成品永远不参与轮转。
_TMP_PREFIX = ".atomic-copy-"
_TMP_SUFFIX = ".tmp"


def persona_backup_path(bdir: Path, name: str) -> Path:
    """人格改前备份落点：秒级时间戳 + pid + 进程内单调序号的唯一名。

    上轮遗留 M1：旧实现纯秒级时间戳——同秒两次保存（web 连点/脚本重放）
    后者覆盖前者，改前备份只剩最后一份。仅靠 while-exists 探测不够：轮转删掉
    旧份后计数器会复位，跨进程重启更是从零开始，故把 pid 与单调序号编进名字。
    """
    global _bak_seq
    stamp = time.strftime("%Y%m%d-%H%M%S")
    while True:
        _bak_seq += 1
        candidate = bdir / f"{name}.md.{stamp}.{os.getpid()}.{_bak_seq}.bak"
        if not candidate.exists():
            return candidate


def atomic_copy_0600(src: Path, dst: Path) -> None:
    """复制为 0600 并原子发布：同目录唯一临时文件写满 + fsync 后 rename。

    旧实现直接往最终 ``.bak`` 写（``O_TRUNC`` + 一次 ``write``）：短写/写异常会
    在备份目录留下半截 ``.bak``——名字合法，会被 ``prune_persona_backups`` 当成
    一份备份参与轮转、把真实历史挤掉；已存在的同名目标还会保留旧 mode
    （``os.open`` 的 mode 参数只对新建生效）。#209 改为：

    - ``tempfile.mkstemp``（``O_CREAT|O_EXCL|O_NOFOLLOW``、0600）建同目录唯一
      临时文件，再 ``fchmod 0600`` 钉死（umask 只能去位）；
    - 循环 ``os.write`` 补齐短写，写入 0 字节视为失败（否则会空转）；
    - ``fsync`` 落盘后 ``os.replace`` 原子发布——最终 ``.bak`` 要么完整、要么
      不存在；
    - 任何异常（含 BaseException）都清掉临时文件，失败不留半成品；
    - 目标是符号链接时拒写（``os.replace`` 本就不跟随链接，这里显式 fail-closed
      保持旧 ``O_NOFOLLOW`` 的语义）。
    """
    data = src.read_bytes()
    if dst.is_symlink():
        raise OSError(errno.ELOOP, "refusing to publish backup over symlink", str(dst))
    fd, tmp_name = tempfile.mkstemp(
        dir=dst.parent, prefix=_TMP_PREFIX, suffix=_TMP_SUFFIX
    )
    try:
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            else:  # pragma: no cover — Windows 无 fchmod
                os.chmod(tmp_name, 0o600)
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                if not written:
                    raise OSError(
                        errno.EIO, "backup 临时文件写入 0 字节（短写）", str(tmp_name)
                    )
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp_name, dst)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def prune_persona_backups(bdir: Path, name: str) -> None:
    """每个人格只保留最近 PERSONA_BAK_KEEP 份 .bak（按 mtime），其余删
    （上轮遗留 M1：旧实现无滚动，personas/ 备份目录无界增长）。"""
    olds = sorted(
        bdir.glob(f"{name}.md.*.bak"), key=lambda p: p.stat().st_mtime, reverse=True
    )[PERSONA_BAK_KEEP:]
    for p in olds:
        p.unlink(missing_ok=True)
