"""cron agent_turn 的共享更新服务（QQ 命令、LLM 技能与 Web 可复用）。

只负责「给定已授权的部分字段，安全地修改一条既有任务」；鉴权、预览确认和
审计由调用方负责。所有 load→改→save 都走 jobs.write_lock，临界区内不 await。
"""

from __future__ import annotations

import copy
from typing import Any

from agentcore.boolenv import env_flag
from agentcore.scheduler import jobs as jobs_mod

_FIELDS = (
    "name",
    "cron",
    "message",
    "to",
    "targets",
    "tz",
    "enabled",
    "owner",
    "trusted",
    "delete_after_run",
    "once_at_ms",
)
_SCHEDULE_FIELDS = {"cron", "tz", "delete_after_run", "once_at_ms"}


def _clean_changes(changes: dict, actor: str) -> dict:
    if not isinstance(changes, dict):
        raise jobs_mod.JobsError("修改字段必须是对象")
    unknown = sorted(set(changes) - set(_FIELDS))
    if unknown:
        raise jobs_mod.JobsError(f"不支持的修改字段：{', '.join(unknown)}")
    if not changes:
        raise jobs_mod.JobsError("没有可修改的字段")

    if "to" in changes and "targets" in changes:
        raise jobs_mod.JobsError("to 与 targets 不能同时修改")

    out: dict[str, Any] = {}
    for key, value in changes.items():
        if key in {"name", "message", "to", "cron", "tz", "owner"}:
            out[key] = str(value or "").strip()
        elif key == "targets":
            if not isinstance(value, list) or not (
                1 <= len(value) <= jobs_mod._TARGETS_MAX
            ):
                raise jobs_mod.JobsError(
                    f"targets 必须为 1–{jobs_mod._TARGETS_MAX} 个目标的数组"
                )
            targets: list[str] = []
            for item in value:
                target = str(item or "").strip()
                parsed = jobs_mod.parse_target(target)
                if parsed is None:
                    raise jobs_mod.JobsError(
                        "目标会话应为 group:<群号> 或 private:<QQ号>"
                    )
                canonical = f"{parsed[0]}:{parsed[1]}"
                if canonical not in targets:
                    targets.append(canonical)
            out[key] = targets
        elif key in {"enabled", "trusted", "delete_after_run"}:
            out[key] = env_flag(f"cron.update.{key}", value, False)
        elif key == "once_at_ms":
            if isinstance(value, bool):
                raise jobs_mod.JobsError("once_at_ms 必须是毫秒时间戳")
            try:
                out[key] = int(value)
            except (TypeError, ValueError, OverflowError) as e:
                raise jobs_mod.JobsError("once_at_ms 必须是毫秒时间戳") from e
            if out[key] < 0:
                raise jobs_mod.JobsError("once_at_ms 不能为负数")
            if out[key] > jobs_mod._MAX_TIMESTAMP_MS:
                raise jobs_mod.JobsError("once_at_ms 超出可表示范围")

    if "name" in out and not 1 <= len(out["name"]) <= 40:
        raise jobs_mod.JobsError("任务名称长度应为 1–40 字")
    if "message" in out:
        if not out["message"]:
            raise jobs_mod.JobsError("任务内容不能为空")
        if len(out["message"]) > jobs_mod._MSG_MAX:
            raise jobs_mod.JobsError(f"任务内容最多 {jobs_mod._MSG_MAX} 字")
    if "to" in out:
        parsed = jobs_mod.parse_target(out["to"])
        if parsed is None:
            raise jobs_mod.JobsError("目标会话应为 group:<群号> 或 private:<QQ号>")
        out["to"] = f"{parsed[0]}:{parsed[1]}"
    if "cron" in out and not out["cron"]:
        raise jobs_mod.JobsError("cron 表达式不能为空")
    if "tz" in out:
        if not out["tz"]:
            out["tz"] = None
        else:
            from zoneinfo import ZoneInfo

            try:
                ZoneInfo(out["tz"])
            except Exception as e:
                raise jobs_mod.JobsError(f"tz 不是有效 IANA 时区：{out['tz']!r}") from e
    if "owner" in out and out["owner"]:
        if not (out["owner"].isascii() and out["owner"].isdigit()):
            raise jobs_mod.JobsError("owner 应为纯数字 QQ 号")
    return out


def _apply_changes(
    job: jobs_mod.CronJob, changes: dict, actor: str
) -> jobs_mod.CronJob:
    new = copy.copy(job)
    for key, value in changes.items():
        setattr(new, key, value)
    if "targets" in changes:
        new.to = new.targets[0]
        if len(new.targets) == 1:
            new.targets = []
    elif "to" in changes:
        new.targets = []
    if new.trusted and not new.owner and actor:
        new.owner = actor
    if "delete_after_run" in changes and not new.delete_after_run:
        # 从一次性改回周期任务时清掉旧绝对时刻，避免留下误导性配置。
        if "once_at_ms" not in changes:
            new.once_at_ms = 0
    if (
        ("delete_after_run" in changes or "once_at_ms" in changes)
        and new.delete_after_run
        and not new.once_at_ms
    ):
        raise jobs_mod.JobsError("一次性任务必须提供 once_at_ms")
    if new.delete_after_run and _SCHEDULE_FIELDS.intersection(changes):
        if not jobs_mod._cron_fires_at(new.cron, new.tz, new.once_at_ms):
            raise jobs_mod.JobsError(
                "一次性任务改期时请提供与 cron 和时区匹配的 once_at_ms"
            )

    # 用权威解析器复核完整配置，避免各入口各自实现一套校验后逐渐漂移。
    raw = jobs_mod._dump_job(new, jobs_mod._now_ms())
    parsed, errors = jobs_mod.parse_jobs({"jobs": [raw]})
    if errors or not parsed:
        raise jobs_mod.JobsError("；".join(errors) or "任务配置校验失败")
    checked = parsed[0]
    # parse_jobs 只看纯配置；运行态必须从原快照保留，更新配置不等于执行过一次。
    checked.next_run_at_ms = new.next_run_at_ms
    checked.last_run_at_ms = new.last_run_at_ms
    checked.last_status = new.last_status
    checked.last_run = new.last_run
    checked.raw = raw
    return checked


def _public_fields(job: jobs_mod.CronJob) -> dict:
    return {**{key: getattr(job, key) for key in _FIELDS}, "revision": job.revision()}


def _next_plan(
    before: jobs_mod.CronJob, after: jobs_mod.CronJob, changes: dict
) -> tuple[int, bool]:
    enabling = changes.get("enabled") is True and not before.enabled
    schedule_changed = bool(set(changes) & _SCHEDULE_FIELDS)
    if enabling or schedule_changed:
        return jobs_mod._next_fire_ms(after, jobs_mod._now_ms()), True
    return before.next_run_at_ms, False


def preview_update(
    job_id: str, changes: dict, *, actor: str = "", jobs_path=None
) -> dict:
    """校验部分更新并返回预览；不写 jobs.json/state.json。"""
    cleaned = _clean_changes(changes, actor)
    with jobs_mod.write_lock(jobs_path):
        jobs, _ = jobs_mod.load(jobs_path)
        hit = next((j for j in jobs if j.id == job_id), None)
        if hit is None:
            raise jobs_mod.JobsError(f"没有 id 为 {job_id} 的任务")
        after = _apply_changes(hit, cleaned, actor)
        next_ms, recompute = _next_plan(hit, after, cleaned)
        before_fields = _public_fields(hit)
        after_fields = _public_fields(after)
        return {
            "job_id": job_id,
            "changes": cleaned,
            "before": before_fields,
            "after": after_fields,
            "changed": [
                key for key in _FIELDS if before_fields[key] != after_fields[key]
            ],
            "next_run_ms": next_ms,
            "recompute_next": recompute,
        }


def apply_update(
    job_id: str,
    changes: dict,
    *,
    actor: str = "",
    jobs_path=None,
    expected_before: dict | None = None,
) -> jobs_mod.CronJob:
    """应用部分更新；``expected_before`` 用于确认阶段防预览后被覆盖。"""
    cleaned = _clean_changes(changes, actor)
    with jobs_mod.write_lock(jobs_path):
        jobs, _ = jobs_mod.load(jobs_path)
        index = next((i for i, j in enumerate(jobs) if j.id == job_id), None)
        if index is None:
            raise jobs_mod.JobsError(f"没有 id 为 {job_id} 的任务")
        hit = jobs[index]
        if expected_before is not None and _public_fields(hit) != expected_before:
            raise jobs_mod.JobsError("任务在预览后已被修改，请重新发起更新")
        after = _apply_changes(hit, cleaned, actor)
        next_ms, recompute = _next_plan(hit, after, cleaned)
        old_next = hit.next_run_at_ms
        if recompute:
            try:
                jobs_mod.set_next_run(job_id, next_ms, jobs_path, strict=True)
            except Exception as e:
                raise jobs_mod.JobsError(
                    f"任务 {job_id} 下次时间写入失败：{type(e).__name__}"
                ) from e
        try:
            jobs[index] = after
            jobs_mod.save(jobs, jobs_path)
        except Exception:
            if recompute:
                # 配置没写成时把 sidecar 拉回原值，避免旧周期按新时刻触发。
                jobs_mod.set_next_run(job_id, old_next, jobs_path)
            raise
        return after
