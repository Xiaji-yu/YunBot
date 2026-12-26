"""Web「定时」页的后端：cron job（jobs.json）与提醒（schedules 表）的表单化 CRUD。

分工：
- 纯逻辑（频率 → cron 表达式、校验、人话描述）不依赖 NoneBot，可直接单测；
- 落盘复用 ``agentcore.scheduler.jobs`` 的锁/原子写/改前备份；
- 鉴权与两段确认在 ``web.py``，这里只负责「给定已确认的 payload 写进去」。

cron 的星期字段按 **APScheduler** 口径：0=周一 … 6=周日（不是传统 cron 的
0=周日）。``agentcore/scheduler/reminder.py`` 的 ``_WEEK_MAP`` 同口径。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import re
import uuid
from typing import Any

from agentcore import tz
from agentcore.boolenv import env_flag

logger = logging.getLogger(__name__)

FREQS = {
    "once",
    "daily",
    "weekly",
    "weekdays",
    "weekends",
    "odd",
    "even",
    "monthly",
    # 编辑已存任务时回填用：jobs.json 只存 cron 表达式，反推不出原始频率，
    # 直接让管理员编辑表达式（新建表单不暴露这一项，避免绕开校验）。
    "custom",
}
KINDS = {"agent_turn", "reminder"}

_TARGET_RE = re.compile(r"^(private|group):([0-9]{5,12})$")
_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

_WEEKDAY_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

_FREQ_LABELS = {
    "once": "一次",
    "daily": "每天",
    "weekly": "每周",
    "weekdays": "工作日",
    "weekends": "周末",
    "odd": "单日（日期为奇数）",
    "even": "双日（日期为偶数）",
    "monthly": "每月",
    "custom": "自定义",
}


class CronWebError(ValueError):
    """表单/落盘校验错误；消息可直接展示给管理员。"""


# Web 试跑的进程内 in-flight 守卫。键包含 jobs.json 路径，避免测试/多部署目录
# 互相阻塞；值是对应 run_id，完成后由 task callback 摘除。
_INFLIGHT: dict[str, str] = {}


def _run_key(job_id: str) -> str:
    from agentcore.scheduler import jobs as jobs_mod

    return f"{jobs_mod.jobs_path().resolve()}:{job_id}"


def reminder_revision(row: dict) -> str:
    """提醒配置、排期与 params 的稳定指纹。"""
    fields = (
        "id",
        "kind",
        "target",
        "message",
        "user_id",
        "cron",
        "next_run",
        "enabled",
        "action",
        "params",
        "created_at",
        "tz",
    )
    raw = json.dumps(
        {key: row.get(key) for key in fields},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def find_agent_turn(job_id: str):
    """读取单条 agent_turn；不存在返回 None。"""
    from agentcore.scheduler import jobs as jobs_mod

    try:
        jobs, _ = jobs_mod.load()
    except jobs_mod.JobsError as e:
        raise CronWebError(f"cron 配置读取失败：{e}") from e
    return next((job for job in jobs if job.id == job_id), None)


async def find_reminder(store, reminder_id: str) -> dict | None:
    """读取单条提醒（含已停用）；不存在返回 None。"""
    rows = await store.schedule_list(None, include_disabled=True)
    return next(
        (
            row
            for row in rows
            if str(row.get("id")) == str(reminder_id)
            and (row.get("action") or "remind") == "remind"
        ),
        None,
    )


def _parse_hhmm(text: Any) -> tuple[int, int]:
    m = _HHMM_RE.match(str(text or "").strip())
    if not m:
        raise CronWebError("时间格式应为 HH:MM（24 小时制）")
    return int(m.group(1)), int(m.group(2))


def validate_target(text: Any) -> str:
    t = str(text or "").strip()
    if not _TARGET_RE.match(t):
        raise CronWebError("推送路由应为 private:<QQ号> 或 group:<群号>（纯数字）")
    return t


def validate_targets(value: Any) -> list[str]:
    if not isinstance(value, list) or not (1 <= len(value) <= 8):
        raise CronWebError("推送路由必须为 1–8 个目标的数组")
    targets: list[str] = []
    for raw in value:
        target = validate_target(raw)
        if target not in targets:
            targets.append(target)
    return targets


def _resolve_tz(payload: dict) -> tuple[str, dt.tzinfo]:
    """解析前端回传的 IANA 时区；缺省沿用进程调度时区。"""
    raw = str(payload.get("tz") or "").strip()
    if not raw:
        zone = tz.zoneinfo()
        return str(zone), zone
    from zoneinfo import ZoneInfo

    try:
        return raw, ZoneInfo(raw)
    except Exception as e:
        raise CronWebError("tz 应为有效 IANA 时区") from e


_MAX_TIMESTAMP_MS = 253402300799999


def _parse_once_at_ms(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise CronWebError("once_at_ms 必须是毫秒时间戳")
    try:
        out = int(value)
    except (TypeError, ValueError, OverflowError) as e:
        raise CronWebError("once_at_ms 必须是毫秒时间戳") from e
    if out < 0:
        raise CronWebError("once_at_ms 不能为负数")
    if out > _MAX_TIMESTAMP_MS:
        raise CronWebError("once_at_ms 超出可表示范围")
    return out


def _contains_redacted(value: Any) -> bool:
    if isinstance(value, str):
        return "[redacted]" in value
    if isinstance(value, dict):
        return any(_contains_redacted(item) for item in value.values())
    if isinstance(value, list | tuple):
        return any(_contains_redacted(item) for item in value)
    return False


def _next_fire(cron: str, now: dt.datetime) -> dt.datetime:
    from apscheduler.triggers.cron import CronTrigger

    try:
        trigger = CronTrigger.from_crontab(cron, timezone=now.tzinfo)
        nxt = trigger.get_next_fire_time(None, now)
    except Exception as e:
        raise CronWebError(f"cron 表达式无法解析：{e}") from e
    if nxt is None:
        raise CronWebError("该 cron 表达式没有下一次触发时间")
    return nxt


def _cron_fires_at(cron: str, zone: dt.tzinfo, ts_ms: int) -> bool:
    """判断 epoch ms 是否正好是 cron 在指定时区的一次触发时刻。"""
    if ts_ms <= 0 or ts_ms % 1000:
        return False
    from apscheduler.triggers.cron import CronTrigger

    try:
        trigger = CronTrigger.from_crontab(cron, timezone=zone)
    except Exception:
        return False
    instant = dt.datetime.fromtimestamp(ts_ms / 1000, zone)
    nxt = trigger.get_next_fire_time(None, instant - dt.timedelta(milliseconds=1))
    return nxt is not None and int(nxt.timestamp() * 1000) == ts_ms


def build_schedule(
    payload: dict, now: dt.datetime | None = None, *, allow_past_once: bool = False
) -> dict:
    """把表单频率翻译成 (cron 表达式, 是否一次性, 下次触发时间)。"""
    freq = str(payload.get("freq") or "").strip().lower()
    if freq not in FREQS:
        raise CronWebError("频率不合法")
    tz_name, zone = _resolve_tz(payload)
    now = now.astimezone(zone) if now is not None else tz.now().astimezone(zone)
    if freq == "custom":
        cron = str(payload.get("cron") or "").strip()
        if not cron:
            raise CronWebError("自定义 cron 表达式不能为空")
        return {
            "cron": cron,
            "delete_after_run": bool(payload.get("delete_after_run")),
            "next_run": _next_fire(cron, now),
            "tz": tz_name,
        }
    hour, minute = _parse_hhmm(payload.get("time"))
    delete_after_run = False

    if freq == "once":
        raw_date = str(payload.get("date") or "").strip()
        try:
            day = dt.date.fromisoformat(raw_date)
        except ValueError as e:
            raise CronWebError("一次性任务需要 YYYY-MM-DD 格式的日期") from e
        fire_at = dt.datetime.combine(day, dt.time(hour, minute), tzinfo=now.tzinfo)
        if fire_at <= now and not allow_past_once:
            raise CronWebError("一次性任务的时间必须晚于当前时间")
        return {
            "cron": f"{minute} {hour} {day.day} {day.month} *",
            "delete_after_run": True,
            "next_run": fire_at,
            "tz": tz_name,
        }
    elif freq == "daily":
        cron = f"{minute} {hour} * * *"
    elif freq == "weekly":
        days: list[int] = []
        for raw in payload.get("weekdays") or []:
            try:
                d = int(raw)
            except (TypeError, ValueError) as e:
                raise CronWebError("每周的星期取值应为 0–6") from e
            if not 0 <= d <= 6:
                raise CronWebError("每周的星期取值应为 0–6（0=周一，6=周日）")
            if d not in days:
                days.append(d)
        if not days:
            raise CronWebError("每周任务至少要选一天")
        cron = f"{minute} {hour} * * {','.join(str(d) for d in sorted(days))}"
    elif freq == "weekdays":
        cron = f"{minute} {hour} * * 0-4"
    elif freq == "weekends":
        cron = f"{minute} {hour} * * 5,6"
    elif freq == "odd":
        cron = f"{minute} {hour} 1-31/2 * *"
    elif freq == "even":
        cron = f"{minute} {hour} 2-30/2 * *"
    else:  # monthly
        try:
            day = int(payload.get("day") or 0)
        except (TypeError, ValueError) as e:
            raise CronWebError("每月日期应为 1–31") from e
        if not 1 <= day <= 31:
            raise CronWebError("每月日期应为 1–31")
        cron = f"{minute} {hour} {day} * *"

    return {
        "cron": cron,
        "delete_after_run": delete_after_run,
        "next_run": _next_fire(cron, now),
        "tz": tz_name,
    }


def describe(item: dict) -> str:
    """给确认框/列表用的一句人话。"""
    freq = str(item.get("freq") or "")
    label = _FREQ_LABELS.get(freq, freq or "—")
    time_text = str(item.get("time") or "")
    if freq == "weekly":
        names = [
            _WEEKDAY_NAMES[int(d)]
            for d in (item.get("weekdays") or [])
            if 0 <= int(d) <= 6
        ]
        label += "（" + "、".join(names) + "）"
    elif freq == "monthly":
        label += f" {item.get('day')} 号"
    elif freq == "once":
        label += f" {item.get('date')}"
    return f"{label} {time_text}".strip()


def normalize_payload(payload: dict, superusers: set[str]) -> dict:
    """校验并归一化表单；返回可直接落盘的完整字段（也用于 challenge 绑定）。"""
    if not isinstance(payload, dict):
        raise CronWebError("payload 不是对象")
    kind = str(payload.get("kind") or "agent_turn").strip()
    if kind not in KINDS:
        raise CronWebError("任务类型不合法")
    freq = str(payload.get("freq") or "").strip().lower()

    name = str(payload.get("name") or "").strip()
    if not 1 <= len(name) <= 40:
        raise CronWebError("任务名称长度应为 1–40 字")

    message = str(payload.get("message") or "").strip()
    limit = 2000 if kind == "agent_turn" else 200
    if not message:
        raise CronWebError("任务内容不能为空")
    if len(message) > limit:
        raise CronWebError(f"任务内容最多 {limit} 字")

    params = payload.get("params") if kind == "reminder" else {}
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise CronWebError("params 必须是对象")
    if _contains_redacted(params):
        raise CronWebError("params 含脱敏占位符，请刷新后重试")

    raw_targets = payload.get("targets")
    if raw_targets is not None:
        targets = validate_targets(raw_targets)
        if kind == "reminder" and len(targets) > 1:
            raise CronWebError("提醒只支持单个推送目标")
        target = targets[0]
    else:
        target = validate_target(payload.get("target"))
        targets = [target]
    trusted = env_flag("cron_web.trusted", payload.get("trusted"), False)
    owner = str(payload.get("owner") or "").strip()
    if trusted:
        if not owner or owner not in superusers:
            raise CronWebError("trusted 任务必须指定 SUPERUSERS 中的执行身份")
    elif not owner:
        owner = next(iter(sorted(superusers)), "")
    # L1（REVIEW-e079b8d..3a3ce4a）：owner 非空但非 QQ 号时修前一路裸奔到
    # jobs 层才被 load 的 _validate_job 拒（JobsError 不是 CronWebError →
    # web 层 500 裸异常）。这里与 _validate_job 同判据前置校验。
    if owner and not (owner.isascii() and owner.isdigit()):
        raise CronWebError("owner 应为纯数字 QQ 号")
    if kind == "reminder" and not owner:
        raise CronWebError("提醒需要一个归属管理员（SUPERUSERS 为空）")

    tz_name, zone = _resolve_tz(payload)
    requested_once = _parse_once_at_ms(payload.get("once_at_ms"))
    is_edit = bool(str(payload.get("id") or "").strip())
    preserve_once = bool(
        is_edit
        and requested_once
        and freq in {"once", "custom"}
        and (freq == "once" or payload.get("delete_after_run"))
    )
    schedule = build_schedule(payload, allow_past_once=preserve_once)
    delete_after_run = bool(schedule["delete_after_run"])
    if delete_after_run:
        if requested_once is not None:
            if requested_once <= 0:
                raise CronWebError("一次性任务必须提供有效的 once_at_ms")
            next_run = dt.datetime.fromtimestamp(requested_once / 1000, zone)
            if freq == "once":
                expected_cron = f"{next_run.minute} {next_run.hour} {next_run.day} {next_run.month} *"
                if (
                    schedule["cron"] != expected_cron
                    or schedule["next_run"].year != next_run.year
                ):
                    raise CronWebError("once_at_ms 与日期/时间不一致")
            elif freq == "custom" and not _cron_fires_at(
                schedule["cron"], zone, requested_once
            ):
                raise CronWebError("once_at_ms 与自定义 cron 表达式不一致")
        else:
            # 改期/未回传旧绝对时间：按新 schedule 重算一次性触发时刻。
            next_run = schedule["next_run"]
        once_at_ms = int(next_run.timestamp() * 1000)
    else:
        next_run = schedule["next_run"]
        once_at_ms = 0
    enabled = payload.get("enabled")
    # 提醒是固定文本、不走 LLM：只支持启用态，trusted 没有执行语义。
    if kind == "reminder":
        if trusted:
            raise CronWebError("提醒不支持 trusted 执行权限")
        if enabled is False:
            raise CronWebError("提醒只支持启用态")
        enabled = True
    else:
        # trusted 任务默认停用（与 /cron add 的 M7 两步确认一致）；普通任务
        # 默认启用。前端也会按这个规则初始化开关。
        if enabled is None:
            enabled = not trusted
        else:
            enabled = env_flag("cron_web.enabled", enabled, False)

    return {
        "id": str(payload.get("id") or "").strip(),
        "revision": str(
            payload.get("revision") or payload.get("base_revision") or ""
        ).strip(),
        "kind": kind,
        "name": name,
        "message": message,
        "target": target,
        "targets": targets,
        "params": params,
        "preserve_params": kind == "reminder"
        and is_edit
        and payload.get("params") is None,
        "freq": freq,
        "time": str(payload.get("time") or "").strip(),
        "date": str(payload.get("date") or "").strip(),
        "weekdays": list(payload.get("weekdays") or []),
        "day": payload.get("day"),
        "trusted": trusted,
        "owner": owner,
        "enabled": enabled,
        "cron": schedule["cron"],
        "tz": tz_name,
        "delete_after_run": delete_after_run,
        # JSON 里不塞 datetime（前端/confirm 绑定都要可序列化）
        "next_run_ts": next_run.timestamp(),
        "once_at_ms": once_at_ms,
        "next_run_text": next_run.strftime("%m-%d %H:%M"),
    }


# ---------------------------------------------------------------- 读取


def _normalize_param_key(key: str) -> str:
    """camelCase / 连字符 / 下划线统一成 snake_case 再做凭据键匹配（M28）。"""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key)
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _safe_params(value):
    """递归复制提醒 params，并脱敏凭据类键；其余 JSON 内容原样返回。"""
    if isinstance(value, dict):
        out = {}
        for raw_key, item in value.items():
            key = str(raw_key)
            normalized = _normalize_param_key(key)
            if normalized in {"key", "auth", "bearer", "session"} or any(
                part in normalized
                for part in (
                    "api_key",
                    "apikey",
                    "auth_key",
                    "session_id",
                    "client_secret",
                    "token",
                    "secret",
                    "password",
                    "passwd",
                    "authorization",
                    "cookie",
                    "credential",
                    "private_key",
                    "access_key",
                    "database_url",
                    "dsn",
                )
            ):
                out[key] = "[redacted]"
            else:
                out[key] = _safe_params(item)
        return out
    if isinstance(value, list | tuple):
        return [_safe_params(item) for item in value]
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


def agent_turn_detail(job_id: str) -> dict:
    """鉴权面编辑详情：完整正文 + 安全元数据，不暴露 jobs.json raw。"""
    hit = find_agent_turn(job_id)
    if hit is None:
        raise CronWebError("job_not_found")
    detail = hit.public()
    detail.update(
        {
            "kind": "agent_turn",
            "target": hit.to,
            "tz": hit.tz or str(tz.zoneinfo()),
            "message": hit.message,
        }
    )
    return detail


async def reminder_detail(store, reminder_id: str) -> dict:
    """鉴权面提醒编辑详情：完整正文与脱敏 params。"""
    row = await find_reminder(store, reminder_id)
    if row is None:
        raise CronWebError("reminder_not_found")
    next_run = row.get("next_run")
    schedule_kind = str(row.get("kind") or "once")
    target = str(row.get("target") or "")
    return {
        "id": row.get("id"),
        "kind": "reminder",
        "schedule_kind": schedule_kind,
        "name": "提醒",
        "message": row.get("message") or "",
        "params": _safe_params(row.get("params") or {}),
        "target": target,
        "targets": [target],
        "owner": row.get("user_id") or "",
        "cron": row.get("cron") or "",
        "enabled": bool(row.get("enabled")),
        "next_run": next_run,
        "once_at_ms": int(float(next_run) * 1000)
        if schedule_kind != "cron" and next_run
        else 0,
        "tz": str(row.get("tz") or tz.zoneinfo()),
        "delete_after_run": schedule_kind != "cron",
        "trusted": False,
        "revision": reminder_revision(row),
    }


async def list_all(store=None) -> dict:
    """jobs.json + 提醒列表；只回安全元数据，不回任务正文或存储私有字段。"""
    from agentcore.scheduler import jobs as jobs_mod

    try:
        jobs, errors = jobs_mod.load()
    except jobs_mod.JobsError as e:
        raise CronWebError(f"cron 配置读取失败：{e}") from e
    errors = list(errors)

    effective_tz = str(tz.zoneinfo())
    out_jobs = []
    for j in jobs:
        d = j.public()
        d["tz"] = j.tz or effective_tz
        out_jobs.append(d)

    reminders: list[dict] = []
    if store is not None:
        try:
            rows = await store.schedule_list(None, include_disabled=False)
            for row in rows:
                if (row.get("action") or "remind") != "remind":
                    continue
                next_run = row.get("next_run")
                once = str(row.get("kind") or "") != "cron"
                reminders.append(
                    {
                        "id": row.get("id"),
                        "kind": row.get("kind"),
                        "cron": row.get("cron") or "",
                        "target": row.get("target") or "",
                        "owner": row.get("user_id") or "",
                        "enabled": bool(row.get("enabled")),
                        "next_run": next_run,
                        "once_at_ms": int(float(next_run) * 1000)
                        if once and next_run
                        else 0,
                        "tz": str(row.get("tz") or effective_tz),
                        "revision": reminder_revision(row),
                    }
                )
        except Exception as e:
            logger.warning("读取提醒列表失败", exc_info=True)
            errors.append(f"读取提醒列表失败：{type(e).__name__}")
    return {"jobs": out_jobs, "reminders": reminders, "errors": errors}


# ---------------------------------------------------------------- 写入


def _unique_id(jobs: list, base: str) -> str:
    existing = {j.id for j in jobs}
    if base not in existing:
        return base
    n = 1
    while f"{base}-{n}" in existing:
        n += 1
    return f"{base}-{n}"


def _check_item_revision(item: dict, expected_revision: str | None) -> None:
    supplied = str(item.get("revision") or "")
    if expected_revision is not None and supplied and supplied != expected_revision:
        raise CronWebError("stale_revision")


def save_agent_turn(item: dict, *, expected_revision: str | None = None) -> str:
    from agentcore.scheduler import jobs as jobs_mod

    _check_item_revision(item, expected_revision)
    tz_name, zone = _resolve_tz(item)
    delete_after_run = bool(item.get("delete_after_run"))
    once_at_ms = _parse_once_at_ms(item.get("once_at_ms")) or 0
    if delete_after_run and once_at_ms <= 0:
        raise CronWebError("一次性任务必须提供有效的 once_at_ms")
    if not delete_after_run:
        once_at_ms = 0
    elif int(item["next_run_ts"] * 1000) != once_at_ms:
        raise CronWebError("once_at_ms 与下次执行时间不一致")
    elif item.get("enabled") and once_at_ms <= int(
        tz.now().astimezone(zone).timestamp() * 1000
    ):
        raise CronWebError("一次性任务的时间必须晚于当前时间")

    path = jobs_mod.jobs_path()
    try:
        with jobs_mod.write_lock(path):
            jobs, errors = jobs_mod.load(path)
            if errors:
                raise CronWebError(
                    "cron 配置存在无效条目，已禁止写入；请先修复 jobs.json："
                    + "；".join(errors[:3])
                )
            jid = item.get("id") or ""
            hit = next((j for j in jobs if j.id == jid), None) if jid else None
            if expected_revision is not None:
                current_revision = hit.revision() if hit is not None else ""
                if current_revision != expected_revision:
                    raise CronWebError("stale_revision")
            if hit is None:
                if jid:
                    raise CronWebError("任务不存在（可能已被删除），请刷新后重试")
                jid = _unique_id(jobs, jobs_mod._slug(item["name"]))
                hit = jobs_mod.CronJob(
                    id=jid,
                    name=item["name"],
                    enabled=item["enabled"],
                    cron=item["cron"],
                    message=item["message"],
                    to=item["target"],
                    targets=item["targets"] if len(item["targets"]) > 1 else [],
                    channel="onebot",
                    tz=tz_name,
                    delete_after_run=delete_after_run,
                    created_at_ms=0,
                    owner=item["owner"],
                    trusted=item["trusted"],
                    once_at_ms=once_at_ms,
                )
                jobs.append(hit)
            else:
                hit.name = item["name"]
                hit.enabled = item["enabled"]
                hit.cron = item["cron"]
                hit.message = item["message"]
                hit.to = item["target"]
                hit.targets = item["targets"] if len(item["targets"]) > 1 else []
                hit.tz = tz_name
                hit.delete_after_run = delete_after_run
                hit.owner = item["owner"]
                hit.trusted = item["trusted"]
                hit.once_at_ms = once_at_ms
            # M13：启用任务必须先严格写入 sidecar 的下次时间；失败时不落 enabled，
            # 否则 sidecar 缺失/为 0 会被下一个 tick 当成立即执行。
            state_file = path.parent / jobs_mod.STATE_FILENAME
            try:
                state_before = state_file.read_bytes()
            except FileNotFoundError:
                state_before = None
            try:
                jobs_mod.set_next_run(
                    jid,
                    int(item["next_run_ts"] * 1000),
                    path,
                    strict=bool(item["enabled"]),
                )
            except Exception as e:
                raise CronWebError(f"下次执行时间写入失败：{type(e).__name__}") from e
            try:
                jobs_mod.save(jobs, path)
            except Exception:
                # jobs 未落盘：恢复 sidecar 原状，避免孤儿 nextRunAtMs。
                try:
                    if state_before is None:
                        state_file.unlink(missing_ok=True)
                    else:
                        jobs_mod._atomic_write(state_file, state_before.decode("utf-8"))
                except Exception:
                    logger.warning("回滚 cron 运行态失败", exc_info=True)
                raise
    except jobs_mod.JobsError as e:
        raise CronWebError(f"cron 配置读写失败：{e}") from e
    return jid


async def save_reminder(
    item: dict, store, *, expected_revision: str | None = None
) -> str:
    from agentcore.memory.store import ScheduleConflict

    params = item.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise CronWebError("params 必须是对象")
    if _contains_redacted(params):
        raise CronWebError("params 含脱敏占位符，请刷新后重试")
    _check_item_revision(item, expected_revision)
    current = None
    if item.get("id"):
        current = await find_reminder(store, str(item["id"]))
        if current is None or not current.get("enabled", True):
            raise CronWebError("stale_revision")
        if (
            expected_revision is not None
            and reminder_revision(current) != expected_revision
        ):
            raise CronWebError("stale_revision")
        if item.get("preserve_params", "params" not in item):
            params = current.get("params") or {}
    # Web 确认路径必须原子替换，禁止降级为先建后删。
    atomic = current is not None and expected_revision is not None
    once = item["freq"] == "once" or bool(item.get("delete_after_run"))
    try:
        new_id = await store.schedule_add(
            kind="once" if once else "cron",
            target=item["target"],
            message=item["message"],
            user_id=item["owner"],
            cron="" if once else item["cron"],
            next_run=item["next_run_ts"],
            action="remind",
            params=params,
            tz=str(item.get("tz") or tz.zoneinfo()),
            **({"replace_expected": current} if atomic else {}),
        )
    except ScheduleConflict as exc:
        raise CronWebError("stale_revision") from exc
    if not atomic and item.get("id") and item["id"] != new_id:
        try:
            if not await store.schedule_cancel(
                item["id"], user_id=None, expected=current
            ):
                raise CronWebError("stale_revision")
        except Exception:
            # add 已成功：必须补偿停用新行，避免端点报错后两条提醒都生效。
            # 补偿也失败时保留原始异常，由上层记录失败审计与可读错误。
            try:
                if not await store.schedule_cancel(new_id, user_id=None):
                    logger.error("提醒编辑补偿未生效：new_id=%s", new_id)
            except Exception:
                logger.exception("提醒编辑补偿停用失败：new_id=%s", new_id)
            raise
    return new_id


def toggle_agent_turn(
    job_id: str, enabled: bool, *, expected_revision: str | None = None
) -> None:
    from agentcore.scheduler import jobs as jobs_mod

    try:
        jobs_mod.set_enabled(job_id, enabled, expected_revision=expected_revision)
    except jobs_mod.JobsError as e:
        raise CronWebError(str(e)) from e


def delete_agent_turn(job_id: str, *, expected_revision: str | None = None) -> None:
    from agentcore.scheduler import jobs as jobs_mod

    path = jobs_mod.jobs_path()
    try:
        with jobs_mod.write_lock(path):
            jobs, errors = jobs_mod.load(path)
            if errors:
                raise CronWebError(
                    "cron 配置存在无效条目，已禁止写入；请先修复 jobs.json："
                    + "；".join(errors[:3])
                )
            hit = next((j for j in jobs if j.id == job_id), None)
            if expected_revision is not None:
                current_revision = hit.revision() if hit is not None else ""
                if current_revision != expected_revision:
                    raise CronWebError("stale_revision")
            kept = [j for j in jobs if j.id != job_id]
            if len(kept) == len(jobs):
                raise CronWebError("任务不存在（可能已被删除）")
            jobs_mod.save(kept, path)
            jobs_mod.remove_state(job_id, path)
    except jobs_mod.JobsError as e:
        raise CronWebError(f"cron 配置读写失败：{e}") from e


async def delete_reminder(
    reminder_id: str, store, *, expected_revision: str | None = None
) -> None:
    current = None
    if expected_revision is not None:
        current = await find_reminder(store, reminder_id)
        current_revision = reminder_revision(current) if current is not None else ""
        if current is None or current_revision != expected_revision:
            raise CronWebError("stale_revision")
    ok = await store.schedule_cancel(
        reminder_id,
        user_id=None,
        **({"expected": current} if current is not None else {}),
    )
    if not ok:
        if expected_revision is not None:
            raise CronWebError("stale_revision")
        raise CronWebError("提醒不存在（可能已被删除）")


def start_agent_turn_run(
    job_id: str, *, expected_revision: str | None = None
) -> dict[str, str]:
    """校验并启动一次试跑，返回消息与供前端对账的 run_id。"""
    import asyncio

    from agentcore.scheduler import cron_admin
    from agentcore.scheduler import jobs as jobs_mod

    runner = cron_admin._RUNNER_REF[0]
    if runner is None:
        raise CronWebError("试跑器未接线（bot 尚未完成启动）")
    path = jobs_mod.jobs_path()
    try:
        with jobs_mod.write_lock(path):
            jobs, errors = jobs_mod.load(path)
            if errors:
                raise CronWebError(
                    "cron 配置存在无效条目，请先修复 jobs.json 后再试跑："
                    + "；".join(errors[:3])
                )
            hit = next((j for j in jobs if j.id == job_id), None)
            if expected_revision is not None:
                current_revision = hit.revision() if hit is not None else ""
                if current_revision != expected_revision:
                    raise CronWebError("stale_revision")
            if hit is None:
                raise CronWebError("任务不存在（可能已被删除）")
            if hit.last_status == "partial":
                raise CronWebError(
                    "该任务上次仅部分目标投递成功，不能整轮重跑（会重复给已成功目标发内容）；"
                    "请检查 lastRun 后重新配置或新建任务"
                )
            if hit.last_status == "uncertain":
                raise CronWebError(
                    "该任务上次投递结果不确定，不能整轮重跑（可能重复投递）；"
                    "请检查 lastRun 后重新配置或新建任务"
                )
            key = _run_key(job_id)
            if (
                key in _INFLIGHT
                or hit.last_status == "running"
                or (hasattr(runner, "is_running") and runner.is_running(job_id))
            ):
                raise CronWebError("job_running")
            run_id = uuid.uuid4().hex
            _INFLIGHT[key] = run_id
            # 先同步登记到 runner 的共享 admission 表，再 create_task：否则从
            # create_task 到 run_job 真正开始写 running 之间，tick 可能抢先再跑。
            claimed = bool(
                hasattr(runner, "try_claim") and runner.try_claim(job_id, run_id)
            )
            if hasattr(runner, "try_claim") and not claimed:
                _INFLIGHT.pop(key, None)
                raise CronWebError("job_running")
            # L3（REVIEW-e079b8d..3a3ce4a）：事件循环只持 task 弱引用，长跑 run_job
            # 有被 GC 中途取消的文档化风险——保存引用，完成即摘（/cron run 试跑同型）。
            from agentcore.scheduler.cron_admin import _BG_TASKS

            try:
                task = asyncio.get_running_loop().create_task(
                    runner.run_job(hit, run_id=run_id)
                )
            except Exception:
                _INFLIGHT.pop(key, None)
                if claimed:
                    runner.release_claim(job_id, run_id)
                raise
            _BG_TASKS.add(task)

            def _done(done) -> None:
                _BG_TASKS.discard(done)
                if _INFLIGHT.get(key) == run_id:
                    _INFLIGHT.pop(key, None)
                if claimed:
                    runner.release_claim(job_id, run_id)
                if not done.cancelled():
                    exc = done.exception()
                    if exc is not None:
                        logger.error("cron web run %s failed: %s", run_id, exc)

            task.add_done_callback(_done)
    except jobs_mod.JobsError as e:
        raise CronWebError(f"cron 配置读取失败：{e}") from e
    hints = []
    if hit.delete_after_run:
        hints.append("一次性任务，成功投递后停用（不删除）")
    if hit.trusted:
        hints.append(
            f"trusted，将以 {hit.owner} 权限真实执行一轮"
            if hit.owner
            else "trusted，但 owner 缺失，将按非 trusted 失败关闭执行"
        )
    msg = f"试跑已发起：{job_id}"
    if hints:
        msg += "（" + "；".join(hints) + "）"
    return {"message": msg, "run_id": run_id}


def run_agent_turn(job_id: str, *, expected_revision: str | None = None) -> str:
    """兼容旧 Python 调用方：只返回试跑消息。"""
    return start_agent_turn_run(job_id, expected_revision=expected_revision)["message"]
