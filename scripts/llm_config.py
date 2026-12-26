#!/usr/bin/env python3
"""独立维护 LLM provider JSON：status / migrate / reset。

只读写 provider 文件与当前环境变量，不启动机器人、不依赖 NoneBot。
输出只包含路径、数量与字段名，绝不打印 API key 或其它配置值。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agentcore.llm import providers as ps  # noqa: E402

_BACKUP_KEEP = 10


def _load_env() -> None:
    raw = os.getenv("AGENT_ENV_FILE", "").strip()
    path = Path(raw).expanduser() if raw else ROOT / ".env"
    if path.is_file():
        load_dotenv(path, override=False)


def _current_cfg() -> Any:
    from agentcore.llm.client import _LLMCfg

    return _LLMCfg()


def _resolve_path(path: Path | None) -> Path:
    return path if path is not None else ps.providers_path()


def _backup_file_0600(path: Path) -> Path:
    if path.is_symlink():
        raise ps.ProviderConfigError("providers_file_is_symlink")
    backup_dir = path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 10**6:06d}"
    backup = backup_dir / f"{path.name}.{stamp}.bak"
    fd = os.open(
        backup,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        with os.fdopen(fd, "wb") as out, path.open("rb") as src:
            shutil.copyfileobj(src, out)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(backup, 0o600)
    except Exception:
        backup.unlink(missing_ok=True)
        raise
    for old in sorted(backup_dir.glob(f"{path.name}.*.bak"))[:-_BACKUP_KEEP]:
        old.unlink(missing_ok=True)
    return backup


def build_status(path: Path | None = None, cfg: Any | None = None) -> dict[str, Any]:
    p = _resolve_path(path)
    cfg = cfg if cfg is not None else _current_cfg()
    report: dict[str, Any] = {
        "path": str(p),
        "exists": p.exists(),
        "valid": False,
        "usable": False,
        "providers": 0,
        "active": None,
        "file_reason": None,
        "env_usable": False,
        "env_reason": None,
        "env_drift": [],
    }
    try:
        file_cfg = ps.load(p)
    except FileNotFoundError:
        report["file_reason"] = "file_missing"
    except ps.ProviderConfigError as exc:
        report["file_reason"] = str(exc)
    except OSError as exc:
        report["file_reason"] = type(exc).__name__
    else:
        report["valid"] = True
        report["providers"] = len(file_cfg.providers)
        report["active"] = file_cfg.active
        report["usable"] = any(ps.provider_usable(prov) for prov in file_cfg.providers)
        report["env_drift"] = ps.env_drift(file_cfg, cfg)
    try:
        migrated = ps.migrate_from_env(cfg)
    except Exception as exc:
        report["env_reason"] = type(exc).__name__
    else:
        report["env_usable"] = bool(migrated.providers)
    return report


def _format_status(report: dict[str, Any]) -> str:
    def yes_no(value: bool) -> str:
        return "yes" if value else "no"

    drift = report["env_drift"]
    lines = [
        f"provider_file: {report['path']}",
        f"exists: {yes_no(report['exists'])}",
        f"valid: {yes_no(report['valid'])}",
        f"usable: {yes_no(report['usable'])}",
        f"providers: {report['providers']}",
        f"active: {report['active'] or '-'}",
        f"env_usable: {yes_no(report['env_usable'])}",
        f"env_drift: {', '.join(drift) if drift else 'none'}",
    ]
    if report.get("file_reason"):
        lines.append(f"file_reason: {report['file_reason']}")
    if report.get("env_reason"):
        lines.append(f"env_reason: {report['env_reason']}")
    return "\n".join(lines)


def run_migrate(path: Path | None = None, cfg: Any | None = None) -> tuple[bool, str]:
    p = _resolve_path(path)
    cfg = cfg if cfg is not None else _current_cfg()
    migrated = ps.migrate_from_env(cfg)
    if not migrated.providers:
        return (
            False,
            "no usable LLM config in env (model/base_url/api_key required); "
            f"provider file not written: {p}",
        )
    existed = p.exists()
    try:
        ps.save(migrated, p)
        verified = ps.load(p)
        mode = ps.restore_mode(p)
    except (ps.ProviderConfigError, OSError) as exc:
        return False, f"migrate failed: {exc}"
    if verified.active != migrated.active or len(verified.providers) != len(
        migrated.providers
    ):
        return False, "migrate verify failed: provider file content mismatch"
    if mode != 0o600:
        return False, f"migrate verify failed: expected mode 0600, got {mode:04o}"
    backup = f" (backup: {p.parent / 'backups'})" if existed else ""
    return (
        True,
        f"migrated {len(migrated.providers)} providers -> {p} (mode 0600){backup}",
    )


def run_reset(path: Path | None = None) -> tuple[bool, str]:
    p = _resolve_path(path)
    if p.is_symlink():
        return False, "reset refused: providers_file_is_symlink"
    if not p.exists():
        return True, f"provider file not found: {p} (nothing to reset)"
    try:
        backup = _backup_file_0600(p)
        p.unlink()
    except (ps.ProviderConfigError, OSError) as exc:
        return False, f"reset failed: {exc}"
    return True, f"reset complete: removed {p}; backup -> {backup}"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="查看/迁移/重置 LLM provider JSON（不打印密钥）"
    )
    parser.add_argument(
        "--path",
        default=None,
        help="provider JSON 路径（默认读取 AGENT_LLM_PROVIDERS_FILE 或 data/llm-providers.json）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    status = sub.add_parser("status", help="只读查看文件状态、可用性与 env drift")
    status.add_argument("--json", action="store_true", help="输出 JSON")
    status.add_argument("--path", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    migrate = sub.add_parser("migrate", help="从当前 env 迁移并写 provider JSON")
    migrate.add_argument("--path", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    reset = sub.add_parser("reset", help="先备份再删除 provider JSON")
    reset.add_argument("--path", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    _load_env()
    args = _build_parser().parse_args(argv)
    path = Path(args.path).expanduser() if args.path else None
    if args.command == "status":
        report = build_status(path)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        else:
            print(_format_status(report))
        return 0
    if args.command == "migrate":
        ok, message = run_migrate(path)
    else:
        ok, message = run_reset(path)
    print(message, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
