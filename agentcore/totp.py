"""TOTP 双因素认证：5 分钟滚动码 + secret 管理（0600 文件）。

用于 web 写面的 2FA——用户私聊 bot 获取滚动码，网页填入才能确认修改。
secret 存独立 0600 文件（gitignore），首次自动生成；基于 RFC 4226 HOTP，
时间步长 300s（5 分钟窗口），验证容忍 ±1 步（时钟漂移/边界）。

设计：TOTP 码是「门禁」（证明持有者刚从 bot 拿到码），不绑定具体操作；
操作绑定由 web 的 challenge（HMAC(nonce|key|值)）负责，两者叠加。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

SECRET_FILE_ENV = "AGENT_2FA_SECRET_FILE"
_DEFAULT_PATH = "data/2fa-secret.json"
_STEP = 300  # 5 分钟窗口
_DIGITS = 6
# 危险路径被拒绝时不能在每次调用时重新随机：Web 写面与 /2fa 命令会因此
# 持有不同 secret，2FA 永久无法匹配且 Web 被锁死。按路径缓存一个仅内存
# secret，保证同一进程内稳定；管理员修正 AGENT_2FA_SECRET_FILE 后重新启动
# 才会迁回专用文件。
_MEMORY_SECRETS: dict[str, str] = {}
_MEMORY_SECRETS_LOCK = threading.Lock()


def _memory_secret(path: Path) -> str:
    key = str(path)
    with _MEMORY_SECRETS_LOCK:
        secret = _MEMORY_SECRETS.get(key)
        if secret is None:
            secret = generate_secret()
            _MEMORY_SECRETS[key] = secret
        return secret


def _secret_path() -> Path:
    """secret 文件路径：env 显式值优先，**空串/纯空白回落默认**。

    `os.getenv(ENV, default)` 对 `KEY=`（load_dotenv 注入空串）不回落——
    旧实现空串 → `Path("")` = `.`，读分支 IsADirectoryError 被吞、写分支
    `with_name` 抛 ValueError 逃逸 → /2fa 无响应 + web 全部写路由 500
    （REVIEW-1b16fa7..9c2d3c1 M18：README 的 `cp .env.example .env` 新部署
    全链断裂）。
    """
    return Path((os.getenv(SECRET_FILE_ENV) or "").strip() or _DEFAULT_PATH)


def generate_secret() -> str:
    """生成 base32 secret（20 字节 → 32 字符，兼容 authenticator App）。"""
    return base64.b32encode(os.urandom(20)).decode("ascii").rstrip("=")


def load_or_create_secret() -> str:
    """读 secret；不存在才生成并落盘 0600（幂等，首次自动生成）。

    M05/M54：
    - 已存在但不是合法 TOTP JSON（无论坏 JSON、非对象、缺 secret、secret 非
      base32）时 **fail-closed**：绝不覆盖原文件，改为返回进程内稳定内存
      secret，保证 /2fa 与 Web 写面在同一进程内仍一致。
    - 落盘用 ``getattr(os, "O_NOFOLLOW", 0)`` 兼容 Windows；落盘失败仍返回
      内存 secret（本次进程可用，重启后重新生成）。
    """
    p = _secret_path()
    # H4（REVIEW-858afcc..909e19e）：secret 只能落在专用文件里。Web 曾允许
    # 把本键写成 .env/config.yaml；损坏回落时的 os.replace 会把配置/凭据文件
    # 整个换成 TOTP JSON。格式校验之外，这里连运行时目标也 fail-closed。
    if (
        p.name.lower() == ".env"
        or p.name.lower().startswith(".env.")
        or p.suffix.lower() in {".env", ".yaml", ".yml", ".db", ".sqlite", ".sqlite3"}
    ):
        logger.error("2fa secret 目标不是专用文件，拒绝读写：%s", p)
        return _memory_secret(p)
    try:
        if p.is_symlink():
            logger.error("2fa secret 目标是符号链接，拒绝读写：%s", p)
            return _memory_secret(p)
    except OSError:
        pass

    try:
        raw_text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _create_secret_file(p)
    except OSError:
        logger.warning(
            "2fa secret 文件不可读，fail-closed（不覆盖）：%s", p, exc_info=True
        )
        return _memory_secret(p)

    secret: str | None = None
    try:
        data = json.loads(raw_text)
    except (json.JSONDecodeError, ValueError):
        logger.warning(
            "2fa secret 文件损坏，fail-closed（不覆盖）：%s", p, exc_info=True
        )
        return _memory_secret(p)
    if isinstance(data, dict) and isinstance(data.get("secret"), str):
        candidate = data["secret"].strip()
        if candidate:
            try:
                decoded = base64.b32decode(candidate + "=" * (-len(candidate) % 8))
            except (ValueError, binascii.Error):
                logger.warning(
                    "2fa secret 非 base32，fail-closed（不覆盖）：%s", p, exc_info=True
                )
            else:
                if decoded:
                    secret = candidate
    if secret is None:
        # 合法 JSON 但不是 TOTP secret 文件（例如 llm-providers.json）：不得
        # 覆盖原文件，按专用失败路径返回内存 secret。
        logger.warning(
            "2fa secret 文件不是合法 TOTP JSON，fail-closed（不覆盖）：%s", p
        )
        return _memory_secret(p)
    try:
        os.chmod(p, 0o600)
    except OSError:
        logger.warning("2fa secret 权限收紧失败（%s）", p, exc_info=True)
    return secret


def _create_secret_file(p: Path) -> str:
    """文件不存在时生成新 secret 并原子落盘（失败仅内存生效）。"""
    secret = generate_secret()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
        fd = os.open(
            tmp,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({"secret": secret}, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except OSError:
        logger.warning("2fa secret 落盘失败（仅内存生效）", exc_info=True)
    return secret


def _hotp(secret: str, counter: int) -> str:
    """HMAC-based OTP（RFC 4226）：HMAC-SHA1(secret, counter) 动态截取。"""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, counter.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (
        (digest[offset] & 0x7F) << 24
        | (digest[offset + 1] & 0xFF) << 16
        | (digest[offset + 2] & 0xFF) << 8
        | (digest[offset + 3] & 0xFF)
    )
    return str(code % (10**_DIGITS)).zfill(_DIGITS)


def current_code(secret: str, timestamp: float | None = None) -> str:
    """当前 5 分钟窗口的滚动码。"""
    t = int(timestamp if timestamp is not None else time.time())
    return _hotp(secret, t // _STEP)


def verify(secret: str, code: str, timestamp: float | None = None) -> bool:
    """验证滚动码：当前窗口 ±1 步（容忍时钟漂移与窗口边界）。"""
    code = str(code or "").strip()
    if not (len(code) == _DIGITS and code.isascii() and code.isdigit()):
        return False
    t = int(timestamp if timestamp is not None else time.time())
    counter = t // _STEP
    for c in (counter - 1, counter, counter + 1):
        if hmac.compare_digest(_hotp(secret, c), code):
            return True
    return False
