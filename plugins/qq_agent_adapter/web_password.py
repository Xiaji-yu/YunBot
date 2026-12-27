"""Web 访问密码的本地持久化与首次登录强制改密。

初始密码来自 ``AGENT_WEB_TOKEN``；首次成功登录后会话标记为
``must_change``，在调用 ``/agent-web/api/account/password`` 设置新密码前，
除改密与登出外的数据面都会被拒绝。新密码只保存为加盐 PBKDF2 摘要，
落盘在 ``data/state/web-password.json``（0600、原子替换、拒绝符号链接）。
该路径在 ``data/state/`` 下，被 gitignore 且不在 ``self_update`` 的
跟踪文件/回滚清理范围里，因此代码更新不会覆盖用户改过的密码。

密码本身永不写日志/审计/响应；恢复方式是经 SSH 删除该文件后，用
``AGENT_WEB_TOKEN`` 重新首次登录并设置新密码。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import time
from pathlib import Path

DEFAULT_PASSWORD_FILE = Path("data/state/web-password.json")
PASSWORD_FILE = DEFAULT_PASSWORD_FILE
MIN_PASSWORD_LEN = 12
MAX_PASSWORD_LEN = 128
PBKDF2_ITERATIONS = 600_000
_ALGORITHM = "pbkdf2_sha256"
_SALT_BYTES = 16
_HASH_BYTES = 32


def configured() -> bool:
    """是否已经写入过用户自设密码（路径存在或为符号链接都算已配置）。"""
    return os.path.lexists(PASSWORD_FILE)


def validate_new_password(value: object) -> str | None:
    """校验新密码，返回错误码或 None。仅允许 ASCII 可见字符。"""
    if not isinstance(value, str) or not value:
        return "password_required"
    if len(value) < MIN_PASSWORD_LEN:
        return "password_too_short"
    if len(value) > MAX_PASSWORD_LEN:
        return "password_too_long"
    if any(ord(ch) < 33 or ord(ch) > 126 for ch in value):
        return "password_invalid_chars"
    return None


def _derive(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def _read_record() -> dict | None:
    """读取密码文件；缺失、符号链接或损坏一律返回 None（不回落初始密码）。"""
    path = PASSWORD_FILE
    if path.is_symlink() or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != 1:
        return None
    if data.get("algorithm") != _ALGORITHM:
        return None
    iterations = data.get("iterations")
    if (
        not isinstance(iterations, int)
        or isinstance(iterations, bool)
        or iterations < 1_000
        or iterations > 10_000_000
    ):
        return None
    if not all(isinstance(data.get(k), str) and data[k] for k in ("salt", "hash")):
        return None
    return data


def verify_stored_password(password: str) -> bool:
    if not isinstance(password, str) or not password:
        return False
    if len(password) > MAX_PASSWORD_LEN or not password.isascii():
        return False
    record = _read_record()
    if record is None:
        return False
    try:
        salt = base64.b64decode(record["salt"], validate=True)
        expected = base64.b64decode(record["hash"], validate=True)
    except (ValueError, TypeError):
        return False
    if len(salt) < _SALT_BYTES or len(expected) < _HASH_BYTES:
        return False
    actual = _derive(password, salt, int(record["iterations"]))
    return hmac.compare_digest(actual, expected)


def verify_login(password: str, bootstrap_token: str) -> tuple[bool, bool]:
    """校验登录密码，返回 ``(是否通过, 是否必须改密)``。

    已存密码文件存在时只认自设密码（初始 token 不再可登录，文件损坏/
    符号链接按 fail-closed 拒绝）；尚不存在时才接受初始 token 并强制改密。
    """
    if configured():
        return verify_stored_password(password), False
    if (
        isinstance(password, str)
        and password
        and password.isascii()
        and bootstrap_token
        and hmac.compare_digest(password, bootstrap_token)
    ):
        return True, True
    return False, False


def set_password(password: object) -> None:
    """把新密码摘要原子写入 0600 状态文件。密码规则不满足抛 ValueError。"""
    error = validate_new_password(password)
    if error:
        raise ValueError(error)
    assert isinstance(password, str)
    path = PASSWORD_FILE
    if path.is_symlink():
        raise ValueError("password_store_invalid")
    if os.path.lexists(path) and not path.is_file():
        raise ValueError("password_store_invalid")
    salt = secrets.token_bytes(_SALT_BYTES)
    iterations = PBKDF2_ITERATIONS
    digest = _derive(password, salt, iterations)
    record = {
        "version": 1,
        "algorithm": _ALGORITHM,
        "iterations": iterations,
        "salt": base64.b64encode(salt).decode("ascii"),
        "hash": base64.b64encode(digest).decode("ascii"),
        "updated_at": int(time.time()),
    }
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".web-password-")
    tmp_path = Path(tmp)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink():
            raise ValueError("password_store_invalid")
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
