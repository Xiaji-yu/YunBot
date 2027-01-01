"""web 受控写入核心（D2-1）：``.env`` 手术式回写 + 运行态同步。

设计定稿（BACKLOG §1 D 组，2026-09-29 两轮交互）：

- **白名单**：可写清单与元数据在 :mod:`settings_spec`（单一事实源）。2026-12-11
  起全部键可写（D3 定稿），危险键靠两层护栏挡：**纯函数护栏**（本模块
  ``validate_value``：URL / 绝对路径 / 枚举 / CIDR / token 长度 / CSV 数字）与
  **上下文护栏**（web 写路由两段都跑：CIDR 必须含当前请求 IP、DATABASE_URL
  必须连得上）。凭据类仍然「只写不回显」，值永不进响应体与审计。
- **持久化 = 改文件本身**：写 ``.env``（唯一落盘），优先级模型不变
  （env > config.yaml > 默认）；web 改的就是 env 层。
- **运行态同步**：``spec.live=True`` 的键（调用时读 env，或 budget/群上下文
  这类有专门回写钩子的）保存即生效；其余返回 ``boot``，由 UI 提示重启。
  不引入任何新的优先级层，也不做 DB 覆盖。
- **值注入防御**：``.env`` 是行格式，值里出现换行等于注入任意新键，
  引号/``#`` 会改变 dotenv 解析边界——一律在落盘前拒绝。
- 备份 / 原子写 / 写后验证的编排由调用方（``web.py``）完成，本模块只出
  可单测的纯函数。
"""

from __future__ import annotations

import fnmatch
import ipaddress
import logging
import math
import os
import re
import shutil
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .settings_spec import ENV_SPECS, EnvSpec

logger = logging.getLogger(__name__)

ENV_FILE_ENV = "AGENT_ENV_FILE"
ENV_FILE_MISSING_REASON = "env_file_missing"
# 与各读取点的解析口径对齐：vision/budget 的真值集合都接受 true（group_context
# 接受一切非 {"0","false","no","off"}），canonical 写 "true"/"false" 两边都认。
_TRUE_TEXT = "true"
_FALSE_TEXT = "false"
_FORBIDDEN_CHARS = ("\r", "\n", "#", '"', "'")
_BACKUP_KEEP = 10
_MASK_MAX = 120


# 白名单与元数据来自 settings_spec（单一事实源）；这里只保留"怎么写"。
KeySpec = EnvSpec
WRITABLE: dict[str, KeySpec] = {s.key: s for s in ENV_SPECS if s.writable}

# 群上下文两键的运行时承载是单例实例属性（record/snapshot 都读它们，不是
# os.environ）——apply_runtime 需要知道往哪个属性回写（REVIEW M2）
_GROUP_CONTEXT_ATTRS = {
    "AGENT_GROUP_CONTEXT_LINES": "max_lines",
    "AGENT_GROUP_CONTEXT_TTL": "ttl",
}


class ValueValidationError(ValueError):
    """值不合法：message 面向管理员，直接进 HTTP 422。"""


# ---------------------------------------------------------------------------
# P3（2026-12-11）纯函数护栏：全部键可写之后，"写错就起不来/锁死 web"的键
# 必须在**落盘前**拒掉，而不是等重启后才发现。错误码面向管理员（页面 toast
# 原文展示），因此用可读的 guard_* 命名而不是内部枚举。
# ---------------------------------------------------------------------------

# http(s) 端点：scheme + netloc 必须齐（DATABASE_URL 是 postgresql:// 走连通性护栏）
_URL_KEYS = frozenset(
    {
        "LLM_BASE_URL",
        "LLM_FALLBACK_BASE_URL",
        "SEARCH_BASE_URL",
        "EMBEDDING_BASE_URL",
        "NAPCAT_HTTP_URL",
        "AGENT_DASHBOARD_URL",
        "AGENT_MUSIC_API_URL",
        "AGENT_TTS_BASE_URL",
    }
)

# 结构路径：必须绝对（相对路径取决于 CWD，重启/换 supervisor 就漂）+ 无 NUL
_PATH_KEYS = frozenset(
    {
        "AGENT_CONFIG",
        "WORKSPACE_DIR",
        "AGENT_BUDGET_DIR",
        "AGENT_LOG_DIR",
        "AGENT_DOC_DIR",
        "AGENT_DOC_QUOTA",
        "AGENT_ARCHIVE_DIR",
        "AGENT_BACKUP_DIR",
        "AGENT_BACKUP_MIRROR_DIR",
        "AGENT_CRON_DIR",
        "AGENT_NOTIFY_BUDGET_FILE",
        "AGENT_OUTBOX_FILE",
        "AGENT_NUDGE_CONFIG",
        "AGENT_NUDGE_HOTSPOT_FILE",
        "AGENT_MUSIC_CACHE_DIR",
        "AGENT_TTS_USAGE_FILE",
        "AGENT_LLM_PROVIDERS_FILE",
        "AGENT_SEARCH_PROVIDERS_FILE",
        "AGENT_MCP_CONFIG_FILE",
        "AGENT_2FA_SECRET_FILE",
    }
)

# 逗号分隔的 CIDR/IP（与 web._ip_allowed 同一解析口径）
_CIDR_KEYS = frozenset(
    {"AGENT_WEB_ALLOW_CIDRS", "AGENT_WEB_TRUSTED_PROXIES", "AGENT_FETCH_ALLOW_RANGES"}
)

# QQ 号 / 群号列表：每项必须是 ASCII 数字（全角数字能过 isdigit()，不能过 isascii）
_NUMERIC_CSV_KEYS = frozenset(
    {
        "SUPERUSERS",
        "ALLOWED_GROUPS",
        "BLOCKED_USERS",
        "AGENT_MUSIC_ALLOWED_GROUPS",
        "AGENT_TTS_ALLOWED_GROUPS",
        "AGENT_GROUP_STATS_ALLOWED_GROUPS",
    }
)
_FEISHU_USER_CSV_KEYS = frozenset({"FEISHU_SUPERUSERS", "FEISHU_BLOCKED_USERS"})
_FEISHU_GROUP_CSV_KEYS = frozenset({"FEISHU_ALLOWED_GROUPS"})

# 空值有明确语义的键（留空 = 不限制 / 回落默认），普通写入也允许写空
_EMPTY_ALLOWED = frozenset(
    {
        "ALLOWED_GROUPS",
        "BLOCKED_USERS",
        "AGENT_WEB_TRUSTED_PROXIES",
        "AGENT_MUSIC_ALLOWED_GROUPS",
        "AGENT_TTS_ALLOWED_GROUPS",
        "AGENT_GROUP_STATS_ALLOWED_GROUPS",
        "AGENT_GROUP_EXTRA_SKILLS",
        "AGENT_SCHEDULER_TZ",
        # int 键但没有哨兵值以外的空语义：留空 = 未配置（不发送 max_tokens）
        "LLM_MAX_TOKENS",
    }
)

# 写空 = 自锁或起不来，一律不给「清除此值」入口
_NO_CLEAR = frozenset(
    {"SUPERUSERS", "AGENT_WEB_TOKEN", "AGENT_WEB_ALLOW_CIDRS", "DATABASE_URL"}
)

# 普通写入也必须非空的键：键 → 错误码
_REQUIRE_NON_EMPTY = {"SUPERUSERS": "guard_superusers_empty"}

_PERMISSION_LEVELS = frozenset({"low", "medium", "high"})
_WEB_TOKEN_MIN_LEN = 16
# AGENT_WEB_ALLOW_CIDRS 允许在 IP 文本中使用 * 通配符（如 192.168.*.*）；
# 只接受 IP 字面量字符与 *，不接受 fnmatch 的 ?/[] 等扩展语法。
_IP_WILDCARD_RE = re.compile(r"[0-9A-Fa-f:.*]+")


def is_valid_ip_rule(rule: str) -> bool:
    """IP/CIDR 或仅含 ``*`` 的 IP 通配符规则是否合法。"""
    text = rule.strip()
    if not text:
        return False
    try:
        ipaddress.ip_network(text, strict=False)
        return True
    except ValueError:
        pass
    return "*" in text and _IP_WILDCARD_RE.fullmatch(text) is not None


def ip_rule_matches(host: str, rule: str) -> bool:
    """源 IP 是否命中 IP/CIDR 或 ``*`` 通配符规则。"""
    text = rule.strip()
    if not text:
        return False
    try:
        addr = ipaddress.ip_address(host.strip())
    except ValueError:
        return False
    if "*" in text:
        if not is_valid_ip_rule(text):
            return False
        return fnmatch.fnmatchcase(addr.compressed.lower(), text.lower())
    try:
        return addr in ipaddress.ip_network(text, strict=False)
    except ValueError:
        return False


def can_clear(spec: KeySpec) -> bool:
    """是否提供「清除此值」（写空字符串）。只给值本身可空且不会自锁的键。"""
    return (
        (spec.kind in {"str", "csv"} or spec.key in _EMPTY_ALLOWED)
        and (spec.secret or spec.default == "" or spec.key in _EMPTY_ALLOWED)
        and spec.key not in _NO_CLEAR
    )


def guard_path(value: str) -> None:
    """结构路径护栏：必须绝对 + 无 NUL，且父目录建得出来。

    供 ``config_yaml`` 的目录类键复用（同一套判据，不各写一份）。
    """
    if "\x00" in value or not Path(value).is_absolute():
        raise ValueValidationError("guard_path_invalid")
    parent = Path(value).parent
    missing = not parent.exists()
    anc = parent
    while not anc.exists() and anc.parent != anc:
        anc = anc.parent
    if not anc.is_dir():
        raise ValueValidationError("guard_path_invalid")
    if missing and not os.access(anc, os.W_OK | os.X_OK):
        # 父目录还不存在且最近的已有祖先不可写 → 运行期也建不出来
        raise ValueValidationError("guard_path_parent_not_writable")


def _guard_key(key: str, s: str) -> None:
    """键级格式护栏（与 kind 无关，对规范化前的去空白字符串生效）。"""
    if key in _URL_KEYS:
        parts = urlsplit(s)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueValidationError("guard_url_invalid")
    if key in _PATH_KEYS:
        guard_path(s)
    if key == "AGENT_2FA_SECRET_FILE":
        # H4（REVIEW-858afcc..909e19e）+ M05：2FA secret 只能使用专用文件。
        # 仅靠扩展名黑名单会放过任意 .json（如 llm-providers.json）；损坏
        # secret 的再生路径会原子替换目标文件，因此这里固定要求专用文件名，
        # 不接受其它 JSON 配置/状态文件。
        target = Path(s)
        if target.name.lower() != "2fa-secret.json":
            raise ValueValidationError("guard_2fa_secret_dedicated_file_required")
    if key in _CIDR_KEYS:
        for item in (x.strip() for x in s.split(",")):
            if not item:
                continue
            if key == "AGENT_WEB_ALLOW_CIDRS":
                # 访问白名单支持 IP 通配符（如 192.168.*.*）；可信代理与 SSRF
                # 放行段仍只接受严格 IP/CIDR，避免扩大信任边界。
                if not is_valid_ip_rule(item):
                    raise ValueValidationError("guard_cidr_invalid") from None
                continue
            try:
                ipaddress.ip_network(item, strict=False)
            except ValueError:
                raise ValueValidationError("guard_cidr_invalid") from None
    if key in _NUMERIC_CSV_KEYS:
        items = [x.strip() for x in s.split(",") if x.strip()]
        if key == "SUPERUSERS" and any(x == "*" for x in items):
            # env 层通配 superuser 已被明令禁止（permissions.py），别让 web 写回去
            raise ValueValidationError("guard_superusers_wildcard")
        if key in _REQUIRE_NON_EMPTY and not items:
            raise ValueValidationError(_REQUIRE_NON_EMPTY[key])
        if any(not (x.isascii() and x.isdigit()) for x in items):
            raise ValueValidationError("guard_csv_not_numeric")
    if key in _FEISHU_USER_CSV_KEYS or key in _FEISHU_GROUP_CSV_KEYS:
        from agentcore.platform_ids import normalize_feishu_group, normalize_feishu_user

        normalizer = (
            normalize_feishu_user
            if key in _FEISHU_USER_CSV_KEYS
            else normalize_feishu_group
        )
        items = [x.strip() for x in s.split(",") if x.strip()]
        if any(normalizer(item) is None for item in items):
            raise ValueValidationError("guard_feishu_id_invalid")
    if key == "AGENT_PERMISSION_LEVEL" and s.lower() not in _PERMISSION_LEVELS:
        raise ValueValidationError("guard_permission_level")
    if key == "AGENT_WEB_TOKEN":
        if len(s) < _WEB_TOKEN_MIN_LEN:
            # 太短的 token 等于没有鉴权；而写错/写空会让整个 /agent-web 不挂载
            raise ValueValidationError("guard_token_too_short")
        if not s.isascii() or any(c.isspace() or not c.isprintable() for c in s):
            # M06：非 ASCII token 在 mount_web 会直接拒绝挂载（自锁）；空白/
            # 控制字符也会破坏 Bearer 头与比较语义。
            raise ValueValidationError("guard_token_invalid_chars")


def validate_value(
    key: str, raw: object, *, allow_empty: bool = False
) -> tuple[KeySpec, object, str]:
    """校验并归一化。返回 ``(spec, normalized, file_text)``；不合法抛
    :class:`ValueValidationError`。

    ``file_text`` 是写进 .env 的规范字符串（与 normalized 语义等价，
    读取端解析回来必须得到同一个 normalized）。

    ``allow_empty=True`` 只给「清除此值」动作用（写空字符串），普通写入
    走 :func:`can_clear` 之外的规则：secret 必须非空。
    """
    spec = WRITABLE.get(key)
    if spec is None:
        raise ValueValidationError("key_not_writable")
    s = str(raw if raw is not None else "").strip()
    if not s:
        if key in _REQUIRE_NON_EMPTY:
            raise ValueValidationError(_REQUIRE_NON_EMPTY[key])
        if spec.kind not in {"str", "csv"} and key not in _EMPTY_ALLOWED:
            # bool/int/float 没有「空」这个取值：写空串只会让读取端回落默认，
            # 却在 .env 里留下一行看起来像配置的空值，直接拒；但 LLM_MAX_TOKENS
            # 明确以留空表示「不发送 max_tokens」，属于约定语义。
            raise ValueValidationError("empty_value")
        if allow_empty:
            if not can_clear(spec):
                raise ValueValidationError("guard_clear_not_allowed")
        elif spec.secret or not (spec.default == "" or key in _EMPTY_ALLOWED):
            # secret 的空值只能走「清除此值」（留空提交 = 不写）；默认非空的键
            # 写空会改变读取语义（env 空串 ≠ 未设置），不接受。
            raise ValueValidationError("empty_value")
        return spec, ([] if spec.kind == "csv" else ""), ""
    if any(c in s for c in _FORBIDDEN_CHARS):
        # 行格式注入面：换行=注入任意新键；# 引号改变 dotenv 解析边界
        raise ValueValidationError("value_contains_forbidden_chars")
    _guard_key(key, s)
    if spec.kind == "bool":
        low = s.lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ValueValidationError("bool_expect_true_false")
        normalized = low in {"1", "true", "yes", "on"}
        return spec, normalized, _TRUE_TEXT if normalized else _FALSE_TEXT
    if spec.kind == "int":
        try:
            normalized = int(s)
        except ValueError:
            raise ValueValidationError("int_expect_integer") from None
        if spec.min_value is not None and normalized < spec.min_value:
            raise ValueValidationError("int_below_min")
        if spec.max_value is not None and normalized > spec.max_value:
            raise ValueValidationError("int_above_max")
        return spec, normalized, str(normalized)
    if spec.kind == "csv":
        items = [x.strip() for x in s.split(",") if x.strip()]
        if not items:
            raise ValueValidationError("csv_empty")
        if spec.max_items is not None and len(items) > spec.max_items:
            raise ValueValidationError("csv_too_many_items")
        if spec.item_max_len is not None and any(
            len(x) > spec.item_max_len for x in items
        ):
            raise ValueValidationError("csv_item_too_long")
        normalized = items
        return spec, normalized, ",".join(items)
    if spec.kind == "float":
        try:
            normalized = float(s)
        except ValueError:
            raise ValueValidationError("float_expect_number") from None
        if not math.isfinite(normalized):
            # L02：nan/inf 能写进 .env 并热生效（比较/预算/阈值全部失真）
            raise ValueValidationError("float_not_finite")
        if spec.min_value is not None and normalized < spec.min_value:
            raise ValueValidationError("float_below_min")
        if spec.max_value is not None and normalized > spec.max_value:
            raise ValueValidationError("float_above_max")
        return spec, normalized, repr(normalized)
    if spec.kind == "str":
        if spec.max_len is not None and len(s) > spec.max_len:
            raise ValueValidationError("str_too_long")
        if spec.validator is not None:
            try:
                return spec, s, spec.validator(s)
            except ValueError as e:
                # 键专属校验（如 LLM_MODEL 的条目语法）自带面向管理员的原因
                raise ValueValidationError(str(e)) from None
        return spec, s, s
    raise ValueValidationError("unknown_kind")  # pragma: no cover - 防未来漏加


def env_file_path() -> Path:
    """``.env`` 路径：``AGENT_ENV_FILE`` 可覆盖（测试注入），默认 CWD 下 .env——
    与 bot.py 的 ``load_dotenv()`` 默认搜索位置一致。"""
    return Path(os.getenv(ENV_FILE_ENV, ".env"))


def backup_dir() -> Path:
    """改前快照目录（测试经 ``AGENT_WEB_BACKUP_DIR`` 注入 tmp）。"""
    return Path(os.getenv("AGENT_WEB_BACKUP_DIR", "data/backups/config"))


class EnvWriteError(RuntimeError):
    """写 .env 失败（IO / 写后验证未过）。message 面向管理员。"""


@dataclass(frozen=True)
class WriteResult:
    key: str
    old: str | None  # 改前的值（键不存在时为 None）
    new: str  # 落盘的规范文本
    backup: Path
    mode: str  # "replace" | "append"


def env_write_block_reason(path: Path | None = None) -> str | None:
    """env 写面运行期只读原因（``None`` = 可尝试写入）。

    仅判「非符号链接且文件不存在」（NAS WebUI 纯 Compose ``environment``
    部署没有 ``.env``）。与 ``EnvSpec.live`` 无关——``live`` 只表示生效时机。
    symlink（含悬空 symlink）返回 ``None``，继续由 ``write_env_key`` 的
    ``env_file_is_symlink`` fail-closed 拦截；底层 ``write_env_key`` 对缺失
    文件同样继续 fail-closed 抛 ``EnvWriteError``，绝不自动创建空 ``.env``。
    """
    p = env_file_path() if path is None else path
    if p.is_symlink():
        return None
    if not p.exists():
        return ENV_FILE_MISSING_REASON
    return None


def write_env_key(spec: KeySpec, file_text: str) -> WriteResult:
    """把白名单键写进 ``.env``：备份 → 手术式补丁 → 原子写 → 写后验证 → 还原。

    web 写面与 QQ ``/model`` 命令共用这一套，因为两边必须守同一组不变量：
    symlink fail-closed（受管 secrets 部署下写链接本体=改了却没改）、0600
    原子写（不留半个文件/不留 0644 残留）、只动目标行（CRLF 与注释原样）、
    写后验证失败即还原并留审计。

    函数内**没有 await**：在单事件循环里它就是原子的，不需要额外的写锁——
    两个调用方（web 路由 / 命令 handler）不可能交错进这段临界区。
    """
    from agentcore.diagnostics import record as _record

    path = env_file_path()
    if path.is_symlink():
        # symlink .env（受管 secrets/部署符号链接）：直接写会替换链接本体、
        # 真实目标不更新而接口还返回 ok——REVIEW M4 复现实锤，fail-closed
        raise ValueValidationError("env_file_is_symlink")
    if not path.exists():
        raise EnvWriteError(ENV_FILE_MISSING_REASON)
    try:
        old_text = read_env_text(path)
    except OSError as e:
        raise EnvWriteError(f"env_read: {type(e).__name__}") from e
    backup = backup_file(path, backup_dir())
    try:
        new_text, mode = patch_env_text(old_text, spec.key, file_text)
    except ValueValidationError:
        # 定位歧义（如 .env 里同键重复出现）是**合法请求撞上脏文件**，
        # 还原并让调用方按 409 让管理员手工处理
        restore_file(backup, path)
        raise
    atomic_write(path, new_text)
    if not verify_env(path, spec.key, file_text):
        # 最后防线：写上了却读不回来 → 立即还原并留痕
        restore_file(backup, path)
        _record("config_write_rollback", key=spec.key, backup=backup.name)
        raise EnvWriteError("verify_failed_rolled_back")
    old_value = parse_env_value(old_text, spec.key)
    # 成功事件由调用方记（web 要带 source_ip/confirm_nonce，QQ /model 要带 by），
    # 这里只负责失败回滚的留痕，避免同一次写入产生两条口径不同的 config_write。
    return WriteResult(spec.key, old_value, file_text, backup, mode)


def _strip_inline_comment(value: str) -> str:
    """按 dotenv 口径剥行内注释：引号内的 ``#`` 保留，引号外的 `` #`` 截断。

    ``AGENT_GROUP_STATS=0  # 暂停周报`` 的实际生效值是 ``0``；旧实现把整段
    当值，gate 判定会把「关闭」当成「开启」（REVIEW M7）。
    """
    quote: str | None = None
    out: list[str] = []
    for i, ch in enumerate(value):
        if quote is not None:
            out.append(ch)
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
            out.append(ch)
        elif ch == "#" and (i == 0 or value[i - 1].isspace()):
            break
        else:
            out.append(ch)
    text = "".join(out).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        text = text[1:-1]
    return text


def _key_start(line: str, key: str) -> int:
    """返回 ``KEY=`` 中 KEY 的起始下标；兼容 ``export KEY=`` 与行首空白。"""
    stripped = line.lstrip()
    offset = len(line) - len(stripped)
    if stripped.startswith("export "):
        stripped = stripped[len("export ") :]
        offset += len("export ")
    if stripped.startswith(key + "="):
        return offset
    return -1


def parse_env_value(text: str, key: str) -> str | None:
    """从 .env 文本取 KEY 的值（最后一次出现为准）；不存在返回 None。

    行模型只用 ``\\n`` 切（dotenv 与文件迭代同口径）：``splitlines()`` 还会切
    U+2028/\\x0c/\\x85 等不可见分隔符，会把单行合法值腰斩（REVIEW L3）。
    兼容 ``export KEY=`` 前缀并剥行内注释（M7/L19）。
    """
    value: str | None = None
    for line in text.split("\n"):
        start = _key_start(line, key)
        if start >= 0:
            value = _strip_inline_comment(line[start + len(key) + 1 :])
    return value


def locate_env_key(text: str, key: str) -> int:
    """KEY= 行的行号（0 基）；不存在返回 -1；重复出现返回 -2（歧义拒绝）。

    行模型与 :func:`parse_env_value` 一致（只按 ``\\n`` 切），兼容 ``export``。
    """
    hits = [i for i, line in enumerate(text.split("\n")) if _key_start(line, key) >= 0]
    if not hits:
        return -1
    if len(hits) > 1:
        return -2
    return hits[0]


def patch_env_text(text: str, key: str, file_text: str) -> tuple[str, str]:
    """手术式替换：只动目标行，其余字节原样保留。

    返回 ``(new_text, mode)``，mode 为 ``replace``（原地改）或 ``append``
    （键不存在，追加到文件尾并注释来源）。
    """
    idx = locate_env_key(text, key)
    if idx == -2:
        raise ValueValidationError("duplicate_key_lines")
    if idx == -1:
        base = text if text.endswith("\n") or not text else text + "\n"
        return (
            base + f"# via agent-web\n{key}={file_text}\n",
            "append",
        )
    lines = text.split("\n")  # 与 parse/locate 同一行模型，保住 CRLF 的 \r
    line = lines[idx]
    start = _key_start(line, key)
    if start < 0:  # pragma: no cover - locate 已保证
        raise ValueValidationError("env_key_not_found")
    cr = "\r" if line.endswith("\r") else ""
    # 保留 export/前导空白，只替换值部分；行内注释随旧值一起丢弃（与旧行为一致）
    lines[idx] = line[: start + len(key) + 1] + file_text + cr
    return "\n".join(lines), "replace"


def _copy2_0600(src: Path, dst: Path) -> None:
    """复制含凭据的配置，创建即 0600，避免 copy2 的短暂 0644 窗口。"""
    fd = os.open(
        dst,
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        fchmod = getattr(os, "fchmod", None)
        if fchmod is not None:
            try:
                fchmod(fd, 0o600)
            except OSError:
                # 某些平台/文件系统不支持 fchmod；关闭后仍有 os.chmod 兜底。
                pass
    finally:
        os.close(fd)
    shutil.copy2(src, dst)
    os.chmod(dst, 0o600)


def backup_file(path: Path, backup_dir: Path) -> Path:
    """整文件快照到备份目录，滚动保留 :data:`_BACKUP_KEEP` 份。

    文件名带纳秒后缀：同一秒内连续写入（测试/连环改键）不互相覆盖；
    定宽零填充保证字典序 = 时间序，裁剪排序不失真。
    """
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 10**6:06d}"
    target = backup_dir / f"{path.name}.{stamp}.bak"
    # 备份含凭据/正文，权限不得继承源文件的 0644（L14）
    _copy2_0600(path, target)
    backups = sorted(backup_dir.glob(f"{path.name}.*.bak"))
    for old in backups[:-_BACKUP_KEEP]:
        old.unlink(missing_ok=True)
    return target


def atomic_write(path: Path, text: str) -> None:
    """同目录临时文件 + fsync + ``os.replace``：任意时刻断电/崩溃不留半个文件。

    临时文件**创建即 0600**（``os.open`` 显式 mode）：open("w") 走 umask 会先以
    0644 承载完整 .env 新文本（含凭据）、chmod 在写入之后——崩溃/被杀就留下
    0644 残留（REVIEW M3 只修对了最终态，REVIEW-3ce6e0a..de09478 M1 堵窗口）。
    ``O_NOFOLLOW`` 防 tmp 名可预测被预置 symlink 截断目标。最终态继承原文件
    权限（0600 的 .env 不放宽）；文件不存在时（理论路径：写路由有 exists
    预检）保持 0600 兜底。
    """
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode = 0o600
    tmp = path.with_name(path.name + ".tmp.write")
    fd = os.open(
        tmp,
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    # newline=""：禁止文本模式把已有 \\r\\n 再翻译成 \\r\\r\\n（Windows）。
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
    try:
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def restore_file(backup: Path, path: Path) -> None:
    """写后验证失败时的还原路径（备份在验证之前生成，永不丢原值）。"""
    _copy2_0600(backup, path)


def read_env_text(path: Path) -> str:
    """newline=""：禁用 Python 通用换行翻译——否则 CRLF 文件会被整体静默转成
    LF，违背"只动目标行、其余字节原样保留"的承诺（审查探针实锤）。"""
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def verify_env(path: Path, key: str, expected_file_text: str) -> bool:
    """写后验证：从磁盘重读并确认新值真的落上了。"""
    try:
        return parse_env_value(read_env_text(path), key) == expected_file_text
    except OSError:
        return False


def apply_runtime(spec: KeySpec, normalized: object, file_text: str) -> str:
    """运行态同步。本表白名单键全部可热生效，返回 ``live``。

    env 同步用 ``file_text``（文件与 os.environ 永远是同一字面值，drift 只可能
    来自进程外的手工 .env 修改）；budget 键额外同步实例属性（账本立即生效）；
    群上下文两键回写单例属性——``GroupContextBuffer`` 在 import 期固化
    max_lines/ttl（record/snapshot 都读实例属性），只改 os.environ 对缓冲无效
    （REVIEW M2：README "全部保存即生效" 的正确性依赖这次回写）。

    ``LLM_MODEL`` 回写共享 ``LLMClient`` 的活跃位：模块级 ``_CFG`` 在 import
    期装配，只改 os.environ 对运行中的进程无效。同步失败只记 ERROR 不回滚——
    文件已是权威值，重启后自然一致，但"改了却没生效"必须留痕。
    """
    os.environ[spec.key] = file_text
    if spec.budget_attr:
        from agentcore.budget import get_budget

        setattr(get_budget(), spec.budget_attr, normalized)
    attr = _GROUP_CONTEXT_ATTRS.get(spec.key)
    if attr:
        from plugins.qq_agent_adapter.group_context import group_context

        descriptor = getattr(type(group_context), attr, None)
        if isinstance(descriptor, property):
            # 动态单例从 env 读属性；测试/显式固定尺寸的实例则更新其固定值。
            fixed_attr = f"_fixed_{attr}"
            if getattr(group_context, fixed_attr, None) is not None:
                setattr(group_context, fixed_attr, normalized)
        else:
            setattr(group_context, attr, normalized)
    if spec.key == "LLM_MODEL":
        try:
            _sync_llm_active(file_text)
        except Exception:
            logger.exception("LLM_MODEL 运行态同步失败（重启后生效）")
    # live=False 的键是启动期装配：文件已改，但进程内对象要到重启才重建。
    # 不能谎报 live——设置页据此提示"重启生效"，用户才知道现在还没变。
    return "live" if spec.live else "boot"


def _sync_llm_active(file_text: str) -> None:
    """把 ``LLM_MODEL`` 的规范文本套到共享 LLMClient 的活跃位上。"""
    from agentcore.llm.client import parse_model_spec
    from agentcore.skills.registry import get_shared_llm_client

    get_shared_llm_client().set_active(parse_model_spec(file_text, allow_key=False))


def redact_model_spec(value: object) -> str:
    """``LLM_MODEL`` 的 ``模型[@端点]`` 展示口径：端点属于 URL 类，不回显。

    L03：LLM_MODEL 允许携带 ``@base_url``，旧实现把整串放进 GET/preview/
    写确认与 recent_events；这里只保留模型名并把端点替换为 ``***``。
    """
    s = str(value if value is not None else "")
    if "@" in s:
        model, _sep, _endpoint = s.rpartition("@")
        return f"{model}@***"
    return s


def masked(value: object, secret: bool = False) -> str:
    """审计用掩码口径：``secret=True``（凭据类键）非空一律 ``***``——secret 键
    的值不得以任何形态（含 ``sk-`` 之外的形态）进响应/确认框/审计；空 secret
    返回空串（专用「未设置」语义，M03），不再伪装成已设置的 ``***``。非 secret
    键超长截断（REVIEW-1b16fa7..9c2d3c1 H2：旧口径只认 ``sk-`` 前缀，
    bocha/tavily/任意 URL 原样漏出）。"""
    if secret:
        if value is None or value == "":
            return ""
        return "***"
    s = str(value if value is not None else "")
    if s.startswith("sk-"):
        return "***"
    return s[:_MASK_MAX]
