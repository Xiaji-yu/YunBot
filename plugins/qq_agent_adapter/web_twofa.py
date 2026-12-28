"""Web 写面登录 2FA 开关的本地持久化。

默认开启（文件缺失/损坏/符号链接都按开启处理，fail-closed）。通过
superuser 私聊 ``/2fa on`` / ``/2fa off`` 修改，状态落盘在
``data/state/web-2fa.json``（0600、原子替换、拒绝符号链接）。关闭后写面
登录只校验访问密码，不再要求 TOTP 码；可随时用 ``/2fa on`` 恢复。
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

DEFAULT_STATE_FILE = Path("data/state/web-2fa.json")
STATE_FILE = DEFAULT_STATE_FILE


def _read_record() -> dict | None:
    """读取开关状态；缺失、符号链接或损坏一律返回 None（由调用方按默认开启）。"""
    path = STATE_FILE
    if path.is_symlink() or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != 1:
        return None
    if not isinstance(data.get("enabled"), bool):
        return None
    return data


def is_enabled() -> bool:
    """是否要求写面登录 2FA；默认开启，状态文件异常也按开启处理。"""
    record = _read_record()
    if record is None:
        return True
    return bool(record["enabled"])


def set_enabled(enabled: bool) -> None:
    """原子写入 0600 状态文件；非布尔值或存储路径异常抛 ValueError。"""
    if not isinstance(enabled, bool):
        raise ValueError("enabled_required")
    path = STATE_FILE
    if path.is_symlink():
        raise ValueError("twofa_store_invalid")
    if os.path.lexists(path) and not path.is_file():
        raise ValueError("twofa_store_invalid")
    record = {
        "version": 1,
        "enabled": enabled,
        "updated_at": int(time.time()),
    }
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".web-2fa-")
    tmp_path = Path(tmp)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink():
            raise ValueError("twofa_store_invalid")
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
