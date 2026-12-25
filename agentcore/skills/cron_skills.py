"""cron 定时任务的 LLM 自然语言技能（cron_job_add / list / update / cancel）。

让 superuser 可以直接在对话中用自然语言建立/管理 agent_turn 定时任务，
不再需要手写 /cron add <JSON>。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from agentcore import tz
from agentcore.boolenv import env_flag
from agentcore.scheduler.jobs import (
    CronJob,
    JobsError,
    load,
    parse_target,
    save,
    write_lock,
)
from agentcore.scheduler.reminder import parse_when
from agentcore.skills.levels import at_least
from agentcore.workspace.utils import is_superuser

logger = logging.getLogger(__name__)

# 5段 cron 正则粗筛
_CRON_5_RE = re.compile(
    r"^\s*([0-9*,/-]+)\s+([0-9*,/-]+)\s+([0-9*,/-]+)\s+([0-9*,/-]+)\s+([0-9*,/-]+)\s*$"
)


def _resolve_cron_schedule(when: str) -> tuple[str | None, str | None, str | None]:
    """解析时间描述为 (cron_expr, human_label, error)。

    支持：
    1. 标准 5 段 cron 表达式（如 "30 14 * * *"）
    2. 自然语言周期描述（如 "每天下午2点半"、"工作日9点"、"每周一10点"）
    """
    raw = (when or "").strip()
    if not raw:
        return None, None, "时间描述不能为空"

    # 先查是否是直接传的 5 段 cron
    if _CRON_5_RE.match(raw):
        from apscheduler.triggers.cron import CronTrigger

        try:
            CronTrigger.from_crontab(raw)
            return raw, f"cron: {raw}", None
        except Exception as e:
            return None, None, f"cron 表达式非法: {e}"

    # 尝试自然语言解析
    parsed = parse_when(raw)
    if not parsed.get("ok"):
        return None, None, f"没能理解时间「{raw}」：{parsed.get('error')}"

    cron_expr = parsed.get("cron")
    if not cron_expr:
        # 单次时间（如「10 分钟后」）**不能**转成「分 时 日 月 *」——那是个年度
        # cron，明年同一时刻会以原样再触发一次，而界面上还标着「单次执行」
        # （2026-11 评审 M6）。真一次性语义在 reminder：到点投递一次即结束。
        # 这里拒绝并指路，让放权摩擦与语义都对齐命令面。
        if parsed.get("run_at"):
            return (
                None,
                None,
                f"「{raw}」是一次性时间，定时任务是周期语义（会每年重复）；"
                "需要「只跑一次」请用 reminder_add（如「10 分钟后提醒我…」）",
            )
        return None, None, f"「{raw}」未生成有效的周期调度表达式"

    return cron_expr, parsed.get("human", raw), None


def register_cron_skills(
    registry,
    jobs_path: Path | None = None,
) -> None:
    """注册自然语言 cron 管理技能（仅 superuser 可见可用，私聊/群聊均可）。"""

    @registry.register(
        "cron_job_add",
        "为当前用户或群聊创建定时自主任务（agent_turn）。到点后 agent 会自动以指定任务书"
        "执行一轮对话，并可调用工具（发文件、执行脚本、查数据等），结果自动发到目标会话。"
        "when 支持自然语言如「每天下午2点半」「工作日9点」「每周一10点」或标准 5 段 cron 表达式（如「30 14 * * *」）；"
        "task 是交给 agent 的具体指令（如「读取工作区 memorandum.md 用 send_markdown_file 发给我」）；"
        "target 缺省时自动使用当前会话（私聊发给提问者，群聊发到当前群）；"
        "targets 可一次指定多个投递目标（与 target 二选一，最多 8 个）。",
        {
            "type": "object",
            "properties": {
                "when": {
                    "type": "string",
                    "description": "触发时间，如「每天14:30」「工作日9点」「30 14 * * *」",
                },
                "task": {
                    "type": "string",
                    "description": "到点要执行的具体任务内容/指令说明",
                },
                "name": {
                    "type": "string",
                    "description": "任务名称（简短，如「每日备忘录」；缺省自动生成）",
                },
                "target": {
                    "type": "string",
                    "description": "投递目标会话，如 private:123456789 或 group:123456789；缺省自动推导",
                },
                "targets": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 8,
                    "description": "多个投递目标；与 target 二选一，按顺序投递同一份结果",
                },
                "trusted": {
                    "type": "boolean",
                    "description": "是否以管理员最高权限执行任务（可调 run_shell/db_query 等；默认 false，开启前请确认）",
                },
            },
            "required": ["when", "task"],
        },
        permission="superuser",
        platforms=frozenset({"qq"}),
        sessions="all",
        min_level="medium",
    )
    async def cron_job_add_skill(
        when: str,
        task: str,
        name: str = "",
        target: str = "",
        targets: list[str] | None = None,
        trusted: bool = False,
        user_id: str = "",
        group_id: str = "",
    ) -> str:
        if not user_id:
            return "错误：缺失当前提问者身份，无法验证权限"
        if not is_superuser(user_id):
            return "无权限：仅管理员可创建定时任务。"
        if not at_least("medium"):
            return "无权限：当前权限级别不足，cron 管理需要 medium 级别。"
        trusted = env_flag("cron.trusted", trusted, False)

        task = (task or "").strip()
        if not task:
            return "错误：任务指令 (task) 不能为空"

        cron_expr, human_time, err = _resolve_cron_schedule(when)
        if err or not cron_expr:
            return f"错误：{err}"

        # 确定投递目标：targets 与 target 二选一，多目标保存为扩展字段。
        final_targets: list[str] = []
        if targets is not None:
            if (target or "").strip():
                return "错误：target 与 targets 不能同时提供"
            if not isinstance(targets, list) or not (1 <= len(targets) <= 8):
                return "错误：targets 必须为 1–8 个目标的数组"
            for raw in targets:
                value = str(raw or "").strip()
                parsed = parse_target(value)
                if parsed is None:
                    return (
                        f"错误：目标会话格式不合法（{value}），应为 group:<群号> 或 "
                        "private:<QQ号>"
                    )
                canonical = f"{parsed[0]}:{parsed[1]}"
                if canonical not in final_targets:
                    final_targets.append(canonical)
            final_target = final_targets[0]
        else:
            final_target = (target or "").strip()
            if not final_target:
                if group_id:
                    final_target = f"group:{group_id}"
                else:
                    final_target = f"private:{user_id}"
            parsed = parse_target(final_target)
            if parsed is None:
                return (
                    f"错误：目标会话格式不合法（{final_target}），应为 group:<群号> 或 "
                    "private:<QQ号>"
                )
            final_target = f"{parsed[0]}:{parsed[1]}"

        # 任务名称与 id
        job_name = (name or "").strip()
        if not job_name:
            job_name = task[:16].replace("\n", " ")

        from agentcore.scheduler.jobs import _slug

        job_id = _slug(job_name)

        # M9：load→改→save 是全量写，整个临界区进锁（内不得 await——见
        # jobs._LOCKS 的形态说明）。id 去重必须在锁内做：锁外读到的「现有 id
        # 集合」可能已过期，两个轮次会算出同一个 id。
        try:
            with write_lock(jobs_path):
                current_jobs, _ = load(jobs_path)

                # 避免 id 冲突
                base_id = job_id
                counter = 1
                existing_ids = {j.id for j in current_jobs}
                while job_id in existing_ids:
                    job_id = f"{base_id}-{counter}"
                    counter += 1

                new_job = CronJob(
                    id=job_id,
                    name=job_name,
                    # M7：与 /cron add 的放权摩擦对齐——新任务先停用，试跑后再 /cron on。
                    # 一句自然语言就 enabled=True（next_run_at_ms=0，下个 tick 即首跑）
                    # 会把「创建」和「启用」两步确认压成一步。
                    enabled=False,
                    cron=cron_expr,
                    tz=str(tz.zoneinfo()),
                    message=task,
                    channel="onebot",
                    to=final_target,
                    targets=final_targets if len(final_targets) > 1 else [],
                    owner=user_id,
                    trusted=trusted,
                )

                current_jobs.append(new_job)
                save(current_jobs, jobs_path)
        except JobsError as e:
            return f"错误：任务配置读写失败：{e}"

        from agentcore.diagnostics import record

        record(
            "cron_updated",
            by=user_id,
            action="add",
            job_id=job_id,
            via="llm_skill",
        )

        trust_desc = (
            "⚠ 已开启超管权限（可调 run_shell/db_query）" if trusted else "普通沙箱权限"
        )
        return (
            f"已创建定时任务 #{job_id}（{job_name}）（停用状态）：\n"
            f"· 触发周期：{human_time}（cron: {cron_expr}）\n"
            f"· 投递目标：{'、'.join(new_job.delivery_targets())}\n"
            f"· 权限模式：{trust_desc}\n"
            f"· 任务内容：{task}\n"
            f"试跑：/cron run {job_id} · 启用：/cron on {job_id}"
        )

    @registry.register(
        "cron_job_list",
        "列出当前所有的定时自主任务（agent_turn jobs）。",
        {"type": "object", "properties": {}},
        permission="superuser",
        platforms=frozenset({"qq"}),
        sessions="all",
        read_only=True,
        min_level="low",
    )
    async def cron_job_list_skill(user_id: str = "") -> str:
        if not user_id:
            return "错误：缺失当前会话身份"
        if not is_superuser(user_id):
            return "无权限：仅管理员可查看定时任务。"

        try:
            jobs, _ = load(jobs_path)
        except JobsError as e:
            return f"错误：读取任务列表失败：{e}"

        if not jobs:
            return "当前没有任何定时自主任务。"

        lines = [f"当前共有 {len(jobs)} 个定时自主任务："]
        for j in jobs:
            state = "启用" if j.enabled else "停用"
            trust = " [trusted]" if j.trusted else ""
            lines.append(
                f"- #{j.id} [{state}]{trust} {j.name} | 周期: {j.cron} | "
                f"目标: {'、'.join(j.delivery_targets())} | 归属: {j.owner or '-'}"
            )
        return "\n".join(lines)

    @registry.register(
        "cron_job_update",
        "修改一个已有的定时自主任务，不会新建任务。job_id 必填；其余字段只传需要改的部分。"
        "when 支持自然语言周期或标准 5 段 cron；task 是新的任务内容；target/targets 是新的投递目标；"
        "enabled 可启停；trusted 可调整执行权限。改周期或启用时会重算下一次触发时间，"
        "只改内容/目标时保留原下次时间。",
        {
            "type": "object",
            "properties": {
                "job_id": {
                    "type": "string",
                    "description": "要修改的任务 id（从 cron_job_list 获取）",
                },
                "when": {
                    "type": "string",
                    "description": "新的触发周期，如「每天9点」「工作日9点」「0 9 * * *」",
                },
                "task": {
                    "type": "string",
                    "description": "新的任务内容/指令",
                },
                "name": {
                    "type": "string",
                    "description": "新的任务名称",
                },
                "target": {
                    "type": "string",
                    "description": "新的单一投递目标，如 private:123456789 或 group:123456789",
                },
                "targets": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 8,
                    "description": "新的多个投递目标；与 target 二选一，按顺序投递同一份结果",
                },
                "trusted": {
                    "type": "boolean",
                    "description": "是否以管理员最高权限执行；默认不修改",
                },
                "enabled": {
                    "type": "boolean",
                    "description": "是否启用；默认不修改",
                },
            },
            "required": ["job_id"],
        },
        permission="superuser",
        platforms=frozenset({"qq"}),
        sessions="all",
        min_level="medium",
    )
    async def cron_job_update_skill(
        job_id: str,
        when: str | None = None,
        task: str | None = None,
        name: str | None = None,
        target: str | None = None,
        targets: list[str] | None = None,
        trusted: bool | None = None,
        enabled: bool | None = None,
        user_id: str = "",
    ) -> str:
        if not user_id:
            return "错误：缺失当前会话身份"
        if not is_superuser(user_id):
            return "无权限：仅管理员可修改定时任务。"
        if not at_least("medium"):
            return "无权限：当前权限级别不足，cron 管理需要 medium 级别。"

        jid = (job_id or "").strip()
        if not jid:
            return "错误：请提供要修改的任务 id"

        changes: dict = {}
        if when is not None:
            cron_expr, _human_time, err = _resolve_cron_schedule(when)
            if err or not cron_expr:
                return f"错误：{err}"
            changes["cron"] = cron_expr
        if task is not None:
            changes["message"] = task
        if name is not None:
            changes["name"] = name
        if targets is not None:
            if target is not None:
                return "错误：target 与 targets 不能同时提供"
            changes["targets"] = targets
        elif target is not None:
            changes["to"] = target
        if trusted is not None:
            changes["trusted"] = trusted
        if enabled is not None:
            changes["enabled"] = enabled
        if not changes:
            return "错误：没有提供要修改的字段"

        from agentcore.scheduler.cron_service import apply_update

        try:
            apply_update(jid, changes, actor=user_id, jobs_path=jobs_path)
        except JobsError as e:
            return f"错误：任务修改失败：{e}"

        from agentcore.diagnostics import record

        record(
            "cron_updated",
            by=user_id,
            action="update",
            job_id=jid,
            via="llm_skill",
            changed=",".join(sorted(changes)),
        )
        return (
            f"已修改定时任务 #{jid}（未新建任务）\n"
            f"· 修改字段：{', '.join(sorted(changes))}\n"
            "· 只改内容/目标时保留原下次时间；改周期或启用时已重算下次触发"
        )

    @registry.register(
        "cron_job_cancel",
        "取消或删除一个定时自主任务，参数为任务编号 id（如从 cron_job_list 查看到的 id）。",
        {
            "type": "object",
            "properties": {
                "job_id": {
                    "type": "string",
                    "description": "要取消的任务 id",
                }
            },
            "required": ["job_id"],
        },
        permission="superuser",
        platforms=frozenset({"qq"}),
        sessions="all",
        min_level="medium",
    )
    async def cron_job_cancel_skill(job_id: str, user_id: str = "") -> str:
        if not user_id:
            return "错误：缺失当前会话身份"
        if not is_superuser(user_id):
            return "无权限：仅管理员可删除定时任务。"
        if not at_least("medium"):
            return "无权限：当前权限级别不足，cron 管理需要 medium 级别。"

        jid = (job_id or "").strip()
        if not jid:
            return "错误：请提供要取消的任务 id"

        try:
            # M9：整个 load→改→save 进锁（内不得 await，见 jobs._LOCKS 说明）。
            # 「找不到」的判定也必须在锁内读到的列表上做——锁外读到的可能是旧快照。
            with write_lock(jobs_path):
                jobs, _ = load(jobs_path)
                hit = next((j for j in jobs if j.id == jid), None)
                if not hit:
                    return f"未找到编号为 {jid} 的定时任务"
                kept = [j for j in jobs if j.id != jid]
                save(kept, jobs_path)
        except JobsError as e:
            return f"错误：任务配置读写失败：{e}"

        from agentcore.diagnostics import record

        record(
            "cron_updated",
            by=user_id,
            action="del",
            job_id=jid,
            via="llm_skill",
        )
        return f"已成功删除定时任务 #{jid}（{hit.name}）"
