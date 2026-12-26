"""cron QQ 命令通道与 /openclaw 导入（P2b）。

命令解析与动作执行（run_cron_action/parse_cron_cmd）是纯函数，与 nonebot
matcher 解耦——matcher 侧只做 ACL 与文本搬运。superuser 的 ACL 由 matcher
分支保证（is_superuser_id），这里的单测聚焦业务；文件尾另有
``_build_cron_jobs`` 装配接线冒烟（启动事故回归，见 TestCronJobsWiring）。
"""

from __future__ import annotations

import json

import pytest

from agentcore.scheduler.cron_admin import (
    _apply_add,
    import_openclaw,
    parse_cron_cmd,
    run_cron_action,
)

_JOB_JSON = json.dumps(
    {
        "id": "sample",
        "name": "示例任务",
        "enabled": True,
        "schedule": {"kind": "cron", "expr": "0 9 * * *", "tz": "Asia/Shanghai"},
        "payload": {
            "kind": "agent_turn",
            "message": "早安报告",
            "channel": "onebot",
            "to": "group:123456789",
        },
    }
)


class TestParse:
    def test_actions(self):
        assert parse_cron_cmd("")[0] == "list"
        assert parse_cron_cmd("list")[0] == "list"
        assert parse_cron_cmd("add {}") == ("add", "{}")
        assert parse_cron_cmd("update j1 {}") == ("update", "j1 {}")
        assert parse_cron_cmd("edit j1 {}") == ("update", "j1 {}")
        assert parse_cron_cmd("del  j1 ") == ("del", "j1")
        assert parse_cron_cmd("on j1") == ("on", "j1")
        assert parse_cron_cmd("off j1") == ("off", "j1")
        assert parse_cron_cmd("run j1") == ("run", "j1")
        assert parse_cron_cmd("confirm tok1") == ("confirm", "tok1")
        # 未知动词回落 list（防注入面最小的宽容口径：只读）
        assert parse_cron_cmd("随便写点什么")[0] == "list"

    def test_full_message_prefix_is_stripped(self):
        """matcher 传的是完整消息（含 /cron）；不剥前缀会让所有子命令回落 list。

        2026-11-06 线上：用户发 `/cron on 每日备忘录推送` 永远只拿到任务列表，
        任务始终开不起来。
        """
        assert parse_cron_cmd("/cron on 每日备忘录推送") == (
            "on",
            "每日备忘录推送",
        )
        assert parse_cron_cmd("/cron add {}") == ("add", "{}")
        assert parse_cron_cmd("/cron del j1") == ("del", "j1")
        assert parse_cron_cmd("/定时任务 off j1") == ("off", "j1")
        assert parse_cron_cmd("/cron") == ("list", "")
        assert parse_cron_cmd("/cron list")[0] == "list"

    def test_openclaw_prefix_is_stripped(self):
        from agentcore.scheduler.cron_admin import parse_openclaw_cmd

        assert parse_openclaw_cmd("/openclaw import /tmp/x") == "/tmp/x"
        assert parse_openclaw_cmd("import /tmp/x") == "/tmp/x"
        assert parse_openclaw_cmd("/openclaw") is None
        assert parse_openclaw_cmd("/openclaw foo") is None


class TestCronActions:
    def _seed(self, tmp_path):
        p = tmp_path / "jobs.json"
        from agentcore.scheduler import jobs as jobs_mod

        jobs, _ = jobs_mod.parse_jobs({"jobs": []})
        jobs_mod.save(jobs, p)
        return p

    def _seed_with_sample(self, tmp_path, *, enabled=True):
        p = self._seed(tmp_path)
        from agentcore.scheduler import jobs as jobs_mod

        parsed = jobs_mod.parse_jobs({"jobs": [json.loads(_JOB_JSON)]})[0]
        job = parsed[0]
        job.enabled = enabled
        jobs_mod.save([job], p)
        return p

    def test_add_two_phase_then_enable(self, tmp_path):
        p = self._seed(tmp_path)
        # 第一段：add 只进预览 + confirm token，**不落盘**（两段确认防手滑）
        reply = run_cron_action("add", _JOB_JSON, jobs_path=p)
        assert "确认落盘" in reply and "停用状态" in reply
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["jobs"] == [], "未 confirm 不得落盘"
        # 第二段：confirm 走 _apply_add → 停用状态入库
        from agentcore.scheduler import jobs as jobs_mod

        parsed = jobs_mod.parse_jobs({"jobs": [json.loads(_JOB_JSON)]})[0]
        job = parsed[0]
        ok, msg = _apply_add(job, jobs_path=p)
        assert ok is True, msg
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["jobs"][0]["enabled"] is False, "新任务必须先停用（试跑后再开）"
        run_cron_action("on", "sample", jobs_path=p)
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["jobs"][0]["enabled"] is True
        assert "已启用" in run_cron_action("on", "sample", jobs_path=p)

    def test_update_two_phase_modifies_existing(self, tmp_path):
        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed_with_sample(tmp_path, enabled=False)
        before = p.read_text(encoding="utf-8")
        reply = run_cron_action(
            "update",
            'sample {"message":"新内容","to":"group:1051425116"}',
            jobs_path=p,
            owner="2224513919",
        )
        assert "修改预览" in reply and "确认落盘" in reply
        assert p.read_text(encoding="utf-8") == before, "预览阶段不得落盘"
        token = reply.split("/cron confirm ")[1].strip()
        assert "已修改" in run_cron_action("confirm", token, jobs_path=p)

        jobs, _ = jobs_mod.load(p)
        assert len(jobs) == 1
        assert jobs[0].id == "sample"
        assert jobs[0].message == "新内容"
        assert jobs[0].to == "group:1051425116"

    def test_update_schedule_recomputes_next_run(self, tmp_path):
        import datetime as dt
        import time
        from zoneinfo import ZoneInfo

        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed_with_sample(tmp_path, enabled=True)
        reply = run_cron_action("update", 'sample {"cron":"30 10 * * *"}', jobs_path=p)
        token = reply.split("/cron confirm ")[1].strip()
        assert "已修改" in run_cron_action("confirm", token, jobs_path=p)

        jobs, _ = jobs_mod.load(p)
        assert jobs[0].cron == "30 10 * * *"
        state = jobs_mod._load_state(tmp_path / "state.json")
        next_ms = state["sample"]["nextRunAtMs"]
        assert next_ms > int(time.time() * 1000)
        fired = dt.datetime.fromtimestamp(next_ms / 1000, tz=ZoneInfo("Asia/Shanghai"))
        assert (fired.hour, fired.minute) == (10, 30)

    def test_update_enable_uses_activation_semantics(self, tmp_path):
        import time

        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed_with_sample(tmp_path, enabled=False)
        reply = run_cron_action("update", 'sample {"enabled":true}', jobs_path=p)
        token = reply.split("/cron confirm ")[1].strip()
        assert "已修改" in run_cron_action("confirm", token, jobs_path=p)

        jobs, _ = jobs_mod.load(p)
        assert jobs[0].enabled is True
        state = jobs_mod._load_state(tmp_path / "state.json")
        assert state["sample"]["nextRunAtMs"] > int(time.time() * 1000)

    def test_update_preview_conflict_is_rejected(self, tmp_path):
        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed_with_sample(tmp_path, enabled=False)
        reply = run_cron_action("update", 'sample {"message":"新内容"}', jobs_path=p)
        token = reply.split("/cron confirm ")[1].strip()
        jobs, _ = jobs_mod.load(p)
        jobs[0].name = "别人先改了"
        jobs_mod.save(jobs, p)

        out = run_cron_action("confirm", token, jobs_path=p)
        assert "预览后已被修改" in out
        jobs, _ = jobs_mod.load(p)
        assert jobs[0].message == "早安报告"

    def test_update_invalid_target_rejected_without_write(self, tmp_path):
        p = self._seed_with_sample(tmp_path, enabled=False)
        before = p.read_text(encoding="utf-8")
        reply = run_cron_action("update", 'sample {"to":"group:abc"}', jobs_path=p)
        assert "修改预览失败" in reply
        assert p.read_text(encoding="utf-8") == before

    def test_add_multi_targets_preview_and_confirm(self, tmp_path):
        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed(tmp_path)
        payload = json.loads(_JOB_JSON)
        payload["payload"].pop("to")
        payload["payload"]["targets"] = [
            "private:2224513919",
            "group:1051425116",
        ]
        reply = run_cron_action(
            "add", json.dumps(payload, ensure_ascii=False), jobs_path=p
        )
        assert "private:2224513919、group:1051425116" in reply
        token = reply.split("/cron confirm ")[1].strip()
        assert "已新增" in run_cron_action("confirm", token, jobs_path=p)
        jobs, _ = jobs_mod.load(p)
        assert jobs[0].targets == ["private:2224513919", "group:1051425116"]
        assert jobs[0].to == "private:2224513919"

    @pytest.mark.asyncio
    async def test_partial_job_manual_run_rejected(self, tmp_path):
        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed_with_sample(tmp_path)
        jobs_mod.update_state(
            "sample",
            status="partial",
            next_run_ms=jobs_mod._now_ms() + 60_000,
            last_run={
                "runId": "r1",
                "status": "partial",
                "targets": {
                    "group:123456789": {"status": "sent"},
                    "private:2224513919": {"status": "failed"},
                },
            },
            path=p,
        )
        reply = run_cron_action("run", "sample", jobs_path=p)
        assert "部分目标投递成功" in reply and "不能整轮重跑" in reply

    def test_enable_sets_future_next_run(self, tmp_path):
        """启用新任务不是试跑：sidecar 必须写成未来的下一次周期。"""
        import datetime as dt
        import time
        from zoneinfo import ZoneInfo

        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed_with_sample(tmp_path, enabled=False)
        reply = run_cron_action("on", "sample", jobs_path=p)
        assert "已启用" in reply

        jobs, _ = jobs_mod.load(p)
        assert jobs[0].enabled is True
        state = jobs_mod._load_state(tmp_path / "state.json")
        next_ms = state["sample"]["nextRunAtMs"]
        assert next_ms > int(time.time() * 1000)
        fired = dt.datetime.fromtimestamp(next_ms / 1000, tz=ZoneInfo("Asia/Shanghai"))
        assert (fired.hour, fired.minute) == (9, 0)

    def test_enable_sidecar_failure_keeps_disabled(self, tmp_path, monkeypatch):
        """下次时间写不进去时不能把 enabled 落成 true（fail-closed）。"""
        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed_with_sample(tmp_path, enabled=False)

        def _boom(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(jobs_mod, "set_next_run", _boom)
        reply = run_cron_action("on", "sample", jobs_path=p)
        assert "下次时间写入失败" in reply
        jobs, _ = jobs_mod.load(p)
        assert jobs[0].enabled is False

    def test_enable_expired_once_rejected(self, tmp_path):
        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed(tmp_path)
        raw = json.loads(_JOB_JSON)
        raw["enabled"] = False
        raw["deleteAfterRun"] = True
        raw["onceAtMs"] = 1
        job = jobs_mod.parse_jobs({"jobs": [raw]})[0][0]
        jobs_mod.save([job], p)

        reply = run_cron_action("on", "sample", jobs_path=p)
        assert "已过期" in reply
        jobs, _ = jobs_mod.load(p)
        assert jobs[0].enabled is False

    def test_del(self, tmp_path):
        p = self._seed_with_sample(tmp_path)
        reply = run_cron_action("del", "sample", jobs_path=p)
        assert "已删除" in reply
        assert (
            run_cron_action("del", "sample", jobs_path=p)
            == "没有 id 为 sample 的任务。"
        )

    def test_off(self, tmp_path):
        p = self._seed_with_sample(tmp_path, enabled=True)
        assert "已停用" in run_cron_action("off", "sample", jobs_path=p)

    def test_apply_add_rejects_duplicate(self, tmp_path):
        p = self._seed(tmp_path)
        from agentcore.scheduler import jobs as jobs_mod

        parsed = jobs_mod.parse_jobs({"jobs": [json.loads(_JOB_JSON)]})[0]
        job = parsed[0]
        ok, msg = _apply_add(job, jobs_path=p)
        assert ok is True, msg
        ok2, msg2 = _apply_add(job, jobs_path=p)
        assert ok2 is False and "id 已存在" in msg2

    def test_apply_add_dict_trusted_string_fails_closed(self, tmp_path):
        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed(tmp_path)
        raw = json.loads(_JOB_JSON)
        raw["id"] = "dirty-trusted"
        job = jobs_mod.parse_jobs({"jobs": [raw]})[0][0]
        payload = vars(job)
        payload["trusted"] = "false"
        ok, msg = _apply_add(payload, jobs_path=p)
        assert ok, msg
        loaded, _ = jobs_mod.load(p)
        assert next(j for j in loaded if j.id == "dirty-trusted").trusted is False

    def test_add_bad_json_message(self, tmp_path):
        self._seed(tmp_path)
        reply = run_cron_action("add", "{不是json", jobs_path=tmp_path / "jobs.json")
        assert "解析失败" in reply

    def test_add_records_owner_and_trusted(self, tmp_path):
        """AC-cron-superuser-only / AC-cron-trusted:add 把操作者写进 owner
        （trusted 轮次的权限身份来源）、trusted 声明透传落盘，预览带放权提示；
        审计 by 记真实 QQ。"""
        from agentcore.diagnostics import recent

        p = self._seed(tmp_path)
        payload = json.loads(_JOB_JSON)
        payload["trusted"] = True
        reply = run_cron_action(
            "add",
            json.dumps(payload, ensure_ascii=False),
            jobs_path=p,
            owner="2224513919",
        )
        assert "trusted" in reply, "预览必须明示放权"
        token = reply.split("/cron confirm ")[1].strip()
        assert "已新增" in run_cron_action("confirm", token, jobs_path=p)

        data = json.loads(p.read_text(encoding="utf-8"))
        job = data["jobs"][0]
        assert job["owner"] == "2224513919"
        assert job["trusted"] is True

        adds = [
            e
            for e in recent()
            if e.get("kind") == "cron_updated"
            and e.get("by") == "2224513919"
            and e.get("action") == "add"
        ]
        assert adds, "审计 by 应记操作者"

    def test_add_without_owner_still_lands_untrusted(self, tmp_path):
        """owner 缺省（理论路径）也应落盘，trusted 照 payload；agent_turn 侧
        对 trusted 但无 owner 的 job fail-closed（见 test_scheduler_jobs）。"""
        p = self._seed(tmp_path)
        payload = json.loads(_JOB_JSON)
        payload["trusted"] = True
        reply = run_cron_action(
            "add", json.dumps(payload, ensure_ascii=False), jobs_path=p
        )
        token = reply.split("/cron confirm ")[1].strip()
        assert "已新增" in run_cron_action("confirm", token, jobs_path=p)
        job = json.loads(p.read_text(encoding="utf-8"))["jobs"][0]
        assert "owner" not in job and job["trusted"] is True

    def test_parse_rejects_non_numeric_owner(self, tmp_path):
        from agentcore.scheduler import jobs as jobs_mod

        raw = json.loads(_JOB_JSON)
        raw["owner"] = "cron:fake"
        jobs, errors = jobs_mod.parse_jobs({"jobs": [raw]})
        assert jobs == [] and errors and "owner" in errors[0]


class TestOpenclawImport:
    def _make_openclaw(self, root, *, soul=True, jobs=True, memory=True):
        root.mkdir(parents=True, exist_ok=True)
        if soul:
            (root / "SOUL.md").write_text(
                "name: soul_persona\n你是一个从 OpenClaw 迁来的助手。\n",
                encoding="utf-8",
            )
        if jobs:
            (root / "cron").mkdir(exist_ok=True)
            (root / "cron" / "jobs.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "jobs": [
                            {
                                "id": "oc-job",
                                "name": "OpenClaw 任务",
                                "enabled": False,
                                "schedule": {"kind": "cron", "expr": "0 12 * * *"},
                                "payload": {
                                    "kind": "agent_turn",
                                    "message": "午报",
                                    "channel": "onebot",
                                    "to": "group:123456789",
                                },
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        if memory:
            (root / "memory").mkdir(exist_ok=True)
            (root / "memory" / "2026.md").write_text("记忆内容", encoding="utf-8")

    def test_import_soul_and_cron(self, tmp_path):
        oc = tmp_path / "openclaw"
        self._make_openclaw(oc)
        cron_jobs = tmp_path / "jobs.json"
        from agentcore.scheduler import jobs as jobs_mod

        jobs_mod.save([], cron_jobs)
        report = import_openclaw(
            str(oc), persona_manager=_StubPM(tmp_path / "personas"), jobs_path=cron_jobs
        )
        assert "SOUL.md → soul_persona" in report
        assert "导入 1 条" in report
        # 人格落到了 data/personas 风格的目录（stub 的 tmp_path/personas）
        assert (tmp_path / "personas" / "soul_persona.md").exists()
        # cron 合并成功且为纯配置
        data = json.loads(cron_jobs.read_text(encoding="utf-8"))
        assert data["jobs"][0]["id"] == "oc-job"
        assert "state" not in data["jobs"][0]
        assert "memory" in report  # 明确提示不支持，不静默吞

    def test_import_never_overwrites_existing(self, tmp_path):
        oc = tmp_path / "openclaw"
        self._make_openclaw(oc)
        # 现网已有同名人格与同 id 任务
        pm = _StubPM(tmp_path / "personas")
        pm.save("soul_persona", body="现网现有人格，不能被覆盖", default=False)
        cron_jobs = tmp_path / "jobs.json"
        from agentcore.scheduler import jobs as jobs_mod

        jobs, _ = jobs_mod.parse_jobs(
            {
                "jobs": [
                    {
                        "id": "oc-job",
                        "name": "现网任务",
                        "enabled": True,
                        "schedule": {"kind": "cron", "expr": "0 8 * * *"},
                        "payload": {
                            "kind": "agent_turn",
                            "message": "现网",
                            "channel": "onebot",
                            "to": "group:123456789",
                        },
                    }
                ]
            }
        )
        jobs_mod.save(jobs, cron_jobs)
        before = (tmp_path / "personas" / "soul_persona.md").read_text(encoding="utf-8")
        report = import_openclaw(str(oc), persona_manager=pm, jobs_path=cron_jobs)
        assert "已存在，跳过" in report
        after = (tmp_path / "personas" / "soul_persona.md").read_text(encoding="utf-8")
        assert before == after, "已存在的人格不得被覆盖"
        data = json.loads(cron_jobs.read_text(encoding="utf-8"))
        assert data["jobs"][0]["name"] == "现网任务", "同 id 任务不得被覆盖"

    def test_import_missing_dir(self, tmp_path):
        report = import_openclaw(
            str(tmp_path / "nope"),
            persona_manager=None,
            jobs_path=tmp_path / "jobs.json",
        )
        assert "目录不存在" in report

    def test_import_chinese_persona_name_is_folded_not_crash(self, tmp_path):
        """M4（REVIEW-63f9444..858afcc）：中文人格名不再让导入崩溃。

        旧实现把 frontmatter 原名直接交给 pm.save——PersonaManager 的
        ^[A-Za-z0-9_-]+$ 校验抛 ValueError 且无人捕获：命令崩溃、无回复、
        无审计（已复现 ValueError: invalid persona name: '夏祭的助手'）。
        """
        oc = tmp_path / "openclaw"
        oc.mkdir()
        (oc / "SOUL.md").write_text(
            "name: 夏祭的助手\n你是一个从 OpenClaw 迁来的助手。\n", encoding="utf-8"
        )
        report = import_openclaw(
            str(oc), persona_manager=_StubPM(tmp_path / "personas")
        )
        assert "已折叠" in report
        assert (tmp_path / "personas" / "soul.md").exists(), (
            "纯非法人格名折叠后回落 soul"
        )

    def test_imported_jobs_are_disabled(self, tmp_path):
        """M8（REVIEW-63f9444..858afcc）：导入条目一律先停用。

        旧实现原样保留 enabled=true：无 state 即 next=0，下个 tick（≤60s）
        立即向目标投递 LLM 产物，无人审核——与 _apply_add「先停用试跑再
        启用」的姿态不一致。
        """
        oc = tmp_path / "openclaw"
        self._make_openclaw(oc)
        src = oc / "cron" / "jobs.json"
        payload = json.loads(src.read_text(encoding="utf-8"))
        payload["jobs"][0]["enabled"] = True
        src.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        cron_jobs = tmp_path / "jobs.json"
        from agentcore.scheduler import jobs as jobs_mod

        jobs_mod.save([], cron_jobs)
        report = import_openclaw(str(oc), jobs_path=cron_jobs)
        assert "均已停用" in report
        data = json.loads(cron_jobs.read_text(encoding="utf-8"))
        assert data["jobs"][0]["enabled"] is False, "导入条目必须先停用"


class _StubPM:
    """PersonaManager 的最小替身：get/save 落 tmp 目录（导入测试不依赖包内模板）。"""

    def __init__(self, dir_path):
        self.dir_path = dir_path
        self.dir = dir_path
        self.dir.mkdir(parents=True, exist_ok=True)

    def get(self, name):
        f = self.dir_path / f"{name}.md"
        return None if not f.exists() else {"name": name}

    def save(self, name, description="", body="", default=False):
        (self.dir_path / f"{name}.md").write_text(
            f"---\nname: {name}\n---\n{body}", encoding="utf-8"
        )


class TestPendingBounds:
    """REVIEW-full-4aa677a M29：预览暂存必须有 TTL 与容量上限。"""

    @pytest.fixture(autouse=True)
    def _clear_pending(self):
        from agentcore.scheduler import cron_admin

        cron_admin._pending.clear()
        yield
        cron_admin._pending.clear()

    @staticmethod
    def _add(tmp_path, n):
        import re

        payload = json.loads(_JOB_JSON)
        payload["id"] = f"job-{n}"
        payload["name"] = f"任务{n}"
        reply = run_cron_action(
            "add",
            json.dumps(payload, ensure_ascii=False),
            jobs_path=tmp_path / "jobs.json",
        )
        return re.search(r"/cron confirm ([0-9a-f]+)", reply).group(1)

    def test_capacity_evicts_oldest(self, tmp_path):
        from agentcore.scheduler import cron_admin

        first = self._add(tmp_path, 0)
        for n in range(1, 40):
            self._add(tmp_path, n)
        assert len(cron_admin._pending) == cron_admin._PENDING_MAX
        assert first not in cron_admin._pending

    def test_expired_entries_pruned_on_insert(self, tmp_path):
        from agentcore.scheduler import cron_admin

        old = self._add(tmp_path, 0)
        token, (at, payload) = next(iter(cron_admin._pending.items()))
        cron_admin._pending[token] = (at - cron_admin._PENDING_TTL - 1, payload)
        self._add(tmp_path, 1)
        assert old not in cron_admin._pending


class TestCronJobsWiring:
    """`_build_cron_jobs` 装配接线冒烟（2026-11-02 启动事故回归）。

    事故链：`__init__._build_cron_jobs` 函数体内 `from .cron_cmd import
    set_runner_ref`（符号实际在 cron_admin，ImportError）叠加
    `_RUNNER_REF: list = []` 配 `[0] =` 赋值（IndexError）——两条都炸在
    **on_startup 钩子**里，而单测（只测 cron_admin 纯函数）、pyright
    （只查 agentcore）、`import bot` 冒烟（不执行 startup 钩子）三道门禁
    全部放过，服务直到真实重启才暴露。

    这里**直接调用装配函数**（不 import 符号本身）：两条断裂都必须在此红。
    """

    @pytest.fixture(autouse=True)
    def _isolate(self, tmp_path, monkeypatch):
        # jobs.json 隔离到空目录（_cron_jobs_snapshot 走 jobs_mod.load 默认
        # 路径，由 AGENT_CRON_DIR 决定；不隔离会读到真实 data/cron/jobs.json）
        monkeypatch.setenv("AGENT_CRON_DIR", str(tmp_path))
        # _RUNNER_REF 是进程级全局：只做 teardown 还原（防污染后续用例），
        # **setup 不预设内容**——装配函数看到的必须是模块真实初值，否则
        # 「空 list 下标赋值」这类断裂会被夹具藏掉（变异复核实测）。
        from agentcore.scheduler import cron_admin

        yield
        cron_admin._RUNNER_REF[:] = [None]

    def test_build_cron_jobs_wires_runner(self):
        from agentcore.scheduler import cron_admin
        from plugins.qq_agent_adapter import _build_cron_jobs

        class _Scheduler:
            def __init__(self):
                self.intervals: list[tuple] = []

            def add_interval(self, job_id, seconds, func, *, name=""):
                self.intervals.append((job_id, seconds, func))
                return True

        scheduler = _Scheduler()
        runner = _build_cron_jobs(None, None, scheduler)

        assert runner is not None, "register 失败会返回 None，装配必须成功"
        assert [n for n, _, _ in scheduler.intervals] == ["cron_jobs"], (
            "runner.register() 必须挂上 60s tick"
        )
        assert cron_admin._RUNNER_REF[0] is runner, (
            "set_runner_ref 必须把试跑器挂进全局（曾经的 IndexError 现场）"
        )


class TestCmdFixes:
    def _seed(self, tmp_path):
        p = tmp_path / "jobs.json"
        from agentcore.scheduler import jobs as jobs_mod

        jobs_mod.save([], p)
        return p

    def test_add_preserves_delete_after_run_and_once_at_ms(self, tmp_path):
        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed(tmp_path)
        raw = json.loads(_JOB_JSON)
        raw["deleteAfterRun"] = True
        # 取整分钟，避免 onceAtMs 的秒位与 5 段 cron 表达式不一致
        import datetime as dt
        from zoneinfo import ZoneInfo

        zone = ZoneInfo("Asia/Shanghai")
        moment = dt.datetime.fromtimestamp(1_999_999_980, zone).replace(
            second=0, microsecond=0
        )
        once_ms = int(moment.timestamp() * 1000)
        raw["onceAtMs"] = once_ms
        raw["schedule"]["expr"] = (
            f"{moment.minute} {moment.hour} {moment.day} {moment.month} *"
        )
        reply = run_cron_action("add", json.dumps(raw, ensure_ascii=False), jobs_path=p)
        token = reply.split("/cron confirm ")[1].strip()
        assert "已新增" in run_cron_action("confirm", token, jobs_path=p)
        saved = json.loads(p.read_text(encoding="utf-8"))["jobs"][0]
        assert saved["deleteAfterRun"] is True
        assert saved["onceAtMs"] == once_ms
        jobs, errors = jobs_mod.load(p)
        assert not errors and jobs[0].delete_after_run is True
        assert jobs[0].once_at_ms == once_ms

    def test_add_rejects_unsafe_delete_after_run_fields(self, tmp_path):
        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed(tmp_path)

        def parsed(**over):
            raw = json.loads(_JOB_JSON)
            raw.update(over)
            jobs, errors = jobs_mod.parse_jobs({"jobs": [raw]})
            assert not errors, errors
            return jobs[0]

        ok, msg = _apply_add(parsed(deleteAfterRun=True), jobs_path=p)
        assert ok is False and "onceAtMs" in msg
        ok, msg = _apply_add(
            parsed(
                deleteAfterRun=True,
                onceAtMs=2_000_000_000_000,
                schedule={"kind": "cron", "expr": "0 9 * * *", "tz": "Asia/Shanghai"},
            ),
            jobs_path=p,
        )
        assert ok is False and "不一致" in msg

    @pytest.mark.asyncio
    async def test_uncertain_job_manual_run_rejected(self, tmp_path):
        from agentcore.scheduler import jobs as jobs_mod

        p = tmp_path / "jobs.json"
        jobs, _ = jobs_mod.parse_jobs({"jobs": [json.loads(_JOB_JSON)]})
        jobs_mod.save(jobs, p)
        jobs_mod.update_state(
            "sample",
            status="uncertain",
            next_run_ms=jobs_mod._now_ms() + 60_000,
            path=p,
        )
        reply = run_cron_action("run", "sample", jobs_path=p)
        assert "结果不确定" in reply and "不能整轮重跑" in reply

    def test_write_oserror_is_reported_as_jobs_error(self, tmp_path, monkeypatch):
        from agentcore.scheduler import jobs as jobs_mod

        p = self._seed(tmp_path)

        def boom(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(jobs_mod, "_atomic_write", boom)
        with pytest.raises(jobs_mod.JobsError):
            jobs_mod.save([], p)

    def test_del_write_failure_returns_readable_error(self, tmp_path, monkeypatch):
        p = tmp_path / "jobs.json"
        from agentcore.scheduler import jobs as jobs_mod

        jobs, _ = jobs_mod.parse_jobs({"jobs": [json.loads(_JOB_JSON)]})
        jobs_mod.save(jobs, p)
        monkeypatch.setattr(
            jobs_mod,
            "_atomic_write",
            lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")),
        )
        reply = run_cron_action("del", "sample", jobs_path=p)
        assert "任务配置读写失败" in reply


def test_del_failure_records_audit_event(tmp_path, monkeypatch):
    from agentcore.diagnostics import clear as diag_clear
    from agentcore.diagnostics import recent
    from agentcore.scheduler import jobs as jobs_mod

    p = tmp_path / "jobs.json"
    jobs, _ = jobs_mod.parse_jobs({"jobs": [json.loads(_JOB_JSON)]})
    jobs_mod.save(jobs, p)
    monkeypatch.setattr(
        jobs_mod,
        "_atomic_write",
        lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")),
    )
    diag_clear()
    try:
        reply = run_cron_action("del", "sample", jobs_path=p, owner="10000")
    finally:
        events = recent()
    assert "任务配置读写失败" in reply
    failed = [e for e in events if e.get("kind") == "cron_failed"]
    assert failed and failed[-1].get("action") == "del"
    assert failed[-1].get("job_id") == "sample"
