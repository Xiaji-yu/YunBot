#!/usr/bin/env python
"""更新 runner 的 check-only 影子模式。

只读检查：preflight → fetch → 比较 main → GitHub Checks → 工作树 → migration。
不 merge、不 sync、不重启、不写 ``data/state/update.json``；结果写
``data/state/update-runner.json``，需要关注时写 ``update-runner-notice.json``。

与手动 ``/update`` 共用 ``data/state/update.lock``；锁被占用时记 ``skipped``，
避免更新与检查互相踩踏。CI 门禁不允许 ``--skip-ci-check``。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import self_update as su  # noqa: E402
from dotenv import find_dotenv, load_dotenv  # noqa: E402

STATE_DIR = su.STATE_DIR
STATE_FILE = STATE_DIR / "update-runner.json"
NOTICE_FILE = STATE_DIR / "update-runner-notice.json"
TERMINAL_STATUSES = {
    "up_to_date",
    "update_available",
    "ci_failed",
    "migration_required",
    "dirty",
    "refused",
    "failed",
    "skipped",
}
NOTICE_STATUSES = {
    "update_available",
    "ci_failed",
    "migration_required",
    "dirty",
    "refused",
    "failed",
}


def _atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".update-runner-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def write_state(payload: dict) -> None:
    if payload.get("status") in TERMINAL_STATUSES:
        payload.setdefault("finished_at", time.time())
    _atomic_json(STATE_FILE, payload)


def write_notice(payload: dict) -> None:
    if payload.get("status") == "skipped":
        # 锁占用意味着本轮未检查，不是“检查通过”；保留上一轮真实告警。
        return
    if payload.get("status") not in NOTICE_STATUSES:
        try:
            NOTICE_FILE.unlink()
        except FileNotFoundError:
            pass
        return
    _atomic_json(
        NOTICE_FILE,
        {
            "status": payload["status"],
            "reason": payload.get("reason", ""),
            "target_sha": payload.get("target_sha", ""),
            "checked_at": payload.get("checked_at", time.time()),
        },
    )


def migration_changes(prev_sha: str, target_sha: str) -> tuple[bool, list[str]]:
    """目标提交是否改动了迁移注册表或新增/修改了迁移 SQL。

    返回 ``(是否可比较, 变更列表)``；diff 失败不是“需要迁移”，由调用方记 failed。
    """
    proc = su.git(
        "diff",
        "--name-only",
        f"{prev_sha}..{target_sha}",
        "--",
        "agentcore/memory/migrations",
        "agentcore/memory/migrations.py",
    )
    if proc.returncode != 0:
        return False, []
    return True, [line for line in proc.stdout.splitlines() if line.strip()]


def run() -> dict:
    payload: dict = {
        "schema": 1,
        "checked_at": time.time(),
        "mode": "check_only",
        "status": "failed",
        "reason": "",
    }
    lock = su.acquire_lock()
    if lock is None:
        payload.update(status="skipped", reason="更新锁被占用，跳过本轮检查")
        write_state(payload)
        write_notice(payload)
        return payload

    try:
        head = su.git("rev-parse", "HEAD")
        if head.returncode != 0:
            payload["reason"] = "无法读取当前 HEAD"
            return payload
        prev_sha = head.stdout.strip()
        payload["prev_sha"] = prev_sha

        ok, reason = su.preflight()
        if not ok:
            payload.update(
                status="dirty" if "工作树有改动" in reason else "refused",
                reason=reason,
            )
            return payload

        fetch = su.git("fetch", su.REMOTE, su.BRANCH)
        if fetch.returncode != 0:
            payload["reason"] = (
                f"git fetch 失败：{(fetch.stderr or fetch.stdout).strip()[:200]}"
            )
            return payload

        target = su.git("rev-parse", f"{su.REMOTE}/{su.BRANCH}")
        if target.returncode != 0:
            payload["reason"] = "无法解析远端 main"
            return payload
        target_sha = target.stdout.strip()
        payload["target_sha"] = target_sha
        if target_sha == prev_sha:
            payload.update(status="up_to_date", reason="main 无新提交")
            return payload

        ci_ok, ci_reason = su.ci_checks_passed(target_sha)
        if not ci_ok:
            payload.update(status="ci_failed", reason=ci_reason)
            return payload

        dirty = su.dirty_paths()
        blocking = su.blocking_dirty(dirty)
        if blocking:
            payload.update(
                status="dirty",
                reason="工作树有改动（只允许 data/ 与人格目录）",
                dirty=blocking[:20],
            )
            return payload

        comparable, changed_migrations = migration_changes(prev_sha, target_sha)
        payload["migration_comparable"] = comparable
        payload["migration_changes"] = changed_migrations
        if not comparable:
            payload.update(status="failed", reason="无法比较目标提交的 migration 变更")
            return payload
        if changed_migrations:
            payload.update(
                status="migration_required",
                reason="目标提交包含数据库 migration，必须人工评估并演练",
            )
            return payload

        schema = su._schema_versions()
        payload["schema_versions"] = schema
        if schema is None:
            payload["schema_warning"] = "无法读取数据库迁移账本（不阻塞 check-only）"
        payload.update(
            status="update_available",
            reason="main 有新提交且 CI/工作树/migration 检查通过；当前仅检查，未应用",
        )
        return payload
    except Exception as exc:
        payload["reason"] = f"{type(exc).__name__}: {exc}"
        return payload
    finally:
        lock.close()


def execute() -> dict:
    payload = run()
    write_state(payload)
    write_notice(payload)
    return payload


def main() -> int:
    load_dotenv(find_dotenv(usecwd=True))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        payload = execute()
    except Exception as exc:  # 最外层兜底，确保 journal 有结论
        payload = {
            "schema": 1,
            "checked_at": time.time(),
            "mode": "check_only",
            "status": "failed",
            "reason": f"{type(exc).__name__}: {exc}",
        }
        write_state(payload)
        write_notice(payload)
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload.get("status") in TERMINAL_STATUSES else 1


if __name__ == "__main__":
    raise SystemExit(main())
