"""cron 命令与 /openclaw 导入的业务逻辑（纯函数，无 nonebot 依赖）。

插件壳（plugins/qq_agent_adapter/cron_cmd.py）只做 ACL 与文本搬运；
本模块可被单测在无 nonebot 初始化的环境独立 import（P2b）。
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import time
from typing import Any

from agentcore.boolenv import env_flag

logger = logging.getLogger(__name__)

# L3（REVIEW-e079b8d..3a3ce4a）：cron 试跑后台任务引用集合。asyncio 事件
# 循环只持 task 弱引用，长跑的 run_job 有被 GC 中途取消的文档化风险
# （CPython 官方建议保存引用）。web「定时」页试跑与这里共用（agentcore 侧
# 定义，plugins 层 import 方向不变）。
_BG_TASKS: set = set()

# 两段确认的内存暂存：token → (时间戳, 数据)；5 分钟过期
_pending: dict[str, tuple[float, dict]] = {}
_PENDING_TTL = 300
_PENDING_MAX = 32
# 试跑器引用：接线处（plugins）把 AgentTurnRunner 挂进来，/cron run 复用真实
# engine/sink——命令逻辑不直接持有 engine 引用。
_RUNNER_REF: list = [None]


def set_runner_ref(runner) -> None:
    _RUNNER_REF.clear()
    _RUNNER_REF.append(runner)


def _confirm_token() -> str:
    return secrets.token_hex(8)


def _prune_pending(now: float) -> None:
    for token, (at, _payload) in list(_pending.items()):
        if now - at > _PENDING_TTL:
            _pending.pop(token, None)
    for token in sorted(_pending, key=lambda key: _pending[key][0])[
        : max(0, len(_pending) - _PENDING_MAX)
    ]:
        _pending.pop(token, None)


def _pop_pending(token: str) -> dict | None:
    _prune_pending(time.time())
    ent = _pending.pop(token, None)
    if ent is None:
        return None
    at, payload = ent
    if time.time() - at > _PENDING_TTL:
        return None
    return payload


_CMD_PREFIX_RE = re.compile(r"^[/!！]?(cron|定时任务)[\s/]*", re.IGNORECASE)
_OPENCLAW_CMD_RE = re.compile(r"^[/!！]?(openclaw)[\s/]*", re.IGNORECASE)


def parse_cron_cmd(raw: str) -> tuple[str, str]:
    """解析 /cron 的参数，返回 (action, rest)：
    - ("list", "")         列表（空参数/未知动词都回落 list，与 /persona 同口径）
    - ("add", json_text)
    - ("update", "job_id json_text")；``edit`` 是别名
    - ("del"|"on"|"off"|"run"|"confirm", job_id 或 token)

    入参可能是**完整消息**（matcher 传 ``str(event.get_message())``，含
    ``/cron`` 前缀），也可能是裸参数（单测）。不剥前缀时 ``/cron on xxx``
    的首 token 是 ``/cron`` → 永远回落 list，所有子命令静默失效
    （2026-11-06 线上「``/cron on`` 始终开不了任务」）。与 /kb /memory
    /persona 的前缀剥离同口径。
    """
    text = _CMD_PREFIX_RE.sub("", (raw or "").strip()).strip()
    tokens = text.split(None, 1)
    if not tokens:
        return "list", ""
    action = tokens[0].strip().lower()
    rest = tokens[1].strip() if len(tokens) > 1 else ""
    if action in {"update", "edit"}:
        return "update", rest
    if action in {"add", "del", "on", "off", "run", "confirm"}:
        return action, rest
    return "list", text


def parse_openclaw_cmd(raw: str) -> str | None:
    """从完整消息/裸参数里取 ``import <目录>`` 的目录；用法不对返回 None。

    与 :func:`parse_cron_cmd` 同源 bug：matcher 传的是完整消息，直接
    ``startswith("import")`` 永远为假 → ``/openclaw import ...`` 只会回用法。
    """
    text = _OPENCLAW_CMD_RE.sub("", (raw or "").strip()).strip()
    if not text.startswith("import"):
        return None
    return text[len("import") :].strip()


def _parse_job_payload(text: str) -> tuple[Any | None, str | None]:
    """把 add 的 JSON 文本解析成单条 job 配置；返回 (job, 错误)。"""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return None, f"不是合法 JSON: {e}"
    from agentcore.scheduler import jobs as jobs_mod

    jobs, errors = jobs_mod.parse_jobs({"jobs": [data]})
    if errors:
        return None, errors[0]
    if not jobs:
        return None, "没有可解析的任务"
    return jobs[0], None


def _record(kind: str, **kw) -> None:
    from agentcore.diagnostics import record

    record(kind, **kw)


def _record_failure(
    action: str, error: object, *, job_id: str = "", owner: str = ""
) -> None:
    _record(
        "cron_failed",
        by=owner or "qq",
        action=action,
        job_id=job_id,
        reason=str(error)[:200],
    )


def _fmt_list(manager, jobs_path=None) -> str:
    from agentcore.scheduler import jobs as jobs_mod

    try:
        jobs, errors = jobs_mod.load(jobs_path)
    except jobs_mod.JobsError as e:
        return f"cron 配置读取失败：{e}"
    if errors:
        head = "\n".join("· " + e for e in errors[:5]) + "\n"
    else:
        head = ""
    if not jobs:
        return (
            (head or "")
            + "当前没有 cron 任务。\n模板：docs/examples/cron-jobs.example.json\n"
            "新增：/cron add <JSON>（见模板字段）"
        )
    lines = []
    from agentcore.tz import fmt_ts

    for j in jobs:
        state = "✓" if j.enabled else "停用"
        next_run = (
            f"，下次 {fmt_ts(j.next_run_at_ms / 1000, '%m-%d %H:%M')}"
            if j.next_run_at_ms
            else ""
        )
        last = f"，上次 {j.last_status}" if j.last_status else ""
        targets = "、".join(j.delivery_targets())
        lines.append(
            f"· [{state}] {j.name}（{j.id}）{j.cron} → {targets}{next_run}{last}"
        )
    return head + "\n".join(lines)


def _fmt_update_preview(preview: dict) -> str:
    lines = [f"修改预览（{preview['job_id']}）："]
    for key in preview["changed"]:
        before = preview["before"][key]
        after = preview["after"][key]
        if key == "message":
            before = str(before)[:120]
            after = str(after)[:120]
        lines.append(f"· {key}: {before!r} → {after!r}")
    next_text = (
        "重算下次触发时间" if preview["recompute_next"] else "保留原下次触发时间"
    )
    lines.append(f"· 下次时间：{next_text}")
    return "\n".join(lines)


def _apply_add(job_payload: Any, jobs_path=None, owner: str = "") -> tuple[bool, str]:
    from agentcore.scheduler import jobs as jobs_mod

    # CronJob 对象与 dict 都接受（dataclass → dict 取运行字段）
    if not isinstance(job_payload, dict):
        job_payload = vars(job_payload)

    # M9：load→改→save 是全量写，整个临界区进**一把**锁（内不得 await，见
    # jobs._LOCKS 的形态说明）。id 查重也必须读锁内的列表——锁外读到的现有 id
    # 集合可能已过期，两个轮次会放过同一个 id。
    try:
        with jobs_mod.write_lock(jobs_path):
            jobs, errors = jobs_mod.load(jobs_path)
            if any(j.id == job_payload["id"] for j in jobs):
                return False, (
                    f"id 已存在：{job_payload['id']}（先 /cron del 再加，或换 id）"
                )
            new = dict(job_payload)
            new["enabled"] = False  # 新任务先停用：/cron run 试跑后再 on
            delete_after_run = env_flag(
                "cron.add.deleteAfterRun", new.get("delete_after_run", False), False
            )
            once_at_ms = int(new.get("once_at_ms") or 0)
            # M16：一次性声明透传并校验绝对时刻与 cron 一致，不能静默降级成周期任务。
            if delete_after_run:
                if once_at_ms <= 0 or once_at_ms > jobs_mod._MAX_TIMESTAMP_MS:
                    return (
                        False,
                        "deleteAfterRun=true 时 onceAtMs 必须为有效的毫秒时间戳",
                    )
                if not jobs_mod._cron_fires_at(
                    str(new.get("cron") or ""), new.get("tz") or None, once_at_ms
                ):
                    return False, "onceAtMs 与 cron 表达式/时区不一致"
            raw_payload = {
                "id": new["id"],
                "name": new["name"],
                "enabled": False,
                # owner：/cron add 的操作者（superuser）——trusted 轮次的权限身份来源
                **({"owner": owner} if owner else {}),
                # trusted：轮次放权声明（默认 False；见 CronJob 字段注释）
                "trusted": env_flag("cron.trusted", new.get("trusted", False), False),
                "schedule": {
                    "kind": "cron",
                    "expr": new["cron"],
                    **({"tz": new["tz"]} if new.get("tz") else {}),
                },
                "payload": {
                    "kind": "agent_turn",
                    "message": new["message"],
                    "channel": new["channel"],
                    **(
                        {"targets": new["targets"]}
                        if new.get("targets")
                        else {"to": new["to"]}
                    ),
                },
                "deleteAfterRun": delete_after_run,
                **({"onceAtMs": once_at_ms} if once_at_ms else {}),
            }
            parsed, errors = jobs_mod.parse_jobs({"jobs": [raw_payload]})
            if errors or not parsed:
                return False, "；".join(errors) or "解析失败"
            jobs.append(parsed[0])
            jobs_mod.save(jobs, jobs_path)
    except jobs_mod.JobsError as e:
        _record_failure("add", e, job_id=str(new.get("id") or ""), owner=owner)
        return False, f"任务配置读写失败：{e}"
    _record("cron_updated", by=owner or "qq", action="add", job_id=new["id"])
    return True, (
        f"已新增（停用状态，试跑后再 /cron on {new['id']}）：\n"
        f"/cron run {new['id']} 试跑 · /cron on {new['id']} 启用"
    )


def run_cron_action(action: str, rest: str, jobs_path=None, owner: str = "") -> str:
    """执行 /cron 动作并返回回复文本（与 matcher 解耦，纯函数可测）。

    ``owner``：操作者 QQ（superuser），落进 job 的 owner 字段（trusted 轮次的
    权限身份来源）与审计 ``by``。
    """
    from agentcore.scheduler import jobs as jobs_mod

    if action == "list":
        return _fmt_list(None, jobs_path)

    if action == "add":
        if not rest:
            return (
                "用法：/cron add <JSON>（字段见 docs/examples/cron-jobs.example.json）"
            )
        job, err = _parse_job_payload(rest)
        if job is None:
            return f"解析失败：{err}"
        token = _confirm_token()
        now = time.time()
        _prune_pending(now)
        _pending[token] = (
            now,
            {
                "action": "add",
                "job": job,
                "owner": owner,
                # add 与 confirm 必须同一落盘目标：不透传的话 confirm 会
                # 写到默认路径（测试/多实例部署下路径分裂）
                "jobs_path": jobs_path,
            },
        )
        _prune_pending(now)
        trust_note = (
            "· ⚠ trusted：到点轮次将以你的权限执行（可调 superuser 技能）\n"
            if getattr(job, "trusted", False)
            else ""
        )
        return (
            f"新增预览（{job.id}）：\n· 名称 {job.name}\n· 周期 {job.cron}"
            f"（{job.tz or '进程时区'}）\n· 投递 → {'、'.join(job.delivery_targets())}\n{trust_note}"
            f"· 内容 {job.message[:120]}\n"
            f"确认落盘（停用状态）：/cron confirm {token}"
        )

    if action == "confirm":
        payload = _pop_pending(rest)
        if payload is None:
            return "确认令牌无效或已过期（5 分钟），请重新发起。"
        if payload.get("action") == "add":
            ok, msg = _apply_add(
                payload["job"], payload.get("jobs_path"), owner=payload.get("owner", "")
            )
            return msg
        if payload.get("action") == "update":
            from agentcore.scheduler.cron_service import apply_update

            try:
                apply_update(
                    payload["job_id"],
                    payload["changes"],
                    actor=payload.get("owner", ""),
                    jobs_path=payload.get("jobs_path"),
                    expected_before=payload.get("expected_before"),
                )
            except jobs_mod.JobsError as e:
                _record_failure(
                    "update",
                    e,
                    job_id=payload.get("job_id", ""),
                    owner=payload.get("owner", ""),
                )
                return f"修改失败：{e}"
            _record(
                "cron_updated",
                by=payload.get("owner") or "qq",
                action="update",
                job_id=payload["job_id"],
                changed=",".join(payload.get("changed") or []),
            )
            return f"已修改：{payload['job_id']}（未改变任务 id）"
        return "未知的确认类型。"

    if action == "update":
        parts = rest.split(None, 1)
        if len(parts) != 2:
            return "用法：/cron update <任务id> <部分字段JSON>（edit 为别名）"
        jid, json_text = parts
        try:
            changes = json.loads(json_text)
        except json.JSONDecodeError as e:
            return f"解析失败：不是合法 JSON: {e}"
        if not isinstance(changes, dict):
            return "解析失败：修改字段必须是 JSON 对象"
        from agentcore.scheduler.cron_service import preview_update

        try:
            preview = preview_update(jid, changes, actor=owner, jobs_path=jobs_path)
        except jobs_mod.JobsError as e:
            _record_failure("update", e, job_id=jid, owner=owner)
            return f"修改预览失败：{e}"
        token = _confirm_token()
        now = time.time()
        _prune_pending(now)
        _pending[token] = (
            now,
            {
                "action": "update",
                "job_id": jid,
                "changes": changes,
                "owner": owner,
                "jobs_path": jobs_path,
                "expected_before": preview["before"],
                "changed": preview["changed"],
            },
        )
        _prune_pending(now)
        return _fmt_update_preview(preview) + f"\n确认落盘：/cron confirm {token}"

    if not rest:
        return "缺任务 id。"
    jid = rest.strip()

    if action == "del":
        # M9：load→改→save 临界区进锁（内不得 await，见 jobs._LOCKS）
        try:
            with jobs_mod.write_lock(jobs_path):
                jobs, _ = jobs_mod.load(jobs_path)
                kept = [j for j in jobs if j.id != jid]
                if len(kept) == len(jobs):
                    return f"没有 id 为 {jid} 的任务。"
                jobs_mod.save(kept, jobs_path)
                jobs_mod.remove_state(jid, jobs_path)
        except jobs_mod.JobsError as e:
            _record_failure("del", e, job_id=jid, owner=owner)
            return f"任务配置读写失败：{e}"
        _record("cron_updated", by=owner or "qq", action="del", job_id=jid)
        return f"已删除：{jid}"

    if action in {"on", "off"}:
        # 启用不是试跑：共享激活逻辑先写未来的 nextRunAtMs，再落盘 enabled。
        # 否则新任务 sidecar=0 会在下一个 tick 立即跑一轮真实 LLM/工具。
        try:
            jobs_mod.set_enabled(jid, action == "on", jobs_path)
        except jobs_mod.JobsError as e:
            _record_failure(action, e, job_id=jid, owner=owner)
            return f"任务配置读写失败：{e}"
        _record("cron_updated", by=owner or "qq", action=action, job_id=jid)
        return f"已{'启用' if action == 'on' else '停用'}：{jid}"

    if action == "run":
        try:
            # 线1-L1（REVIEW-6867995..e079b8d）：六个读写动作里这里曾是唯一
            # 漏透传 jobs_path 的——测试/多实例部署下会去读默认路径
            with jobs_mod.write_lock(jobs_path):
                jobs, _ = jobs_mod.load(jobs_path)
                hit = next((j for j in jobs if j.id == jid), None)
                if hit is None:
                    return f"没有 id 为 {jid} 的任务。"
                if hit.last_status == "partial":
                    return (
                        "该任务上次仅部分目标投递成功，不能整轮重跑（会重复给已成功目标发内容）；"
                        "请检查 lastRun 后重新配置或新建任务。"
                    )
                if hit.last_status == "uncertain":
                    return (
                        "该任务上次投递结果不确定，不能整轮重跑（可能重复投递）；"
                        "请检查 lastRun 后重新配置或新建任务。"
                    )
                runner = _RUNNER_REF[0]
                if runner is None:
                    return "试跑器未接线（bot 尚未完成启动）。"
                if hit.last_status == "running" or (
                    hasattr(runner, "is_running") and runner.is_running(hit.id)
                ):
                    return "该任务正在运行，不能重复试跑；请等待当前轮次结束。"
                claim_token = secrets.token_hex(16)
                claimed = bool(
                    hasattr(runner, "try_claim")
                    and runner.try_claim(hit.id, claim_token)
                )
                if hasattr(runner, "try_claim") and not claimed:
                    return "该任务正在运行，不能重复试跑；请等待当前轮次结束。"
                # 后台试跑（run_job 可能要几十秒），立即回执；结果投递到配置的目标，
                # 状态看 /cron 列表。L3：保存 task 引用（与 web 试跑共用引用集合）。
                import asyncio

                try:
                    task = asyncio.get_running_loop().create_task(
                        runner.run_job(hit, run_id=claim_token)
                        if claimed
                        else runner.run_job(hit)
                    )
                except Exception:
                    if claimed:
                        runner.release_claim(hit.id, claim_token)
                    raise
                _BG_TASKS.add(task)

                def _done(done) -> None:
                    _BG_TASKS.discard(done)
                    if claimed:
                        runner.release_claim(hit.id, claim_token)

                task.add_done_callback(_done)
        except jobs_mod.JobsError as e:
            _record_failure("run", e, job_id=jid, owner=owner)
            return f"读取失败：{e}"
        hints = []
        if hit.delete_after_run:
            hints.append("一次性任务，成功投递后停用（不删除）")
        if hit.trusted:
            hints.append(
                f"trusted，将以 {hit.owner} 权限真实执行一轮"
                if hit.owner
                else "trusted，但 owner 缺失，将按非 trusted 失败关闭执行"
            )
        msg = f"试跑已发起（{jid}）"
        if hints:
            msg += "：" + "；".join(hints)
        targets = "、".join(hit.delivery_targets())
        return msg + f"；结果将投递到 {targets}，完成后状态见 /cron。"

    return f"未知动作：{action}"


def import_openclaw(root: str, *, persona_manager=None, jobs_path=None) -> str:
    """扫描 OpenClaw 工作区目录并分拣导入；返回报告文本。

    - SOUL.md → 用户人格（frontmatter 缺 name 时取名 soul；name 含人格名
      非法字符时折叠为合法名并在报告注明）
    - cron/jobs.json → 合并进 data/cron/jobs.json（按 id 去重，逐条报告；
      导入条目一律先停用——/cron run 试跑认可后再 /cron on）
    - memory/ 暂不支持（格式转换另议）
    全程只增不改：已存在的同名人格/id 一律跳过并报告，绝不覆盖现网配置。
    """
    import re as _re
    from pathlib import Path as _Path

    from agentcore.scheduler import jobs as jobs_mod

    src = _Path(root).expanduser()
    if not src.is_dir():
        return f"目录不存在：{src}"
    report: list[str] = []

    soul = src / "SOUL.md"
    if soul.is_file():
        text = soul.read_text(encoding="utf-8", errors="replace")
        m = _re.search(r"^name:\s*(.+)$", text, _re.MULTILINE)
        name = (m.group(1).strip() if m else "soul") or "soul"
        if persona_manager is not None:
            pm = persona_manager
            if pm.get(name) is None:
                # M4（REVIEW-63f9444..858afcc）：人格名只允许 A-Za-z0-9_-，
                # 中文名是 OpenClaw 迁移最常见形态——旧实现直接把原名交给
                # pm.save 抛 ValueError 且无人捕获，命令崩溃、无回复、无审计。
                # 折叠非法字符（纯非法回落 soul）再落盘，报告里说明改名。
                safe = _re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_") or "soul"
                try:
                    pm.save(safe, f"OpenClaw 导入（{src.name}）", text, default=False)
                except ValueError as e:
                    report.append(f"人格：{name} 落盘失败，已跳过（{e}）")
                else:
                    if safe != name:
                        report.append(
                            f"人格：SOUL.md → {safe}（name 含非法字符，已折叠）"
                        )
                    else:
                        report.append(f"人格：SOUL.md → {safe}")
            else:
                report.append(f"人格：{name} 已存在，跳过（不覆盖）")

    jobs_file = src / "cron" / "jobs.json"
    if jobs_file.is_file():
        try:
            incoming, errors = jobs_mod.load(jobs_file)
        except jobs_mod.JobsError as e:
            report.append(f"cron：读取失败（{e}）")
            incoming = []
        # M9：导入也是 load→append→save 的全量写，临界区进锁（内不得 await）。
        # 入站文件的解析留在锁外——它不碰 jobs.json。
        try:
            with jobs_mod.write_lock(jobs_path):
                current, _ = jobs_mod.load(jobs_path)
                have = {j.id for j in current}
                added = skipped = 0
                for j in incoming:
                    if j.id in have:
                        skipped += 1
                        continue
                    # M8（REVIEW-63f9444..858afcc）：导入一律先停用——无人审核的导入
                    # 条目（enabled=true + 无 state 即 next=0）会在下个 tick 立即向
                    # 目标投递 LLM 产物，与 _apply_add「先停用试跑再启用」同一姿态。
                    j.enabled = False
                    current.append(j)
                    have.add(j.id)
                    added += 1
                jobs_mod.save(current, jobs_path)
        except jobs_mod.JobsError as e:
            report.append(f"cron：落盘失败（{e}）")
        else:
            note = "（均已停用：/cron run 试跑后再 /cron on 逐条启用）" if added else ""
            report.append(f"cron：导入 {added} 条{note}，跳过已存在 {skipped} 条")

    if (src / "memory").is_dir():
        report.append("memory：暂不支持自动导入（格式转换另议），文件已保留原处")

    if not report:
        return "目录里没有可识别的内容（SOUL.md / cron/jobs.json）。"
    return "\n".join(report)
