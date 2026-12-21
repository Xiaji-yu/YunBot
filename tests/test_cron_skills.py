"""cron 定时任务的自然语言 LLM 技能测试（cron_job_add / list / cancel）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from agentcore.diagnostics import recent
from agentcore.scheduler import jobs as jobs_mod
from agentcore.skills.cron_skills import register_cron_skills
from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry

_SU = "2224513919"


@pytest.fixture(autouse=True)
def _superuser_env(monkeypatch):
    monkeypatch.setenv("SUPERUSERS", _SU)
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
    # CI 不带本地 .env；显式固定群白名单，避免测试依赖开发机配置。
    monkeypatch.setenv("ALLOWED_GROUPS", "1108838060")


def _make_reg(jobs_path: Path, superusers=None):
    su = set(superusers) if superusers is not None else {_SU}
    reg = SkillRegistry(permission_checker=PermissionChecker(superusers=su))
    register_cron_skills(reg, jobs_path=jobs_path)
    return reg


class TestCronSkills:
    @pytest.mark.parametrize(
        "name",
        ["cron_job_add", "cron_job_update", "cron_job_cancel"],
    )
    def test_cron_mutation_skills_declare_high_min_level(self, tmp_path, name):
        reg = _make_reg(tmp_path / "jobs.json")
        assert reg.skills[name].min_level == "high"

    def test_cron_list_stays_low_min_level(self, tmp_path):
        reg = _make_reg(tmp_path / "jobs.json")
        assert reg.skills["cron_job_list"].min_level == "low"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("level", ["low", "medium"])
    async def test_cron_mutations_hidden_below_high_but_list_visible(
        self, tmp_path, monkeypatch, level
    ):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", level)
        reg = _make_reg(tmp_path / "jobs.json")

        names = {s["function"]["name"] for s in reg.get_schemas(_SU, group_id=None)}
        assert "cron_job_list" in names
        assert "cron_job_add" not in names
        assert "cron_job_update" not in names
        assert "cron_job_cancel" not in names
        assert "当前没有任何定时自主任务" in await reg.execute(
            "cron_job_list", user_id=_SU
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("level", ["low", "medium"])
    async def test_cron_handlers_recheck_high_when_registry_bypassed(
        self, tmp_path, monkeypatch, level
    ):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", level)
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)

        class _AllowAll:
            def is_allowed(self, *a, **k):
                return True

        reg.permission_checker = _AllowAll()
        cases = [
            ("cron_job_add", {"when": "每天9点", "task": "x"}),
            ("cron_job_update", {"job_id": "x", "task": "y"}),
            ("cron_job_cancel", {"job_id": "x"}),
        ]
        for skill, kwargs in cases:
            out = await reg.execute(skill, user_id=_SU, **kwargs)
            assert "无权限" in out and "high" in out, (skill, out)
        jobs, _ = jobs_mod.load(p)
        assert jobs == []

    @pytest.mark.asyncio
    async def test_cron_job_add_natural_language_private(self, tmp_path):
        """自然语言时间（每天14:30）+ 私聊缺省 target → private:<user_id>。

        M6/M7（2026-11 评审）：trusted 缺省 **False**、新任务落盘**停用**
        （与 /cron add 的放权摩擦对齐）——此前默认 True + 立即启用，
        一句「10 分钟后跑 X」就等于以最高执行权放行。"""
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)

        res = await reg.execute(
            "cron_job_add",
            user_id=_SU,
            group_id=None,
            when="每天下午2点半",
            task="读取 memorandum.md 发送给用户",
            name="每日备忘录",
        )
        assert "已创建定时任务" in res and "停用状态" in res
        assert "30 14 * * *" in res
        assert f"private:{_SU}" in res
        assert "普通沙箱权限" in res
        assert "试跑：/cron run" in res

        jobs, _ = jobs_mod.load(p)
        assert len(jobs) == 1
        j = jobs[0]
        assert j.name == "每日备忘录"
        assert j.cron == "30 14 * * *"
        assert j.to == f"private:{_SU}"
        assert j.owner == _SU
        assert j.trusted is False
        assert j.enabled is False  # 试跑后再 /cron on

        # 审计
        evs = [
            e
            for e in recent()
            if e.get("kind") == "cron_updated" and e.get("via") == "llm_skill"
        ]
        assert evs and evs[-1]["by"] == _SU and evs[-1]["action"] == "add"

    @pytest.mark.asyncio
    async def test_cron_job_add_group_target_and_5part_cron(self, tmp_path):
        """high 写技能仅私聊可调；显式 group target 仍可创建群投递任务。"""
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)

        res = await reg.execute(
            "cron_job_add",
            user_id=_SU,
            group_id=None,
            target="group:1108838060",
            when="0 9 * * 1-5",
            task="群内工作日巡检并播报",
        )
        assert "已创建定时任务" in res and "停用状态" in res
        assert "0 9 * * 1-5" in res
        assert "group:1108838060" in res

        jobs, _ = jobs_mod.load(p)
        assert len(jobs) == 1
        assert jobs[0].cron == "0 9 * * 1-5"
        assert jobs[0].to == "group:1108838060"
        assert jobs[0].owner == _SU

    @pytest.mark.asyncio
    async def test_cron_job_list_and_cancel_flow(self, tmp_path):
        """创建后 list 检查，再 cancel 移除。"""
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)

        await reg.execute(
            "cron_job_add",
            user_id=_SU,
            when="每天9点",
            task="任务1",
            name="任务一",
        )
        await reg.execute(
            "cron_job_add",
            user_id=_SU,
            when="每天10点",
            task="任务2",
            name="任务二",
        )

        listed = await reg.execute("cron_job_list", user_id=_SU)
        assert "当前共有 2 个定时自主任务" in listed
        assert "任务一" in listed and "任务二" in listed

        jobs, _ = jobs_mod.load(p)
        first_id = jobs[0].id

        cancel_res = await reg.execute("cron_job_cancel", user_id=_SU, job_id=first_id)
        assert f"已成功删除定时任务 #{first_id}" in cancel_res

        jobs_after, _ = jobs_mod.load(p)
        assert len(jobs_after) == 1
        assert jobs_after[0].id != first_id

    @pytest.mark.asyncio
    async def test_non_superuser_denied_everywhere(self, tmp_path):
        """非超管：私聊/群聊均无 schema，execute 均返回 unknown skill。"""
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)

        for gid in (None, "1108838060"):
            schemas = reg.get_schemas("999999", group_id=gid)
            names = [s["function"]["name"] for s in schemas]
            assert "cron_job_add" not in names
            assert "cron_job_list" not in names
            assert "cron_job_update" not in names
            assert "cron_job_cancel" not in names

            res = await reg.execute(
                "cron_job_add", user_id="999999", group_id=gid, when="每天9点", task="x"
            )
            assert "unknown skill" in res

    @pytest.mark.asyncio
    async def test_handler_rechecks_superuser_when_registry_bypassed(self, tmp_path):
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)

        class _AllowAll:
            def is_allowed(self, *a, **k):
                return True

        reg.permission_checker = _AllowAll()
        cases = [
            ("cron_job_add", {"when": "每天9点", "task": "x"}),
            ("cron_job_list", {}),
            ("cron_job_update", {"job_id": "x", "task": "y"}),
            ("cron_job_cancel", {"job_id": "x"}),
        ]
        for skill, kwargs in cases:
            out = await reg.execute(skill, user_id="999999", **kwargs)
            assert "无权限" in out, (skill, out)

    @pytest.mark.asyncio
    async def test_superuser_visible_in_group_and_private(self, tmp_path):
        """超管私聊可见全部；群内只读 list 可见，high 写技能按策略隐藏。"""
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)

        for gid in (None, "1108838060"):
            schemas = reg.get_schemas(_SU, group_id=gid)
            names = [s["function"]["name"] for s in schemas]
            assert "cron_job_list" in names
            if gid is None:
                assert "cron_job_add" in names
                assert "cron_job_update" in names
                assert "cron_job_cancel" in names
            else:
                assert "cron_job_add" not in names
                assert "cron_job_update" not in names
                assert "cron_job_cancel" not in names
                assert "unknown skill" in await reg.execute(
                    "cron_job_add",
                    user_id=_SU,
                    group_id=gid,
                    when="每天9点",
                    task="x",
                )

    @pytest.mark.asyncio
    async def test_one_shot_time_is_rejected(self, tmp_path):
        """M6：一次性时间不得转成年度 cron（「单次执行」标签实为每年重复）。"""
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)

        res = await reg.execute(
            "cron_job_add",
            user_id=_SU,
            group_id=None,
            when="10分钟后",
            task="提醒我开会",
        )
        assert "一次性时间" in res
        assert "reminder_add" in res, "应指路真正的一次性语义（reminder）"
        jobs, _ = jobs_mod.load(p)
        assert jobs == [], "被拒绝的单次任务不得落盘"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("raw", ["false", "disabled", "nope"])
    async def test_trusted_dirty_string_fails_closed(self, tmp_path, raw):
        """REVIEW-full-4aa677a M4：LLM 参数类型未强校验，handler 直构 CronJob。"""
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)
        res = await reg.execute(
            "cron_job_add",
            user_id=_SU,
            when="每天9点",
            task="任务",
            name="脏布尔",
            trusted=raw,
        )
        jobs, _ = jobs_mod.load(p)
        assert jobs[0].trusted is False
        assert "已开启超管权限" not in res
        assert "普通沙箱权限" in res

    @pytest.mark.asyncio
    async def test_trusted_can_be_requested_explicitly(self, tmp_path):
        """显式 trusted=True 仍可用，但回执必须带 ⚠ 警示。"""
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)

        res = await reg.execute(
            "cron_job_add",
            user_id=_SU,
            group_id=None,
            when="每天9点",
            task="跑运维巡检",
            trusted=True,
        )
        assert "⚠ 已开启超管权限" in res
        jobs, _ = jobs_mod.load(p)
        assert jobs[0].trusted is True
        assert jobs[0].enabled is False

    @pytest.mark.asyncio
    async def test_cron_job_update_modifies_existing_without_clone(self, tmp_path):
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)
        await reg.execute(
            "cron_job_add",
            user_id=_SU,
            when="每天9点",
            task="旧内容",
            name="每日摘要",
        )
        jobs, _ = jobs_mod.load(p)
        jid = jobs[0].id
        next_before = jobs[0].next_run_at_ms

        res = await reg.execute(
            "cron_job_update",
            user_id=_SU,
            job_id=jid,
            task="新内容",
            target="group:1051425116",
        )
        assert "已修改定时任务" in res and "未新建任务" in res

        jobs_after, _ = jobs_mod.load(p)
        assert len(jobs_after) == 1
        assert jobs_after[0].id == jid
        assert jobs_after[0].message == "新内容"
        assert jobs_after[0].to == "group:1051425116"
        assert jobs_after[0].next_run_at_ms == next_before

        evs = [
            e
            for e in recent()
            if e.get("kind") == "cron_updated"
            and e.get("action") == "update"
            and e.get("job_id") == jid
        ]
        assert evs and evs[-1]["via"] == "llm_skill"

    @pytest.mark.asyncio
    async def test_cron_job_add_multi_targets(self, tmp_path):
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)
        res = await reg.execute(
            "cron_job_add",
            user_id=_SU,
            when="每天9点",
            task="每日摘要",
            name="多目标摘要",
            targets=["private:2224513919", "group:1051425116"],
        )
        assert "已创建定时任务" in res
        assert "private:2224513919、group:1051425116" in res
        jobs, _ = jobs_mod.load(p)
        assert len(jobs) == 1
        assert jobs[0].targets == ["private:2224513919", "group:1051425116"]
        assert jobs[0].to == "private:2224513919"

    @pytest.mark.asyncio
    async def test_cron_job_update_multi_targets_without_clone(self, tmp_path):
        p = tmp_path / "jobs.json"
        reg = _make_reg(p)
        await reg.execute(
            "cron_job_add",
            user_id=_SU,
            when="每天9点",
            task="每日摘要",
            name="多目标摘要",
            target="private:2224513919",
        )
        jobs, _ = jobs_mod.load(p)
        jid = jobs[0].id
        next_before = jobs[0].next_run_at_ms
        res = await reg.execute(
            "cron_job_update",
            user_id=_SU,
            job_id=jid,
            targets=["private:2224513919", "group:1051425116"],
        )
        assert "已修改定时任务" in res and "未新建任务" in res
        jobs_after, _ = jobs_mod.load(p)
        assert len(jobs_after) == 1
        assert jobs_after[0].id == jid
        assert jobs_after[0].targets == ["private:2224513919", "group:1051425116"]
        assert jobs_after[0].next_run_at_ms == next_before
