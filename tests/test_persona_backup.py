"""``agentcore.personas.backup`` 原子发布回归（#209）。

旧实现直接往最终 ``.bak`` 写（``O_TRUNC`` + 一次 ``write``）：短写/写异常会在
备份目录留下半截 ``.bak``——名字合法，会被 ``prune_persona_backups`` 当成一份
备份参与轮转，把真实历史挤掉；已存在的同名目标还会保留旧 mode（``os.open`` 的
mode 参数只对新建生效）。这里锁住：失败不留半成品与临时文件、失败产物不参与
轮转、发布即 0600、符号链接目标拒写。
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

import pytest

from agentcore.personas import backup as backup_mod
from agentcore.personas.backup import (
    PERSONA_BAK_KEEP,
    atomic_copy_0600,
    persona_backup_path,
    prune_persona_backups,
)


class _OsShim:
    """只替换 ``os.write``，其余属性委托真实 ``os``（避免全局污染）。"""

    def __init__(self, write):
        self._write = write

    def __getattr__(self, name):
        return getattr(os, name)

    def write(self, fd, data):
        return self._write(fd, data)


def _boom_after_half(fd, data):
    """先写一半再抛：最容易留下半成品的形态。"""
    os.write(fd, bytes(data)[:10])
    raise OSError(errno.ENOSPC, "disk full")


def _src(tmp_path: Path, payload: bytes = b"---\nname: tester\n---\nbody\n") -> Path:
    src = tmp_path / "tester.md"
    src.write_bytes(payload)
    return src


def _dst(bdir: Path) -> Path:
    return bdir / "tester.md.20260101-000000.1.1.bak"


def test_publish_lands_complete_0600_and_leaves_no_temp(tmp_path):
    src = _src(tmp_path)
    bdir = tmp_path / "backups"
    bdir.mkdir()
    dst = _dst(bdir)
    atomic_copy_0600(src, dst)
    assert dst.read_bytes() == src.read_bytes()
    if os.name == "posix":
        assert stat.S_IMODE(dst.stat().st_mode) == 0o600
    assert [p.name for p in bdir.iterdir()] == [dst.name]  # 临时文件不残留


def test_short_writes_are_retried_until_complete(tmp_path, monkeypatch):
    payload = b"0123456789" * 8
    src = _src(tmp_path, payload)
    bdir = tmp_path / "backups"
    bdir.mkdir()
    dst = _dst(bdir)
    calls: list[int] = []

    def short_write(fd, data):
        chunk = bytes(data)[:3]
        calls.append(len(chunk))
        return os.write(fd, chunk)

    monkeypatch.setattr(backup_mod, "os", _OsShim(short_write))
    atomic_copy_0600(src, dst)
    assert dst.read_bytes() == payload
    assert len(calls) > 1, "短写必须被循环补齐"
    assert [p.name for p in bdir.iterdir()] == [dst.name]


def test_write_exception_leaves_no_backup_and_no_temp(tmp_path, monkeypatch):
    src = _src(tmp_path, b"x" * 100)
    bdir = tmp_path / "backups"
    bdir.mkdir()
    dst = _dst(bdir)
    monkeypatch.setattr(backup_mod, "os", _OsShim(_boom_after_half))
    with pytest.raises(OSError):
        atomic_copy_0600(src, dst)
    assert not dst.exists(), "写异常不得留下半截 .bak"
    assert list(bdir.iterdir()) == [], "临时文件必须清理"


def test_zero_progress_write_is_failure(tmp_path, monkeypatch):
    src = _src(tmp_path, b"y" * 100)
    bdir = tmp_path / "backups"
    bdir.mkdir()
    dst = _dst(bdir)
    monkeypatch.setattr(backup_mod, "os", _OsShim(lambda fd, data: 0))
    with pytest.raises(OSError):
        atomic_copy_0600(src, dst)
    assert not dst.exists()
    assert list(bdir.iterdir()) == []


def test_flush_failure_does_not_publish(tmp_path, monkeypatch):
    src = _src(tmp_path, b"z" * 100)
    bdir = tmp_path / "backups"
    bdir.mkdir()
    dst = _dst(bdir)

    def fail_flush(fd):
        raise OSError(errno.EIO, "flush failed")

    monkeypatch.setattr(backup_mod, "os", _OsShim(lambda fd, data: os.write(fd, data)))
    monkeypatch.setattr(backup_mod.os, "fsync", fail_flush)
    with pytest.raises(OSError):
        atomic_copy_0600(src, dst)
    assert not dst.exists(), "flush 失败不得发布最终 .bak"
    assert list(bdir.iterdir()) == [], "flush 失败必须清理临时文件"


def test_replace_failure_keeps_existing_backup_and_cleans_temp(tmp_path, monkeypatch):
    src = _src(tmp_path, "新内容".encode())
    bdir = tmp_path / "backups"
    bdir.mkdir()
    dst = _dst(bdir)
    dst.write_bytes("旧内容".encode())

    def fail_replace(src_path, dst_path):
        raise OSError(errno.EIO, "replace failed")

    shim = _OsShim(lambda fd, data: os.write(fd, data))
    monkeypatch.setattr(backup_mod, "os", shim)
    monkeypatch.setattr(shim, "replace", fail_replace)
    with pytest.raises(OSError):
        atomic_copy_0600(src, dst)
    assert dst.read_bytes() == "旧内容".encode(), "发布失败不得破坏既有备份"
    assert [p.name for p in bdir.iterdir()] == [dst.name], "临时文件必须清理"


def test_publish_over_existing_destination_is_0600(tmp_path):
    src = _src(tmp_path, "新内容".encode())
    bdir = tmp_path / "backups"
    bdir.mkdir()
    dst = _dst(bdir)
    dst.write_bytes("旧内容".encode())
    os.chmod(dst, 0o644)
    atomic_copy_0600(src, dst)
    assert dst.read_bytes() == "新内容".encode()
    if os.name == "posix":
        assert stat.S_IMODE(dst.stat().st_mode) == 0o600


def test_symlink_destination_is_refused(tmp_path, symlinks_supported):
    src = _src(tmp_path, "新内容".encode())
    bdir = tmp_path / "backups"
    bdir.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_bytes("原始".encode())
    dst = _dst(bdir)
    dst.symlink_to(victim)
    with pytest.raises(OSError):
        atomic_copy_0600(src, dst)
    assert victim.read_bytes() == "原始".encode(), "不得顺着符号链接写"
    assert dst.is_symlink()
    assert [p.name for p in bdir.iterdir()] == [dst.name]  # 临时文件不残留


def test_failed_backup_never_enters_rotation(tmp_path, monkeypatch):
    """失败产物不参与轮转：历史备份不得被半成品挤掉。"""
    bdir = tmp_path / "backups"
    bdir.mkdir()
    src = _src(tmp_path, "新版本".encode())
    hist: list[Path] = []
    for i in range(PERSONA_BAK_KEEP):
        p = bdir / f"tester.md.2026010{i}-000000.1.{i + 1}.bak"
        p.write_bytes(f"历史{i}".encode())
        os.utime(p, (1_700_000_000 + i, 1_700_000_000 + i))
        hist.append(p)
    dst = persona_backup_path(bdir, "tester")
    monkeypatch.setattr(backup_mod, "os", _OsShim(_boom_after_half))
    with pytest.raises(OSError):
        atomic_copy_0600(src, dst)
    assert sorted(p.name for p in bdir.iterdir()) == sorted(p.name for p in hist)
    prune_persona_backups(bdir, "tester")
    assert sorted(p.name for p in bdir.glob("*.bak")) == sorted(p.name for p in hist)
    for i, p in enumerate(hist):
        assert p.read_bytes() == f"历史{i}".encode()


def test_prune_ignores_unpublished_temp_files(tmp_path):
    """未发布的临时文件既不计数也不被轮转删掉（哪怕 mtime 最新）。"""
    bdir = tmp_path / "backups"
    bdir.mkdir()
    for i in range(PERSONA_BAK_KEEP + 1):
        p = bdir / f"tester.md.2026010{i}-000000.1.{i + 1}.bak"
        p.write_bytes(b"x")
        os.utime(p, (1_700_000_000 + i, 1_700_000_000 + i))
    temp = bdir / ".atomic-copy-abcdef12.tmp"
    temp.write_bytes("半截".encode())
    os.utime(temp, (1_800_000_000, 1_800_000_000))
    prune_persona_backups(bdir, "tester")
    assert temp.is_file()
    assert len(list(bdir.glob("*.bak"))) == PERSONA_BAK_KEEP
