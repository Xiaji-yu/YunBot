#!/usr/bin/env python
"""读取本地健康心跳并执行独立 DB 探测；退出 0=健康，1=不健康。

    python scripts/health_check.py
    python scripts/health_check.py --expected-sha <target-sha>

脚本不监听端口、不打印连接串或业务内容。 heartbeat 缺失/过期、PID 或 SHA
不一致、OneBot/Web/DB/scheduler 关键项失败都会返回非 0。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dotenv import find_dotenv, load_dotenv  # noqa: E402
from self_update import ROOT, _pid_runs_this_checkout  # noqa: E402

HEALTH_PATH = ROOT / "data/state/health.json"
BOOT_PATH = ROOT / "data/state/boot.json"
_DB_PROBE_TIMEOUT = 5.0


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _sha_matches(left: str | None, right: str | None) -> bool:
    return bool(left and right and left[:12] == right[:12])


def _max_age() -> float:
    raw = (os.getenv("AGENT_HEALTH_MAX_AGE") or "").strip()
    try:
        value = float(raw) if raw else 15.0
    except ValueError:
        value = 15.0
    return value if math.isfinite(value) and value > 0 else 15.0


async def _db_ok() -> tuple[bool | None, str | None]:
    url = (os.getenv("DATABASE_URL") or "").strip()
    if not url:
        return None, None
    try:
        import asyncpg

        # connect 的 timeout 只约束建连；查询/close 可能同样卡死，需总超时。
        async with asyncio.timeout(_DB_PROBE_TIMEOUT):
            conn = await asyncpg.connect(url, timeout=5)
            try:
                await conn.fetchval("SELECT 1")
            finally:
                await conn.close()
        return True, None
    except Exception as exc:
        return False, f"db: {type(exc).__name__}"


def validate(
    *,
    expected_sha: str | None = None,
    now: float | None = None,
    max_age: float | None = None,
) -> tuple[bool, dict]:
    """纯校验：返回 (ok, 脱敏结果)。独立 DB 探测由 main 追加。"""
    now = time.time() if now is None else now
    max_age = _max_age() if max_age is None else max_age
    health = _read_json(HEALTH_PATH)
    boot = _read_json(BOOT_PATH)
    reasons: list[str] = []

    pid = health.get("pid")
    pid_ok = False
    if isinstance(pid, int) and pid > 0:
        try:
            os.kill(pid, 0)
            pid_ok = _pid_runs_this_checkout(pid)
        except (OSError, ValueError):
            pid_ok = False
    if not pid_ok:
        reasons.append("pid: 进程不存在或不属于本 checkout")

    health_sha = health.get("sha") if isinstance(health.get("sha"), str) else None
    boot_sha = boot.get("sha") if isinstance(boot.get("sha"), str) else None
    if expected_sha:
        if not _sha_matches(health_sha, expected_sha):
            reasons.append("sha: 心跳与期望提交不一致")
        if not _sha_matches(boot_sha, expected_sha):
            reasons.append("boot: 启动标记与期望提交不一致")
    elif not _sha_matches(health_sha, boot_sha):
        reasons.append("sha: 心跳与启动标记不一致")
    if not health_sha:
        reasons.append("sha: 心跳缺少提交指纹")

    heartbeat = health.get("heartbeat_at")
    age: float | None = None
    if not isinstance(heartbeat, (int, float)):
        reasons.append("heartbeat: 缺失或类型错误")
    else:
        age = max(0.0, now - float(heartbeat))
        if age > max_age:
            reasons.append(f"heartbeat: 已过期 {age:.1f}s > {max_age:.1f}s")

    if health.get("shutting_down") is not False:
        reasons.append("shutting_down: 正在停机或字段缺失")
    if health.get("healthy") is not True:
        reasons.append("healthy: 心跳自报不健康")
    if health.get("onebot") is not True:
        reasons.append("onebot: 未连接")
    if health.get("scheduler") is not True:
        reasons.append("scheduler: 未运行或正在 drain")
    if "web" not in health or health.get("web") not in (None, True):
        reasons.append("web: 配置了 Web 但未挂载，或字段缺失")
    if "db" not in health or health.get("db") not in (None, True):
        reasons.append("db: 心跳内 DB 探测失败，或字段缺失")
    errors = health.get("errors")
    if not isinstance(errors, list):
        reasons.append("errors: 字段缺失或类型错误")
    elif errors:
        reasons.append("errors: " + "; ".join(str(e) for e in errors))

    return not reasons, {
        "ok": not reasons,
        "pid": pid,
        "sha": health_sha,
        "heartbeat_age": age,
        "components": {
            "onebot": health.get("onebot"),
            "web": health.get("web"),
            "db": health.get("db"),
            "scheduler": health.get("scheduler"),
            "shutting_down": health.get("shutting_down"),
        },
        "reasons": reasons,
    }


async def main(argv: list[str] | None = None) -> int:
    load_dotenv(find_dotenv(usecwd=True))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-sha", default=None)
    args = parser.parse_args(argv)
    ok, result = validate(expected_sha=args.expected_sha)
    db_ok, db_error = await _db_ok()
    result["independent_db"] = db_ok
    if db_ok is False:
        ok = False
        result["ok"] = False
        result["reasons"].append(db_error or "db: 独立探测失败")
    print(json.dumps(result, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
