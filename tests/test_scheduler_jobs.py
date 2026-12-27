"""cron 定时任务（jobs.json / agent_turn）——出沙箱落点、state 拆 sidecar、
投递白名单（M1）、会话隔离（M2）、崩溃窗口不重投（L3）。

来源：AC-group-guest-mode.md D2/D4（P2 批，骨架移植自 UGREEN a7e221b 并改造）；
cron 联网意图分类回归来自 33a453c 审查。
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path

import pytest

from agentcore.scheduler import jobs as jobs_mod
from agentcore.scheduler.agent_turn import (
    AgentTurnRunner,
    _classify_search_task,
    _target_allowed,
)


def _job_raw(**over) -> dict:
    raw = {
        "id": "j1",
        "name": "测试任务",
        "enabled": True,
        "schedule": {"kind": "cron", "expr": "0 */3 * * *", "tz": "Asia/Shanghai"},
        "payload": {
            "kind": "agent_turn",
            "message": "跑一轮报告",
            "channel": "onebot",
            "to": "group:123456789",
        },
    }
    raw.update(over)
    return raw


def _write_jobs(tmp_path, **over) -> Path:
    """落一个合法 jobs.json 并返回路径（模块级，供多个 Test 类共用）。"""
    p = tmp_path / "jobs.json"
    jobs, _ = jobs_mod.parse_jobs({"jobs": [_job_raw(**over)]})
    jobs_mod.save(jobs, p)
    return p


class TestParse:
    def test_valid_job(self, tmp_path):
        jobs, errors = jobs_mod.parse_jobs({"jobs": [_job_raw()]})
        assert not errors and len(jobs) == 1
        j = jobs[0]
        assert j.id == "j1" and j.to == "group:123456789"

    def test_rejects_never_fire_cron_expr(self):
        """能解析但永触发（2 月 30 日）必须拒：``_next_run_ms`` 对这类表达式返
        ``_NEVER_FIRE``，而 tick 的「首次运行」语义把 0 当没跑过 → 每 60s 跑一次
        完整 LLM 回合 + 投递，无限烧 token 且永不标记 failed。"""
        jobs, errors = jobs_mod.parse_jobs(
            {"jobs": [_job_raw(schedule={"kind": "cron", "expr": "0 0 30 2 *"})]}
        )
        assert jobs == [] and "永触发" in errors[0]

    def test_accepts_leap_day_cron_expr(self):
        """闰日（2 月 29）每 4 年真会触发，不是永触发，不能误拒。"""
        jobs, errors = jobs_mod.parse_jobs(
            {"jobs": [_job_raw(schedule={"kind": "cron", "expr": "0 0 29 2 *"})]}
        )
        assert len(jobs) == 1 and errors == []

    def test_bad_entry_skipped_not_fatal(self, tmp_path):
        raw = _job_raw()
        raw["schedule"] = {"kind": "cron", "expr": "不是cron"}
        jobs, errors = jobs_mod.parse_jobs({"jobs": [raw, _job_raw(id="j2")]})
        assert len(jobs) == 1 and jobs[0].id == "j2"
        assert len(errors) == 1

    @pytest.mark.parametrize("raw", ["false", "0", "off", "disabled", "nope"])
    def test_trusted_dirty_strings_fail_closed(self, raw):
        jobs, errors = jobs_mod.parse_jobs({"jobs": [_job_raw(trusted=raw)]})
        assert not errors and jobs[0].trusted is False

    def test_direct_cron_job_construction_coerces_trusted(self):
        """cron_skills 直接构造 CronJob，也必须在这里收口脏字符串。"""
        job = jobs_mod.CronJob(
            id="j1",
            name="任务",
            enabled=False,
            cron="0 9 * * *",
            message="x",
            to="private:1",
            trusted="false",
        )
        assert job.trusted is False

    def test_openclaw_state_field_used_as_initial(self):
        """互拷进来的文件带 state 字段：作运行态初值（next=0 即首个 tick 立即跑）。"""
        raw = _job_raw(
            state={"lastRunAtMs": 111, "lastStatus": "ok", "nextRunAtMs": 222}
        )
        (jobs, errors) = jobs_mod.parse_jobs({"jobs": [raw]})
        assert not errors
        assert jobs[0].last_run_at_ms == 111 and jobs[0].next_run_at_ms == 222

    def test_chinese_name_without_id_gets_unicode_slug(self):
        """M5（REVIEW-63f9444..858afcc）：纯中文 name 无显式 id 必须可解析。

        旧 _ID_RE 只认 ASCII，job 会被自己派生的中文 id 拒之门外——docstring
        自举的例子「每3小时用电用水报告」就是反例（已复现 REJECTED）。
        """
        jobs, errors = jobs_mod.parse_jobs(
            {"jobs": [_job_raw(id="", name="每3小时用电用水报告")]}
        )
        assert not errors, errors
        assert jobs[0].id == "每3小时用电用水报告"
        assert jobs_mod._ID_RE.match(jobs[0].id)
        # 空格/标点仍然拒绝（id 会进会话键与日志，不能放任任意字符）
        _, errors2 = jobs_mod.parse_jobs({"jobs": [_job_raw(id="坏 id!")]})
        assert len(errors2) == 1 and "id 非法" in errors2[0]


class TestSandboxLocation:
    def test_default_dir_out_of_workspace(self, monkeypatch, tmp_path):
        """D2 出沙箱：默认目录绝不能在 data/workspace 下（H1 的落点铁律）。"""
        monkeypatch.delenv("AGENT_CRON_DIR", raising=False)
        assert "workspace" not in str(jobs_mod.cron_dir())
        assert str(jobs_mod.cron_dir()) == "data/cron"

    def test_workspace_purity_repo_guard(self):
        """仓库守卫（B1 的静态面）：生产代码不得引用 data/workspace/cron 路径。"""
        import subprocess

        r = subprocess.run(
            [
                "git",
                "grep",
                "-n",
                r"data/workspace/cron",
                "--",
                "agentcore/",
                "plugins/",
            ],
            capture_output=True,
            text=True,
        )
        assert r.stdout.strip() == "", f"沙箱内 cron 路径回迁：\n{r.stdout}"


class TestStateSidecar:
    def test_save_writes_pure_config_no_state_key(self, tmp_path):
        p = tmp_path / "jobs.json"
        jobs, _ = jobs_mod.parse_jobs({"jobs": [_job_raw()]})
        jobs[0].last_status = "ok"
        jobs_mod.save(jobs, p)
        data = json.loads(p.read_text(encoding="utf-8"))
        assert "state" not in data["jobs"][0], "jobs.json 必须是纯配置（M4）"

    def test_update_state_writes_sidecar_not_jobs(self, tmp_path):
        p = tmp_path / "jobs.json"
        jobs, _ = jobs_mod.parse_jobs({"jobs": [_job_raw()]})
        jobs_mod.save(jobs, p)
        before = p.read_text(encoding="utf-8")
        jobs_mod.update_state("j1", status="ok", next_run_ms=999, path=p)
        assert p.read_text(encoding="utf-8") == before, "状态回写不得触碰 jobs.json"
        sidecar = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
        assert sidecar["j1"]["lastStatus"] == "ok"
        assert sidecar["j1"]["nextRunAtMs"] == 999

    def test_update_state_none_preserves_next_run(self, tmp_path):
        p = tmp_path / "jobs.json"
        jobs, _ = jobs_mod.parse_jobs({"jobs": [_job_raw()]})
        jobs_mod.save(jobs, p)
        jobs_mod.update_state("j1", status="running", next_run_ms=12345, path=p)
        jobs_mod.update_state("j1", status="ok", next_run_ms=None, path=p)
        sidecar = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
        assert sidecar["j1"]["lastStatus"] == "ok"
        assert sidecar["j1"]["nextRunAtMs"] == 12345

    def test_load_merges_sidecar(self, tmp_path):
        p = tmp_path / "jobs.json"
        jobs, _ = jobs_mod.parse_jobs({"jobs": [_job_raw()]})
        jobs_mod.save(jobs, p)
        jobs_mod.update_state("j1", status="ok", next_run_ms=12345, path=p)
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].last_status == "ok" and loaded[0].next_run_at_ms == 12345

    def test_corrupt_state_fails_closed(self, tmp_path):
        p = tmp_path / "jobs.json"
        jobs, _ = jobs_mod.parse_jobs({"jobs": [_job_raw()]})
        jobs_mod.save(jobs, p)
        (tmp_path / "state.json").write_text("{broken", encoding="utf-8")
        with pytest.raises(jobs_mod.JobsError, match="运行态"):
            jobs_mod.load(p)

    def test_jobs_backup_copy_has_no_copy2_window(self, tmp_path, monkeypatch):
        p = tmp_path / "jobs.json"
        jobs, _ = jobs_mod.parse_jobs({"jobs": [_job_raw()]})
        jobs_mod.save(jobs, p)

        real_copy = jobs_mod.shutil.copy2

        def checked(_src, dst):
            assert Path(dst).stat().st_mode & 0o777 == 0o600
            return real_copy(_src, dst)

        monkeypatch.setattr(jobs_mod.shutil, "copy2", checked)
        monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)
        jobs_mod.save(jobs, p)
        backup = next((tmp_path / "backups").glob("jobs.json.*.bak"))
        assert backup.stat().st_mode & 0o777 == 0o600

    def test_save_backup_rolls(self, tmp_path):
        p = tmp_path / "jobs.json"
        jobs, _ = jobs_mod.parse_jobs({"jobs": [_job_raw()]})
        for _ in range(12):
            jobs_mod.save(jobs, p)
        backups = list((tmp_path / "backups").glob("jobs.json.*.bak"))
        assert len(backups) <= jobs_mod._BACKUP_KEEP


class _FakeSink:
    def __init__(self, outcome: str = "sent"):
        self.sent: list[str] = []
        self.outcome = outcome

    async def send_once(self, target, message, *, ref: str = ""):
        self.sent.append(target)
        return self.outcome


class _FakeEngine:
    def __init__(self, text="报告正文", exc: Exception | None = None):
        self._text = text
        self._exc = exc
        self.contexts: list[dict] = []

    async def run(self, context, message):
        self.contexts.append(context)
        if self._exc:
            raise self._exc
        return self._text


class TestAgentTurn:
    def _write_job(self, tmp_path, **over):
        p = tmp_path / "jobs.json"
        jobs, _ = jobs_mod.parse_jobs({"jobs": [_job_raw(**over)]})
        jobs_mod.save(jobs, p)
        return p

    @pytest.mark.asyncio
    async def test_m1_group_target_out_of_allowlist_zero_delivery(self, tmp_path):
        """C1：白名单外群目标 → failed + WARNING + 零投递；next 已推进。"""

        p = self._write_job(tmp_path)
        sink = _FakeSink()
        engine = _FakeEngine()
        runner = AgentTurnRunner(
            engine, sink, group_allowed=lambda g: False, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        status = await runner.run_job(jobs[0])
        assert status == "failed"
        assert sink.sent == [], "白名单外必须零投递"
        assert engine.contexts == [], "白名单外不得执行 agent 轮"
        sidecar = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
        assert sidecar["j1"]["nextRunAtMs"] > 0, "失败的 job 也要推进到下个周期"

    @pytest.mark.asyncio
    async def test_m1_no_allowlist_fn_fail_closed(self, tmp_path):
        """未注入白名单判定：群目标 fail-closed（宁可少投，不可绕过）。"""
        p = self._write_job(tmp_path)
        sink = _FakeSink()
        runner = AgentTurnRunner(_FakeEngine(), sink, jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "failed"
        assert sink.sent == []

    @pytest.mark.asyncio
    async def test_m1_private_target_unrestricted(self, tmp_path):
        """私聊目标不设限（superuser 本人配置的通道）。"""
        p = self._write_job(
            tmp_path,
            payload={
                "kind": "agent_turn",
                "message": "私聊报告",
                "channel": "onebot",
                "to": "private:123456789",
            },
        )
        sink = _FakeSink()
        runner = AgentTurnRunner(
            _FakeEngine(), sink, group_allowed=lambda g: False, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "ok"
        assert sink.sent == ["private:123456789"]

    @pytest.mark.asyncio
    async def test_m7_delete_after_run_disables_after_successful_run(self, tmp_path):
        """M7（REVIEW-6867995..e079b8d）：一次性任务跑成即停用落盘。

        deleteAfterRun 此前只有解析/落盘/面板三处消费，执行侧从不停用——
        跑成后 last_status=ok 让它从「待处理」面板消失，明年同一时刻却照常
        触发且不可见。跑成 → enabled=False 落盘；失败/uncertain 不停用
        （还要重试，停了反而丢任务）。
        """
        p = self._write_job(
            tmp_path,
            deleteAfterRun=True,
            payload={
                "kind": "agent_turn",
                "message": "只跑一次的报告",
                "channel": "onebot",
                "to": "private:123456789",
            },
        )
        runner = AgentTurnRunner(_FakeEngine(), _FakeSink(), jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "ok"
        after, _ = jobs_mod.load(p)
        assert [j.enabled for j in after] == [False], (
            "一次性任务跑成必须落盘停用（变异：去掉执行侧停用即红）"
        )

        # 失败不停用：还要靠下个周期重试
        (tmp_path / "f").mkdir()
        p2 = self._write_job(
            tmp_path / "f",
            deleteAfterRun=True,
            payload={
                "kind": "agent_turn",
                "message": "只跑一次的报告",
                "channel": "onebot",
                "to": "private:123456789",
            },
        )
        runner2 = AgentTurnRunner(
            _FakeEngine(), _FakeSink(outcome="failed"), jobs_path=p2
        )
        jobs2, _ = jobs_mod.load(p2)
        assert await runner2.run_job(jobs2[0]) == "failed"
        after2, _ = jobs_mod.load(p2)
        assert [j.enabled for j in after2] == [True], "未送达的一次性任务必须保留重试"

    @pytest.mark.asyncio
    async def test_m2_session_and_route_override_passed_to_engine(self, tmp_path):
        """C2：engine 收到 cron 命名空间的会话键与路由键（隔离由 engine 落实）。"""
        p = self._write_job(tmp_path)
        engine = _FakeEngine()
        runner = AgentTurnRunner(
            engine, _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        await runner.run_job(jobs[0])
        ctx = engine.contexts[0]
        assert ctx["session_override"] == "cron:j1"
        assert ctx["route_override"] == "cron:j1"
        assert ctx["search_policy"] == "auto", "普通任务由模型按正文判断是否联网"

    @pytest.mark.parametrize(
        ("message", "expected"),
        [
            ("生成每日 AI 与科技资讯摘要", "auto"),
            ("查询今天的天气并给出建议", "required"),
            ("总结今天油价", "auto"),
            ("生成今日头条摘要", "auto"),
            ("查询当前气温", "required"),
            ("最近发生了什么", "auto"),
            ("查询今天股市行情并给出建议", "required"),
            ("将今日头条整理成文件发送", "auto"),
            ("把今天油价整理成文件发给我", "auto"),
            ("不要联网，把备忘录文件发给我", "off"),
            ("不联网，发送 report.md", "off"),
            ("无需搜索，直接发送文件", "off"),
            ("离线执行，不要搜索，把报告发给我", "off"),
            ("不要搜索本地文件，联网查最新新闻", "required"),
            ("把 memorandum.md 的完整内容发给我", "off"),
            ("今天把备忘录文件推送给我", "off"),
            ("把更新后的备忘录文件发给我", "off"),
            ("把最新的备忘录文件发给我", "off"),
            ("把周报.pdf 推送给我", "off"),
            ("发送价格表.xlsx", "off"),
            ("把 search.log 发给我", "off"),
            ("发送最新生成的 report.md", "off"),
            ("把写好的 report.md 发我", "off"),
            ("给我发文件", "off"),
            ("把文件给我", "off"),
            ("send me the file", "off"),
            ("执行本地脚本并把输出发给我", "auto"),
            ("执行本地脚本更新配置并发送结果", "auto"),
            ("用 curl 检查本地服务并发送结果", "auto"),
            ("更新 webhook 配置", "auto"),
            ("更新本地依赖", "auto"),
            ("读取这个网页并保存到本地", "auto"),
            ("打开链接并总结内容", "auto"),
            ("发布本地脚本", "auto"),
            ("把更新后的 data.json 发给我", "off"),
            ("搜索本地最新的日志并发送", "auto"),
            ("发送最新天气报告", "auto"),
            ("不要使用搜索，直接发送报告", "off"),
            ("搜索本地最新的日志并获取最新天气", "required"),
        ],
    )
    def test_search_policy_classification(self, message, expected):
        """显式指令、纯文件投递、本地任务与时效信息必须分开识别。"""
        policy, reason = _classify_search_task(message)
        assert policy == expected
        assert reason, "分类理由要能解释给 LLM，不能只返回一个标签"

    @pytest.mark.asyncio
    async def test_search_policy_and_reason_from_task_prompt(self, tmp_path):
        """run_job 把策略与理由一并交给 engine，供 prompt 解释真实意图。"""
        message = "不要联网，把备忘录文件发给我"
        p = self._write_job(
            tmp_path,
            payload={
                "kind": "agent_turn",
                "message": message,
                "channel": "onebot",
                "to": "private:123456789",
            },
        )
        engine = _FakeEngine()
        runner = AgentTurnRunner(engine, _FakeSink(), jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "ok"
        assert engine.contexts[0]["search_policy"] == "off"
        assert "离线" in engine.contexts[0]["search_policy_reason"]

    @pytest.mark.asyncio
    async def test_m2_identity_pseudo_user_and_unattended_flag(self, tmp_path):
        """M2/M3（REVIEW-63f9444..858afcc）：轮次身份是伪用户 cron:<job_id>。

        旧实现私聊目标把真实 QQ 塞进 user_id——where 轴视作私聊全放行（超管
        目标的无人值守轮次可见全部 superuser 技能），growth 也记到真实用户名下
        （其本人私聊即召回）。收窄后权限轴按非超管收口，unattended 供 engine
        跳过 growth；目标身份只用于投递（Sink 正文 + 技能级 delivery_*，
        见 test_delivery_target_in_context_for_delivery_skills）。

        已知产品口径（本轮不改行为）：非 trusted cron 仍进入完整 engine.run
        LLM 循环；伪用户能否调用具体 skill 由 AccessPolicy 单独收窄。这里只锁
        「执行入口不短路」，不表示非 trusted 轮次拥有任何技能权限。
        """
        p = self._write_job(tmp_path)
        engine = _FakeEngine()
        runner = AgentTurnRunner(
            engine, _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        await runner.run_job(jobs[0])
        ctx = engine.contexts[0]
        assert ctx["user_id"] == "cron:j1", "群目标也以伪用户执行"
        assert ctx["unattended"] is True
        assert ctx["group_id"] == "123456789"

        p2 = self._write_job(
            tmp_path,
            id="j2",
            payload={
                "kind": "agent_turn",
                "message": "私聊报告",
                "channel": "onebot",
                "to": "private:2224513919",
            },
        )
        engine2 = _FakeEngine()
        runner2 = AgentTurnRunner(engine2, _FakeSink(), jobs_path=p2)
        jobs2, _ = jobs_mod.load(p2)
        await runner2.run_job(jobs2[0])
        ctx2 = engine2.contexts[0]
        assert ctx2["user_id"] == "cron:j2", "私聊目标不得以真实 QQ 作轮次身份"
        assert ctx2["group_id"] is None and ctx2["unattended"] is True

    @pytest.mark.asyncio
    async def test_delivery_target_in_context_for_delivery_skills(self, tmp_path):
        """无人值守轮次的技能级投递目标：job.to 解析进 context（delivery_*）。

        轮次身份是伪用户 cron:<job_id>，发文件/图片类技能直接拿 user_id 当
        投递目标必然失败（非法 QQ 号）——产物去处由 delivery_user_id /
        delivery_group_id 声明。只解耦「投给谁」，权限轴不变（superuser 技能
        依旧不可见，见 test_m2_identity_pseudo_user_and_unattended_flag）。
        """
        p = self._write_job(tmp_path)  # 默认群目标 group:123456789
        engine = _FakeEngine()
        runner = AgentTurnRunner(
            engine, _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        await runner.run_job(jobs[0])
        ctx = engine.contexts[0]
        assert ctx["delivery_group_id"] == "123456789"
        assert ctx["delivery_user_id"] == ""

        p2 = self._write_job(
            tmp_path,
            id="j2",
            payload={
                "kind": "agent_turn",
                "message": "私聊报告",
                "channel": "onebot",
                "to": "private:2224513919",
            },
        )
        engine2 = _FakeEngine()
        runner2 = AgentTurnRunner(engine2, _FakeSink(), jobs_path=p2)
        jobs2, _ = jobs_mod.load(p2)
        await runner2.run_job(jobs2[0])
        ctx2 = engine2.contexts[0]
        assert ctx2["delivery_user_id"] == "2224513919"
        assert ctx2["delivery_group_id"] == ""

    @pytest.mark.asyncio
    async def test_trusted_job_carries_perm_user_id_fail_closed(
        self, tmp_path, monkeypatch
    ):
        """AC-cron-trusted：trusted+owner → context 带 perm_user_id=owner
        （权限身份，仅影响技能可见性/放行）；trusted 与 owner 任一缺失 →
        不带（fail-closed，按伪用户收窄）。trusted 轮次记审计。"""
        from agentcore.diagnostics import recent

        monkeypatch.setenv("SUPERUSERS", "2224513919")
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")

        def trusted_events() -> list[dict]:
            return [e for e in recent() if e.get("kind") == "cron_trusted_run"]

        baseline = len(trusted_events())

        # ① 非 trusted：无 perm_user_id，无审计
        p = self._write_job(tmp_path, id="plain")
        engine = _FakeEngine()
        runner = AgentTurnRunner(
            engine, _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        await runner.run_job(jobs[0])
        assert "perm_user_id" not in engine.contexts[0]
        assert len(trusted_events()) == baseline

        # ② trusted + owner：perm_user_id=owner + 审计一条（其余身份字段不变）
        p2 = self._write_job(tmp_path, id="t1", trusted=True, owner="2224513919")
        engine2 = _FakeEngine()
        runner2 = AgentTurnRunner(
            engine2, _FakeSink(), group_allowed=lambda g: True, jobs_path=p2
        )
        jobs2, _ = jobs_mod.load(p2)
        await runner2.run_job(jobs2[0])
        ctx = engine2.contexts[0]
        assert ctx["perm_user_id"] == "2224513919"
        assert ctx["user_id"] == "cron:t1", "数据身份仍是伪用户"
        assert ctx["session_override"] == "cron:t1", "会话隔离不变"
        assert ctx["unattended"] is True, "growth 跳过不变"
        assert len(trusted_events()) == baseline + 1

        # ③ trusted 但无 owner：fail-closed
        p3 = self._write_job(tmp_path, id="t2", trusted=True)
        engine3 = _FakeEngine()
        runner3 = AgentTurnRunner(
            engine3, _FakeSink(), group_allowed=lambda g: True, jobs_path=p3
        )
        jobs3, _ = jobs_mod.load(p3)
        await runner3.run_job(jobs3[0])
        assert "perm_user_id" not in engine3.contexts[0]
        assert len(trusted_events()) == baseline + 1

        # ④ 非 trusted + 有 owner（/cron add 的默认形态）：owner 不等于放权，
        # 必须显式 trusted——漏检这个等于开关失效
        p4 = self._write_job(tmp_path, id="t3", owner="2224513919")
        engine4 = _FakeEngine()
        runner4 = AgentTurnRunner(
            engine4, _FakeSink(), group_allowed=lambda g: True, jobs_path=p4
        )
        jobs4, _ = jobs_mod.load(p4)
        await runner4.run_job(jobs4[0])
        assert "perm_user_id" not in engine4.contexts[0]
        assert len(trusted_events()) == baseline + 1

    @pytest.mark.asyncio
    async def test_trusted_private_cron_uses_private_axis_and_owner_skills(
        self, tmp_path, monkeypatch
    ):
        """私聊 trusted cron 必须用 None 表示私聊，不能写成空串群号。

        空串会被 AccessPolicy 当群聊，导致 owner 的 superuser 技能全部不可见。
        """
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        owner = "2224513919"
        monkeypatch.setenv("SUPERUSERS", owner)
        monkeypatch.setenv("ALLOWED_GROUPS", "")
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        p = self._write_job(
            tmp_path,
            id="trusted-private",
            trusted=True,
            owner=owner,
            payload={
                "kind": "agent_turn",
                "message": "私聊报告",
                "channel": "onebot",
                "to": f"private:{owner}",
            },
        )
        engine = _FakeEngine()
        runner = AgentTurnRunner(engine, _FakeSink(), jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "ok"

        ctx = engine.contexts[0]
        assert ctx["group_id"] is None
        assert ctx["perm_user_id"] == owner
        assert ctx["trusted_channel"] is True

        registry = SkillRegistry(PermissionChecker(superusers={owner}))

        @registry.register(
            "owner_probe",
            "所有者技能探针",
            {"type": "object"},
            permission="superuser",
            read_only=True,
            min_level="high",
        )
        async def owner_probe():
            return "ok"

        names = {
            s["function"]["name"]
            for s in registry.get_schemas(
                ctx["user_id"], group_id=ctx["group_id"], perm_user_id=owner
            )
        }
        assert "owner_probe" in names
        assert (
            await registry.execute(
                "owner_probe",
                user_id=ctx["user_id"],
                group_id=ctx["group_id"],
                perm_user_id=owner,
            )
            == "ok"
        )

    @pytest.mark.asyncio
    async def test_trusted_owner_removed_from_superusers_fails_closed(
        self, tmp_path, monkeypatch, caplog
    ):
        """owner 被移出 SUPERUSERS 后，旧 trusted job 不得继续带权限身份。"""
        from agentcore.diagnostics import recent
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        owner = "2224513919"
        monkeypatch.setenv("SUPERUSERS", "999999")
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        p = self._write_job(
            tmp_path,
            id="removed-owner",
            trusted=True,
            owner=owner,
            payload={
                "kind": "agent_turn",
                "message": "私聊报告",
                "channel": "onebot",
                "to": f"private:{owner}",
            },
        )
        engine = _FakeEngine()
        runner = AgentTurnRunner(engine, _FakeSink(), jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        with caplog.at_level("WARNING"):
            assert await runner.run_job(jobs[0]) == "ok"

        ctx = engine.contexts[0]
        assert "perm_user_id" not in ctx
        assert "trusted_channel" not in ctx
        assert any("removed-owner" in r.getMessage() for r in caplog.records)
        events = [e for e in recent() if e.get("kind") == "cron_trusted_denied"]
        assert events and events[0]["job_id"] == "removed-owner"
        assert events[0]["owner"] == owner

        registry = SkillRegistry(PermissionChecker(superusers={"999999"}))

        @registry.register(
            "owner_probe",
            "所有者技能探针",
            {"type": "object"},
            permission="superuser",
            read_only=True,
            min_level="high",
        )
        async def owner_probe():
            return "leaked"

        assert registry.get_schemas(ctx["user_id"], group_id=None) == []
        assert "unknown skill" in await registry.execute(
            "owner_probe", user_id=ctx["user_id"], group_id=None
        )

    @pytest.mark.asyncio
    async def test_trusted_wildcard_superusers_fails_closed(
        self, tmp_path, monkeypatch, caplog
    ):
        """SUPERUSERS=* 必须整体 fail-closed，trusted owner='*' 也不得放权。"""
        from agentcore.diagnostics import recent

        monkeypatch.setenv("SUPERUSERS", "*")
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        p = self._write_job(
            tmp_path,
            id="wildcard-owner",
            trusted=True,
            owner="2224513919",
            payload={
                "kind": "agent_turn",
                "message": "通配符 owner 测试",
                "channel": "onebot",
                "to": "private:10000",
            },
        )
        engine = _FakeEngine()
        runner = AgentTurnRunner(engine, _FakeSink(), jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        # 文件解析层会拒绝非数字 owner；这里直接覆盖内存快照，锁住 runner
        # 对 future/legacy 调用方仍必须 fail-closed。
        jobs[0].owner = "*"
        with caplog.at_level("WARNING"):
            assert await runner.run_job(jobs[0]) == "ok"

        ctx = engine.contexts[0]
        assert "perm_user_id" not in ctx
        assert "trusted_channel" not in ctx
        events = [
            e
            for e in recent()
            if e.get("kind") == "cron_trusted_denied"
            and e.get("job_id") == "wildcard-owner"
        ]
        assert events and events[0]["owner"] == "*"
        assert events[0]["reason"] == "owner_not_superuser"

        # 同一 runner 路径下，合法 owner 仍按 trusted 执行。
        monkeypatch.setenv("SUPERUSERS", "2224513919")
        p2 = self._write_job(
            tmp_path,
            id="legal-owner",
            trusted=True,
            owner="2224513919",
            payload={
                "kind": "agent_turn",
                "message": "合法 owner 测试",
                "channel": "onebot",
                "to": "private:10000",
            },
        )
        engine2 = _FakeEngine()
        runner2 = AgentTurnRunner(engine2, _FakeSink(), jobs_path=p2)
        jobs2, _ = jobs_mod.load(p2)
        assert await runner2.run_job(jobs2[0]) == "ok"
        assert engine2.contexts[0]["perm_user_id"] == "2224513919"
        assert engine2.contexts[0]["trusted_channel"] is True

    @pytest.mark.asyncio
    async def test_m9_concurrent_run_jobs_are_deduped(self, tmp_path):
        """H2：手动试跑与 tick 并发进入 run_job 必须去重（而不是排队长跑两轮）。"""
        import asyncio

        p = self._write_job(tmp_path)
        events: list[str] = []

        class _SlowEngine:
            async def run(self, context, message):
                events.append("in")
                await asyncio.sleep(0.02)
                events.append("out")
                return "x"

        runner = AgentTurnRunner(
            _SlowEngine(), _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        results = await asyncio.gather(runner.run_job(jobs[0]), runner.run_job(jobs[0]))
        assert events == ["in", "out"], "并发 run_job 必须去重，否则同 job 双投递"
        assert sorted(results) == ["ok", "skipped"]
        assert not runner.is_running("j1")

    @pytest.mark.asyncio
    async def test_tick_skips_job_claimed_by_manual_run(self, tmp_path):
        """H2：Web/QQ 已登记 claim 后，tick 不能再用旧快照抢跑同一 job。"""
        import asyncio

        p = self._write_job(tmp_path)
        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        class _BlockingEngine:
            async def run(self, context, message):
                nonlocal calls
                calls += 1
                started.set()
                await release.wait()
                return "x"

        runner = AgentTurnRunner(
            _BlockingEngine(), _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        token = "web-run-token"
        assert runner.try_claim("j1", token)
        task = asyncio.create_task(runner.run_job(jobs[0], run_id=token))
        await asyncio.wait_for(started.wait(), timeout=1)
        await runner.tick()
        assert calls == 1, "tick 不得与已登记试跑并发执行同一 job"
        release.set()
        assert await task == "ok"
        assert not runner.is_running("j1")

    @pytest.mark.asyncio
    async def test_tick_reloads_and_skips_deleted_or_advanced_job(self, tmp_path):
        """H2：tick 持锁后重读配置，已删除或 next_run 被推进的旧快照跳过。"""
        p = self._write_job(tmp_path)
        runner = AgentTurnRunner(
            _FakeEngine(), _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        jobs_mod.set_next_run("j1", jobs_mod._now_ms() + 3600_000, p)
        assert await runner.run_job(jobs[0], from_tick=True) == "skipped"
        assert await runner.run_job(jobs[0]) == "ok"

    @pytest.mark.asyncio
    async def test_l3_crash_mid_run_does_not_rerun(self, tmp_path):
        """L3：执行前先推进 next；投递异常按 uncertain 保守处理且不重发。"""

        class _BoomSink:
            async def send_once(self, target, message, *, ref: str = ""):
                raise RuntimeError("进程在投递时被杀")

        p = self._write_job(tmp_path)
        runner = AgentTurnRunner(
            _FakeEngine(text="正文"),
            _BoomSink(),
            group_allowed=lambda g: True,
            jobs_path=p,
        )
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "uncertain"
        sidecar = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
        assert sidecar["j1"]["lastStatus"] == "uncertain"
        assert sidecar["j1"]["lastRun"]["targets"]["group:123456789"]["status"] == (
            "uncertain"
        )
        assert sidecar["j1"]["nextRunAtMs"] > 0, (
            "执行前必须先推进 next（崩溃窗口不重投），否则进程死亡后下个 tick 立即重跑"
        )

    @pytest.mark.asyncio
    async def test_once_failure_retries_after_delay_not_next_year(self, tmp_path):
        import time

        p = self._write_job(
            tmp_path,
            deleteAfterRun=True,
            payload={
                "kind": "agent_turn",
                "message": "只跑一次",
                "channel": "onebot",
                "to": "private:123456789",
            },
        )
        runner = AgentTurnRunner(
            _FakeEngine(), _FakeSink(outcome="failed"), jobs_path=p, retry_delay=30
        )
        jobs, _ = jobs_mod.load(p)
        before = time.time()
        assert await runner.run_job(jobs[0]) == "failed"
        after = time.time()
        state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
        next_ms = state["j1"]["nextRunAtMs"]
        assert before * 1000 + 25_000 <= next_ms <= after * 1000 + 35_000
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].enabled is True

    @pytest.mark.asyncio
    async def test_once_empty_output_retries_after_delay(self, tmp_path):
        import time

        p = self._write_job(
            tmp_path,
            deleteAfterRun=True,
            payload={
                "kind": "agent_turn",
                "message": "只跑一次",
                "channel": "onebot",
                "to": "private:123456789",
            },
        )
        runner = AgentTurnRunner(
            _FakeEngine(text=""), _FakeSink(), jobs_path=p, retry_delay=30
        )
        jobs, _ = jobs_mod.load(p)
        before = time.time()
        assert await runner.run_job(jobs[0]) == "failed"
        state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
        assert (
            before * 1000 + 25_000
            <= state["j1"]["nextRunAtMs"]
            <= time.time() * 1000 + 35_000
        )

    @pytest.mark.asyncio
    async def test_once_uncertain_disables_without_retry(self, tmp_path):
        import time

        p = self._write_job(
            tmp_path,
            deleteAfterRun=True,
            payload={
                "kind": "agent_turn",
                "message": "只跑一次",
                "channel": "onebot",
                "to": "private:123456789",
            },
        )
        runner = AgentTurnRunner(
            _FakeEngine(), _FakeSink(outcome="uncertain"), jobs_path=p, retry_delay=30
        )
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "uncertain"
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].enabled is False
        state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
        assert state["j1"]["nextRunAtMs"] > time.time() * 1000

    @pytest.mark.asyncio
    async def test_tick_corrupt_state_never_fires_enabled_job(self, tmp_path):
        p = self._write_job(tmp_path)
        (tmp_path / "state.json").write_text("{broken", encoding="utf-8")
        engine = _FakeEngine()
        sink = _FakeSink()
        runner = AgentTurnRunner(
            engine, sink, group_allowed=lambda _g: True, jobs_path=p
        )
        await runner.tick()
        assert engine.contexts == [] and sink.sent == []

    @pytest.mark.asyncio
    async def test_tick_skips_stale_once_job_across_year(self, tmp_path):
        """L23：一次性任务停机跨年后不得按年度 cron 补跑。"""
        import time

        old_ms = int(time.time() * 1000) - 366 * 86400 * 1000
        p = self._write_job(
            tmp_path,
            deleteAfterRun=True,
            onceAtMs=old_ms,
            state={"nextRunAtMs": old_ms},
        )
        raw = json.loads(p.read_text(encoding="utf-8"))["jobs"][0]
        assert raw["onceAtMs"] == old_ms
        jobs_mod.set_next_run("j1", old_ms, p)
        engine = _FakeEngine()
        sink = _FakeSink()
        runner = AgentTurnRunner(engine, sink, jobs_path=p)
        await runner.tick()
        assert engine.contexts == [] and sink.sent == []
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].enabled is False

    @pytest.mark.asyncio
    async def test_running_job_does_not_overwrite_updated_schedule(self, tmp_path):
        """运行中改周期：旧快照只回写 last status，不覆盖更新后的 nextRunAtMs。"""
        from agentcore.scheduler.cron_service import apply_update

        p = self._write_job(tmp_path)

        class _BlockingEngine:
            def __init__(self):
                self.started = asyncio.Event()
                self.release = asyncio.Event()

            async def run(self, context, message):
                self.started.set()
                await self.release.wait()
                return "旧快照正文"

        engine = _BlockingEngine()
        runner = AgentTurnRunner(
            engine, _FakeSink(), group_allowed=lambda _g: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        task = asyncio.create_task(runner.run_job(jobs[0]))
        await asyncio.wait_for(engine.started.wait(), timeout=1)

        apply_update("j1", {"cron": "30 10 * * *"}, jobs_path=p)
        expected_next = jobs_mod._load_state(tmp_path / "state.json")["j1"][
            "nextRunAtMs"
        ]
        engine.release.set()
        assert await task == "ok"

        sidecar = jobs_mod._load_state(tmp_path / "state.json")["j1"]
        assert sidecar["lastStatus"] == "ok"
        assert sidecar["nextRunAtMs"] == expected_next

    @pytest.mark.asyncio
    async def test_tick_respects_future_next_run(self, tmp_path):
        """到点判断：next 在未来 → 不执行。"""
        self._write_job(
            tmp_path,
            state={"nextRunAtMs": 999999999999999},
        )
        sink = _FakeSink()
        engine = _FakeEngine()
        runner = AgentTurnRunner(engine, sink, group_allowed=lambda g: True)
        await runner.tick()
        assert sink.sent == [] and engine.contexts == []


class TestEngineOverride:
    def test_engine_honors_session_override(self):
        """engine.run 对 session_override / route_override 的落实（M2 的另一侧）。
        源码级断言：行为由 AgentEngine 集成测试覆盖，这里钉住两行不被顺手删掉。"""
        src = Path("agentcore/loop/engine.py").read_text(encoding="utf-8")
        # 子串不含引号定位（format 可能拆行）：语义级钉住两个 override 被读取
        assert "session_override" in src and "resolve_session(user_id, group_id)" in src
        assert "route_override" in src


class TestTargetAllowed:
    def test_private_always_allowed_even_without_fn(self):
        assert _target_allowed("private:123456789", None) is True

    def test_group_fail_closed_without_fn(self):
        assert _target_allowed("group:123456789", None) is False

    def test_invalid_target_rejected(self):
        assert _target_allowed("随便写", lambda g: True) is False


class TestNotifyBudgetGate:
    """P3 打扰预算在 agent_turn 面的接线。

    预算闸放在引擎**之前**：agent_turn 的产出是 LLM 生成正文，跑一轮要花
    token——拦在引擎前省的是真金白银的调用，也省一次无意义的 tool-loop。
    """

    def _exhaust(self, runner, target: str = "group:123456789") -> None:
        """把当日全局额度占满（模拟该目标今天已经被别类投递刷满）。

        直接往 runner 自己那个共享实例上记账：另起实例读的是各自的内存计数，
        看不到对方的写入（记账本就该只有一个写入口）。
        """
        budget = runner._budget
        for _ in range(max(1, budget.daily_limit)):
            budget.record(target, "push")

    @pytest.mark.asyncio
    async def test_exhausted_budget_skips_engine_run(self, tmp_path, caplog):
        """额度耗尽 → 不跑引擎、不投递，但仍推进下次执行时刻。

        不推进会让 tick 每 60s 重试一次，把日志刷满。
        """
        import logging

        p = _write_jobs(tmp_path)
        sink = _FakeSink()
        engine = _FakeEngine()
        runner = AgentTurnRunner(
            engine, sink, group_allowed=lambda g: True, jobs_path=p
        )
        self._exhaust(runner)
        jobs, _ = jobs_mod.load(p)
        with caplog.at_level(logging.WARNING, logger="agentcore.scheduler.agent_turn"):
            status = await runner.run_job(jobs[0])
        assert status == "failed"
        assert engine.contexts == [], "额度耗尽不得执行 agent 轮（省 token）"
        assert sink.sent == [], "额度耗尽不得投递"
        assert runner._budget.by_kind("group:123456789").get("agent_turn", 0) == 0, (
            "被拦下的投递不记账"
        )
        assert "打扰预算" in caplog.text
        sidecar = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
        assert sidecar["j1"]["lastStatus"] == "failed"
        assert sidecar["j1"]["nextRunAtMs"] > 0, "被拦也要推进下次，否则每 tick 重试"

    @pytest.mark.asyncio
    async def test_sent_records_budget(self, tmp_path):
        """确认送达才记账（uncertain 不记——可能没到用户手上）。"""
        p = _write_jobs(tmp_path)
        runner = AgentTurnRunner(
            _FakeEngine(), _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        await runner.run_job(jobs[0])
        assert runner._budget.by_kind("group:123456789") == {"agent_turn": 1}

    @pytest.mark.asyncio
    async def test_uncertain_is_not_recorded(self, tmp_path):
        """结果不确定时不记账：记了会让预算凭空少一格。"""
        p = _write_jobs(tmp_path)
        runner = AgentTurnRunner(
            _FakeEngine(),
            _FakeSink(outcome="uncertain"),
            group_allowed=lambda g: True,
            jobs_path=p,
        )
        jobs, _ = jobs_mod.load(p)
        await runner.run_job(jobs[0])
        assert runner._budget.by_kind("group:123456789") == {}

    @pytest.mark.asyncio
    async def test_budget_warning_deduped_per_job(self, tmp_path, caplog):
        """同一 job 的预算告警只报一次（按 (job.id, target) 去重）。

        与 ACL 告警的区别：预算每天重置，恢复后要能重新报。
        """
        import logging

        p = _write_jobs(tmp_path)
        runner = AgentTurnRunner(
            _FakeEngine(), _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        self._exhaust(runner)
        jobs, _ = jobs_mod.load(p)
        with caplog.at_level(logging.WARNING, logger="agentcore.scheduler.agent_turn"):
            await runner.run_job(jobs[0])
            await runner.run_job(jobs[0])
        assert caplog.text.count("打扰预算") == 1

    @pytest.mark.asyncio
    async def test_budget_warning_reports_again_next_day(self, tmp_path, caplog):
        """L6：日键去重；跨日重新告警，旧日键被清理。"""
        import logging

        p = _write_jobs(tmp_path)
        runner = AgentTurnRunner(
            _FakeEngine(), _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        current_day = ["2026-12-14"]

        class _Exhausted:
            def day_key(self, now=None):
                return current_day[0]

            def reserve(self, target, kind):
                return False, None

            def record_blocked(self, target, kind):
                pass

        runner._budget = _Exhausted()
        jobs, _ = jobs_mod.load(p)
        with caplog.at_level(logging.WARNING, logger="agentcore.scheduler.agent_turn"):
            await runner.run_job(jobs[0])
            await runner.run_job(jobs[0])
            current_day[0] = "2026-12-15"
            await runner.run_job(jobs[0])
        assert caplog.text.count("打扰预算") == 2
        assert runner._budget_warned == {
            ("j1", "group:123456789", "2026-12-14"),
            ("j1", "group:123456789", "2026-12-15"),
        }

    def test_budget_warning_prunes_old_days(self):
        runner = AgentTurnRunner(_FakeEngine(), _FakeSink())
        runner._budget.day_key = lambda: "2026-12-14"
        runner._budget_warned.update(
            {
                ("old", "private:1", "2026-12-01"),
                ("keep", "private:2", "2026-12-12"),
            }
        )
        job = jobs_mod.CronJob(
            id="j1",
            name="n",
            enabled=True,
            cron="0 0 * * *",
            message="x",
            to="private:1",
        )
        runner._warn_budget_once(job, "private:1")
        assert ("old", "private:1", "2026-12-01") not in runner._budget_warned
        assert ("keep", "private:2", "2026-12-12") in runner._budget_warned

    @pytest.mark.asyncio
    async def test_blocked_is_counted_separately(self, tmp_path, caplog):
        """P4：被拦下的那一轮要单独记账（blocked 段），且不占 spent。"""
        import logging

        p = _write_jobs(tmp_path)
        runner = AgentTurnRunner(
            _FakeEngine(), _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        self._exhaust(runner)
        jobs, _ = jobs_mod.load(p)
        with caplog.at_level(logging.WARNING, logger="agentcore.scheduler.agent_turn"):
            await runner.run_job(jobs[0])
        budget = runner._budget
        # 被拦计数落 blocked 段；days 段只有占位的那一次 push
        assert budget.blocked_by_kind("group:123456789") == {"agent_turn": 1}
        # days 段只有 _exhaust 占位的那几次 push（默认上限 8），blocked 段另算
        assert budget.by_kind("group:123456789") == {"push": budget.daily_limit}
        # 拦下不占额度：上限还是 1，已用 1，剩余 0（不是 -1）
        assert budget.spent("group:123456789") == budget.daily_limit
        snap = budget.blocked_snapshot()
        assert snap["targets"]["group:123456789"] == {"total": 1, "agent_turn": 1}


class TestWriteLock:
    """M9：jobs.json 的 load→改→save 临界区互斥。

    今天六个临界区经 grep 零 await、单事件循环上本就不可交错——锁是把「不可
    交错」从巧合变成结构保证。这里用真实线程复现无锁时的丢失形态：两个轮次各
    load 到 N 条、各改自己的、先后 save，先落盘的被后者整体覆盖。
    """

    @staticmethod
    def _job(jid: str) -> jobs_mod.CronJob:
        return jobs_mod.CronJob(
            id=jid,
            name=f"任务-{jid}",
            enabled=True,
            cron="0 9 * * *",
            message="x",
            channel="onebot",
            to="group:1",
        )

    def test_concurrent_writes_do_not_lose_entries(self, tmp_path):
        """有锁：两条都在，且临界区互不交叠（events 序证明锁真在串行化）。

        Barrier 把两个轮次的**起跑线**钉在一起——不靠 sleep 赌运气，也不会
        出现「线程根本没并发、断言恒真」。
        """
        p = tmp_path / "jobs.json"
        jobs_mod.save([], p)
        events: list[str] = []
        start = threading.Barrier(2)

        def add(tag: str) -> None:
            start.wait()
            with jobs_mod.write_lock(p):
                jobs, _ = jobs_mod.load(p)
                events.append(f"{tag}-load")
                jobs.append(self._job(tag))
                jobs_mod.save(jobs, p)
                events.append(f"{tag}-save")

        threads = [threading.Thread(target=add, args=(t,)) for t in ("a", "b")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        jobs, _ = jobs_mod.load(p)
        assert sorted(j.id for j in jobs) == ["a", "b"], "并发创建不得静默丢 job"
        # 第二件事必须是 save：说明一轮 load→save 完整跑完另一轮才进来。
        # 若是 load,load,save,save 就是临界区交叠（无锁形态）。
        assert events[1].endswith("-save"), f"临界区交叠了：{events}"

    def test_unlocked_interleaving_loses_entries(self, tmp_path):
        """对照（证明上面的用例真在测东西）：同样并发不拿锁就丢条目。

        Barrier 造在 **load 之后**：两轮各持一份旧快照才放行。结局有两种丢法——
        ① 后 save 的整体覆盖先 save 的；② 更歪的一种——``save`` 的写后重读校验
        发现文件已被对方改过，按**自己动手前的备份**还原回去，把对方的写入也删了
        （实测 ``jobs_verify_failed_rolled_back``，最终 0 条）。两种都算丢。
        这条红不代表缺陷，代表窗口没造成功。
        """
        p = tmp_path / "jobs.json"
        jobs_mod.save([], p)
        both_loaded = threading.Barrier(2)

        def add(tag: str) -> None:
            jobs, _ = jobs_mod.load(p)
            both_loaded.wait()
            jobs.append(self._job(tag))
            try:
                jobs_mod.save(jobs, p)
            except jobs_mod.JobsError:
                pass  # 校验回滚也是一种丢法（见 docstring ②）

        threads = [threading.Thread(target=add, args=(t,)) for t in ("a", "b")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        jobs, _ = jobs_mod.load(p)
        assert len(jobs) < 2, "无锁时两条不可能都在——否则说明窗口没造成功，用例失效"

    def test_callers_actually_hold_the_lock(self, tmp_path, monkeypatch):
        """锁必须被**调用方**包住：只提供锁而调用方不拿，等于没修。

        三个线程各跑一次真实写路径（``_apply_add`` 的 /cron 落盘、两条
        ``cron_job_add`` 技能创建，各自起 loop 的异步 handler），无锁时后落盘的
        整体覆盖先落盘的。这里同时抓「锁本身」与「六个临界区有没有真的包上去」——
        变异「调用方少包一处」此用例必红（已实测：摘掉 cron_admin del 的锁转红）。
        """
        from agentcore.diagnostics import clear as _diag_clear

        p = tmp_path / "jobs.json"
        monkeypatch.setenv("SUPERUSERS", "1")
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        jobs_mod.save([], p)
        # 审计环是进程级共享的：本用例会写 cron_updated 事件，进出都清，
        # 否则后面按 recent()[-1] 断言的用例会读到我们的事件
        _diag_clear()
        try:
            self._run_caller_concurrency(p)
        finally:
            _diag_clear()

    def _run_caller_concurrency(self, p: Path) -> None:
        """并发主体（抽出来只为把审计环的 try/finally 与用例断言分开）。"""
        from agentcore.scheduler.cron_admin import (
            _apply_add,
            import_openclaw,
            run_cron_action,
        )
        from agentcore.skills.cron_skills import register_cron_skills
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        def _payload(jid: str) -> dict:
            return {
                "id": jid,
                "name": f"任务-{jid}",
                "cron": "0 9 * * *",
                "message": "x",
                "channel": "onebot",
                "to": "group:1",
            }

        reg = SkillRegistry(permission_checker=PermissionChecker(superusers={"1"}))
        register_cron_skills(reg, jobs_path=p)

        async def _skill_add(tag: str) -> None:
            await reg.execute(
                "cron_job_add",
                user_id="1",
                when="每天9点",
                task=f"任务{tag}",
                name=f"skill-{tag}",
            )

        threads = [
            threading.Thread(target=_apply_add, args=(_payload("j1"), p, "1")),
            threading.Thread(target=lambda: asyncio.run(_skill_add("a"))),
            threading.Thread(target=lambda: asyncio.run(_skill_add("b"))),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        jobs, errors = jobs_mod.load(p)
        ids = sorted(j.id for j in jobs)
        assert ids == ["j1", "skill-a", "skill-b"], (
            f"三条写路径并发后应三条都在，实际 {ids}（errors={errors}）"
        )

        # del / off / add 三路并发：off 是「load→改→save 不改集合」的形态，
        # 无锁时它整份写回会把并发 add 的条目覆盖掉；del 也不能误伤他人刚加的。
        more = [
            threading.Thread(target=_apply_add, args=(_payload("j2"), p, "1")),
            threading.Thread(target=run_cron_action, args=("del", "j1", p)),
            threading.Thread(target=run_cron_action, args=("off", "skill-a", p)),
        ]
        for t in more:
            t.start()
        for t in more:
            t.join()
        jobs, _ = jobs_mod.load(p)
        assert sorted(j.id for j in jobs) == ["j2", "skill-a", "skill-b"]
        off = next(j for j in jobs if j.id == "skill-a")
        assert off.enabled is False, "off 的效果不能被并发 add 的整份写回抹掉"

        # ④ 两个 OpenClaw 目录并发导入（import_openclaw 的临界区）
        oc_root = p.parent / "oc"
        for tag, jid in (("x", "oc-x"), ("y", "oc-y")):
            d = oc_root / tag
            (d / "cron").mkdir(parents=True)
            (d / "cron" / "jobs.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "jobs": [
                            {
                                "id": jid,
                                "name": f"导入-{tag}",
                                "enabled": True,
                                "schedule": {"kind": "cron", "expr": "0 12 * * *"},
                                "payload": {
                                    "kind": "agent_turn",
                                    "message": "午报",
                                    "channel": "onebot",
                                    "to": "group:1",
                                },
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
        imps = [
            threading.Thread(
                target=import_openclaw,
                args=(str(oc_root / tg),),
                kwargs={"jobs_path": p},
            )
            for tg in ("x", "y")
        ]
        for th in imps:
            th.start()
        for th in imps:
            th.join()

        jobs, _ = jobs_mod.load(p)
        assert sorted(j.id for j in jobs) == [
            "j2",
            "oc-x",
            "oc-y",
            "skill-a",
            "skill-b",
        ], "并发导入不得互相覆盖"

    def test_lock_is_per_path(self, tmp_path):
        """不同 jobs 文件互不阻塞（测试用临时路径、生产用默认路径）。"""
        a, b = tmp_path / "a.json", tmp_path / "b.json"
        jobs_mod.save([], a)
        jobs_mod.save([], b)
        with jobs_mod.write_lock(a):
            # b 的锁必须还能拿到（可重入地试拿：非阻塞成功即说明不互斥）
            assert jobs_mod._lock_for(b).acquire(blocking=False)
            jobs_mod._lock_for(b).release()

    def test_async_caller_can_hold_lock_without_await_inside(self, tmp_path):
        """异步调用方（cron_skills）持锁形态：临界区内零 await。"""

        async def _add(p: Path, tag: str) -> None:
            with jobs_mod.write_lock(p):
                jobs, _ = jobs_mod.load(p)
                jobs.append(self._job(tag))
                jobs_mod.save(jobs, p)

        p = tmp_path / "jobs.json"
        jobs_mod.save([], p)
        asyncio.run(_add(p, "a"))
        asyncio.run(_add(p, "b"))
        jobs, _ = jobs_mod.load(p)
        assert sorted(j.id for j in jobs) == ["a", "b"]


class _OutcomeSink:
    def __init__(self, outcomes: list[str]):
        self.outcomes = list(outcomes)
        self.sent: list[tuple[str, str]] = []

    async def send_once(self, target, message, *, ref: str = ""):
        self.sent.append((target, message))
        return self.outcomes.pop(0) if self.outcomes else "sent"


class _Reservation:
    def __init__(self):
        self.committed = 0
        self.rolled_back = 0

    def commit(self):
        self.committed += 1

    def rollback(self):
        self.rolled_back += 1


class _Budget:
    def __init__(self, allowed: set[str]):
        self.allowed = allowed
        self.reservations: dict[str, _Reservation] = {}
        self.blocked: list[str] = []

    def day_key(self, now=None):
        return "2026-12-14"

    def reserve(self, target, kind):
        if target not in self.allowed:
            return False, None
        reservation = _Reservation()
        self.reservations[target] = reservation
        return True, reservation

    def record_blocked(self, target, kind):
        self.blocked.append(target)


class TestMultiTarget:
    @staticmethod
    def _raw(targets: list[str], **over) -> dict:
        payload = {
            "kind": "agent_turn",
            "message": "跑一轮报告",
            "channel": "onebot",
            "targets": targets,
        }
        return _job_raw(payload=payload, **over)

    @staticmethod
    def _write(tmp_path: Path, targets: list[str], **over) -> Path:
        p = tmp_path / "jobs.json"
        jobs, errors = jobs_mod.parse_jobs(
            {"jobs": [TestMultiTarget._raw(targets, **over)]}
        )
        assert not errors, errors
        jobs_mod.save(jobs, p)
        return p

    def test_parse_and_roundtrip_targets(self, tmp_path):
        raw = self._raw(["group:123456789", "private:2224513919", "group:123456789"])
        jobs, errors = jobs_mod.parse_jobs({"jobs": [raw]})
        assert not errors
        job = jobs[0]
        assert job.to == "group:123456789"
        assert job.targets == ["group:123456789", "private:2224513919"]
        assert job.delivery_targets() == job.targets

        p = tmp_path / "jobs.json"
        jobs_mod.save(jobs, p)
        dumped = json.loads(p.read_text(encoding="utf-8"))["jobs"][0]["payload"]
        assert dumped["targets"] == job.targets
        assert "to" not in dumped
        loaded, errors = jobs_mod.load(p)
        assert not errors and loaded[0].targets == job.targets

    @pytest.mark.parametrize(
        "payload",
        [
            {"kind": "agent_turn", "message": "x", "channel": "onebot", "targets": []},
            {
                "kind": "agent_turn",
                "message": "x",
                "channel": "onebot",
                "targets": [f"private:{10000 + i}" for i in range(9)],
            },
            {
                "kind": "agent_turn",
                "message": "x",
                "channel": "onebot",
                "targets": ["private:abc"],
            },
            {
                "kind": "agent_turn",
                "message": "x",
                "channel": "onebot",
                "to": "private:10000",
                "targets": ["private:20000"],
            },
        ],
    )
    def test_invalid_targets_rejected(self, payload):
        jobs, errors = jobs_mod.parse_jobs({"jobs": [_job_raw(payload=payload)]})
        assert jobs == [] and errors

    def test_restart_normalizes_write_ahead_without_rewriting_sidecar(self, tmp_path):
        p = self._write(tmp_path, ["private:10000", "private:20000"])
        last_run = {
            "runId": "r1",
            "status": "running",
            "targets": {
                "private:10000": {"status": "sent"},
                "private:20000": {"status": "sending"},
            },
        }
        jobs_mod.update_state(
            "j1", status="running", next_run_ms=12345, last_run=last_run, path=p
        )
        before = (tmp_path / "state.json").read_bytes()
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].last_status == "partial"
        assert loaded[0].last_run["targets"]["private:20000"]["status"] == "uncertain"
        assert loaded[0].last_run["targets"]["private:20000"]["errorType"] == (
            "restart_uncertain"
        )
        assert (tmp_path / "state.json").read_bytes() == before

    def test_update_state_preserves_last_run(self, tmp_path):
        p = self._write(tmp_path, ["private:10000", "private:20000"])
        last_run = {
            "runId": "r1",
            "status": "ok",
            "targets": {
                "private:10000": {"status": "sent"},
                "private:20000": {"status": "sent"},
            },
        }
        jobs_mod.update_state(
            "j1", status="ok", next_run_ms=12345, last_run=last_run, path=p
        )
        jobs_mod.update_state("j1", status="running", next_run_ms=None, path=p)
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].last_run["runId"] == "r1"
        assert loaded[0].last_run["targets"] == last_run["targets"]

    @pytest.mark.asyncio
    async def test_all_private_multi_target_uses_private_axis(self, tmp_path):
        targets = ["private:10000", "private:20000"]
        p = self._write(tmp_path, targets)
        engine = _FakeEngine()
        runner = AgentTurnRunner(engine, _OutcomeSink(["sent", "sent"]), jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "ok"
        assert engine.contexts[0]["group_id"] is None
        assert engine.contexts[0]["delivery_targets"] == targets

    @pytest.mark.asyncio
    async def test_mixed_targets_run_engine_once_and_share_body(self, tmp_path):
        targets = ["group:123456789", "private:2224513919"]
        p = self._write(tmp_path, targets)
        engine = _FakeEngine(text="同一份正文")
        sink = _OutcomeSink(["sent", "sent"])
        runner = AgentTurnRunner(
            engine, sink, group_allowed=lambda gid: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "ok"
        assert len(engine.contexts) == 1
        ctx = engine.contexts[0]
        assert ctx["group_id"] == "__cron_multi_group__"
        assert ctx["delivery_targets"] == targets
        assert "delivery_user_id" not in ctx and "delivery_group_id" not in ctx
        assert sink.sent == [(target, "同一份正文") for target in targets]
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].last_status == "ok"
        assert loaded[0].last_run["status"] == "ok"
        assert all(
            entry["status"] == "sent"
            for entry in loaded[0].last_run["targets"].values()
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("outcomes", "expected"),
        [
            (["sent", "sent"], "ok"),
            (["sent", "failed"], "partial"),
            (["failed", "sent"], "partial"),
            (["sent", "uncertain"], "partial"),
            (["uncertain", "sent"], "partial"),
            (["failed", "uncertain"], "uncertain"),
            (["uncertain", "failed"], "uncertain"),
            (["failed", "failed"], "failed"),
            (["sent", "mystery"], "partial"),
        ],
    )
    async def test_delivery_status_matrix(self, tmp_path, outcomes, expected):
        targets = ["private:10000", "private:20000"]
        p = self._write(tmp_path, targets)
        sink = _OutcomeSink(outcomes)
        runner = AgentTurnRunner(_FakeEngine(), sink, jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == expected
        assert len(sink.sent) == 2, "任何目标失败都不能重跑整个 job"
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].last_status == expected
        assert loaded[0].last_run["status"] == expected

    @pytest.mark.asyncio
    async def test_media_partial_receipts_settle_states_and_budget(
        self, tmp_path, monkeypatch
    ):
        """trusted 路径：媒体 PARTIAL/UNCERTAIN 必须进 lastRun 并按真实结果结算预算。"""
        from agentcore.scheduler.notify_budget import NotifyBudget
        from agentcore.skills import file_sender
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        owner = "10000"
        targets = ["private:10000", "private:20000"]
        p = self._write(
            tmp_path, targets, deleteAfterRun=True, trusted=True, owner=owner
        )
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        monkeypatch.setattr(
            "agentcore.scheduler.agent_turn.load_superusers", lambda: {owner}
        )
        registry = SkillRegistry(PermissionChecker(superusers={owner}))
        file_sender.register_file_skills(registry)
        calls = []

        async def fake_send(
            user_id, content, filename="report.md", *, group_id=None, bot=None
        ):
            calls.append(user_id)
            if user_id == "20000":
                return file_sender.FILE_SEND_UNCERTAIN_PREFIX + " 超时"
            return file_sender.FILE_SEND_OK_PREFIX + " 已发送"

        monkeypatch.setattr(file_sender, "send_markdown_file", fake_send)

        class _MediaEngine:
            async def run(self, context, message):
                return await registry.execute(
                    "send_markdown_file",
                    user_id=context["user_id"],
                    delivery_targets=context["delivery_targets"],
                    perm_user_id=context.get("perm_user_id"),
                    content="报告",
                )

        budget = NotifyBudget(tmp_path / "budget.json", daily_limit=8)
        runner = AgentTurnRunner(_MediaEngine(), _OutcomeSink([]), jobs_path=p)
        runner._budget = budget
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "partial"
        assert calls == ["10000", "20000"]
        loaded, _ = jobs_mod.load(p)
        states = loaded[0].last_run["targets"]
        assert states["private:10000"] == {"status": "sent"}
        assert states["private:20000"] == {
            "status": "uncertain",
            "errorType": "delivery_uncertain",
        }
        assert budget.by_kind("private:10000") == {"agent_turn": 1}
        assert budget.by_kind("private:20000") == {}, "uncertain 媒体必须归还预占"
        assert loaded[0].enabled is False, "部分/不确定不得留 enabled 等整轮重跑"

    @pytest.mark.asyncio
    async def test_cancel_settles_media_receipt_and_marks_uncertain(
        self, tmp_path, monkeypatch
    ):
        """复核阻断：engine 取消后已发生的媒体回执必须落盘，未发送目标按 uncertain。"""
        from agentcore.skills.delivery_receipts import record_delivery

        targets = ["private:10000", "private:20000"]
        p = self._write(tmp_path, targets, deleteAfterRun=True)

        class _CancelEngine:
            async def run(self, context, message):
                record_delivery("private:10000", "uncertain", "delivery_uncertain")
                raise asyncio.CancelledError

        runner = AgentTurnRunner(_CancelEngine(), _OutcomeSink([]), jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        with pytest.raises(asyncio.CancelledError):
            await runner.run_job(jobs[0])
        loaded, _ = jobs_mod.load(p)
        states = loaded[0].last_run["targets"]
        assert states["private:10000"] == {
            "status": "uncertain",
            "errorType": "delivery_uncertain",
        }
        assert states["private:20000"] == {
            "status": "uncertain",
            "errorType": "agent_turn_cancelled",
        }
        assert loaded[0].enabled is False

    @pytest.mark.asyncio
    async def test_sink_cancel_marks_remaining_targets_uncertain(self, tmp_path):
        targets = ["private:10000", "private:20000"]
        p = self._write(tmp_path, targets, deleteAfterRun=True)

        class _CancelSink:
            def __init__(self):
                self.calls = []

            async def send_once(self, target, content, *, ref=""):
                self.calls.append(target)
                raise asyncio.CancelledError

        sink = _CancelSink()
        runner = AgentTurnRunner(_FakeEngine(), sink, jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        with pytest.raises(asyncio.CancelledError):
            await runner.run_job(jobs[0])
        assert sink.calls == ["private:10000"], "取消后不得继续投递后续目标"
        loaded, _ = jobs_mod.load(p)
        states = loaded[0].last_run["targets"]
        assert states["private:10000"]["status"] == "uncertain"
        assert states["private:20000"] == {
            "status": "uncertain",
            "errorType": "agent_turn_cancelled",
        }
        assert loaded[0].enabled is False

    @pytest.mark.asyncio
    async def test_media_revoked_target_is_not_sent(self, tmp_path, monkeypatch):
        """trusted 路径：媒体发送前撤目标，技能内部也必须零投递并记 blocked。"""
        from agentcore.scheduler.cron_service import apply_update
        from agentcore.skills import file_sender
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        owner = "10000"
        targets = ["private:10000", "private:20000"]
        p = self._write(tmp_path, targets, trusted=True, owner=owner)
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        monkeypatch.setattr(
            "agentcore.scheduler.agent_turn.load_superusers", lambda: {owner}
        )
        registry = SkillRegistry(PermissionChecker(superusers={owner}))
        file_sender.register_file_skills(registry)
        calls = []
        started = asyncio.Event()
        release = asyncio.Event()

        async def fake_send(
            user_id, content, filename="report.md", *, group_id=None, bot=None
        ):
            calls.append(user_id)
            if user_id == "10000":
                started.set()
                await release.wait()
            return file_sender.FILE_SEND_OK_PREFIX + " 已发送"

        monkeypatch.setattr(file_sender, "send_markdown_file", fake_send)

        class _MediaEngine:
            async def run(self, context, message):
                return await registry.execute(
                    "send_markdown_file",
                    user_id=context["user_id"],
                    delivery_targets=context["delivery_targets"],
                    perm_user_id=context.get("perm_user_id"),
                    content="报告",
                )

        runner = AgentTurnRunner(_MediaEngine(), _OutcomeSink([]), jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        task = asyncio.create_task(runner.run_job(jobs[0]))
        await asyncio.wait_for(started.wait(), timeout=1)
        apply_update("j1", {"targets": ["private:10000"]}, jobs_path=p)
        release.set()
        assert await task == "partial"
        assert calls == ["10000"]
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].last_run["targets"]["private:20000"] == {
            "status": "blocked",
            "errorType": "target_revoked",
        }

    @pytest.mark.asyncio
    async def test_image_uncertain_receipt_blocks_text_resend(
        self, tmp_path, monkeypatch
    ):
        """H8：图片内部 uncertain 同样进入 lastRun，不把 IMAGE_UNCERTAIN 当正文重发。"""
        from agentcore.render.text_card import TextCardResult
        from plugins.qq_agent_adapter import outbound, text_image

        targets = ["private:10000", "private:20000"]
        p = self._write(tmp_path, targets, deleteAfterRun=True)
        monkeypatch.setattr(
            text_image,
            "render_text_card_png",
            lambda *a, **k: TextCardResult(b"\x89PNG-fake"),
        )

        class _Bot:
            async def send_private_msg(self, user_id=0, message=None):
                if user_id == 20000:
                    raise TimeoutError("websocket timed out")

        monkeypatch.setattr(text_image, "_first_bot", lambda: _Bot())

        class _Throttle:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_exc):
                return False

            async def acquire(self, _key):
                return None

        monkeypatch.setattr(outbound, "default_throttle", lambda: _Throttle())

        class _ImageEngine:
            async def run(self, context, message):
                return await text_image.send_text_image(
                    "cron:j1", "正文", targets=context["delivery_targets"]
                )

        sink = _OutcomeSink([])
        runner = AgentTurnRunner(_ImageEngine(), sink, jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "partial"
        assert sink.sent == [], "媒体摘要不得再走文本 sink"
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].last_run["targets"]["private:10000"] == {"status": "sent"}
        assert loaded[0].last_run["targets"]["private:20000"] == {
            "status": "uncertain",
            "errorType": "delivery_uncertain",
        }
        assert loaded[0].enabled is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("second_outcome", ["sent", "uncertain"])
    async def test_empty_body_preserves_media_receipts(
        self, tmp_path, monkeypatch, second_outcome
    ):
        """trusted 路径：空正文不能把媒体 uncertain/blocked 改成 failed 而整轮重跑。"""
        from agentcore.scheduler.cron_service import apply_update
        from agentcore.scheduler.notify_budget import NotifyBudget
        from agentcore.skills import file_sender
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        owner = "10000"
        targets = ["private:10000", "private:20000", "private:30000"]
        p = self._write(
            tmp_path, targets, deleteAfterRun=True, trusted=True, owner=owner
        )
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        monkeypatch.setattr(
            "agentcore.scheduler.agent_turn.load_superusers", lambda: {owner}
        )
        registry = SkillRegistry(PermissionChecker(superusers={owner}))
        file_sender.register_file_skills(registry)

        async def fake_send(
            user_id, content, filename="report.md", *, group_id=None, bot=None
        ):
            if user_id == "10000":
                # 第一个目标媒体已发送；随后撤销第三个目标，使其收到 blocked。
                apply_update(
                    "j1", {"targets": ["private:10000", "private:20000"]}, jobs_path=p
                )
                return file_sender.FILE_SEND_OK_PREFIX + " 已发送"
            if second_outcome == "uncertain":
                return file_sender.FILE_SEND_UNCERTAIN_PREFIX + " 超时"
            return file_sender.FILE_SEND_OK_PREFIX + " 已发送"

        monkeypatch.setattr(file_sender, "send_markdown_file", fake_send)

        class _MediaEngine:
            async def run(self, context, message):
                await registry.execute(
                    "send_markdown_file",
                    user_id=context["user_id"],
                    delivery_targets=context["delivery_targets"],
                    perm_user_id=context.get("perm_user_id"),
                    content="报告",
                )
                return ""

        budget = NotifyBudget(tmp_path / "budget.json", daily_limit=8)
        runner = AgentTurnRunner(_MediaEngine(), _OutcomeSink([]), jobs_path=p)
        runner._budget = budget
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "partial"
        loaded, _ = jobs_mod.load(p)
        states = loaded[0].last_run["targets"]
        assert states["private:10000"] == {"status": "sent"}
        assert states["private:20000"] == {
            "status": "uncertain" if second_outcome == "uncertain" else "sent",
            **(
                {"errorType": "delivery_uncertain"}
                if second_outcome == "uncertain"
                else {}
            ),
        }
        assert loaded[0].last_run["status"] == "partial"
        assert loaded[0].last_status == "partial"
        assert loaded[0].enabled is False, "partial/uncertain 不得整轮再跑"
        assert states["private:30000"] == {
            "status": "blocked",
            "errorType": "target_revoked",
        }
        assert budget.by_kind("private:10000") == {"agent_turn": 1}
        assert budget.by_kind("private:20000") == (
            {"agent_turn": 1} if second_outcome == "sent" else {}
        )
        assert budget.by_kind("private:30000") == {}

    @pytest.mark.asyncio
    async def test_sent_receipt_survives_revocation_before_text_phase(
        self, tmp_path, monkeypatch
    ):
        """trusted 路径：媒体已 sent 后目标被撤，不得被改成 blocked/rollback。"""
        from agentcore.scheduler.cron_service import apply_update
        from agentcore.scheduler.notify_budget import NotifyBudget
        from agentcore.skills import file_sender
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        owner = "10000"
        targets = ["private:10000", "private:20000"]
        p = self._write(tmp_path, targets, trusted=True, owner=owner)
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        monkeypatch.setattr(
            "agentcore.scheduler.agent_turn.load_superusers", lambda: {owner}
        )
        registry = SkillRegistry(PermissionChecker(superusers={owner}))
        file_sender.register_file_skills(registry)

        async def fake_send(
            user_id, content, filename="report.md", *, group_id=None, bot=None
        ):
            if user_id == "20000":
                apply_update("j1", {"targets": ["private:20000"]}, jobs_path=p)
            return file_sender.FILE_SEND_OK_PREFIX + " 已发送"

        monkeypatch.setattr(file_sender, "send_markdown_file", fake_send)

        class _MediaEngine:
            async def run(self, context, message):
                await registry.execute(
                    "send_markdown_file",
                    user_id=context["user_id"],
                    delivery_targets=context["delivery_targets"],
                    perm_user_id=context.get("perm_user_id"),
                    content="报告",
                )
                return "非空正文"

        budget = NotifyBudget(tmp_path / "budget.json", daily_limit=8)
        sink = _OutcomeSink([])
        runner = AgentTurnRunner(_MediaEngine(), sink, jobs_path=p)
        runner._budget = budget
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "ok"
        assert sink.sent == [], "已发生媒体回执的目标不得再发文本摘要"
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].last_run["targets"] == {
            target: {"status": "sent"} for target in targets
        }
        assert loaded[0].last_run["status"] == "ok"
        assert budget.by_kind("private:10000") == {"agent_turn": 1}
        assert budget.by_kind("private:20000") == {"agent_turn": 1}

    @pytest.mark.asyncio
    async def test_mixed_target_where_axis_hides_private_skill(
        self, tmp_path, monkeypatch
    ):
        """M1：群私混合多目标不得落入私聊 where 轴，trusted 也不得例外。"""
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        owner = "10000"
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        monkeypatch.setattr(
            "agentcore.scheduler.agent_turn.load_superusers", lambda: {owner}
        )
        targets = ["group:123456789", "private:10000"]
        p = self._write(tmp_path, targets, trusted=True, owner=owner)
        engine = _FakeEngine()
        runner = AgentTurnRunner(
            engine, _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "ok"
        assert engine.contexts[0]["group_id"] == "__cron_multi_group__"
        assert engine.contexts[0]["perm_user_id"] == owner
        reg = SkillRegistry(PermissionChecker(superusers={owner}))

        @reg.register(
            "private_only", "私聊技能", {"type": "object"}, sessions="private"
        )
        async def private_only():
            return "leaked"

        sentinel = engine.contexts[0]["group_id"]
        assert reg.get_schemas(user_id="cron:j1", group_id=sentinel) == []
        assert (
            reg.get_schemas(user_id="cron:j1", group_id=sentinel, perm_user_id="10000")
            == []
        )
        assert "unknown skill" in await reg.execute(
            "private_only", user_id="cron:j1", group_id=sentinel, perm_user_id="10000"
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("targets", "expect_group_tool"),
        [
            (["group:20002"], True),
            (["group:20002", "group:20002"], True),
            (["private:10000"], False),
            (["private:10000", "private:20000"], False),
            (["group:20002", "private:10000"], True),
            (["group:20002", "group:20005"], True),
        ],
    )
    async def test_non_trusted_cron_keeps_public_skills_across_targets(
        self, tmp_path, targets, expect_group_tool
    ):
        """非 trusted cron 的目标组合不得改变 public low 只读工具面。"""
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        p = self._write(tmp_path, targets)
        engine = _FakeEngine()
        runner = AgentTurnRunner(
            engine, _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "ok"
        context = engine.contexts[0]
        reg = SkillRegistry(
            PermissionChecker(superusers=set(), allowed_groups={"20002", "20005"})
        )

        for name in ("search_web", "search_multi"):

            @reg.register(name, "公开只读技能", {"type": "object"}, read_only=True)
            async def public_readonly_skill():
                return "ok"

        @reg.register(
            "render_text_image",
            "公开群成员工具",
            {"type": "object"},
            group_member_allowed=True,
        )
        async def render_text_image():
            return "ok"

        @reg.register(
            "private_only", "私聊技能", {"type": "object"}, sessions="private"
        )
        async def private_only():
            return "leaked"

        @reg.register("public_write", "公开写技能", {"type": "object"})
        async def public_write():
            return "leaked"

        @reg.register(
            "public_medium",
            "公开 medium 技能",
            {"type": "object"},
            group_member_allowed=True,
            min_level="medium",
        )
        async def public_medium():
            return "leaked"

        names = {
            schema["function"]["name"]
            for schema in reg.get_schemas(
                user_id=context["user_id"], group_id=context["group_id"]
            )
        }
        assert {"search_web", "search_multi"} <= names
        assert ("render_text_image" in names) is expect_group_tool
        for denied in ("private_only", "public_write", "public_medium"):
            assert denied not in names
        assert "ok" == await reg.execute(
            "search_web",
            user_id=context["user_id"],
            group_id=context["group_id"],
        )
        for denied in ("private_only", "public_write", "public_medium"):
            assert "unknown skill" in await reg.execute(
                denied,
                user_id=context["user_id"],
                group_id=context["group_id"],
            )

    @pytest.mark.asyncio
    async def test_mixed_target_trusted_owner_keeps_public_hides_private(
        self, tmp_path, monkeypatch
    ):
        """trusted owner 在 mixed sentinel 下可执行 public，但 private 仍不可见。"""
        from agentcore.skills.permissions import PermissionChecker
        from agentcore.skills.registry import SkillRegistry

        owner = "10000"
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        monkeypatch.setattr(
            "agentcore.scheduler.agent_turn.load_superusers", lambda: {owner}
        )
        targets = ["group:123456789", "private:10000"]
        p = self._write(tmp_path, targets, trusted=True, owner=owner)
        engine = _FakeEngine()
        runner = AgentTurnRunner(
            engine, _FakeSink(), group_allowed=lambda g: True, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "ok"
        ctx = engine.contexts[0]
        assert ctx["group_id"] == "__cron_multi_group__"
        assert ctx["perm_user_id"] == owner

        reg = SkillRegistry(PermissionChecker(superusers={owner}))

        for name in ("search_web", "search_multi", "render_text_image"):

            @reg.register(name, "公开技能", {"type": "object"}, read_only=True)
            async def public_skill():
                return "ok"

        @reg.register(
            "private_only", "私聊技能", {"type": "object"}, sessions="private"
        )
        async def private_only():
            return "leaked"

        names = {
            schema["function"]["name"]
            for schema in reg.get_schemas(
                ctx["user_id"], group_id=ctx["group_id"], perm_user_id=owner
            )
        }
        assert {"search_web", "search_multi", "render_text_image"} <= names
        assert "private_only" not in names
        assert "ok" == await reg.execute(
            "search_web",
            user_id=ctx["user_id"],
            group_id=ctx["group_id"],
            perm_user_id=owner,
        )
        assert "unknown skill" in await reg.execute(
            "private_only",
            user_id=ctx["user_id"],
            group_id=ctx["group_id"],
            perm_user_id=owner,
        )

    @pytest.mark.asyncio
    async def test_text_target_revoked_before_sink(self, tmp_path):
        """M2：文字 sink 发送前撤目标，也必须重读配置后零投递。"""
        from agentcore.scheduler.cron_service import apply_update

        p = self._write(tmp_path, ["private:10000", "private:20000"])

        class _RevokingSink(_OutcomeSink):
            async def send_once(self, target, message, *, ref=""):
                apply_update("j1", {"targets": ["private:10000"]}, jobs_path=p)
                return await super().send_once(target, message, ref=ref)

        runner = AgentTurnRunner(_FakeEngine(), _RevokingSink(["sent"]), jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "partial"
        assert runner.sink.sent == [("private:10000", "报告正文")]
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].last_run["targets"]["private:20000"]["status"] == "blocked"

    @pytest.mark.asyncio
    async def test_once_config_change_does_not_disable_new_schedule(self, tmp_path):
        """M4：旧一次性执行结束不得停用运行中改成周期的新配置。"""
        p = self._write(
            tmp_path,
            ["private:10000"],
            deleteAfterRun=True,
            onceAtMs=jobs_mod._now_ms() + 60_000,
        )
        started = asyncio.Event()
        release = asyncio.Event()

        class _BlockingEngine:
            async def run(self, context, message):
                started.set()
                await release.wait()
                return "旧执行"

        runner = AgentTurnRunner(_BlockingEngine(), _FakeSink(), jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        task = asyncio.create_task(runner.run_job(jobs[0]))
        await asyncio.wait_for(started.wait(), timeout=1)
        raw = json.loads(p.read_text(encoding="utf-8"))
        raw["jobs"][0]["deleteAfterRun"] = False
        p.write_text(json.dumps(raw), encoding="utf-8")
        release.set()
        assert await task == "ok"
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].enabled is True
        assert loaded[0].delete_after_run is False
        assert loaded[0].last_status == "ok"

    @pytest.mark.asyncio
    async def test_acl_blocks_only_denied_target(self, tmp_path):
        targets = ["group:123456789", "private:10000"]
        p = self._write(tmp_path, targets)
        engine = _FakeEngine()
        sink = _OutcomeSink(["sent"])
        runner = AgentTurnRunner(
            engine, sink, group_allowed=lambda gid: False, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "partial"
        assert len(engine.contexts) == 1
        assert engine.contexts[0]["delivery_targets"] == ["private:10000"]
        assert sink.sent == [("private:10000", "报告正文")]
        loaded, _ = jobs_mod.load(p)
        state = loaded[0].last_run["targets"]["group:123456789"]
        assert state == {"status": "blocked", "errorType": "target_denied"}

    @pytest.mark.asyncio
    async def test_all_targets_blocked_skips_engine(self, tmp_path):
        p = self._write(tmp_path, ["group:123456789", "group:987654321"])
        engine = _FakeEngine()
        sink = _OutcomeSink([])
        runner = AgentTurnRunner(
            engine, sink, group_allowed=lambda gid: False, jobs_path=p
        )
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "failed"
        assert engine.contexts == [] and sink.sent == []

    @pytest.mark.asyncio
    async def test_budget_is_per_target_and_partial_still_runs(self, tmp_path):
        targets = ["private:10000", "private:20000"]
        p = self._write(tmp_path, targets)
        engine = _FakeEngine()
        sink = _OutcomeSink(["sent"])
        runner = AgentTurnRunner(engine, sink, jobs_path=p)
        budget = _Budget({"private:10000"})
        runner._budget = budget
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "partial"
        assert len(engine.contexts) == 1
        assert sink.sent == [("private:10000", "报告正文")]
        assert budget.blocked == ["private:20000"]
        assert budget.reservations["private:10000"].committed == 1
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].last_run["targets"]["private:20000"] == {
            "status": "blocked",
            "errorType": "budget_exhausted",
        }

    @pytest.mark.asyncio
    async def test_write_ahead_failure_prevents_engine_and_rolls_back_budget(
        self, tmp_path, monkeypatch
    ):
        from agentcore.scheduler import agent_turn

        targets = ["private:10000", "private:20000"]
        p = self._write(tmp_path, targets)
        engine = _FakeEngine()
        sink = _OutcomeSink([])
        runner = AgentTurnRunner(engine, sink, jobs_path=p)
        budget = _Budget(set(targets))
        runner._budget = budget

        def _fail_strict(*args, **kwargs):
            if kwargs.get("strict"):
                raise OSError("disk full")
            return None

        monkeypatch.setattr(agent_turn, "update_state", _fail_strict)
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "failed"
        assert engine.contexts == [] and sink.sent == []
        assert all(r.rolled_back == 1 for r in budget.reservations.values())

    @pytest.mark.asyncio
    async def test_once_partial_disables_and_never_reruns_whole_job(self, tmp_path):
        targets = ["private:10000", "private:20000"]
        p = self._write(
            tmp_path,
            targets,
            deleteAfterRun=True,
            onceAtMs=jobs_mod._now_ms() + 60_000,
        )
        sink = _OutcomeSink(["sent", "failed"])
        runner = AgentTurnRunner(_FakeEngine(), sink, jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "partial"
        loaded, _ = jobs_mod.load(p)
        assert loaded[0].enabled is False
        assert loaded[0].last_status == "partial"
        assert len(sink.sent) == 2


class TestSchedulerAuditFixes:
    @pytest.mark.asyncio
    async def test_expiry_keeps_invalid_siblings(self, tmp_path):
        p = tmp_path / "jobs.json"
        raw = {"jobs": [_job_raw(deleteAfterRun=True, onceAtMs=1), {"id": "repair"}]}
        p.write_text(json.dumps(raw))
        await AgentTurnRunner(_FakeEngine(), _FakeSink(), jobs_path=p).tick()
        assert json.loads(p.read_text()) == raw

    @pytest.mark.asyncio
    @pytest.mark.parametrize("outcome", ["sent", "uncertain"])
    async def test_terminal_once_does_not_resend(self, tmp_path, monkeypatch, outcome):
        from datetime import timedelta

        from agentcore.scheduler import agent_turn

        now = agent_turn.tz.now()
        p = _write_jobs(
            tmp_path, deleteAfterRun=True, onceAtMs=int(now.timestamp() * 1000)
        )
        sink = _FakeSink(outcome)
        runner = AgentTurnRunner(
            _FakeEngine(), sink, jobs_path=p, group_allowed=lambda _: True
        )

        def fail(*args):
            raise OSError("disk full")

        with monkeypatch.context() as m:
            m.setattr(jobs_mod, "save", fail)
            await runner.tick()
        assert len(sink.sent) == 1 and jobs_mod.load(p)[0][0].enabled
        monkeypatch.setattr(agent_turn.tz, "now", lambda: now + timedelta(minutes=6))
        await runner.tick()
        assert len(sink.sent) == 1
        assert not jobs_mod.load(p)[0][0].enabled

    @pytest.mark.asyncio
    async def test_recreated_job_rejects_old_delivery_and_status(self, tmp_path):
        p = _write_jobs(tmp_path)

        class Engine:
            async def run(self, *args, **kwargs):
                next_ms = jobs_mod.load(p)[0][0].next_run_at_ms
                jobs_mod.save([], p)
                _write_jobs(tmp_path, name="replacement")
                jobs_mod.set_next_run("j1", next_ms, p, strict=True)
                return "old output"

        sink = _FakeSink()
        await AgentTurnRunner(
            Engine(), sink, jobs_path=p, group_allowed=lambda _: True
        ).tick()
        assert not sink.sent
        assert not jobs_mod.load(p)[0][0].last_status

    def test_delete_after_run_dirty_string_false_is_false(self):
        jobs, errors = jobs_mod.parse_jobs({"jobs": [_job_raw(deleteAfterRun="false")]})
        assert not errors and jobs[0].delete_after_run is False

    def test_invalid_iana_timezone_rejected_on_parse(self):
        jobs, errors = jobs_mod.parse_jobs(
            {
                "jobs": [
                    _job_raw(
                        schedule={
                            "kind": "cron",
                            "expr": "0 9 * * *",
                            "tz": "Not/AZone",
                        }
                    )
                ]
            }
        )
        assert jobs == [] and errors and "IANA" in errors[0]

    def test_cron_service_rejects_invalid_timezone(self, tmp_path):
        from agentcore.scheduler.cron_service import apply_update

        p = _write_jobs(tmp_path)
        with pytest.raises(jobs_mod.JobsError, match="IANA"):
            apply_update("j1", {"tz": "Not/AZone"}, jobs_path=p)

    def test_huge_once_at_ms_rejected_on_parse(self):
        jobs, errors = jobs_mod.parse_jobs(
            {"jobs": [_job_raw(deleteAfterRun=True, onceAtMs=10**20)]}
        )
        assert jobs == [] and errors and "onceAtMs" in errors[0]

    def test_revision_changes_after_delete_recreate_same_millisecond(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(jobs_mod, "_now_ms", lambda: 1_700_000_000_000)
        p = tmp_path / "jobs.json"
        jobs, _ = jobs_mod.parse_jobs({"jobs": [_job_raw()]})
        jobs_mod.save(jobs, p)
        old_rev = jobs_mod.load(p)[0][0].revision()
        jobs_mod.save([], p)
        jobs2, _ = jobs_mod.parse_jobs({"jobs": [_job_raw()]})
        jobs_mod.save(jobs2, p)
        new_rev = jobs_mod.load(p)[0][0].revision()
        assert new_rev != old_rev, "同毫秒重建必须获得不同的不可预测 revision"

    @pytest.mark.asyncio
    async def test_tick_skips_job_disabled_while_another_job_blocked(self, tmp_path):
        import time

        raw_a = _job_raw(id="a", name="A")
        raw_b = _job_raw(
            id="b",
            name="B",
            payload={
                "kind": "agent_turn",
                "message": "B",
                "channel": "onebot",
                "to": "private:20000",
            },
        )
        p = tmp_path / "jobs.json"
        jobs, errors = jobs_mod.parse_jobs({"jobs": [raw_a, raw_b]})
        assert not errors
        jobs_mod.save(jobs, p)
        now_ms = int(time.time() * 1000)
        jobs_mod.set_next_run("a", now_ms - 1000, p)
        jobs_mod.set_next_run("b", now_ms - 1000, p)

        started = asyncio.Event()
        release = asyncio.Event()

        class _BlockingEngine:
            def __init__(self):
                self.calls = []

            async def run(self, context, message):
                self.calls.append(message)
                if message == "跑一轮报告":
                    started.set()
                    await release.wait()
                return "正文"

        class _Sink:
            def __init__(self):
                self.sent = []

            async def send_once(self, target, message, *, ref=""):
                self.sent.append(target)
                return "sent"

        engine = _BlockingEngine()
        sink = _Sink()
        runner = AgentTurnRunner(
            engine, sink, group_allowed=lambda g: True, jobs_path=p
        )
        task = asyncio.create_task(runner.tick())
        await asyncio.wait_for(started.wait(), timeout=1)
        # A 执行期间停用 B
        a_loaded, _ = jobs_mod.load(p)
        for job in a_loaded:
            if job.id == "b":
                job.enabled = False
        jobs_mod.save(a_loaded, p)
        release.set()
        await task
        assert sink.sent == ["group:123456789"], "阻塞期间停用的 B 不得执行/投递"

    @pytest.mark.asyncio
    async def test_tick_send_recheck_skips_job_disabled_during_engine(self, tmp_path):
        import time

        p = _write_jobs(tmp_path)
        now_ms = int(time.time() * 1000)
        jobs_mod.set_next_run("j1", now_ms - 1000, p)
        started = asyncio.Event()
        release = asyncio.Event()

        class _BlockingEngine:
            async def run(self, context, message):
                started.set()
                await release.wait()
                return "正文"

        class _Sink:
            def __init__(self):
                self.sent = []

            async def send_once(self, target, message, *, ref=""):
                self.sent.append(target)
                return "sent"

        sink = _Sink()
        runner = AgentTurnRunner(
            _BlockingEngine(), sink, group_allowed=lambda g: True, jobs_path=p
        )
        task = asyncio.create_task(runner.tick())
        await asyncio.wait_for(started.wait(), timeout=1)
        loaded, _ = jobs_mod.load(p)
        loaded[0].enabled = False
        jobs_mod.save(loaded, p)
        release.set()
        await task
        assert sink.sent == [], "执行期间被停用的任务发送前必须丢弃结果"

    @pytest.mark.asyncio
    async def test_once_failure_retry_beyond_five_minute_grace_still_runs(
        self, tmp_path
    ):
        import time

        p = _write_jobs(
            tmp_path,
            deleteAfterRun=True,
            payload={
                "kind": "agent_turn",
                "message": "只跑一次",
                "channel": "onebot",
                "to": "private:123456789",
            },
        )
        # 第一次失败后重试排到 now+600s（超过旧 5 分钟宽限）；模拟已到重试时刻。
        runner = AgentTurnRunner(
            _FakeEngine(), _FakeSink(outcome="failed"), jobs_path=p, retry_delay=600
        )
        jobs, _ = jobs_mod.load(p)
        assert await runner.run_job(jobs[0]) == "failed"
        now_ms = int(time.time() * 1000)
        # once_at 设为 6 分钟前，next_run 为当前（失败重试已到期）
        jobs_mod.update_state(
            "j1",
            status="failed",
            next_run_ms=now_ms - 1000,
            last_run={"status": "failed", "targets": {}},
            path=p,
        )
        raw = json.loads(p.read_text(encoding="utf-8"))
        raw["jobs"][0]["onceAtMs"] = now_ms - 6 * 60 * 1000
        p.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        sink = _FakeSink()
        runner2 = AgentTurnRunner(
            _FakeEngine(), sink, group_allowed=lambda g: True, jobs_path=p
        )
        await runner2.tick()
        assert len(sink.sent) == 1, "失败重试不得被 5 分钟宽限提前停用"
        after, _ = jobs_mod.load(p)
        assert after[0].enabled is False, "成功投递后一次性任务仍应停用"
