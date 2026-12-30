"""数据库备份/恢复。

策略（`strategy=auto`）：
1. **pg_dump**（优先）：完美保真（schema + 数据 + vector 类型）。宿主机没有 pg 客户端时，
   自动改用运行 PG 的容器 `docker exec <container> pg_dump ...`——容器内进程不继承
   宿主机环境变量，密码必须经 `-e PGPASSWORD=...` 显式传入（否则静默降级、必然认证失败）。
2. **JSONL 导出**（兜底）：纯 asyncpg 在单个只读 REPEATABLE READ 事务中读全表写
   gzip JSONL，无外部依赖；恢复默认 `strict` 全有或全无，显式 `merge` 才逐行尽力
   （`ON CONFLICT <主键> DO NOTHING` + 重置序列）。

两者产物都放在 `data/backups/`，按天命名，按保留天数轮转。备份范围是**全部业务表**
（含 `schedules`——用户提醒的持久化完全依赖它，漏掉则恢复后提醒全丢）。

完整性保障（进程中断/磁盘满不应留下「看起来最新」的半截备份）：
- 原子写：先写 `<name>.part`，成功后 `os.replace` 到最终名；
- 校验和：写成功后生成 `<name>.sha256` sidecar；`verify_backup` 做全量校验
  （旧备份无 sidecar 时退化为全量可读性检查）；prune 先删校验失败的文件，
  保留期只对完好的备份计数。

按天 + 轮转意味着：**任何一次事故最多丢一天**，而不是全部。
恢复入口只经由 `scripts/backup_db.py`（需要显式 --yes；.sql.gz 恢复前会自动做一次
pre-restore 快照），避免误触。
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import zlib
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import IO, Literal, TypeGuard

logger = logging.getLogger(__name__)

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover — Windows 无 fcntl，见 _backup_lock 的跨进程降级
    _fcntl = None

try:  # pragma: no cover - 仅 Windows 有 msvcrt
    import msvcrt as _msvcrt
except ImportError:
    _msvcrt = None

DEFAULT_KEEP = 7
DEFAULT_DIR = "data/backups"
# 表清单唯一来源见 agentcore/memory/schema.py：新增表漏登记会让备份/恢复
# 静默丢数据（group_persona 就是这样丢过）。这里保留旧名以兼容测试 monkeypatch。
from agentcore.memory.schema import (  # noqa: E402
    CONFLICT_TARGET,
    DATA_TABLES,
    RESTORE_ORDER,
    SEQUENCE_TABLES,
)

_PGDATA_TABLES = DATA_TABLES
# 恢复顺序：先父表后子表（外键依赖）
_RESTORE_ORDER = RESTORE_ORDER
_SEQ_TABLES = SEQUENCE_TABLES
# ON CONFLICT 的冲突目标 = 各表主键列（user_state/group_persona 主键不是 id）
_CONFLICT_TARGET: dict[str, str] = CONFLICT_TARGET
# M3：恢复时表名/列名要拼进 SQL（值已参数化，标识符没有）——被篡改的备份文件
# 不得借此注入任意 SQL。表名必须在白名单内，列名必须是安全标识符。
_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_BACKUP_LOCK_NAME = ".backup.lock"
_BACKUP_LOCK_EXCL_NAME = ".backup.lock.excl"
_BACKUP_LOCK_STALE_SECONDS = 6 * 3600
_PG_DUMP_TIMEOUT = 300  # 秒；pg_dump 整体超时（stdout 流读完 + 进程退出）


# M57：JSONL 解压大小/单行上限。防止小 gzip 放大成内存/CPU 炸弹；
# 合法备份应远低于这些上限（可用环境变量覆盖以适配超大库）。
def _env_positive_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name) or default)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


_JSONL_MAX_DECOMPRESSED_BYTES = _env_positive_int(
    "AGENT_BACKUP_JSONL_MAX_BYTES", 4 * 1024 * 1024 * 1024
)
_JSONL_MAX_LINE_BYTES = _env_positive_int(
    "AGENT_BACKUP_JSONL_MAX_LINE_BYTES", 4 * 1024 * 1024
)
_JSONL_READ_CHUNK = 1 << 20
_SUPPORTS_DIR_FD = (
    os.name == "posix"
    and hasattr(os, "O_DIRECTORY")
    and os.unlink in os.supports_dir_fd
    and os.open in os.supports_dir_fd
    and os.stat in os.supports_dir_fd
)
_AGE_MAGIC = b"age-encryption.org/v1"
# pg_dump 刻意排除的表（单一事实源，恢复演练 drill_restore.py 同源引用）：
# schema_migrations 是部署元数据而非业务数据——随 dump 恢复会让老备份把账本
# "倒回"过去，启动时误判迁移已应用；排除后由启动期 runner 按当前代码重建账本
# （基线幂等），见 agentcore/memory/migrate.py。
# 统计四表（I2，REVIEW 2026-11-02）"不在备份范围"（agentcore/memory/schema.py）：
# JSONL 路径只遍历 DATA_TABLES，pg_dump 路径若全量导出则两条路径产物不可互换，
# 且 keep 按文件数轮换、目录体积闸门只有 mirror 脚本有，NAS 上会把磁盘吃满。
BACKUP_EXCLUDED_TABLES = (
    "schema_migrations",
    "group_msg_daily",
    "group_word_daily",
    "group_reviews",
    "group_messages_raw",
)


def _backup_encryption() -> tuple[str, str] | None:
    """读取可选备份加密配置，返回 ``(age 可执行文件, recipient)``。

    ``AGENT_BACKUP_ENCRYPT=age`` 才启用；其余空值/off 视为不加密。配置错误一律
    fail-loud——备份是隐私兜底，绝不能因为写错 key 就悄悄落一份明文全库。
    """
    mode = (os.getenv("AGENT_BACKUP_ENCRYPT") or "").strip().lower()
    if mode in {"", "none", "off", "0"}:
        return None
    if mode != "age":
        raise RuntimeError(
            f"AGENT_BACKUP_ENCRYPT={mode!r} 不支持（可选值：空/off/age）"
        )
    recipient = (os.getenv("AGENT_BACKUP_AGE_RECIPIENT") or "").strip()
    if not recipient:
        raise RuntimeError(
            "AGENT_BACKUP_ENCRYPT=age 但未配置 AGENT_BACKUP_AGE_RECIPIENT"
        )
    if any(ch in recipient for ch in "\r\n"):
        raise RuntimeError("AGENT_BACKUP_AGE_RECIPIENT 含换行，拒绝使用")
    age_bin = shutil.which("age")
    if age_bin is None:
        raise RuntimeError(
            "AGENT_BACKUP_ENCRYPT=age 但宿主机没有 age 命令（请先安装 age）"
        )
    return age_bin, recipient


# ---------- 工具探测 ----------
def _pg_container_candidates() -> list[str]:
    """显式配置优先；未配置时兼容新默认容器与改名前的旧容器。"""
    explicit = (os.getenv("PG_CONTAINER") or "").strip()
    if explicit:
        return [explicit]
    return ["yunbot-db-1", "agent-demo-db-1"]


def _container_tool(tool: str) -> tuple[list[str], str] | None:
    if not shutil.which("docker"):
        return None
    for container in _pg_container_candidates():
        try:
            probe = subprocess.run(
                ["docker", "exec", container, "which", tool],
                capture_output=True,
                text=True,
                timeout=20,
            )
        except (subprocess.TimeoutExpired, OSError):
            logger.warning(
                "docker exec 探测 %s 失败/超时（container=%s）",
                tool,
                container,
                exc_info=True,
            )
            continue
        if probe.returncode == 0:
            return (
                ["docker", "exec", "-i", container, tool],
                f"{tool} in container {container}",
            )
    return None


def find_pg_dump() -> tuple[list[str], str] | None:
    """返回 (执行前缀, 说明)。宿主机有 pg_dump 直接用；否则尝试 docker exec。"""
    if shutil.which("pg_dump"):
        return (["pg_dump"], "local pg_dump")
    return _container_tool("pg_dump")


def _dsn_parts(db_url: str) -> dict:
    import urllib.parse as up

    p = up.urlparse(db_url)
    return {
        "host": p.hostname or "127.0.0.1",
        "port": int(p.port or 5432),
        "user": up.unquote(p.username or ""),
        "password": up.unquote(p.password or ""),
        "database": (p.path or "").lstrip("/"),
    }


def _sh_quote(value: str) -> str:
    """POSIX 单引号安全包裹（密码可含任意字符）。"""
    return "'" + value.replace("'", "'\"'\"'") + "'"


def _container_script_wrap(
    prefix: list[str], password: str, args: list[str]
) -> tuple[list[str], str]:
    """容器备份路径：密码经 stdin 注入 ``sh -s`` 脚本，不进 argv。

    M7（REVIEW-1e0f5ae..a0a6bb4）：旧实现 `docker exec -e PGPASSWORD=…` 把密码
    放进 docker CLI 的 argv——宿主机 `/proc/<pid>/cmdline` 对同机其他本地用户
    可读。备份路径的 stdin 空闲，改为 stdin 喂脚本（``export PGPASSWORD=…;
    exec pg_dump <逐项转义的参数>``）：argv 只剩无敏感参数，pg_dump 的 stdout
    仍是备份流。**pg_dump 参数必须整段放脚本内**（逐项 `_sh_quote` 转义）——
    不要改回 `sh -s pg_dump "$@"` 位置参数转发：dash 不把首个 operand 当 $0
    （偏离 POSIX），命令名会混进 "$@" 实测炸 pg_dump（too many arguments）。
    返回 ``(argv, stdin_script)``；非容器路径返回 ``(prefix+args, "")``
    （密码走进程环境变量，本就不经 argv）。
    """
    if not password or not prefix or prefix[0] != "docker":
        return [*prefix, *args], ""
    idx = 2  # 跳过 "docker exec"（可选 flag 归下一个循环处理）
    while idx < len(prefix) and prefix[idx].startswith("-"):
        idx += 1
    # prefix[idx] = 容器名，prefix[idx+1] = 容器内命令（pg_dump）
    inner = prefix[idx + 1] if idx + 1 < len(prefix) else "pg_dump"
    quoted = " ".join(_sh_quote(a) for a in args)
    script = f"export PGPASSWORD={_sh_quote(password)}\nexec {inner} {quoted}\n"
    return [*prefix[:idx], prefix[idx], "sh", "-s"], script


def _with_container_env(prefix: list[str], password: str) -> list[str]:
    """L15：容器内进程不继承宿主机环境变量，PGPASSWORD 必须经 `docker exec -e`
    传进容器。注意 -e 必须放在**容器名之前**（docker exec 的参数），否则会被当成
    容器内命令自己的参数（pg_dump 的 -e 恰好是 --extension，报错极具迷惑性）。
    本机 pg_dump/psql 路径走进程环境变量（见各调用点的 env），原样返回。

    **仅 restore（psql）路径使用**（M7，REVIEW-1e0f5ae..a0a6bb4）：密码确实
    驻留 argv 数秒，这里是有意豁免——psql 的 stdin 被恢复 SQL 流占用，
    「sh -s 由 stdin 注入」不可行；换成容器内 PGPASSFILE 落盘则是把「argv
    秒级驻留」换成「容器文件系统驻留 + 三步失败分支」，不成比例。缓解：
    单用户部署、进程秒级结束。备份路径已改 stdin 注入（见
    _container_script_wrap），此处不要再「顺手统一」。
    """
    if not password or not prefix or prefix[0] != "docker":
        return list(prefix)
    idx = 2  # 跳过 "docker exec"
    while idx < len(prefix) and prefix[idx].startswith("-"):
        idx += 1
    return [*prefix[:idx], "-e", f"PGPASSWORD={password}", *prefix[idx:]]


# ---------- 备份 ----------
def _claim_part(part: Path) -> bool:
    """原子占位：用 O_CREAT|O_EXCL 创建 0600 的 ``.part``。"""
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(part, flags, 0o600)
    except FileExistsError:
        return False
    try:
        _fchmod_0600(fd, part)
    finally:
        os.close(fd)
    return True


def _backup_path(out_dir: Path, tag: str, suffix: str) -> Path:
    """按天命名；同日第二次起加唯一后缀，绝不覆盖已有备份。

    M55：仅检查最终路径是否存在会与并发备份竞态（两者选到同一文件名）。
    这里用 ``.part`` 的 O_CREAT|O_EXCL 原子占位来认领文件名；最终文件在
    备份成功后由 ``os.replace`` 原子落地，失败时调用方清理 ``.part``。
    """
    day = time.strftime("%Y-%m-%d")
    base = out_dir / f"{tag}-{day}{suffix}"

    def _try_claim(candidate: Path) -> bool:
        part = Path(f"{candidate}.part")
        if candidate.exists() or part.exists():
            return False
        if not _claim_part(part):
            return False
        if candidate.exists():  # 极窄竞态：占位期间最终文件被别的进程落地
            with contextlib.suppress(OSError):
                part.unlink()
            return False
        return True

    if _try_claim(base):
        return base
    stamp = time.strftime("%Y-%m-%d-%H%M%S")
    n = 1
    while True:
        candidate = out_dir / f"{tag}-{stamp}-{n}{suffix}"
        if _try_claim(candidate):
            return candidate
        n += 1


def _fchmod_0600(fd: int, path: Path) -> None:
    """把已打开文件收敛到 0600；Windows 无 fchmod 时退回 chmod（失败静默）。"""
    try:
        fchmod = getattr(os, "fchmod", None)
        if fchmod is not None:
            fchmod(fd, 0o600)
        else:
            os.chmod(path, 0o600)
    except (OSError, AttributeError):
        # Windows 无 POSIX 权限语义（只读位除外）：别让备份因此失败
        logger.debug("backup: fchmod 0600 skipped for %s", path, exc_info=True)


def _open_part_0600(part: Path) -> IO[bytes]:
    """创建（或截断）``.part`` 并**保证** 0600，返回二进制写句柄。

    C1（REVIEW 2026-11-02）：``Path.touch(mode=0o600)`` 只对**不存在的**文件生效——
    exist_ok=True 时它先 ``os.utime`` 成功就返回，陈旧 ``.part``（硬 kill / 旧版本
    留下的，prune 只清 6 小时以上的）带着 0644 会被原样保留；随后 ``gzip.open(part,
    "wb") 内部是 builtins.open(filename, mode)、不传 mode，截断也不改权限位。
    于是整个 dump 窗口（624MB 库是分钟级）里全量聊天记录对同机其它本地用户可读。
    同文件 :678 的 JSONL 路径与两个 sidecar 也各有一次同类窗口。

    用 os.open(..., 0o600) + os.fchmod 把模式写死：新文件创建即 0600，
    陈旧文件在这一步就修好，不依赖「文件恰好不存在」这个前提。
    """
    fd = os.open(
        part,
        os.O_WRONLY
        | os.O_CREAT
        | os.O_TRUNC
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0),
        0o600,
    )
    _fchmod_0600(fd, part)
    return os.fdopen(fd, "wb")


def _harden(path: Path) -> None:
    """备份含全部聊天记录/人格数据，落盘即收紧为仅属主可读写（0600，M5）。

    Windows 无 POSIX 权限语义：chmod 可能无效或抛错，静默跳过。
    """
    try:
        os.chmod(path, 0o600)
    except OSError:
        logger.debug("backup: chmod 0600 skipped for %s", path, exc_info=True)


def _harden_dir(path: Path) -> None:
    """备份目录收紧到 0700（M51：目录内文件即使短暂松权限也不被同机他人列/读）。"""
    try:
        os.chmod(path, 0o700)
    except OSError:
        logger.debug("backup: dir chmod 0700 skipped for %s", path, exc_info=True)


def _copy2_0600(src: Path, dst: Path) -> None:
    """同目录唯一临时文件复制，失败时保留旧副本。"""
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{dst.name}.", suffix=".tmp", dir=dst.parent
    )
    tmp = Path(tmp_name)
    try:
        try:
            _fchmod_0600(fd, tmp)
        finally:
            os.close(fd)
        shutil.copy2(src, tmp)
        with open(tmp, "rb") as fh:
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_checksum(path: Path) -> None:
    """写 `<name>.sha256` sidecar（hex 摘要），供 verify / 异地核对（M6）。"""
    sidecar = Path(f"{path}.sha256")
    tmp = Path(f"{sidecar}.part")
    # C1（REVIEW 2026-11-02）：sidecar 也要创建即 0600（原 write_text 走 umask 落 0644）
    with _open_part_0600(tmp) as fh:
        fh.write((_sha256_file(path) + "\n").encode("utf-8"))
    os.replace(tmp, sidecar)


async def _current_schema_version(db_url: str) -> str | None:
    """备份时记录 schema 版本，供恢复前做"备份比代码新"的守卫。"""
    import asyncpg

    conn = await asyncpg.connect(db_url)
    try:
        exists = await conn.fetchval(
            "SELECT to_regclass('schema_migrations') IS NOT NULL"
        )
        if not exists:
            return None
        return await conn.fetchval("SELECT max(version) FROM schema_migrations")
    finally:
        await conn.close()


def _schema_sidecar_path(path: Path) -> Path:
    """sidecar 的规范路径：加密备份按**解密后的名字**命名。

    ``a.sql.gz.age`` 的 sidecar 是 ``a.sql.gz.schema.json``——restore 只接受
    解密出的 ``a.sql.gz``，按 ``f"{path}.schema.json"`` 命名会得到
    ``a.sql.gz.age.schema.json``，解密后永远读不到，版本守卫静默失效
    （REVIEW-ee39c8e..e55cab5 M2）。
    """
    name = path.name[: -len(".age")] if path.name.endswith(".age") else path.name
    return path.with_name(name + ".schema.json")


def _write_schema_sidecar(path: Path, version: str) -> None:
    sidecar = _schema_sidecar_path(path)
    tmp = Path(f"{sidecar}.part")
    # C1（REVIEW 2026-11-02）：同上，创建即 0600（内容只有版本号，impact 低但口径统一）
    with _open_part_0600(tmp) as fh:
        fh.write(
            (
                json.dumps({"schema_version": version, "created": time.time()}) + "\n"
            ).encode("utf-8")
        )
    os.replace(tmp, sidecar)
    _harden(sidecar)


def _schema_sidecar_candidates(path: Path) -> list[Path]:
    """读取顺序：规范名 → 旧加密名（<file>.age.schema.json）→ 旧通用名。

    旧加密备份的 sidecar 落在 ``a.sql.gz.age.schema.json``；用户解密出
    ``a.sql.gz`` 后只有这条历史命名能找到版本信息。
    """
    candidates = [_schema_sidecar_path(path), Path(f"{path}.age.schema.json")]
    legacy = Path(f"{path}.schema.json")
    if legacy not in candidates:
        candidates.append(legacy)
    return candidates


def _read_schema_sidecar(path: Path) -> str | None:
    """读 backup 的 schema 版本；没有 sidecar 返回 None（旧备份）。

    存在但损坏/字段不合法时 **raise**：restore 是覆盖性操作，读不到版本就
    无法判断"备份比代码新"，静默跳过等于把版本守卫关掉（L4）。
    """
    sidecar = None
    for candidate in _schema_sidecar_candidates(path):
        try:
            st = candidate.lstat()
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            sidecar = candidate
            break
        if stat.S_ISLNK(st.st_mode):
            raise RuntimeError(
                f"备份的 schema sidecar 是符号链接，拒绝读取：{candidate}"
            )
    if sidecar is None:
        return None
    try:
        fd, _st = open_regular_readonly(sidecar)
    except OSError as exc:
        raise RuntimeError(f"备份的 schema sidecar 无法解析：{sidecar}") from exc
    try:
        with os.fdopen(fd, encoding="utf-8") as fh:
            data = json.loads(fh.read(1 << 20))
    except (OSError, ValueError, UnicodeError) as exc:
        raise RuntimeError(f"备份的 schema sidecar 无法解析：{sidecar}") from exc
    version = data.get("schema_version") if isinstance(data, dict) else None
    if isinstance(version, str) and version.isdigit():
        return version
    raise RuntimeError(f"备份的 schema sidecar 缺少合法的 schema_version：{sidecar}")


# ---------- 普通文件安全打开 / 内容身份 / 校验删除（M51/M52） ----------
class BackupIdentityChanged(RuntimeError):
    """备份文件在身份校验之后发生了变化。"""


def open_regular_readonly(
    path: str | os.PathLike[str] | None = None,
    *,
    dir_fd: int | None = None,
    name: str | None = None,
) -> tuple[int, os.stat_result]:
    """以 O_RDONLY|O_NOFOLLOW 打开普通文件并校验打开前后是同一 inode。

    ``lstat`` 要求 S_ISREG（符号链接/目录/设备一律拒绝），随后 open 带
    O_NOFOLLOW（Windows 无此常量时退化为 lstat+身份比较），fstat 再确认
    dev/ino 未变，避免检查与打开之间的替换。
    """
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    binary = getattr(os, "O_BINARY", 0)
    if dir_fd is not None:
        assert name is not None
        try:
            lst = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        except OSError:
            raise
        if not stat.S_ISREG(lst.st_mode):
            raise OSError(errno.ELOOP, "not a regular file", name)
        fd = os.open(name, os.O_RDONLY | nofollow | binary, dir_fd=dir_fd)
    else:
        assert path is not None
        p = os.fspath(path)
        lst = os.lstat(p)
        if not stat.S_ISREG(lst.st_mode):
            raise OSError(errno.ELOOP, "not a regular file", p)
        fd = os.open(p, os.O_RDONLY | nofollow | binary)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (
            st.st_dev,
            st.st_ino,
        ) != (lst.st_dev, lst.st_ino):
            raise OSError(errno.ESTALE, "file changed while opening")
    except BaseException:
        os.close(fd)
        raise
    return fd, st


def _sha256_fd(fd: int) -> str:
    h = hashlib.sha256()
    os.lseek(fd, 0, os.SEEK_SET)
    while True:
        chunk = os.read(fd, 1 << 20)
        if not chunk:
            break
        h.update(chunk)
    os.lseek(fd, 0, os.SEEK_SET)
    return h.hexdigest()


def file_identity_from_fd(fd: int, st: os.stat_result | None = None) -> str:
    """内容绑定的文件身份：inode 元数据 + 全量 SHA-256（M52）。

    不把 ``st_ctime`` 当内容变更时间（Windows 上它是创建时间）；同大小原地
    改写并恢复 mtime 会改变摘要，从而让确认值/下载票据/删除校验/verify 缓存
    全部失效。
    """
    if st is None:
        st = os.fstat(fd)
    digest = _sha256_fd(fd)
    return ":".join(
        str(value)
        for value in (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, digest)
    )


def file_identity(path: str | os.PathLike[str]) -> str:
    fd, st = open_regular_readonly(path)
    try:
        return file_identity_from_fd(fd, st)
    finally:
        os.close(fd)


def _sha256_stream(stream) -> str:
    h = hashlib.sha256()
    while True:
        chunk = stream.read(1 << 20)
        if not chunk:
            break
        h.update(chunk)
    return h.hexdigest()


def _backup_sidecar_paths(path: Path) -> list[Path]:
    out: list[Path] = [Path(f"{path}.sha256")]
    for candidate in _schema_sidecar_candidates(path):
        if candidate not in out:
            out.append(candidate)
    return out


@contextlib.contextmanager
def _backup_lock(out_dir: Path):
    """备份全程互斥（L13）：cron 与手动同时跑会交叉写坏同一当日文件。

    LOCK_NB：拿不到锁直接报「已有备份在运行」，绝不排队——排队的备份做完时，
    前一个的 prune 可能已把它刚写的当日文件轮转掉。M55：Windows 无 fcntl 时
    用 msvcrt.locking；若连 msvcrt 都不可用（或测试模拟）退回 O_CREAT|O_EXCL
    锁文件 + 过期清理，保证嵌套/跨进程仍有互斥。
    """
    out_dir = Path(out_dir)
    if _fcntl is not None:
        lock_path = out_dir / _BACKUP_LOCK_NAME
        fd = os.open(
            lock_path,
            os.O_CREAT
            | os.O_WRONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_BINARY", 0),
            0o600,
        )
        try:
            try:
                _fcntl.flock(fd, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
            except OSError:
                raise RuntimeError(f"已有备份在运行（拿不到 {lock_path}）") from None
            try:
                yield
            finally:
                _fcntl.flock(fd, _fcntl.LOCK_UN)
        finally:
            os.close(fd)
        return
    if _msvcrt is not None:
        lock_path = out_dir / _BACKUP_LOCK_NAME
        fd = os.open(
            lock_path,
            os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0),
            0o600,
        )
        try:
            try:
                if os.fstat(fd).st_size == 0:
                    os.write(fd, b"\0")
                os.lseek(fd, 0, os.SEEK_SET)
                _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)  # pyright: ignore[reportAttributeAccessIssue]
            except OSError:
                raise RuntimeError(f"已有备份在运行（拿不到 {lock_path}）") from None
            try:
                yield
            finally:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)  # pyright: ignore[reportAttributeAccessIssue]
                except OSError:
                    logger.debug("backup lock: msvcrt unlock failed", exc_info=True)
        finally:
            os.close(fd)
        return
    # 无 fcntl/msvcrt：O_CREAT|O_EXCL 锁文件（非阻塞 + 过期清理）
    lock_path = out_dir / _BACKUP_LOCK_EXCL_NAME
    acquired = False
    for attempt in range(2):
        try:
            fd = os.open(
                lock_path,
                os.O_CREAT
                | os.O_EXCL
                | os.O_WRONLY
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_BINARY", 0),
                0o600,
            )
        except FileExistsError:
            try:
                age = time.time() - lock_path.lstat().st_mtime
            except OSError:
                continue
            if age > _BACKUP_LOCK_STALE_SECONDS and attempt == 0:
                with contextlib.suppress(OSError):
                    lock_path.unlink()
                continue
            raise RuntimeError(f"已有备份在运行（拿不到 {lock_path}）") from None
        try:
            os.write(fd, f"{os.getpid()} {time.time()}\n".encode("ascii"))
        finally:
            os.close(fd)
        acquired = True
        break
    if not acquired:
        raise RuntimeError(f"已有备份在运行（拿不到 {lock_path}）")
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            lock_path.unlink()


async def backup_database(
    db_url: str,
    out_dir: str | Path = DEFAULT_DIR,
    *,
    keep: int = DEFAULT_KEEP,
    strategy: str = "auto",
    tag: str = "yunbot",
    mirror_dir: str | Path | None = None,
) -> dict:
    """做一次备份，返回 {path, strategy, bytes, pruned, mirrored, mirror_path}。

    mirror_dir 给定时，会在本地备份成功后再复制一份到该目录（异地/另一块盘），
    并按同样的 keep 轮转。镜像失败**不算本地备份失败**，但会在结果里标
    `mirrored=False` 并 error 级告警——否则用户会以为有异地副本而实际没有。
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    _harden_dir(out)
    encryption = _backup_encryption()
    if encryption and strategy == "jsonl":
        raise RuntimeError(
            "AGENT_BACKUP_ENCRYPT=age 仅支持 pg_dump 备份（JSONL 不回退、不加密）"
        )

    with _backup_lock(out):
        result = None
        if strategy in ("auto", "pg_dump"):
            try:
                result = await _backup_pg_dump(db_url, out, tag, encryption=encryption)
            except RuntimeError:
                if strategy == "pg_dump" or encryption:
                    # 加密请求下绝不回退 JSONL：那会悄悄落一份明文全库
                    raise
                # auto：pg_dump 失败回退 JSONL（原因已带 stderr 尾部记录在案）
                logger.warning(
                    "pg_dump failed, falling back to JSONL export", exc_info=True
                )
            if result is None:
                if encryption:
                    raise RuntimeError(
                        "AGENT_BACKUP_ENCRYPT=age 需要 pg_dump（宿主机与容器都没有）"
                    )
                if strategy == "pg_dump":
                    raise RuntimeError("pg_dump 不可用（宿主机与容器都没有）")
        if result is None:
            result = await _backup_jsonl(db_url, out, tag)

        # M（REVIEW-a604023..679c9b3）：prune 内部对每份备份全量 gunzip + 逐行
        # json.loads + 整份 SHA256，同步跑会停摆事件循环（实测 2.16s/41MB）→ 移入线程
        pruned = await asyncio.to_thread(prune_backups, out, keep, tag)
        result["pruned"] = pruned

        # schema 版本 sidecar 必须在镜像之前写：异地副本要带同一份守卫信息
        try:
            schema_version = await _current_schema_version(db_url)
        except Exception:
            logger.warning(
                "backup: schema version probe failed; restore guard unavailable",
                exc_info=True,
            )
        else:
            if schema_version:
                _write_schema_sidecar(Path(result["path"]), schema_version)
                result["schema_version"] = schema_version
        logger.info(
            "backup: %s (%s, %.1f KB), pruned=%s",
            result["path"],
            result["strategy"],
            result["bytes"] / 1024,
            pruned,
        )

        if mirror_dir:
            mirrored, mirror_path = await asyncio.to_thread(
                _mirror_backup, Path(result["path"]), Path(mirror_dir), keep, tag
            )
            result["mirrored"] = mirrored
            result["mirror_path"] = mirror_path
    return result


def _mirror_backup(
    src: Path, mirror_dir: Path, keep: int, tag: str = "yunbot"
) -> tuple[bool, str | None]:
    """把备份复制到镜像目录并轮转。返回 (是否成功, 目标路径)。"""
    try:
        mirror_dir.mkdir(parents=True, exist_ok=True)
        _harden_dir(mirror_dir)
        dst = mirror_dir / src.name
        _copy2_0600(src, dst)
        # M（REVIEW-a604023..679c9b3）：sidecar 校验和必须同镜像——
        # 否则异地副本永久 checksum="missing"，无法识别"gzip 合法但内容被改"
        sidecar = src.with_name(src.name + ".sha256")
        if sidecar.is_file():
            _copy2_0600(sidecar, mirror_dir / sidecar.name)
        else:
            logger.warning("源备份缺少 .sha256 sidecar，镜像副本将无法校验：%s", src)
        schema_sidecar = _schema_sidecar_path(src)
        if schema_sidecar.is_file():
            _copy2_0600(schema_sidecar, mirror_dir / schema_sidecar.name)
        prune_backups(mirror_dir, keep, tag=tag)
        logger.info("backup mirrored: %s", dst)
        return True, str(dst)
    except Exception:
        logger.error(
            "备份镜像失败（%s → %s）：本地备份成功，但异地副本未更新，请检查该路径是否挂载/可写",
            src,
            mirror_dir,
            exc_info=True,
        )
        return False, None


def _pump_pg_dump_stdout(proc, part, age_stdin: IO[bytes] | None = None) -> None:
    # 注意：不能把 GzipFile 直接交给 subprocess（它只用底层 fd，会绕过压缩层）。
    # 这里流式读取子进程输出并压缩写入，避免整份 dump 进内存。
    # 加密时压缩流直接喂进 age 的 stdin：明文 SQL 不落盘。
    # L12：``part`` 传已用 O_NOFOLLOW 打开的句柄，不再按路径重新 open（防 symlink 替换）。
    assert proc.stdout is not None
    if age_stdin is not None:
        with gzip.GzipFile(fileobj=age_stdin, mode="wb") as fh:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
        return
    close_fh = False
    if isinstance(part, (str, os.PathLike)):
        part_fh = _open_part_0600(Path(part))
        close_fh = True
    else:
        part_fh = part
    try:
        with gzip.GzipFile(fileobj=part_fh, mode="wb") as fh:
            # .part 阶段含全量聊天记录：创建即 0600（080_harden 只在改名后跑）
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
    finally:
        if close_fh:
            part_fh.close()


def _stderr_tail(err_fh, limit: int = 800) -> str:
    """只读取 stderr 临时文件末尾 limit 字节（M56：不再全量读入内存）。"""
    try:
        err_fh.seek(0, os.SEEK_END)
        size = err_fh.tell()
        start = max(0, size - limit)
        err_fh.seek(start, os.SEEK_SET)
        data = err_fh.read(limit)
    except (OSError, ValueError, AttributeError, TypeError):
        try:
            err_fh.seek(0, os.SEEK_END)
            size = err_fh.tell()
            err_fh.seek(max(0, size - limit), os.SEEK_SET)
            data = err_fh.read()
        except (OSError, ValueError, AttributeError, TypeError):
            return ""
    if isinstance(data, bytes):
        return data[-limit:].decode("utf-8", "replace").strip()
    return str(data)[-limit:].strip()


def _pg_dump_rest_args(p: dict) -> list[str]:
    """pg_dump 的连接/过滤参数（不含工具前缀）。

    ``schema_migrations`` 是部署元数据而非业务数据：它随 dump 恢复会让老备份
    把账本"倒回"过去，启动时误判迁移已应用。排除后由启动期 runner 按当前代码
    重建账本（基线幂等），见 agentcore/memory/migrate.py。
    """
    return [
        "-h",
        p["host"],
        "-p",
        str(p["port"]),
        "-U",
        p["user"],
        "--no-owner",
        "--no-privileges",
        "--clean",
        "--if-exists",
        *(f"--exclude-table={t}" for t in BACKUP_EXCLUDED_TABLES),
        p["database"],
    ]


async def _backup_pg_dump(
    db_url: str,
    out: Path,
    tag: str,
    *,
    encryption: tuple[str, str] | None = None,
) -> dict | None:
    spec = find_pg_dump()
    if spec is None:
        return None
    prefix, desc = spec
    p = _dsn_parts(db_url)
    path = _backup_path(out, tag, ".sql.gz.age" if encryption else ".sql.gz")
    part = Path(f"{path}.part")
    # C1（REVIEW 2026-11-02）：touch(mode=0o600) 修不了陈旧 .part 的权限位，
    # 且 gzip.open 不传 mode；改用 _open_part_0600 把模式写死（见该函数 docstring）
    # L12/M51：只打开一次，后续 gzip/age 都写同一句柄，不再按路径重开。
    part_fh = _open_part_0600(part)
    env = dict(os.environ)
    if p["password"]:
        env["PGPASSWORD"] = p["password"]
    rest = _pg_dump_rest_args(p)
    cmd, stdin_script = _container_script_wrap(prefix, p["password"], rest)
    # L14：stderr 落临时文件而不是 PIPE——无人读的 PIPE 塞满（>64KB）会永久挂起；
    # stdout 抽水整体包 asyncio.wait_for，pg_dump 卡死时能超时杀掉并把 stderr
    # 尾部带进异常消息。
    loop = asyncio.get_running_loop()
    proc: subprocess.Popen | None = None
    age_proc: subprocess.Popen | None = None
    returncode: int | None = None

    def _abort() -> None:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()
        if age_proc is not None and age_proc.poll() is None:
            age_proc.kill()
            age_proc.wait()

    try:
        with tempfile.TemporaryFile() as err_fh, tempfile.TemporaryFile() as age_err_fh:
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=err_fh,
                    env=env,
                    stdin=subprocess.PIPE if stdin_script else None,
                )
            except BaseException:
                part_fh.close()
                part.unlink(missing_ok=True)
                raise
            try:
                if encryption is not None:
                    age_bin, recipient = encryption
                    try:
                        # --recipient= 形式：recipient 由管理员配置，不能变成额外 argv
                        age_proc = subprocess.Popen(
                            [age_bin, f"--recipient={recipient}"],
                            stdin=subprocess.PIPE,
                            stdout=part_fh,
                            stderr=age_err_fh,
                        )
                    except BaseException:
                        _abort()
                        part_fh.close()
                        part.unlink(missing_ok=True)
                        raise

                if stdin_script:
                    # M7：注入脚本很小（<PIPE 缓冲），写完即关、不依赖 pg_dump 消费
                    stdin = proc.stdin
                    assert stdin is not None  # 由上面的 stdin= 参数保证
                    try:
                        stdin.write(stdin_script.encode("utf-8"))
                        stdin.close()
                    except (BrokenPipeError, OSError):
                        logger.warning(
                            "backup: 容器 pg_dump stdin 注入失败（进程提前退出）"
                        )
                        with contextlib.suppress(Exception):
                            stdin.close()
                try:
                    await asyncio.wait_for(
                        loop.run_in_executor(
                            None,
                            _pump_pg_dump_stdout,
                            proc,
                            part_fh,
                            age_proc.stdin if age_proc is not None else None,
                        ),
                        timeout=_PG_DUMP_TIMEOUT,
                    )
                except TimeoutError:
                    _abort()
                    raise RuntimeError(
                        f"pg_dump 超时（>{_PG_DUMP_TIMEOUT}s），已终止："
                        f"{_stderr_tail(err_fh)}"
                    ) from None
                if age_proc is not None:
                    assert age_proc.stdin is not None
                    with contextlib.suppress(OSError, ValueError):
                        age_proc.stdin.close()
                    try:
                        age_code = age_proc.wait(timeout=60)
                    except subprocess.TimeoutExpired:
                        _abort()
                        raise RuntimeError("age 退出超时，已终止") from None
                    if age_code != 0:
                        _abort()
                        raise RuntimeError(
                            f"age 加密失败（退出码 {age_code}）：{_stderr_tail(age_err_fh)}"
                        )
                try:
                    returncode = proc.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    _abort()
                    raise RuntimeError(
                        f"pg_dump 退出超时，已终止：{_stderr_tail(err_fh)}"
                    ) from None
            except RuntimeError:
                _abort()
                if not part_fh.closed:
                    part_fh.close()
                part.unlink(missing_ok=True)
                raise
            except Exception:
                _abort()
                if not part_fh.closed:
                    part_fh.close()
                part.unlink(missing_ok=True)
                if encryption is not None:
                    # 已承诺加密就绝不回退明文 JSONL；把 age/pg_dump 的 stderr 带出去
                    raise RuntimeError(
                        "加密备份流写入失败："
                        f"{_stderr_tail(age_err_fh) or _stderr_tail(err_fh) or 'stream error'}"
                    ) from None
                logger.exception("pg_dump 执行异常，回退 JSONL 导出")
                return None
            if returncode != 0:
                if not part_fh.closed:
                    part_fh.close()
                part.unlink(missing_ok=True)
                raise RuntimeError(
                    f"pg_dump 退出码 {returncode}：{_stderr_tail(err_fh)}"
                )
    finally:
        if not part_fh.closed:
            part_fh.close()
    os.replace(part, path)  # M6：原子改名，绝不留半截文件顶着最终名
    _harden(path)
    _write_checksum(path)
    return {
        "path": str(path),
        "strategy": f"{desc} + age" if encryption else desc,
        "bytes": path.stat().st_size,
    }


def _serialize_rows(table: str, records) -> str:
    """把一批行序列化成 JSONL 文本（CPU 密集，供 to_thread 调用）。"""
    parts = []
    for r in records:
        parts.append(
            json.dumps(
                {"table": table, "row": _jsonable(dict(r))},
                ensure_ascii=False,
            )
            + "\n"
        )
    return "".join(parts)


_JSONL_BATCH_ROWS = 500  # 每批序列化行数：控制内存峰值，同时避免线程调度过碎


async def _iter_table_jsonl(conn, table: str, batch_rows: int = _JSONL_BATCH_ROWS):
    """按批产出该表的 JSONL 文本与行数：游标读取（不整表进内存）+ 线程内序列化。

    M（REVIEW-a604023..679c9b3）：原实现 `await conn.fetch("SELECT * FROM t")` 把整表
    读进内存再逐行 dumps——大表下既是内存峰值也是事件循环停摆来源。改为游标流式，
    每 `batch_rows` 行交给 to_thread 序列化一次。
    """
    batch: list = []
    async for record in conn.cursor(f"SELECT * FROM {table}"):  # noqa: S608 — 表名为本模块常量
        batch.append(record)
        if len(batch) >= batch_rows:
            yield await asyncio.to_thread(_serialize_rows, table, batch), len(batch)
            batch = []
    if batch:
        yield await asyncio.to_thread(_serialize_rows, table, batch), len(batch)


async def _backup_jsonl(db_url: str, out: Path, tag: str) -> dict:
    import asyncpg

    path = _backup_path(out, tag, ".jsonl.gz")
    part = Path(f"{path}.part")
    # C1（REVIEW 2026-11-02）：同上（JSONL 路径原来靠 touch，陈旧 .part 漏修）
    # L12/M51：用同一 0600 句柄写 gzip，避免 .part 窗口按路径重开被 symlink 替换。
    part_fh = _open_part_0600(part)
    conn = None
    rows_total = 0
    try:
        conn = await asyncpg.connect(db_url)
        # 单连接、单只读 RR 事务：PostgreSQL 在第一条 SELECT 时固定快照，
        # 后续表即使被其他事务提交也仍读到同一时间点，避免跨表前后不一致。
        async with conn.transaction(readonly=True, isolation="repeatable_read"):
            with gzip.GzipFile(fileobj=part_fh, mode="wb") as fh:
                fh.write(
                    (
                        json.dumps(
                            {
                                "__meta__": {
                                    "created": time.time(),
                                    "tables": list(_PGDATA_TABLES),
                                }
                            }
                        )
                        + "\n"
                    ).encode("utf-8")
                )
                for table in _PGDATA_TABLES:
                    async for chunk, n in _iter_table_jsonl(conn, table):
                        fh.write(chunk.encode("utf-8"))
                        rows_total += n
    except BaseException:
        if not part_fh.closed:
            part_fh.close()
        part.unlink(missing_ok=True)
        raise
    finally:
        if conn is not None:
            await conn.close()
        if not part_fh.closed:
            part_fh.close()
    os.replace(part, path)
    _harden(path)
    _write_checksum(path)
    return {
        "path": str(path),
        "strategy": "asyncpg jsonl",
        "bytes": path.stat().st_size,
        "rows": rows_total,
    }


def _jsonable(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if hasattr(v, "isoformat"):
            out[k] = {"__type__": "datetime", "value": v.isoformat()}
        else:
            out[k] = v
    return out


def _unjsonable(row: dict, *, strict: bool = False) -> dict:
    """JSONL 里的标记字段还原成 Python 类型（asyncpg 需要 datetime 而不是 str）。"""
    out = {}
    for k, v in row.items():
        if isinstance(v, dict) and v.get("__type__") == "datetime":
            try:
                out[k] = datetime.fromisoformat(v["value"])
            except (KeyError, TypeError, ValueError) as exc:
                if strict:
                    raise ValueError(
                        f"restore: invalid datetime for column {k}"
                    ) from exc
                logger.warning("restore: unparseable datetime for column %s", k)
                out[k] = None
        else:
            out[k] = v
    return out


def _backup_tags(tag: str) -> tuple[str, ...]:
    """新 tag 兼容改名前的备份；显式旧 tag 与自定义 tag 仍只匹配自身。"""
    if tag == "yunbot":
        return ("yunbot", "agent-demo")
    return (tag,)


def list_backups(out_dir: str | Path = DEFAULT_DIR, tag: str = "yunbot") -> list[dict]:
    out = Path(out_dir)
    if not out.is_dir():
        return []
    items = []
    seen: set[Path] = set()
    for prefix in _backup_tags(tag):
        for p in sorted(out.glob(f"{prefix}-*")):
            if p in seen:
                continue
            seen.add(p)
            if not (p.name.endswith(".gz") or p.name.endswith(".age")):
                continue  # .sha256 / .schema.json / .part 不算备份
            try:
                st = p.lstat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                logger.warning("backup: 跳过非普通文件（符号链接/目录等）：%s", p.name)
                continue
            if p.name.endswith(".sql.gz.age"):
                kind = "pg_dump_encrypted"
            elif p.name.endswith(".sql.gz"):
                kind = "pg_dump"
            else:
                kind = "jsonl"
            items.append(
                {
                    "path": str(p),
                    "name": p.name,
                    "bytes": st.st_size,
                    "mtime": st.st_mtime,
                    "kind": kind,
                }
            )
    return sorted(items, key=lambda i: i["mtime"], reverse=True)


class JsonlLimitError(ValueError):
    """JSONL 解压总字节/单行超过安全上限。"""


def _iter_jsonl_lines_stream(stream) -> Iterator[bytes]:
    """分块读取 gzip 解压流并逐行产出（不含换行），受总字节/单行上限约束。

    M57：不再用 ``gzip.open(..., "rt")`` 的 readline 无界累积；每次最多读
    ``_JSONL_READ_CHUNK``，超限立即抛 JsonlLimitError（caller 判 corrupt）。
    """
    total = 0
    buf = b""
    while True:
        chunk = stream.read(_JSONL_READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > _JSONL_MAX_DECOMPRESSED_BYTES:
            raise JsonlLimitError(
                f"JSONL 解压总大小超过上限 {_JSONL_MAX_DECOMPRESSED_BYTES} 字节"
            )
        buf += chunk
        while True:
            nl = buf.find(b"\n")
            if nl == -1:
                break
            line = buf[:nl]
            buf = buf[nl + 1 :]
            if len(line) > _JSONL_MAX_LINE_BYTES:
                raise JsonlLimitError(
                    f"JSONL 单行超过上限 {_JSONL_MAX_LINE_BYTES} 字节"
                )
            yield line
        if len(buf) > _JSONL_MAX_LINE_BYTES:
            raise JsonlLimitError(f"JSONL 单行超过上限 {_JSONL_MAX_LINE_BYTES} 字节")
    if buf:
        if len(buf) > _JSONL_MAX_LINE_BYTES:
            raise JsonlLimitError(f"JSONL 单行超过上限 {_JSONL_MAX_LINE_BYTES} 字节")
        yield buf


def _iter_jsonl_file_lines(path: Path) -> Iterator[bytes]:
    """安全打开（拒绝 symlink）并流式产出 JSONL 行。"""
    fd, _st = open_regular_readonly(path)
    raw = os.fdopen(fd, "rb")
    try:
        with gzip.GzipFile(fileobj=raw, mode="rb") as gz:
            yield from _iter_jsonl_lines_stream(gz)
    finally:
        raw.close()


def verify_backup(path: str | Path) -> dict:
    """全量校验一份备份，返回 ``ok/kind/status/checksum/tables/error``。

    ``status`` 区分 ``ok``、``corrupt``（已证明损坏）与 ``unreadable``
    （瞬时 I/O/权限/介质错误）。prune 只能删除前者，后者必须保留并告警。
    """
    p = Path(path)
    if p.name.endswith(".sql.gz.age"):
        kind = "pg_dump_encrypted"
    elif p.name.endswith(".sql.gz"):
        kind = "pg_dump"
    else:
        kind = "jsonl"
    tables: dict[str, int] = {}
    error = None
    status = "ok"
    try:
        lst = p.lstat()
        if not stat.S_ISREG(lst.st_mode):
            return {
                "ok": False,
                "kind": kind,
                "status": "corrupt",
                "checksum": "missing",
                "error": "备份路径不是普通文件（拒绝符号链接/目录）",
            }
    except OSError as exc:
        return {
            "ok": False,
            "kind": kind,
            "status": "unreadable",
            "checksum": "missing",
            "error": f"{type(exc).__name__}: {exc}"[:300],
        }
    try:
        if kind == "jsonl":
            with gzip.open(p, "rb") as fh:
                for raw_line in _iter_jsonl_lines_stream(fh):
                    line = raw_line.decode("utf-8").strip()
                    if not line:
                        continue
                    rec = json.loads(line)
                    if not isinstance(rec, dict) or "__meta__" in rec:
                        continue
                    name = str(rec.get("table") or "<unknown>")
                    tables[name] = tables.get(name, 0) + 1
        elif kind == "pg_dump_encrypted":
            with open(p, "rb") as fh:
                head = fh.read(len(_AGE_MAGIC))
            if head != _AGE_MAGIC:
                error = "不是有效的 age 密文（缺少 age-encryption.org/v1 头）"
                status = "corrupt"
        else:
            with gzip.open(p, "rb") as fh:
                while fh.read(1 << 20):
                    pass
    except (
        gzip.BadGzipFile,
        EOFError,
        zlib.error,
        json.JSONDecodeError,
        UnicodeError,
        JsonlLimitError,
        RecursionError,
    ) as exc:
        error = f"{type(exc).__name__}: {exc}"[:300]
        status = "corrupt"
    except MemoryError as exc:
        error = f"{type(exc).__name__}: {exc}"[:300]
        status = "unreadable"
    except OSError as exc:
        error = f"{type(exc).__name__}: {exc}"[:300]
        status = "unreadable"
    except ValueError as exc:
        error = f"{type(exc).__name__}: {exc}"[:300]
        status = "corrupt"

    checksum = "missing"
    if error is None:
        sidecar = Path(f"{p}.sha256")
        try:
            sst = sidecar.lstat()
            if not stat.S_ISREG(sst.st_mode):
                return {
                    "ok": False,
                    "kind": kind,
                    "status": "unreadable",
                    "checksum": "unreadable",
                    "error": "sha256 sidecar 不是普通文件（拒绝符号链接）",
                }
            expected = sidecar.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            expected = None
        except (OSError, UnicodeError) as exc:
            return {
                "ok": False,
                "kind": kind,
                "status": "unreadable",
                "checksum": "unreadable",
                "error": f"sha256 sidecar 不可读：{type(exc).__name__}: {exc}"[:300],
            }
        if expected is not None:
            checksum = "mismatch"
            try:
                actual = _sha256_file(p)
            except OSError as exc:
                return {
                    "ok": False,
                    "kind": kind,
                    "status": "unreadable",
                    "checksum": "unreadable",
                    "error": f"备份文件不可读：{type(exc).__name__}: {exc}"[:300],
                }
            if expected == actual:
                checksum = "verified"
            else:
                return {
                    "ok": False,
                    "kind": kind,
                    "status": "corrupt",
                    "checksum": checksum,
                    "error": "sha256 校验和不符（文件被篡改或写入中断）",
                }
    if error is not None:
        return {
            "ok": False,
            "kind": kind,
            "status": status,
            "checksum": checksum,
            "error": error,
        }
    result = {"ok": True, "kind": kind, "status": "ok", "checksum": checksum}
    if kind == "jsonl":
        result["tables"] = tables
    return result


def _remove_backup(path: Path) -> bool:
    """删除备份文件及其全部 sidecar；sidecar 先删、数据文件最后删。

    M53：包含 .sha256 与全部 schema sidecar 命名候选；M13：先删 sidecar 再删
    数据，失败时数据仍在，调用方可安全重试而不是落入「数据没了 sidecar 还在」。
    """
    for sidecar in _backup_sidecar_paths(path):
        try:
            sidecar.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            logger.exception("prune sidecar failed: %s", sidecar)
            return False
    try:
        path.unlink()
    except OSError:
        logger.exception("prune backup failed: %s", path)
        return False
    return True


def delete_backup_verified(
    directory: str | Path,
    name: str,
    expected_identity: str,
) -> os.stat_result:
    """基于目录 fd/O_NOFOLLOW 复核身份后删除备份及全部 sidecar（M51/M53/L13）。

    - 先打开文件 fd 校验内容身份（与确认/ticket 绑定的一致），不一致抛
      BackupIdentityChanged；
    - 先删 sidecar（缺失容忍），再删数据文件；sidecar 删除失败时数据仍在，
      重试不会 404；
    - POSIX 下用 dir_fd 相对操作，避免路径分量替换。
    """
    directory = Path(directory)
    if not name or Path(name).name != name:
        raise OSError(errno.EINVAL, "invalid backup name")
    sidecar_names = [p.name for p in _backup_sidecar_paths(Path(name))]
    if _SUPPORTS_DIR_FD:
        dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fd, st = open_regular_readonly(dir_fd=dir_fd, name=name)
            try:
                ident = file_identity_from_fd(fd, st)
                if ident != expected_identity:
                    raise BackupIdentityChanged(name)
                try:
                    current = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                except FileNotFoundError:
                    raise
                if not stat.S_ISREG(current.st_mode) or (
                    current.st_dev,
                    current.st_ino,
                    current.st_size,
                ) != (st.st_dev, st.st_ino, st.st_size):
                    raise BackupIdentityChanged(name)
                for sidecar_name in sidecar_names:
                    try:
                        os.unlink(sidecar_name, dir_fd=dir_fd)
                    except FileNotFoundError:
                        pass
                # 删除前最后一次确认路径仍指向已校验的同一 inode
                try:
                    current = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                except FileNotFoundError:
                    raise
                if not stat.S_ISREG(current.st_mode) or (
                    current.st_dev,
                    current.st_ino,
                    current.st_size,
                ) != (st.st_dev, st.st_ino, st.st_size):
                    raise BackupIdentityChanged(name)
                os.unlink(name, dir_fd=dir_fd)
                return st
            finally:
                os.close(fd)
        finally:
            os.close(dir_fd)
    path = directory / name
    fd, st = open_regular_readonly(path)
    try:
        ident = file_identity_from_fd(fd, st)
        if ident != expected_identity:
            raise BackupIdentityChanged(name)
        current = os.lstat(path)
        if not stat.S_ISREG(current.st_mode) or (
            current.st_dev,
            current.st_ino,
            current.st_size,
        ) != (st.st_dev, st.st_ino, st.st_size):
            raise BackupIdentityChanged(name)
        for sidecar_name in sidecar_names:
            try:
                (directory / sidecar_name).unlink()
            except FileNotFoundError:
                pass
        current = os.lstat(path)
        if not stat.S_ISREG(current.st_mode) or (
            current.st_dev,
            current.st_ino,
            current.st_size,
        ) != (st.st_dev, st.st_ino, st.st_size):
            raise BackupIdentityChanged(name)
        path.unlink()
        return st
    finally:
        os.close(fd)


def prune_backups(
    out_dir: str | Path = DEFAULT_DIR, keep: int = DEFAULT_KEEP, tag: str = "yunbot"
) -> list[str]:
    """先删校验失败的备份（坏 gzip/坏行/校验和不符——半截备份比没有更危险，
    还会顶着「最新」的 mtime 把好备份挤掉），保留期只对通过校验的文件计数。
    返回被删文件名。
    """
    keep = max(1, int(keep))
    items = list_backups(out_dir, tag)
    removed = []
    valid = []
    unreadable: list[dict] = []
    # 硬 kill 的 .part 残留不在 list_backups 结果里（只收 .gz），会永久滞留
    try:
        stale_parts = sorted(
            {
                part
                for prefix in _backup_tags(tag)
                for part in Path(out_dir).glob(f"{prefix}-*.part")
            }
        )
    except OSError:
        stale_parts = []
    for part in stale_parts:
        try:
            age_h = (time.time() - part.stat().st_mtime) / 3600
        except OSError:
            continue
        if age_h >= 6:
            try:
                part.unlink()
                removed.append(part.name)
                logger.warning("prune: 清理中断残留的 .part %s", part.name)
            except OSError:
                pass
    for item in items:
        p = Path(item["path"])
        check = verify_backup(p)
        if not check["ok"]:
            if check.get("status") == "corrupt":
                logger.warning(
                    "prune: 删除已证明损坏的备份 %s（%s）",
                    p.name,
                    check.get("error", ""),
                )
                if _remove_backup(p):
                    removed.append(p.name)
            else:
                unreadable.append(item)
                logger.error(
                    "prune: 备份暂时不可读，保留不删 %s（%s）",
                    p.name,
                    check.get("error", ""),
                )
        else:
            valid.append(item)
    if unreadable:
        logger.error(
            "prune: %d 份备份不可读，共 %d 字节，已保留且不参与 keep=%d 轮转；"
            "持续不可读会使备份目录只增不减，请尽快修复权限/存储 I/O 或迁移到可读介质",
            len(unreadable),
            sum(item["bytes"] for item in unreadable),
            keep,
        )
    for item in valid[keep:]:
        p = Path(item["path"])
        if _remove_backup(p):
            removed.append(p.name)
    return removed


# ---------- 恢复 ----------
# PostgreSQL 的 setval/nextval 不受事务回滚保护。严格恢复除了依赖数据库事务，
# 还必须在本进程失败时显式补偿已经执行过的序列重置。
_SequenceState = tuple[str, str, int, int | None]


async def _capture_sequence_states(conn, tables) -> dict[str, _SequenceState]:
    states: dict[str, _SequenceState] = {}
    for table in tables:
        row = await conn.fetchrow(
            """
            SELECT n.nspname AS schema_name, c.relname AS sequence_name,
                   s.start_value, s.last_value
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_sequences s
              ON s.schemaname = n.nspname AND s.sequencename = c.relname
            WHERE c.oid = pg_get_serial_sequence($1, 'id')::regclass
            """,
            table,
        )
        if row is not None:
            states[table] = (
                row["schema_name"],
                row["sequence_name"],
                row["start_value"],
                row["last_value"],
            )
    return states


async def _restore_sequence_states(conn, states: dict[str, _SequenceState]) -> None:
    for schema_name, sequence_name, start_value, last_value in states.values():
        await conn.execute(
            "SELECT setval(format('%I.%I', $1::text, $2::text)::regclass, "
            "$3::bigint, $4::boolean)",
            schema_name,
            sequence_name,
            start_value if last_value is None else last_value,
            last_value is not None,
        )


async def _capture_all_sequence_states(db_url: str) -> dict[str, _SequenceState]:
    import asyncpg

    conn = await asyncpg.connect(db_url)
    try:
        rows = await conn.fetch(
            """
            SELECT schemaname, sequencename, start_value, last_value
            FROM pg_sequences
            WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
              AND schemaname NOT LIKE 'pg_toast%'
            """
        )
        return {
            f"{row['schemaname']}.{row['sequencename']}": (
                row["schemaname"],
                row["sequencename"],
                row["start_value"],
                row["last_value"],
            )
            for row in rows
        }
    finally:
        await conn.close()


async def _restore_all_sequence_states(
    db_url: str, states: dict[str, _SequenceState]
) -> None:
    import asyncpg

    conn = await asyncpg.connect(db_url)
    try:
        await _restore_sequence_states(conn, states)
    finally:
        await conn.close()


async def restore_database(
    db_url: str,
    dump_path: str | Path,
    *,
    dry_run: bool = False,
    allow_newer_schema: bool = False,
    mode: Literal["strict", "merge"] = "strict",
) -> dict:
    """从备份恢复。.sql.gz 走 psql/pg_restore；.jsonl.gz 走逐表回灌。

    ``strict``（默认）要求全有或全无：任何行、DDL 或序列重置失败都会回滚，
    并在失败时补偿 PostgreSQL 不受事务回滚保护的序列状态。``merge`` 仅适用于
    JSONL，保留逐行 SAVEPOINT 的 best-effort 语义；坏行会跳过，但最终仍 fail-loud。
    SQL 恢复始终是 strict，``merge`` 对 SQL 不适用。

    加密备份（.sql.gz.age）**不在这里解密**：私钥不应常驻 bot 进程。请先用
    ``age -d -i <私钥> <file> > <file.sql.gz>`` 解出明文，再恢复该 .sql.gz。

    ``schema_migrations`` 不在备份内；若备份 sidecar 记录的 schema 版本高于当前
    代码（用更新版本做的备份恢复进旧代码），默认拒绝——旧代码无法正确处理新表结构。
    """
    if mode not in ("strict", "merge"):
        raise ValueError("mode 必须是 'strict' 或 'merge'")
    path = Path(dump_path)
    if not path.is_file():
        raise FileNotFoundError(f"备份文件不存在：{path}")
    if path.name.endswith(".sql.gz.age"):
        raise RuntimeError(
            "加密备份不能直接恢复：请先解密——"
            f"age -d -i <私钥文件> {path} > {path.name[:-4]}，"
            "再执行 restore <解出的 .sql.gz> --yes"
        )
    check = verify_backup(path)
    if not check.get("ok"):
        # 坏备份直接灌库 = 用投毒/截断数据覆盖生产（JSONL 幂等合并会让
        # 篡改行静默并入），fail-loud 而不是恢复出半个库
        raise RuntimeError(f"备份校验失败，拒绝恢复：{check.get('error', 'unknown')}")
    if check.get("checksum") == "missing":
        logger.warning(
            "restore: %s 无 sha256 sidecar，仅通过可读性校验（旧备份）", path.name
        )
    backup_version = _read_schema_sidecar(path)
    if backup_version:
        from agentcore.memory.migrations import latest_version

        code_version = latest_version()
        if code_version and backup_version > code_version and not allow_newer_schema:
            raise RuntimeError(
                f"备份的 schema 版本 {backup_version} 高于当前代码 {code_version}："
                "旧代码无法正确处理新结构。请升级代码后恢复；确认风险要强行恢复请加 "
                "--allow-newer-schema"
            )
    if path.name.endswith(".sql.gz"):
        if mode == "merge":
            raise ValueError("merge 模式仅适用于 JSONL；SQL 恢复只支持 strict")
        if dry_run:
            result = await asyncio.to_thread(_restore_sql, db_url, path, True)
            return {**result, "mode": "strict", "status": "dry_run"}
        sequence_states = await _capture_all_sequence_states(db_url)
        try:
            result = await asyncio.to_thread(_restore_sql, db_url, path, False)
        except BaseException as exc:
            try:
                await _restore_all_sequence_states(db_url, sequence_states)
            except Exception as seq_exc:
                raise RuntimeError(
                    "恢复失败：strict SQL 已回滚，但序列状态补偿失败："
                    f"{type(seq_exc).__name__}: {seq_exc}"
                ) from exc
            raise
        return {**result, "mode": "strict", "status": "complete"}
    return await _restore_jsonl(db_url, path, dry_run, mode)


_CLEAR_MIGRATION_LEDGER_SQL = (
    "DO $$ BEGIN "
    "IF to_regclass('schema_migrations') IS NOT NULL THEN "
    "DELETE FROM schema_migrations; "
    "END IF; END $$;\n"
)


_RESTORE_STDOUT_TAIL_LIMIT = 64 * 1024
_RESTORE_STDOUT_CHUNK = 65536


def _read_stream_tail(stream, limit: int = _RESTORE_STDOUT_TAIL_LIMIT) -> bytes:
    """分块抽干流，只保留最后 ``limit`` 字节（M56：大 stdout 不再 OOM）。"""
    tail = bytearray()
    while True:
        try:
            chunk = stream.read(_RESTORE_STDOUT_CHUNK)
        except TypeError:
            # 兼容只实现无参 read() 的测试替身/旧文件对象
            chunk = stream.read()
        if not chunk:
            break
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8", "replace")
        if len(chunk) >= limit:
            tail = bytearray(chunk[-limit:])
        else:
            tail.extend(chunk)
            if len(tail) > limit:
                del tail[: len(tail) - limit]
    return bytes(tail)


def _restore_sql(db_url: str, path: Path, dry_run: bool) -> dict:
    spec = None
    if shutil.which("psql"):
        spec = (["psql"], "local psql")
    else:
        # 与 find_pg_dump 同款探测：容器名错/容器里没有 psql 时立刻给出
        # 可行动的错误，而不是等到 SQL 喂到一半才以非零退出暴露
        spec = _container_tool("psql")
    if spec is None:
        raise RuntimeError("没有 psql 可用，无法恢复 .sql.gz（可改用 JSONL 备份）")
    prefix, desc = spec
    p = _dsn_parts(db_url)
    env = dict(os.environ)
    if p["password"]:
        env["PGPASSWORD"] = p["password"]
    cmd = [
        *_with_container_env(prefix, p["password"]),
        "-h",
        p["host"],
        "-p",
        str(p["port"]),
        "-U",
        p["user"],
        "-d",
        p["database"],
        "--single-transaction",
        "-v",
        "ON_ERROR_STOP=1",
    ]
    if dry_run:
        return {"strategy": desc, "dry_run": True, "bytes": path.stat().st_size}
    # 同样不能把 GzipFile 交给 subprocess（stdin 也走 fd）：流式解压边读边喂，
    # 整份 dump 不再全量进 RAM（GB 级库 = 直接 OOM）。
    # L19（REVIEW-de09478..workdir）：stdin/stdout/stderr 三PIPE 且没有并发读 →
    # 双管道死锁：psql 往 stdout 打「INSERT 0 1」（--inserts 格式 dump 每行都有），
    # 塞满 64KB 后阻塞写、于是不再消费 stdin，主线程的 stdin.write 跟着阻塞——
    # 直到 600s 超时（pre-restore 快照兜底，但整次恢复白等 10 分钟）。
    # 修法与 _backup_pg_dump 同源：stderr 落临时文件（无人读的 PIPE 必挂），
    # stdout 由主线程读完，stdin 交给 feeder 线程喂——两侧各有一个消费者。
    logger.info("restore: streaming SQL into %s", p["database"])
    with gzip.open(path, "rb") as src, tempfile.TemporaryFile() as err_fh:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=err_fh,
            env=env,
        )
        assert proc.stdin is not None
        feeder = threading.Thread(
            target=_feed_restore_stdin,
            args=(src, proc, _CLEAR_MIGRATION_LEDGER_SQL.encode()),
            daemon=True,
        )
        feeder.start()
        stdout_tail = [b""]

        def _read_stdout() -> None:
            if proc.stdout is not None:
                stdout_tail[0] = _read_stream_tail(proc.stdout)

        # stdout 必须并发抽水；否则 psql 卡住但持有 stdout 时，主线程会永远
        # 阻塞在 read()，后面的 wait(timeout=600) 永远到不了。
        reader = threading.Thread(target=_read_stdout, daemon=True)
        reader.start()
        try:
            code = proc.wait(timeout=600)
            feeder.join(timeout=30)
            reader.join(timeout=30)
            if reader.is_alive():
                raise subprocess.TimeoutExpired(cmd, 600)
            err_tail = _stderr_tail(err_fh)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            proc.wait()
            reader.join(timeout=5)
            err_tail = _stderr_tail(err_fh)
            # TimeoutExpired 的字符串包含完整 cmd；容器 restore 路径的 cmd
            # 带 PGPASSWORD，原样拼进异常会把凭据写进 CLI/cron 日志。
            raise RuntimeError(
                f"恢复超时（600s）；stderr 尾部：{err_tail[:200]}"
            ) from exc
        finally:
            with contextlib.suppress(OSError, ValueError):
                proc.stdin.close()
    stdout = stdout_tail[0]
    if code != 0:
        raise RuntimeError(f"恢复失败：{err_tail[:800]}")
    return {
        "strategy": desc,
        "restored": True,
        "bytes": path.stat().st_size,
        "stdout_tail": stdout[-200:].decode("utf-8", "replace"),
    }


def _feed_restore_stdin(src, proc, prefix: bytes = b"") -> None:
    r"""feeder 线程：把解压后的 SQL 流喂进 psql 的 stdin，喂完即关。

    ``prefix`` 在 dump 之前写入（恢复前清空迁移账本，见 ``_CLEAR_MIGRATION_LEDGER_SQL``）。

    过滤 pg17 pg_dump 生成、但旧版 psql 不认识的 ``SET transaction_timeout``
    （PG 17 新增会话参数；pg16 psql 恢复 pg17 dump 报
    ``unrecognized configuration parameter``——CI runner 的 pg_dump 与 service
    的 psql 版本漂移即触发，2026-10-21 CI 红）。该 SET 只影响会话超时、不
    影响数据，滤掉即可，避免整份恢复因一行会话设置失败。

    **只滤 COPY 块外的顶格 SET 行**：plain COPY 格式的数据行是原文（tab 分隔），
    字段内容任意位置含该子串——按子串滤会静默删数据行且 COPY 终止符完好、
    psql 不报错（REVIEW-1b16fa7..9c2d3c1 H1，已复现数据行丢失）。故用块状态机：
    ``COPY … FROM stdin;`` 到 ``\.`` 之间一行不滤，块外仅删 ``^SET transaction_timeout``。

    BrokenPipe/OSError 是 psql 早退（SQL 报错 ON_ERROR_STOP）的正常伴随——
    静默收场，错误信息由 stderr 临时文件里的尾部给出。
    """
    try:
        if prefix:
            proc.stdin.write(prefix)
        buf = b""
        in_copy = False
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                break
            buf += chunk
            if b"\n" not in buf:
                continue
            parts = buf.split(b"\n")
            buf = parts.pop()  # 末段可能不完整，留给下次
            kept = []
            for ln in parts:
                if in_copy:
                    kept.append(ln)  # COPY 块内是数据原文，一行不滤
                    if ln == b"\\.":
                        in_copy = False
                elif ln.startswith(b"SET transaction_timeout"):
                    continue  # 块外的顶格会话 SET 才滤
                else:
                    kept.append(ln)
                    if ln.startswith(b"COPY ") and ln.rstrip().endswith(b"FROM stdin;"):
                        in_copy = True
            if kept:
                proc.stdin.write(b"\n".join(kept) + b"\n")
        if buf and not in_copy and not buf.startswith(b"SET transaction_timeout"):
            proc.stdin.write(buf)
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        with contextlib.suppress(OSError, ValueError):
            proc.stdin.close()


def _row_identifiers_safe(table, row) -> TypeGuard[str]:
    """M3：恢复前校验标识符。表名必须在恢复顺序白名单内、列名必须是安全标识符；
    否则该行跳过——被篡改的备份文件不得把任意 SQL 拼进 INSERT。"""
    if not isinstance(table, str) or table not in _RESTORE_ORDER:
        return False
    if not isinstance(row, dict) or not row:
        return False
    return all(isinstance(c, str) and _IDENTIFIER_RE.fullmatch(c) for c in row)


async def _restore_jsonl(
    db_url: str,
    path: Path,
    dry_run: bool,
    mode: Literal["strict", "merge"] = "strict",
) -> dict:
    import asyncpg

    if mode not in ("strict", "merge"):
        raise ValueError("mode 必须是 'strict' 或 'merge'")
    counts: dict[str, int] = {}
    try:
        for raw_line in _iter_jsonl_file_lines(path):
            line = raw_line.decode("utf-8").strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(rec, dict) or "__meta__" in rec:
                continue
            name = str(rec.get("table") or "<unknown>")
            counts[name] = counts.get(name, 0) + 1
    except (
        OSError,
        gzip.BadGzipFile,
        EOFError,
        zlib.error,
        UnicodeError,
        JsonlLimitError,
        RecursionError,
        MemoryError,
    ) as exc:
        raise RuntimeError(f"读取备份 JSONL 失败：{type(exc).__name__}: {exc}") from exc
    if dry_run:
        return {
            "strategy": "asyncpg jsonl",
            "dry_run": True,
            "rows": counts,
            "mode": mode,
            "status": "dry_run",
        }

    conn = await asyncpg.connect(db_url)
    restored: dict[str, int] = {table: 0 for table in _RESTORE_ORDER}
    skipped: dict[str, int] = {}
    failures: dict[str, int] = {}
    sequence_states: dict[str, _SequenceState] = {}
    sequence_reset_started = False
    try:
        if mode == "strict":
            sequence_states = await _capture_sequence_states(conn, _SEQ_TABLES)
        async with conn.transaction():
            # M3：备份不含 schema_migrations；恢复到非空库时旧账本会保留且通常
            # 已是当前版本 → 启动期 migrate 认为"已到最新"而跳过，业务表却回到
            # 备份时的旧结构。清空账本让下次启动按迁移链幂等重建。
            await conn.execute(_CLEAR_MIGRATION_LEDGER_SQL)
            try:
                for raw_line in _iter_jsonl_file_lines(path):
                    line = raw_line.decode("utf-8").strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except (ValueError, RecursionError) as exc:
                        if mode == "strict":
                            raise ValueError(
                                f"restore: invalid JSONL record: {exc}"
                            ) from exc
                        failures["<unparseable>"] = failures.get("<unparseable>", 0) + 1
                        continue
                    if not isinstance(rec, dict):
                        if mode == "strict":
                            raise ValueError("restore: JSONL record must be an object")
                        failures["<invalid>"] = failures.get("<invalid>", 0) + 1
                        continue
                    if "__meta__" in rec:
                        continue
                    table = rec.get("table")
                    if not _row_identifiers_safe(table, rec.get("row")):
                        if mode == "strict":
                            raise ValueError(
                                f"restore: untrusted table/column identifier: {table!r}"
                            )
                        # M3：恶意/被篡改的行直接跳过并计入失败，绝不拼进 SQL
                        key = table if isinstance(table, str) and table else "<invalid>"
                        failures[key] = failures.get(key, 0) + 1
                        logger.warning(
                            "restore: skip row with untrusted identifier (table=%r)",
                            table,
                        )
                        continue
                    row = _unjsonable(rec["row"], strict=mode == "strict")
                    cols = list(row.keys())
                    quoted = ", ".join(f'"{c}"' for c in cols)  # 已过白名单，双引号兜底
                    placeholders = ", ".join(f"${i + 1}" for i in range(len(cols)))
                    conflict = _CONFLICT_TARGET.get(table, "id")
                    sql = (
                        f'INSERT INTO "{table}" ({quoted}) VALUES ({placeholders}) '
                        f'ON CONFLICT ("{conflict}") DO NOTHING'
                    )
                    if mode == "strict":
                        status = await conn.execute(sql, *[row[c] for c in cols])
                    else:
                        try:
                            # M4：SAVEPOINT 隔离单行失败——一行坏数据不再把整个事务拖进
                            # aborted 状态、把后续行全部连坐成静默失败
                            async with conn.transaction():
                                status = await conn.execute(
                                    sql, *[row[c] for c in cols]
                                )
                        except Exception as exc:
                            failures[table] = failures.get(table, 0) + 1
                            logger.warning(
                                "restore row failed table=%s: %s",
                                table,
                                str(exc)[:300],
                            )
                            continue
                    # INSERT 0 0 = ON CONFLICT 跳过：计入 restored 会虚报
                    # 「恢复了 N 行」（重复恢复同一备份时数字全部失真）
                    if str(status).rsplit(" ", 1)[-1] == "1":
                        restored[table] += 1
                    else:
                        skipped[table] = skipped.get(table, 0) + 1
            except (
                OSError,
                gzip.BadGzipFile,
                EOFError,
                zlib.error,
                UnicodeError,
                JsonlLimitError,
                RecursionError,
                MemoryError,
            ) as exc:
                raise RuntimeError(
                    f"读取备份 JSONL 失败：{type(exc).__name__}: {exc}"
                ) from exc
            for table in _SEQ_TABLES:
                sequence_reset_started = True
                try:
                    await conn.execute(
                        f"SELECT setval(pg_get_serial_sequence('{table}','id'), "
                        f"COALESCE((SELECT MAX(id) FROM {table}), 1))"
                    )
                except Exception:
                    if mode == "strict":
                        raise
                    failures[f"sequence:{table}"] = (
                        failures.get(f"sequence:{table}", 0) + 1
                    )
                    logger.exception("restore: reset sequence failed for %s", table)
    except BaseException as exc:
        if mode == "strict":
            if sequence_reset_started and sequence_states:
                try:
                    await _restore_sequence_states(conn, sequence_states)
                except Exception as seq_exc:
                    raise RuntimeError(
                        "恢复失败：strict 模式已回滚，但序列状态补偿失败："
                        f"{type(seq_exc).__name__}: {seq_exc}"
                    ) from exc
            if isinstance(exc, Exception):
                raise RuntimeError(
                    f"恢复失败：strict 模式已全部回滚（{type(exc).__name__}: {exc}）"
                ) from exc
        raise
    finally:
        await conn.close()
    if failures:
        # M4：恢复必须 fail-loud。静默打印 ✅ 的「零行恢复」比失败本身更危险。
        total = sum(failures.values())
        detail = ", ".join(f"{t}×{n}" for t, n in sorted(failures.items()))
        raise RuntimeError(
            f"恢复失败：merge 模式部分恢复，{total} 项未能恢复（{detail}），目标库可能不完整"
        )
    return {
        "strategy": "asyncpg jsonl",
        "restored": restored,
        "skipped": skipped,
        "failures": failures,
        "mode": mode,
        "status": "complete",
    }
