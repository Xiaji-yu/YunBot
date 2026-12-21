"""自我认知 skill：当前能力、运行环境与受限项目目录。

信任边界：
- ``self_capabilities`` 是 public，只从当前轮实际可见的 schema 生成答案；
- ``self_environment`` / ``repo_tree`` / ``repo_read`` 仅管理员，handler 内二次校验；
- 公开面只返回脱敏项目结构，不暴露绝对路径、主机名、IP 或凭据；
- 项目浏览以项目根为界，默认拒绝秘密文件与运行数据目录。``AGENT_REPO_READ_ALLOW``
  可显式开放非秘密的私有目录；``AGENT_REPO_READ_DENY`` 可额外声明私有目录，
  且拒绝名单优先于放行名单。两者都不能覆盖秘密文件门禁。
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import logging
import os
import re
from pathlib import Path

from agentcore.runtime_env import cgroup_text, container_id, in_container
from agentcore.skills.registry import SkillRegistry
from agentcore.workspace.utils import (
    current_perm_user_id,
    is_superuser,
    workspace_root,
)

logger = logging.getLogger(__name__)

_PROJECT_DIR_ENV = "AGENT_PROJECT_DIR"
_ALLOW_ENV = "AGENT_REPO_READ_ALLOW"
_DENY_ENV = "AGENT_REPO_READ_DENY"
_MAX_CAPABILITY_CHARS = 12000
_MAX_TREE_ENTRIES = 300
_MAX_TREE_CHARS = 12000
_MAX_TREE_DEPTH = 3
_MAX_READ_BYTES = 256 * 1024
_MAX_READ_CHARS = 12000

# 公开介绍只描述模块职责，不含真实路径、账号、主机或敏感配置。
PROJECT_OVERVIEW = """项目结构（脱敏，相对项目根）：
- agentcore/：平台无关的 Agent 核心（技能、记忆、调度、LLM）
- plugins/：QQ 平台适配与消息交互
- data/skills/：自定义技能（prompt 型 YAML / 代码型 Python）
- data/workspace/：LLM 沙箱工作区，不是整个项目目录
- docs/：使用与运维文档
- tests/：回归测试"""

_SECRET_SUFFIXES = frozenset(
    {".pem", ".key", ".p12", ".pfx", ".sqlite", ".sqlite3", ".db", ".log"}
)
_SECRET_NAMES = frozenset(
    {
        ".env",
        ".npmrc",
        ".pypirc",
        "config.yaml",
        "config.yml",
        "known_hosts",
        "authorized_keys",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
    }
)
_HIDDEN_PARTS = frozenset(
    {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules"}
)
# 这些目录无论 allow 名单如何都拒绝；名称匹配忽略大小写与尾部点/空格。
_SECRET_DIRS = frozenset(
    {
        ".aws",
        ".config",
        ".ssh",
        ".gnupg",
        ".kube",
        ".docker",
        "secrets",
        "secret",
        "private",
        "backups",
        "backup",
    }
)
# 默认只公开项目代码/文档模块；其它顶层目录需 AGENT_REPO_READ_ALLOW 显式开放。
_PUBLIC_ROOT_DIRS = frozenset({"agentcore", "plugins", "tests", "docs", "scripts"})
# data/ 下只有这两类是代码/语料性质，其余运行数据默认拒绝。
_PUBLIC_DATA_SUBDIRS = frozenset({"skills", "kb_samples"})
_TEXT_SUFFIXES = frozenset(
    {
        ".md",
        ".py",
        ".txt",
        ".yaml",
        ".yml",
        ".toml",
        ".json",
        ".js",
        ".ts",
        ".css",
        ".html",
        ".sh",
        ".ini",
        ".cfg",
        ".example",
    }
)
_SERVICE_RE = re.compile(r"([A-Za-z0-9_.@-]+\.service)")


def _default_project_root() -> Path | None:
    """从包位置推导源码仓库根；不把 site-packages 当项目根。"""
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "agentcore").is_dir() and (candidate / "bot.py").is_file():
        return candidate
    return None


def project_root() -> Path | None:
    raw = (os.getenv(_PROJECT_DIR_ENV) or "").strip()
    if not raw:
        return _default_project_root()
    try:
        root = Path(raw).expanduser().resolve()
    except (OSError, RuntimeError):
        return None
    # 显式配置也不能把文件系统根当项目根，否则误配置会把只读浏览面扩到整机。
    if root == Path(root.anchor):
        return None
    return root if root.is_dir() else None


def _norm_part(part: str) -> str:
    # 与工作区保留名判定同口径：保守处理尾部点/空格与大小写。
    return part.rstrip(" .").casefold()


def _is_under(rel: Path, prefix: Path) -> bool:
    return rel == prefix or prefix in rel.parents


def _secret_denied(rel: Path) -> str | None:
    parts = tuple(_norm_part(p) for p in rel.parts)
    if not parts:
        return None
    for part in parts:
        if part in _HIDDEN_PARTS:
            return f"{part}/ 是代码元数据或缓存目录，不允许浏览"
        if part in _SECRET_DIRS:
            return f"{part}/ 是秘密/私有目录，禁止浏览"
        if part == ".env" or part.startswith(".env."):
            return "环境变量文件可能包含凭据，禁止读取"
    if parts[-1] in _SECRET_NAMES:
        return "配置文件或密钥文件，禁止读取"
    if Path(parts[-1]).suffix in _SECRET_SUFFIXES:
        return "密钥、数据库或日志文件，禁止读取"
    return None


def _parse_path_list(root: Path, env_name: str) -> tuple[Path, ...]:
    raw = (os.getenv(env_name) or "").strip()
    if not raw:
        return ()
    allowed: list[Path] = []
    for item in re.split(r"[,;\s]+", raw):
        if not item:
            continue
        p = Path(item)
        if p.is_absolute():
            logger.warning("%s：拒绝绝对路径 %r", env_name, item)
            continue
        try:
            resolved = (root / p).resolve()
            rel = resolved.relative_to(root)
        except (OSError, RuntimeError, ValueError):
            logger.warning("%s：拒绝越界路径 %r", env_name, item)
            continue
        if not rel.parts:
            logger.warning("%s：不允许把整个项目根列入名单", env_name)
            continue
        # allow 只接受目录，避免把单个文件当目录白名单使用。
        try:
            if not resolved.is_dir():
                logger.warning("%s：只允许目录，拒绝 %r", env_name, item)
                continue
        except OSError:
            logger.warning("%s：无法确认目录，拒绝 %r", env_name, item)
            continue
        allowed.append(rel)
    return tuple(allowed)


def _denied_reason(
    rel: Path,
    allowed: tuple[Path, ...],
    denied: tuple[Path, ...],
) -> str | None:
    # 秘密文件门禁永远优先；显式拒绝名单优先于放行名单。
    secret = _secret_denied(rel)
    if secret:
        return secret
    if any(_is_under(rel, prefix) for prefix in denied):
        return "目录在显式拒绝名单中，禁止访问"
    if any(_is_under(rel, prefix) for prefix in allowed):
        return None
    if not rel.parts:
        return None
    top = _norm_part(rel.parts[0])
    if top == "data":
        if len(rel.parts) == 1:
            return "data/ 是运行数据根目录，默认受限；可浏览其中的公开模块说明"
        if _norm_part(rel.parts[1]) not in _PUBLIC_DATA_SUBDIRS:
            return "运行数据目录默认受限，不向模型披露内容"
    elif len(rel.parts) > 1 and top not in _PUBLIC_ROOT_DIRS:
        return "非公开目录默认受限；如需浏览请显式配置 AGENT_REPO_READ_ALLOW"
    return None


def _resolve_repo_path(
    root: Path,
    value: str,
    allowed: tuple[Path, ...],
    denied: tuple[Path, ...],
) -> tuple[Path, Path]:
    raw = (value or ".").strip() or "."
    candidate = Path(raw)
    if candidate.is_absolute():
        raise ValueError("只接受相对项目根目录的路径，拒绝绝对路径")
    try:
        resolved = (root / candidate).resolve()
        rel = resolved.relative_to(root)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("路径越出项目根目录或无法解析，已拒绝") from exc
    reason = _denied_reason(rel, allowed, denied)
    if reason:
        raise ValueError(f"拒绝访问 {raw}：{reason}")
    return resolved, rel


def _runtime_lines() -> list[str]:
    root = project_root()
    cwd = Path.cwd()
    skills = Path(os.getenv("AGENT_SKILLS_DIR", "data/skills")).expanduser().resolve()
    logs = Path(os.getenv("AGENT_LOG_DIR", "data/logs")).expanduser().resolve()
    lines = [
        f"运行环境：{'容器' if in_container() else '宿主机'}",
        f"项目根目录：{root if root else '(未配置或无法识别)'}",
        f"当前工作目录：{cwd}",
        f"工作区根目录：{workspace_root()}",
        f"技能目录：{skills}",
        f"人格目录：{Path(os.getenv('PERSONAS_DIR') or 'data/personas').resolve()}",
        f"定时任务目录：{Path(os.getenv('AGENT_CRON_DIR') or 'data/cron').resolve()}",
        f"日志目录：{logs}",
    ]
    if in_container():
        cid = container_id()
        lines.append(f"容器标识：{cid[:12] if cid else '(未识别)'}")
    else:
        service = ""
        for line in cgroup_text().splitlines():
            match = _SERVICE_RE.search(line)
            if match:
                service = match.group(1)
                break
        lines.append(f"systemd 服务：{service or '(未识别)'}")
    try:
        version = importlib.metadata.version("yunbot")
    except importlib.metadata.PackageNotFoundError:
        version = "未知"
    lines.append(f"应用版本：{version}")
    return lines


def _visible_capabilities(
    registry: SkillRegistry, user_id: str, group_id: str | None
) -> str:
    schemas = registry.get_schemas(
        user_id, group_id, perm_user_id=current_perm_user_id()
    )
    lines = [f"当前可见 skill 共 {len(schemas)} 个（仅列出本轮你有权使用的）："]
    for schema in sorted(schemas, key=lambda s: s["function"]["name"]):
        fn = schema["function"]
        description = " ".join(str(fn.get("description") or "").split())
        lines.append(f"- {fn['name']}：{description}")
    text = "\n".join(lines)
    if len(text) > _MAX_CAPABILITY_CHARS:
        text = text[:_MAX_CAPABILITY_CHARS] + "\n…（清单过长已截断）"
    return text


def _tree_lines(
    directory: Path,
    root: Path,
    allowed: tuple[Path, ...],
    denied: tuple[Path, ...],
    max_depth: int,
) -> tuple[list[str], bool]:
    lines: list[str] = []
    truncated = False
    scanned = 0
    seen: set[Path] = set()

    def walk(current: Path, depth: int) -> None:
        nonlocal truncated, scanned
        if depth > max_depth or truncated:
            return
        resolved = current.resolve()
        if resolved in seen:
            return
        seen.add(resolved)
        try:
            with os.scandir(current) as iterator:
                entries = sorted(iterator, key=lambda e: e.name)
        except OSError:
            lines.append("[不可读目录]")
            return
        for entry in entries:
            scanned += 1
            # 隐藏项不占输出行，但仍需限制扫描量，避免超大受限目录拖住事件循环外的线程。
            if scanned > _MAX_TREE_ENTRIES * 4:
                truncated = True
                break
            if len(lines) >= _MAX_TREE_ENTRIES:
                truncated = True
                break
            child = Path(entry.path)
            try:
                rel = child.relative_to(root)
            except ValueError:
                lines.append("[外部链接·受限]")
                continue
            if _denied_reason(rel, allowed, denied):
                # 受限项连名字也不披露，避免公开面成为探测私有目录的后门。
                continue
            try:
                if entry.is_symlink():
                    lines.append(f"LINK {entry.name}")
                elif entry.is_dir(follow_symlinks=False):
                    lines.append(f"DIR  {entry.name}")
                    if depth < max_depth:
                        walk(child, depth + 1)
                elif entry.is_file(follow_symlinks=False):
                    lines.append(f"FILE {entry.name}")
                else:
                    lines.append(f"OTHER {entry.name}")
            except OSError:
                lines.append(f"[不可读] {entry.name}")

    walk(directory, 1)
    return lines, truncated


def register_self_skills(registry: SkillRegistry) -> None:
    @registry.register(
        "self_capabilities",
        "查询你当前实际可见的功能清单与脱敏项目结构。当用户问「你会什么」「"
        "有哪些功能」「你能做什么」「项目有哪些模块」时调用，不要凭记忆列举。",
        {"type": "object", "properties": {}},
        permission="public",
        read_only=True,
    )
    async def self_capabilities(user_id: str = "", group_id: str | None = None) -> str:
        return (
            PROJECT_OVERVIEW
            + "\n\n"
            + _visible_capabilities(registry, user_id, group_id)
        )

    @registry.register(
        "self_environment",
        "查询 bot 的运行环境与关键目录：容器/宿主机、项目根、工作区、技能目录、"
        "日志目录与 systemd 服务。仅管理员；不要根据训练记忆猜测部署位置。",
        {"type": "object", "properties": {}},
        permission="superuser",
        read_only=True,
    )
    async def self_environment(user_id: str = "") -> str:
        if not is_superuser(user_id):
            return "无权限：仅管理员可查看运行环境。"
        return "==== 运行环境 ====\n" + "\n".join(_runtime_lines())

    root = project_root()
    if root is None:
        logger.warning(
            "Self-awareness skills: 项目根目录未配置或无法识别，跳过 repo_tree/repo_read"
        )
        return
    allowed = _parse_path_list(root, _ALLOW_ENV)
    denied = _parse_path_list(root, _DENY_ENV)

    @registry.register(
        "repo_tree",
        "以项目根目录为起点查看受限目录树（仅管理员）。path 为相对项目根的路径，"
        "默认 .；depth 1~3。秘密文件、git 元数据与运行数据目录默认不可见。",
        {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "相对项目根目录的路径，默认 .",
                },
                "depth": {
                    "type": "integer",
                    "description": "递归深度，1~3，默认 1",
                },
            },
            "required": [],
        },
        permission="superuser",
        read_only=True,
    )
    async def repo_tree(path: str = ".", depth: int = 1, user_id: str = "") -> str:
        if not is_superuser(user_id):
            return "无权限：仅管理员可浏览项目目录。"
        try:
            depth = max(1, min(int(depth or 1), _MAX_TREE_DEPTH))
        except (TypeError, ValueError):
            return "错误：depth 必须是整数"
        try:
            target, rel = _resolve_repo_path(root, path, allowed, denied)
        except ValueError as exc:
            return str(exc)
        if not target.exists():
            return f"路径不存在：{rel}"
        if target.is_file():
            return f"FILE {rel}"
        lines, truncated = await asyncio.to_thread(
            _tree_lines, target, root, allowed, denied, depth
        )
        text = (
            "==== 项目目录（相对项目根，深度 "
            f"{depth}；受限项已隐藏）====\n" + "\n".join(lines)
        )
        if len(text) > _MAX_TREE_CHARS:
            text = text[:_MAX_TREE_CHARS] + "\n…（目录树过长，已截断）"
        elif truncated:
            text += "\n…（条目过多，已截断）"
        return text

    @registry.register(
        "repo_read",
        "只读项目根目录内的文本文件（仅管理员）。path 必须是相对路径；"
        ".env、config.yaml、密钥、数据库、日志与运行数据目录一律拒绝。",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "相对项目根目录的文件路径"},
            },
            "required": ["path"],
        },
        permission="superuser",
        read_only=True,
    )
    async def repo_read(path: str, user_id: str = "") -> str:
        if not is_superuser(user_id):
            return "无权限：仅管理员可读取项目文件。"
        try:
            target, rel = _resolve_repo_path(root, path, allowed, denied)
        except ValueError as exc:
            return str(exc)
        if not target.exists():
            return f"文件不存在：{rel}"
        if not target.is_file():
            return "目标是目录，请使用 repo_tree"
        if target.suffix.casefold() not in _TEXT_SUFFIXES:
            return "拒绝：只允许读取常见文本文件"
        try:
            return await asyncio.to_thread(_read_text, target, rel)
        except ValueError as exc:
            return str(exc)
        except OSError:
            return "(读取失败，请稍后再试)"

    logger.info(
        "Self-awareness skills registered: self_capabilities, self_environment, "
        "repo_tree, repo_read (project_root=%s, allowlist=%d, denylist=%d)",
        root,
        len(allowed),
        len(denied),
    )


def _read_text(path: Path, rel: Path) -> str:
    size = path.stat().st_size
    if size > _MAX_READ_BYTES:
        raise ValueError(f"拒绝：文件超过 {_MAX_READ_BYTES} 字节上限")
    with path.open("rb") as handle:
        data = handle.read(_MAX_READ_BYTES + 1)
    if len(data) > _MAX_READ_BYTES:
        raise ValueError(f"拒绝：文件超过 {_MAX_READ_BYTES} 字节上限")
    if b"\x00" in data[:8000]:
        raise ValueError("拒绝：二进制文件不进入提示词")
    text = data.decode("utf-8", errors="replace")
    text = re.sub(r"[\x00-\x08\x0e-\x1f\x7f]", "", text)
    if len(text) > _MAX_READ_CHARS:
        text = text[:_MAX_READ_CHARS] + "\n…（文件过长，已截断）"
    return f"==== 项目文件 {rel} ====\n{text}"
