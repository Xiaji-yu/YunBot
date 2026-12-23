"""scripts/self_update.py 的单测：前置检查、健康判定、状态落盘、拒绝路径。

真实的 SIGTERM→systemd 重启不在单测里跑（会动服务）；这里锁的是「要不要重启 /
要不要回滚」的决策面——它错了，线上就是一次没人发现的失败更新。
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location(
        "self_update_script", ROOT / "scripts" / "self_update.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


update = _load()


def _proc(returncode: int = 0, stdout: str = "", stderr: str = ""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


class TestPreflight:
    def test_requires_update_ok(self):
        ok, reason = update.preflight({})
        assert ok is False
        assert "AGENT_UPDATE_OK" in reason, "dev/手工启动的实例必须被挡住"

    def test_rejects_wrong_branch(self, monkeypatch):
        monkeypatch.setattr(update, "main_pid", lambda: 4242)
        monkeypatch.setattr(update, "git", lambda *a, **k: _proc(stdout="feat/x\n"))
        ok, reason = update.preflight({"AGENT_UPDATE_OK": "1"})
        assert ok is False
        assert "main" in reason

    def test_rejects_dirty_tree(self, monkeypatch):
        monkeypatch.setattr(update, "main_pid", lambda: 4242)

        def fake_git(*args, **kwargs):
            if args[:2] == ("rev-parse", "--abbrev-ref"):
                return _proc(stdout="main\n")
            return _proc(stdout=" M agentcore/x.py\n")

        monkeypatch.setattr(update, "git", fake_git)
        ok, reason = update.preflight({"AGENT_UPDATE_OK": "1"})
        assert ok is False
        assert "工作树" in reason

    def test_runtime_paths_are_not_blocking(self):
        """data/ 与人格目录是运行时可写的：装个技能不该把更新永久挡住。"""
        assert update.blocking_dirty(["data/skills/new.yaml", "data/fonts/x.ttf"]) == []
        assert update.blocking_dirty(
            ["agentcore/personas/yun.md", "agentcore/x.py"]
        ) == ["agentcore/x.py"]

    def test_porcelain_parsing_handles_rename(self):
        text = " M agentcore/x.py\n?? data/skills/new.yaml\nR  old.py -> new.py\n"
        assert update.porcelain_paths(text) == [
            "agentcore/x.py",
            "data/skills/new.yaml",
            "new.py",
        ]

    def test_incoming_overlap_is_the_real_gate(self):
        """运行态改动允许，但上游这次改了同名文件就必须停——merge 会覆盖它。"""
        assert update.conflicts_with_incoming(
            ["data/skills/a.yaml"], ["data/skills/a.yaml", "agentcore/x.py"]
        ) == ["data/skills/a.yaml"]
        assert (
            update.conflicts_with_incoming(["data/skills/a.yaml"], ["agentcore/x.py"])
            == []
        )

    def test_requires_restart_target_before_touching_code(self, monkeypatch):
        """M1：重启目标必须在 fetch 之前就位，否则 user_mode 下白拉代码再回滚。"""
        monkeypatch.setattr(update, "main_pid", lambda: None)
        ok, reason = update.preflight({"AGENT_UPDATE_OK": "1"})
        assert ok is False
        assert "主进程号" in reason
        assert "拒绝在改代码之后才发现无法重启" in reason

    def test_main_pid_verifies_cmdline_ownership(self, monkeypatch, tmp_path):
        """M1：同名残留 unit 的 PID 不得采信——按 cmdline 校验归属。"""
        seen = []

        def fake_run(argv, **kwargs):
            seen.append(argv)
            # system 总线返回一个不属于本 checkout 的 PID（残留 unit）
            return _proc(stdout="999999\n")

        monkeypatch.setattr(update, "_run", fake_run)
        monkeypatch.setattr(update, "_pid_runs_this_checkout", lambda pid: False)
        assert update.UNIT_CANDIDATES == ("yunbot", "agent-demo")
        assert update.main_pid() is None
        assert seen == [
            ["systemctl", "show", "-p", "MainPID", "--value", unit]
            for unit in ("yunbot", "agent-demo")
        ] + [
            ["systemctl", "--user", "show", "-p", "MainPID", "--value", unit]
            for unit in ("yunbot", "agent-demo")
        ], "system 总线的 PID 归属不对时还要试 user 总线与旧 unit（升级兼容）"

        monkeypatch.setattr(update, "_pid_runs_this_checkout", lambda pid: True)
        assert update.main_pid() == 999999

    def test_main_pid_falls_back_to_legacy_unit(self, monkeypatch):
        seen = []

        def fake_run(argv, **kwargs):
            seen.append(argv)
            if argv[-1] == "yunbot":
                return _proc(stdout="0\n")
            return _proc(stdout="4242\n")

        monkeypatch.setattr(update, "_run", fake_run)
        monkeypatch.setattr(update, "_pid_runs_this_checkout", lambda pid: pid == 4242)
        assert update.main_pid() == 4242
        assert seen[-1][-1] == "agent-demo"

    def test_pid_ownership_check_reads_proc(self, monkeypatch):
        """_pid_runs_this_checkout：cmdline 含 bot.py 且路径属于本 checkout。"""
        monkeypatch.setattr(
            update.Path, "read_bytes", lambda self: b"/usr/bin/python\0bot.py\0"
        )
        monkeypatch.setattr(update, "ROOT", Path("/opt/agent"))
        assert update._pid_runs_this_checkout(1) is False  # 路径不是本 checkout
        monkeypatch.setattr(
            update.Path,
            "read_bytes",
            lambda self: b"/opt/agent/.venv/bin/python\0/opt/agent/bot.py\0",
        )
        assert update._pid_runs_this_checkout(1) is True

        # 读不到 /proc（非 Linux / 进程已退）：验不了归属就不采信
        def _boom(self):
            raise OSError("no proc")

        monkeypatch.setattr(update.Path, "read_bytes", _boom)
        assert update._pid_runs_this_checkout(1) is False

    def test_pid_ownership_rejects_prefix_overlap(self, monkeypatch):
        """M3（REVIEW-6867995..e079b8d）：路径前缀重叠的残留 checkout 不得采信。

        ``yunbot.bak`` / ``yunbot2`` 的 cmdline 同样含 ``bot.py`` 与 ROOT
        子串——裸子串匹配会误采信并 SIGTERM 旧部署的进程；按 argv 解出脚本
        路径、realpath 后必须逐段等于本 checkout 的 bot.py。
        """
        monkeypatch.setattr(update, "ROOT", Path("/srv/yunbot"))
        for intruder in ("/srv/yunbot.bak", "/srv/yunbot2"):
            payload = f"{intruder}/.venv/bin/python\0{intruder}/bot.py\0".encode()
            monkeypatch.setattr(update.Path, "read_bytes", lambda self, _p=payload: _p)
            assert update._pid_runs_this_checkout(1) is False, (
                f"{intruder} 是别的 checkout，归属校验必须拒绝"
            )
        monkeypatch.setattr(
            update.Path,
            "read_bytes",
            lambda self: b"/srv/yunbot/.venv/bin/python\0/srv/yunbot/bot.py\0",
        )
        assert update._pid_runs_this_checkout(1) is True

    def test_pid_ownership_resolves_relative_script_via_proc_cwd(self, monkeypatch):
        """deploy.py 的 ExecStart 形态是相对路径 ``bot.py``——按 /proc/<pid>/cwd 解析。

        cwd 读不到（权限 / 已退出）就验不了归属，fail-closed 不采信。
        """
        monkeypatch.setattr(update, "ROOT", Path("/srv/yunbot"))
        monkeypatch.setattr(
            update.Path,
            "read_bytes",
            lambda self: b"/srv/yunbot/.venv/bin/python\0bot.py\0",
        )
        monkeypatch.setattr(update.os, "readlink", lambda _p: "/srv/yunbot")
        assert update._pid_runs_this_checkout(7) is True

        def _boom(_p):
            raise OSError("permission")

        monkeypatch.setattr(update.os, "readlink", _boom)
        assert update._pid_runs_this_checkout(7) is False


class TestChecksGate:
    @staticmethod
    def _checks(runs):
        return json.dumps({"check_runs": runs})

    def test_all_checks_must_complete_successfully(self, monkeypatch):
        monkeypatch.setattr(
            update,
            "_run",
            lambda *_a, **_k: _proc(
                stdout=self._checks(
                    [
                        {"name": "CI", "status": "completed", "conclusion": "success"},
                        {
                            "name": "lint",
                            "status": "completed",
                            "conclusion": "skipped",
                        },
                    ]
                )
            ),
        )
        assert update.ci_checks_passed("a" * 40, "owner/repo")[0] is True

        monkeypatch.setattr(
            update,
            "_run",
            lambda *_a, **_k: _proc(
                stdout=self._checks(
                    [{"name": "CI", "status": "completed", "conclusion": "failure"}]
                )
            ),
        )
        ok, reason = update.ci_checks_passed("a" * 40, "owner/repo")
        assert ok is False and "failure" in reason

    def test_pending_or_missing_checks_fail_closed(self, monkeypatch):
        monkeypatch.setattr(
            update,
            "_run",
            lambda *_a, **_k: _proc(
                stdout=self._checks(
                    [{"name": "CI", "status": "in_progress", "conclusion": None}]
                )
            ),
        )
        assert update.ci_checks_passed("a" * 40, "owner/repo")[0] is False
        monkeypatch.setattr(
            update, "_run", lambda *_a, **_k: _proc(stdout=self._checks([]))
        )
        ok, reason = update.ci_checks_passed("a" * 40, "owner/repo")
        assert ok is False and "没有任何" in reason
        monkeypatch.setattr(
            update,
            "_run",
            lambda *_a, **_k: _proc(
                stdout=self._checks(
                    [{"name": "CI", "status": "completed", "conclusion": "skipped"}]
                )
            ),
        )
        assert update.ci_checks_passed("a" * 40, "owner/repo")[0] is False

    def test_paginates_until_last_page(self, monkeypatch):
        """L（线5）：check-runs 默认只回 30 条，不翻页会让第 2 页的 failure 漏检。"""
        page1 = [
            {"name": f"job{i}", "status": "completed", "conclusion": "success"}
            for i in range(update._CHECKS_PER_PAGE)
        ]
        page2 = [{"name": "late", "status": "completed", "conclusion": "failure"}]
        calls = []

        def fake_run(argv, **_k):
            calls.append(argv)
            return _proc(stdout=self._checks(page1 if len(calls) == 1 else page2))

        monkeypatch.setattr(update, "_run", fake_run)
        ok, reason = update.ci_checks_passed("a" * 40, "owner/repo")
        assert ok is False and "failure" in reason
        assert len(calls) == 2
        assert f"per_page={update._CHECKS_PER_PAGE}" in calls[0][-1]
        assert "page=1" in calls[0][-1] and "page=2" in calls[1][-1]

    def test_page_cap_fails_closed(self, monkeypatch):
        """每页都满 = 无法确认是否还有失败项，按上限 fail-closed（且不能死循环）。"""
        full = [
            {"name": "CI", "status": "completed", "conclusion": "success"}
        ] * update._CHECKS_PER_PAGE
        calls = []

        def fake_run(argv, **_k):
            calls.append(argv)
            return _proc(stdout=self._checks(full))

        monkeypatch.setattr(update, "_run", fake_run)
        ok, reason = update.ci_checks_passed("a" * 40, "owner/repo")
        assert ok is False and "分页超过" in reason
        assert len(calls) == update._CHECKS_MAX_PAGES

    def test_gh_or_api_failure_fails_closed(self, monkeypatch):
        monkeypatch.setattr(
            update, "_run", lambda *_a, **_k: _proc(127, stderr="gh not found")
        )
        ok, reason = update.ci_checks_passed("a" * 40, "owner/repo")
        assert ok is False and "--skip-ci-check" in reason

    def test_gh_missing_names_cause_and_both_escape_hatches(self, monkeypatch):
        """M6：gh 缺失时不能只丢一句被截断的报错。

        存量 systemd 部署升级到 1.2.0 后 `/update` 才开始要求 gh——国内服务器
        api.github.com 常不可达，首次遇到只看到一行 gh 报错无从下手。文案必须
        点明原因与两条处置（CLI flag / unit Environment=）。
        """
        monkeypatch.setattr(
            update,
            "_run",
            lambda *_a, **_k: _proc(127, stderr="FileNotFoundError: gh"),
        )
        ok, reason = update.ci_checks_passed("a" * 40, "owner/repo")
        assert ok is False
        assert "找不到 gh" in reason
        assert "--skip-ci-check" in reason
        assert "AGENT_UPDATE_SKIP_CI_CHECK" in reason

    def test_unauthenticated_or_unreachable_names_cause(self, monkeypatch):
        monkeypatch.setattr(
            update, "_run", lambda *_a, **_k: _proc(1, stderr="gh: not logged in")
        )
        ok, reason = update.ci_checks_passed("a" * 40, "owner/repo")
        assert ok is False
        assert "未登录" in reason
        assert "AGENT_UPDATE_SKIP_CI_CHECK" in reason

    @staticmethod
    def _patch_main(monkeypatch, tmp_path, *, ci_ok):
        monkeypatch.setattr(update, "STATE_DIR", tmp_path)
        monkeypatch.setattr(update, "LOCK_FILE", tmp_path / "update.lock")
        monkeypatch.setattr(update, "UPDATE_STATE", tmp_path / "update.json")
        monkeypatch.setattr(update, "LOG_FILE", tmp_path / "update.log")
        monkeypatch.setattr(update, "acquire_lock", lambda: object())
        monkeypatch.setattr(update, "preflight", lambda: (True, "ok"))
        monkeypatch.setattr(update, "dirty_paths", lambda: [])
        monkeypatch.setattr(update, "_schema_versions", lambda: ("0001",))
        prev, target = "1" * 40, "2" * 40
        calls = []

        def fake_git(*args, **_kwargs):
            calls.append(args)
            if args[:2] == ("rev-parse", "HEAD"):
                return _proc(stdout=prev + "\n")
            if args[:2] == ("rev-parse", "origin/main"):
                return _proc(stdout=target + "\n")
            if args[:2] == ("merge", "--ff-only"):
                return _proc(1, stderr="merge stopped")
            return _proc()

        monkeypatch.setattr(update, "git", fake_git)
        monkeypatch.setattr(
            update,
            "ci_checks_passed",
            lambda *_a, **_k: (ci_ok, "CI red" if not ci_ok else ""),
        )
        return calls

    def test_main_refuses_before_merge_when_ci_not_green(self, monkeypatch, tmp_path):
        calls = self._patch_main(monkeypatch, tmp_path, ci_ok=False)
        assert update.main([]) == 2
        assert not any(args[:2] == ("merge", "--ff-only") for args in calls)
        state = json.loads((tmp_path / "update.json").read_text(encoding="utf-8"))
        assert state["status"] == "refused" and "CI red" in state["reason"]

    def test_skip_flag_is_explicit_and_bypasses_gate(self, monkeypatch, tmp_path):
        calls = self._patch_main(monkeypatch, tmp_path, ci_ok=False)

        def forbidden(*_a, **_k):
            raise AssertionError("--skip-ci-check 不应查询 CI")

        monkeypatch.setattr(update, "ci_checks_passed", forbidden)
        assert update.main(["--skip-ci-check"]) == 1  # 后续 fake merge 按预期失败
        assert any(args[:2] == ("merge", "--ff-only") for args in calls)

    def test_skip_flag_leaves_audit_trail(self, monkeypatch, tmp_path):
        """跳过 CI 门禁必须留痕：否则「更新了没跑过 CI 的提交」与正常更新无从区分。"""
        self._patch_main(monkeypatch, tmp_path, ci_ok=False)
        assert update.main(["--skip-ci-check"]) == 1
        text = (tmp_path / "update.log").read_text(encoding="utf-8")
        assert "跳过 GitHub CI/Checks 门禁" in text

    def test_success_state_records_target_version(self, monkeypatch, tmp_path):
        """成功回执要显示目标版本，不能在重启后从旧 pyproject 或运行包猜。"""
        self._patch_main(monkeypatch, tmp_path, ci_ok=True)
        monkeypatch.setattr(update, "_sync_and_smoke", lambda: (True, ""))
        monkeypatch.setattr(update, "_restart_and_wait", lambda _sha: (True, ""))
        monkeypatch.setattr(update, "project_version", lambda: "2.0.0")

        def fake_git(*args, **_kwargs):
            if args[:2] == ("rev-parse", "HEAD"):
                return _proc(stdout="1" * 40 + "\n")
            if args[:2] == ("rev-parse", "origin/main"):
                return _proc(stdout="2" * 40 + "\n")
            return _proc()

        monkeypatch.setattr(update, "git", fake_git)
        assert update.main([]) == 0
        state = json.loads((tmp_path / "update.json").read_text(encoding="utf-8"))
        assert state["status"] == "ok"
        assert state["version"] == "2.0.0"

    def test_project_version_reads_pyproject(self, tmp_path, monkeypatch):
        (tmp_path / "pyproject.toml").write_text(
            '[project]\nname = "yunbot"\nversion = "2.0.0"\n', encoding="utf-8"
        )
        monkeypatch.setattr(update, "ROOT", tmp_path)
        assert update.project_version() == "2.0.0"

    def test_project_version_missing_is_nonfatal(self, tmp_path, monkeypatch):
        monkeypatch.setattr(update, "ROOT", tmp_path)
        assert update.project_version() == ""


class TestSchemaRollbackGuard:
    """M14：迁移前进后不得自动回滚代码，避免旧代码撞 SchemaTooNew。"""

    def test_refuses_rollback_when_schema_changed(self, monkeypatch, tmp_path):
        monkeypatch.setattr(update, "ROOT", tmp_path)
        monkeypatch.setattr(update, "LOG_FILE", tmp_path / "update.log")
        monkeypatch.setattr(update, "_schema_versions", lambda: ("0001", "0002"))
        reset = []
        monkeypatch.setattr(
            update, "git", lambda *a, **k: (reset.append(a), _proc())[1]
        )
        ok, reason = update._rollback(
            "a" * 40, schema_before=("0001",), verify_schema=True
        )
        assert ok is False
        assert "迁移账本已变化" in reason
        assert not reset, "schema 前进时绝不能 reset 旧代码"

    def test_refuses_rollback_when_schema_became_empty(self, monkeypatch, tmp_path):
        """账本从有值变为 ()（表丢失/清空）不是“未配置数据库”。"""
        monkeypatch.setattr(update, "ROOT", tmp_path)
        monkeypatch.setattr(update, "LOG_FILE", tmp_path / "update.log")
        monkeypatch.setattr(update, "_schema_versions", lambda: ())
        reset = []
        monkeypatch.setattr(
            update, "git", lambda *a, **k: (reset.append(a), _proc())[1]
        )
        ok, reason = update._rollback(
            "a" * 40, schema_before=("0001", "0002"), verify_schema=True
        )
        assert ok is False
        assert "迁移账本已变化" in reason
        assert not reset, "账本丢失时绝不能 reset 旧代码"

    def test_refuses_rollback_when_schema_before_was_unknown(
        self, monkeypatch, tmp_path
    ):
        """提前读取失败不能在后来的空结果面前被当作确定的无库部署。"""
        monkeypatch.setattr(update, "ROOT", tmp_path)
        monkeypatch.setattr(update, "LOG_FILE", tmp_path / "update.log")
        monkeypatch.setattr(update, "_schema_versions", lambda: ())
        reset = []
        monkeypatch.setattr(
            update, "git", lambda *a, **k: (reset.append(a), _proc())[1]
        )
        ok, reason = update._rollback("a" * 40, schema_before=None, verify_schema=True)
        assert ok is False
        assert "迁移账本已变化" in reason
        assert not reset

    def test_refuses_rollback_when_schema_unknown(self, monkeypatch, tmp_path):
        monkeypatch.setattr(update, "ROOT", tmp_path)
        monkeypatch.setattr(update, "_schema_versions", lambda: None)
        reset = []
        monkeypatch.setattr(
            update, "git", lambda *a, **k: (reset.append(a), _proc())[1]
        )
        ok, reason = update._rollback(
            "a" * 40, schema_before=("0001",), verify_schema=True
        )
        assert ok is False
        assert "无法确认数据库迁移状态" in reason
        assert not reset

    def test_allows_rollback_when_no_database_is_configured(
        self, monkeypatch, tmp_path
    ):
        """M13：空账本 tuple 是确定的“无数据库”，不能与查询失败 None 混同。"""
        monkeypatch.setattr(update, "ROOT", tmp_path)
        monkeypatch.setattr(update, "LOG_FILE", tmp_path / "update.log")
        monkeypatch.setattr(update, "_schema_versions", lambda: ())
        monkeypatch.setattr(update, "_backup_runtime_changes", lambda _prev: "")
        reset = []
        monkeypatch.setattr(
            update, "git", lambda *a, **k: (reset.append(a), _proc())[1]
        )
        monkeypatch.setattr(update, "_sync_and_smoke", lambda: (True, ""))
        monkeypatch.setattr(update, "_restart_and_wait", lambda _sha: (True, ""))

        ok, reason = update._rollback("a" * 40, schema_before=(), verify_schema=True)

        assert ok, reason
        assert any(a[:2] == ("reset", "--hard") for a in reset)

    def test_allows_rollback_when_schema_unchanged(self, monkeypatch, tmp_path):
        monkeypatch.setattr(update, "ROOT", tmp_path)
        monkeypatch.setattr(update, "LOG_FILE", tmp_path / "update.log")
        monkeypatch.setattr(update, "_schema_versions", lambda: ("0001",))
        monkeypatch.setattr(update, "_sync_and_smoke", lambda: (True, ""))
        monkeypatch.setattr(update, "_restart_and_wait", lambda sha: (True, ""))
        calls = []
        monkeypatch.setattr(
            update, "git", lambda *a, **k: (calls.append(a), _proc())[1]
        )
        ok, _ = update._rollback("a" * 40, schema_before=("0001",), verify_schema=True)
        assert ok is True
        assert any(a[:2] == ("reset", "--hard") for a in calls)

    def test_boot_failure_checks_schema_before_reset(self, monkeypatch, tmp_path):
        TestChecksGate._patch_main(monkeypatch, tmp_path, ci_ok=True)

        monkeypatch.setattr(update, "_sync_and_smoke", lambda: (True, ""))
        monkeypatch.setattr(update, "_restart_and_wait", lambda sha: (False, "boom"))
        reset = []

        def fake_git(*args, **kwargs):
            reset.append(args)
            if args[:2] == ("rev-parse", "HEAD"):
                return _proc(stdout="1" * 40 + "\n")
            if args[:2] == ("rev-parse", "origin/main"):
                return _proc(stdout="2" * 40 + "\n")
            return _proc()

        monkeypatch.setattr(update, "git", fake_git)
        schemas = iter([("0001",), ("0001", "0002")])
        monkeypatch.setattr(update, "_schema_versions", lambda: next(schemas))
        assert update.main([]) == 1
        assert not any(a[:2] == ("reset", "--hard") for a in reset)
        state = json.loads((tmp_path / "update.json").read_text(encoding="utf-8"))
        assert state["status"] == "unhealthy"
        assert "迁移账本已变化" in state["reason"]


class TestSchemaVersions:
    def test_generated_code_executes_and_reads_versions(self, monkeypatch, tmp_path):
        """真实执行生成的源码，避免分号拼接语法错误被 mock 掩盖。"""
        (tmp_path / ".env").write_text("", encoding="utf-8")
        py = tmp_path / ".venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        py.write_text("", encoding="utf-8")
        monkeypatch.setattr(update, "ROOT", tmp_path)
        monkeypatch.setenv("DATABASE_URL", "postgresql://test")

        class FakeConnection:
            async def fetch(self, query):
                assert "schema_migrations" in query
                return [{"version": "0001"}, {"version": "0002"}]

            async def close(self):
                return None

        async def fake_connect(dsn):
            assert dsn == "postgresql://test"
            return FakeConnection()

        dotenv = types.ModuleType("dotenv")
        dotenv.load_dotenv = lambda _path: None
        asyncpg = types.ModuleType("asyncpg")
        asyncpg.connect = fake_connect
        monkeypatch.setitem(sys.modules, "dotenv", dotenv)
        monkeypatch.setitem(sys.modules, "asyncpg", asyncpg)

        def fake_run(argv, **_kwargs):
            assert argv[0] == str(py)
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                exec(
                    compile(argv[2], "<schema-versions>", "exec"),
                    {"__name__": "__main__"},
                )
            return _proc(stdout=stdout.getvalue())

        monkeypatch.setattr(update, "_run", fake_run)
        assert update._schema_versions() == ("0001", "0002")

    def test_missing_database_url_is_empty_schema_not_failure(
        self, monkeypatch, tmp_path
    ):
        (tmp_path / ".env").write_text("", encoding="utf-8")
        py = tmp_path / ".venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        py.write_text("", encoding="utf-8")
        monkeypatch.setattr(update, "ROOT", tmp_path)
        monkeypatch.delenv("DATABASE_URL", raising=False)

        def forbidden(*_args, **_kwargs):
            raise AssertionError("未配置数据库时不应尝试连接")

        monkeypatch.setitem(sys.modules, "asyncpg", types.ModuleType("asyncpg"))

        def fake_run(argv, **_kwargs):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                exec(
                    compile(argv[2], "<schema-versions>", "exec"),
                    {"__name__": "__main__"},
                )
            return _proc(stdout=stdout.getvalue())

        monkeypatch.setattr(update, "_run", fake_run)
        assert update._schema_versions() == ()


class TestHealthStable:
    @staticmethod
    def _clock():
        state = {"now": 0.0}

        def tick(_seconds):
            state["now"] += 1.0

        return state, lambda: state["now"], tick

    def test_requires_continuous_stable_window(self):
        state, clock, tick = self._clock()
        outcomes = [False, True, True, True]

        def probe(_sha, **_kw):
            return outcomes.pop(0), "boom" if not outcomes else ""

        ok, reason = update._wait_health_stable(
            "abc123",
            stable_sec=2,
            clock=clock,
            sleep=tick,
            probe=probe,
        )
        assert ok, reason
        assert state["now"] == 3.0

    def test_failure_resets_stability_window(self):
        _state, clock, tick = self._clock()
        outcomes = [True, True, False, True, True]

        def probe(_sha, **_kw):
            if not outcomes:
                return False, "boom"
            return outcomes.pop(0), "boom" if not outcomes else ""

        ok, reason = update._wait_health_stable(
            "abc123",
            stable_sec=2,
            clock=clock,
            sleep=tick,
            probe=probe,
        )
        assert not ok
        assert "健康未连续稳定" in reason

    def test_waits_for_first_healthy_sample_before_starting_window(self):
        """启动延迟不应吃掉稳定窗：前几次探测失败后还要等满稳定期。"""
        state, clock, tick = self._clock()
        outcomes = [False] * 5 + [True] * 3

        def probe(_sha, **_kw):
            return outcomes.pop(0), "boom" if not outcomes else ""

        ok, reason = update._wait_health_stable(
            "abc123",
            stable_sec=2,
            clock=clock,
            sleep=tick,
            probe=probe,
        )
        assert ok, reason
        assert state["now"] == 7.0

    def test_slow_successful_probe_does_not_shorten_final_timeout(self):
        """慢但成功的探测不能被剩余窗口压缩成 TimeoutExpired。"""
        state = {"now": 0.0}

        def clock():
            return state["now"]

        def sleep(_seconds):
            state["now"] += 1.0

        def probe(_sha, *, timeout):
            if timeout + 1e-9 < 0.4:
                state["now"] += timeout
                return False, "TimeoutExpired"
            state["now"] += 0.4
            return True, ""

        ok, reason = update._wait_health_stable(
            "abc123",
            stable_sec=30,
            clock=clock,
            sleep=sleep,
            probe=probe,
        )
        assert ok, reason

    def test_zero_means_boot_marker_only(self):
        calls = []

        def probe(*_args, **_kw):
            calls.append(1)
            return False, "boom"

        ok, _ = update._wait_health_stable("abc123", stable_sec=0, probe=probe)
        assert ok and not calls


class TestBootReady:
    @staticmethod
    def _wait(boot: Path, target: str, old_pid: int, *, rounds: int = 3) -> bool:
        clock = {"now": 0.0}

        def tick(_seconds):
            clock["now"] += 1.0

        return update.boot_ready(
            target,
            old_pid,
            path=boot,
            timeout=float(rounds),
            poll=1.0,
            clock=lambda: clock["now"],
            sleep=tick,
        )

    def test_requires_new_pid_and_target_sha(self, tmp_path: Path):
        boot = tmp_path / "boot.json"
        boot.write_text(json.dumps({"pid": 222, "sha": "abc123"}), encoding="utf-8")

        assert self._wait(boot, "abc123", 111)
        assert not self._wait(boot, "abc123", 222), "PID 没变说明进程还没重启"
        assert not self._wait(boot, "deadbeef", 111), "sha 不匹配说明跑的不是目标提交"

    def test_times_out_without_marker(self, tmp_path: Path):
        assert not self._wait(tmp_path / "missing.json", "abc", 1)


class TestStateFile:
    def test_write_state_is_private_and_atomic(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(update, "STATE_DIR", tmp_path)
        monkeypatch.setattr(update, "UPDATE_STATE", tmp_path / "update.json")

        update.write_state({"status": "ok", "to": "abc"})

        target = tmp_path / "update.json"
        assert json.loads(target.read_text(encoding="utf-8"))["status"] == "ok"
        assert target.stat().st_mode & 0o777 == 0o600
        assert not list(tmp_path.glob(".update-*")), "临时文件必须被 os.replace 吃掉"

    def test_terminal_states_get_finished_at(self, tmp_path: Path, monkeypatch):
        """M2：终态一律自动补 finished_at——bot 侧 stale 判据读它。

        漏一处的后果：慢更新（fetch+merge+uv sync+import 合法 >600s）时新进程
        按 started_at 把本次结果判成旧账，回执永远不发。显式给了值不被覆盖；
        运行态（restarting/rollingback）不补——它会被随后的终态覆写。
        """
        monkeypatch.setattr(update, "STATE_DIR", tmp_path)
        monkeypatch.setattr(update, "UPDATE_STATE", tmp_path / "update.json")

        update.write_state({"status": "failed", "reason": "x"})
        data = json.loads((tmp_path / "update.json").read_text(encoding="utf-8"))
        assert isinstance(data["finished_at"], float)

        update.write_state({"status": "restarting"})
        data = json.loads((tmp_path / "update.json").read_text(encoding="utf-8"))
        assert "finished_at" not in data

        update.write_state({"status": "ok", "finished_at": 1.0})
        data = json.loads((tmp_path / "update.json").read_text(encoding="utf-8"))
        assert data["finished_at"] == 1.0

    def test_main_refuses_without_gate_and_reports(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(update, "STATE_DIR", tmp_path)
        monkeypatch.setattr(update, "LOCK_FILE", tmp_path / "update.lock")
        monkeypatch.setattr(update, "UPDATE_STATE", tmp_path / "update.json")
        monkeypatch.setattr(update, "LOG_FILE", tmp_path / "update.log")
        monkeypatch.delenv("AGENT_UPDATE_OK", raising=False)

        rc = update.main(["--notify-to", "private:1"])

        assert rc == 2
        data = json.loads((tmp_path / "update.json").read_text(encoding="utf-8"))
        assert data["status"] == "refused"
        assert "AGENT_UPDATE_OK" in data["reason"], (
            "拒绝原因必须指向闸门本身；否则分不清是「没门槛」还是「分支不对」"
        )
        assert data["notify_to"] == "private:1"


class TestRollbackRuntimeBackup:
    """M5：回滚前必须把 RUNTIME_PREFIXES 内被放行的已跟踪修改落备份。"""

    def _fake_git(self, calls):
        def fake_git(*args, **kwargs):
            calls.append(args)
            if args[:2] == ("diff", "--binary") or "--binary" in args:
                return _proc(
                    stdout="diff --git a/data/skills/x.yaml b/data/skills/x.yaml\n"
                )
            if "--name-only" in args:
                return _proc(stdout="data/skills/x.yaml\n")
            if args[:2] == ("reset", "--hard"):
                return _proc()
            return _proc()

        return fake_git

    def test_backup_written_before_reset(self, monkeypatch, tmp_path):
        calls: list[tuple] = []
        monkeypatch.setattr(update, "git", self._fake_git(calls))
        monkeypatch.setattr(update, "ROOT", tmp_path)
        monkeypatch.setattr(update, "LOG_FILE", tmp_path / "update.log")
        # 被备份的源文件要真实存在（copy2 需要）
        src = tmp_path / "data" / "skills" / "x.yaml"
        src.parent.mkdir(parents=True)
        src.write_text("name: x\n", encoding="utf-8")

        dest = update._backup_runtime_changes("a" * 40)

        assert dest, "有改动就必须落备份"
        base = tmp_path / "data" / "backups" / "update-rollback"
        backups = list(base.iterdir())
        assert len(backups) == 1 and backups[0].name.endswith("a" * 12)
        assert (
            (backups[0] / "runtime.patch")
            .read_text(encoding="utf-8")
            .startswith("diff --git")
        )
        assert (backups[0] / "files" / "data" / "skills" / "x.yaml").read_text(
            encoding="utf-8"
        ) == "name: x\n"
        diff_calls = [c for c in calls if "--binary" in c]
        assert diff_calls and "HEAD" in diff_calls[0], (
            "线3-L1：diff 基点必须是 HEAD——裸 git diff 只看 worktree-vs-index，"
            "staged 的运行态改动 reset 会连 index 一起丢且不在备份内"
        )
        patch_mode = os.stat(backups[0] / "runtime.patch").st_mode & 0o777
        assert patch_mode == 0o600, (
            f"线3-L2：runtime.patch 应 0600 落盘（含人格模板/技能 YAML 全文），"
            f"实为 {oct(patch_mode)}"
        )

    def test_backup_survives_non_utf8_diff_output(self, monkeypatch, tmp_path):
        """M4（REVIEW-6867995..e079b8d）：diff 输出含非 UTF-8 字节不得让备份静默消失。

        旧实现 text=True 严格解码 → UnicodeDecodeError 被 _run 兜成 127 →
        「diff 失败」分支静默 return，备份既无文件也无痕、reset 照旧丢改动。
        """
        seen_errors: list[str | None] = []

        def fake_git(*args, **kwargs):
            seen_errors.append(kwargs.get("decode_errors"))
            if "--binary" in args:
                return _proc(stdout="diff --git a/data/x b/data/x\n\xff\xfe\n")
            if "--name-only" in args:
                return _proc(stdout="data/x\n")
            return _proc()

        monkeypatch.setattr(update, "git", fake_git)
        monkeypatch.setattr(update, "ROOT", tmp_path)
        monkeypatch.setattr(update, "LOG_FILE", tmp_path / "update.log")
        src = tmp_path / "data" / "x"
        src.parent.mkdir(parents=True)
        src.write_bytes(b"v\xff\n")

        dest = update._backup_runtime_changes("d" * 40)

        assert dest, "非 UTF-8 内容也必须落备份"
        assert seen_errors and all(e == "replace" for e in seen_errors), (
            "diff/name-only 两路都必须带 decode_errors=replace"
        )
        assert (Path(dest) / "files" / "data" / "x").read_bytes() == b"v\xff\n", (
            "files/ 副本是字节级 copy2，真身不丢"
        )

    def test_run_decode_errors_replace_survives_bad_bytes(self):
        """M4 根因钉子：严格解码遇非 UTF-8 stdout 会 UnicodeDecodeError（→127）。"""
        proc = update._run(
            ["python3", "-c", "import sys; sys.stdout.buffer.write(b'a\\xffb')"],
            decode_errors="replace",
        )
        assert proc.returncode == 0
        assert "\ufffd" in proc.stdout, "坏字节替换为 U+FFFD 而不是抛解码异常"

    def test_no_changes_no_backup(self, monkeypatch, tmp_path):
        calls: list[tuple] = []
        monkeypatch.setattr(update, "ROOT", tmp_path)
        monkeypatch.setattr(update, "LOG_FILE", tmp_path / "update.log")
        monkeypatch.setattr(
            update, "git", lambda *a, **k: (calls.append(a), _proc())[1]
        )
        assert update._backup_runtime_changes("b" * 40) == ""
        assert not (tmp_path / "data" / "backups").exists()

    def test_rollback_calls_backup_before_reset(self, monkeypatch, tmp_path):
        """顺序：先备份、后 reset——反了备份的就是回滚后的样子（什么都没保住）。"""
        calls: list[tuple] = []

        def fake_git(*args, **kwargs):
            calls.append(args)
            if "--binary" in args:
                return _proc(stdout="diff --git a/data/x b/data/x\n")
            if "--name-only" in args:
                return _proc(stdout="data/x\n")
            return _proc()

        monkeypatch.setattr(update, "git", fake_git)
        monkeypatch.setattr(update, "ROOT", tmp_path)
        monkeypatch.setattr(update, "LOG_FILE", tmp_path / "update.log")
        monkeypatch.setattr(update, "_sync_and_smoke", lambda: (True, ""))
        monkeypatch.setattr(update, "_restart_and_wait", lambda sha: (True, ""))
        (tmp_path / "data").mkdir(parents=True, exist_ok=True)
        (tmp_path / "data" / "x").write_text("v\n", encoding="utf-8")

        ok, _ = update._rollback("c" * 40)

        assert ok is True
        kinds = [
            "diff"
            if "--binary" in c
            else ("reset" if c[:2] == ("reset", "--hard") else "other")
            for c in calls
        ]
        assert kinds.index("diff") < kinds.index("reset"), "备份必须发生在 reset 之前"
