"""`/update` 命令面：权限、参数解析、回执文案、systemd-run 接线。

不测真实更新：脚本本身由 tests/test_self_update.py 覆盖决策面，这里只锁
「谁来触发、怎么拉起、说什么话」——历史教训是模块级 on_command 漏接线后
命令静默落到聊天响应器（2026-09-30 /reboot 事故）。
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import importlib
import json
import os
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from nonebot.adapters.onebot.v11 import GroupMessageEvent, PrivateMessageEvent
from nonebot.exception import FinishedException

update_mod = None


@pytest.fixture(scope="module", autouse=True)
def _load_module():
    global update_mod
    import nonebot

    try:
        nonebot.get_driver()
    except ValueError:
        nonebot.init(_env_file=None, superusers={"10000"})
    update_mod = importlib.import_module("plugins.qq_agent_adapter.update_cmd")


class _FakeMatcher:
    def __init__(self):
        self.finished: str | None = None
        self.sent: list[str] = []

    async def finish(self, msg=None, **kwargs):
        self.finished = msg
        raise FinishedException

    async def send(self, msg=None, **kwargs):
        self.sent.append(msg)


def _private_event(text: str, user_id: int = 10000) -> PrivateMessageEvent:
    segs = [{"type": "text", "data": {"text": text}}]
    return PrivateMessageEvent.parse_obj(
        {
            "time": 0,
            "self_id": 1,
            "post_type": "message",
            "sub_type": "friend",
            "user_id": user_id,
            "message_type": "private",
            "message_id": 1,
            "message": segs,
            "original_message": segs,
            "raw_message": text,
            "font": 0,
            "sender": {"user_id": user_id, "nickname": ""},
            "to_me": False,
            "reply": None,
        }
    )


def _group_event(text: str, user_id: int = 10000, group_id: int = 456):
    segs = [{"type": "text", "data": {"text": text}}]
    return GroupMessageEvent.parse_obj(
        {
            "time": 0,
            "self_id": 1,
            "post_type": "message",
            "sub_type": "group",
            "user_id": user_id,
            "message_type": "group",
            "message_id": 1,
            "group_id": group_id,
            "message": segs,
            "original_message": segs,
            "raw_message": text,
            "font": 0,
            "sender": {"user_id": user_id, "nickname": "", "card": ""},
            "to_me": False,
            "reply": None,
            "anonymous": None,
        }
    )


async def _run(monkeypatch, event, *, superuser=True, spawn=None):
    matcher = _FakeMatcher()
    monkeypatch.setattr(update_mod, "update_cmd", matcher)
    monkeypatch.setattr(update_mod, "is_allowed", lambda _e: True)
    monkeypatch.setattr(update_mod, "is_superuser", lambda _uid: superuser)
    watched: list[str] = []
    monkeypatch.setattr(update_mod, "_start_watcher", watched.append)
    if spawn is not None:
        monkeypatch.setattr(update_mod, "_spawn_update", spawn)
    try:
        await update_mod.handle_update(event)
    except FinishedException:
        pass
    return matcher, watched


class TestParsing:
    def test_parse_args(self):
        assert update_mod.parse_update_arg("/update") == "run"
        assert update_mod.parse_update_arg("/update   ") == "run"
        assert update_mod.parse_update_arg("/update status") == "status"
        assert update_mod.parse_update_arg("/update 状态") == "status"
        assert update_mod.parse_update_arg("/update now") == "unknown"

    def test_reply_target(self):
        assert update_mod.reply_target(_private_event("/update")) == "private:10000"
        assert update_mod.reply_target(_group_event("/update")) == "group:456"


class TestNotice:
    def test_formats_each_status(self):
        assert "unhealthy" in update_mod._TERMINAL
        assert (
            update_mod.format_notice(
                {
                    "status": "ok",
                    "from": "aaa",
                    "to": "bbb123456789",
                    "version": "1.9.6",
                }
            )
            == "✅ 已升级成 1.9.6 版本（bbb123456789）"
        )
        assert "更新完成" in update_mod.format_notice(
            {"status": "ok", "from": "aaa", "to": "bbb"}
        ), "旧状态缺版本时必须保留可读兜底"
        assert "已是最新" in update_mod.format_notice({"status": "up_to_date"})
        rolled = update_mod.format_notice(
            {
                "status": "rolled_back",
                "from": "aaa",
                "to": "bbb",
                "reason": "import 失败",
            }
        )
        assert "已自动回滚" in rolled and "import 失败" in rolled
        assert "更新失败" in update_mod.format_notice({"status": "failed"})
        unhealthy = update_mod.format_notice(
            {"status": "unhealthy", "reason": "健康稳定期超时"}
        )
        assert "健康检查未通过" in unhealthy and "健康稳定期超时" in unhealthy
        assert "未更新" in update_mod.format_notice(
            {"status": "refused", "reason": "脏树"}
        )

    def test_stale_notice_is_not_replayed(self):
        """几小时前的失败结果不该在每次重启后又弹一遍（22:35 实测踩中）。"""
        boot = 10_000.0
        fresh = {"started_at": boot - 5}
        stale = {"started_at": boot - 3600}
        assert update_mod.is_stale_notice(fresh, boot) is False
        assert update_mod.is_stale_notice(stale, boot) is True
        assert update_mod.is_stale_notice({}, boot) is False
        assert update_mod.is_stale_notice(stale, None) is False

    def test_slow_update_result_is_not_stale(self):
        """M2：慢更新（合法 >600s）的终态不得被判 stale——否则永远无回执。

        fetch 180s + merge 120s + uv sync 900s + import 180s 轻松超过旧窗口，
        此时 started_at 远早于 boot_started，但 finished_at 就在重启前后。
        旧判据把**本次**的成功/回滚当旧账跳过，notified 永不置位，之后每次
        重启同样 stale——用户只收到过一句「开始更新」。
        """
        boot = 10_000.0
        slow = {"started_at": boot - 1400.0, "finished_at": boot - 1.0}
        assert update_mod.is_stale_notice(slow, boot) is False
        # 真正旧的结果（终态落盘于几小时前）仍然 stale
        old = {"started_at": boot - 7200.0, "finished_at": boot - 7000.0}
        assert update_mod.is_stale_notice(old, boot) is True
        # 缺 finished_at 时回退 started_at（旧行为不丢）
        assert update_mod.is_stale_notice({"started_at": boot - 5}, boot) is False
        assert update_mod.is_stale_notice({"started_at": boot - 3600}, boot) is True

    @pytest.mark.asyncio
    async def test_watcher_outlives_slow_fetch_failure(self, monkeypatch, tmp_path):
        """M3：watcher 预算必须超过脚本各步超时之和，否则回执面整个丢失。

        旧值 180s 与 git fetch 的 timeout 压线：fetch 挂满后脚本约 182s 才写
        failed，watcher 已静默退出——而「更新前失败」正是设计派给旧进程的回执。
        这里用虚拟时钟跑真实 _watch_result：终态在 182s 处才出现。
        """
        now = {"t": 1_000.0}

        def fake_time():
            return now["t"]

        async def fake_sleep(seconds):
            now["t"] += float(seconds)

        monkeypatch.setattr(update_mod, "time", types.SimpleNamespace(time=fake_time))
        monkeypatch.setattr(
            update_mod, "asyncio", types.SimpleNamespace(sleep=fake_sleep)
        )
        monkeypatch.setattr(update_mod, "STATE_DIR", tmp_path)
        monkeypatch.setattr(update_mod, "UPDATE_STATE", tmp_path / "update.json")
        sent: list[str] = []

        async def fake_send(target, text):
            sent.append(text)
            return True

        monkeypatch.setattr(update_mod, "_send", fake_send)

        def fake_read(_path):
            # 脚本最坏的前重启链：fetch 挂满 180s → ~182s 处才落 failed
            if now["t"] >= 1_182.0:
                return {
                    "status": "failed",
                    "reason": "git fetch 失败：timed out",
                    "notify_to": "private:10000",
                }
            return {}

        monkeypatch.setattr(update_mod, "_read", fake_read)

        await update_mod._watch_result("private:10000")

        assert sent, "fetch 挂满后的失败回执必须由旧进程 watcher 补发"
        assert "更新失败" in sent[0]

    @pytest.mark.asyncio
    async def test_watcher_waits_for_rollback_terminal(self, monkeypatch):
        """M12：rolling_back 还没不可逆重启，旧进程必须等到 failed/rolled_back。"""
        now = {"t": 1_000.0}
        state = {"data": {"status": "rolling_back", "reason": "schema 失败"}}

        async def fake_sleep(seconds):
            now["t"] += float(seconds)
            if now["t"] > 1_002.0:
                state["data"] = {
                    "status": "failed",
                    "reason": "schema 失败；回滚未执行",
                }

        monkeypatch.setattr(
            update_mod, "time", types.SimpleNamespace(time=lambda: now["t"])
        )
        monkeypatch.setattr(
            update_mod, "asyncio", types.SimpleNamespace(sleep=fake_sleep)
        )
        monkeypatch.setattr(update_mod, "_read", lambda _path: state["data"])
        sent = []

        async def fake_send(_target, text):
            sent.append(text)
            return True

        monkeypatch.setattr(update_mod, "_send", fake_send)
        monkeypatch.setattr(update_mod, "_write", lambda _data: None)

        @contextlib.asynccontextmanager
        async def no_guard():
            yield

        monkeypatch.setattr(update_mod, "_notice_guard", no_guard)
        await update_mod._watch_result("private:10000")
        assert len(sent) == 1 and "更新失败" in sent[0]

    @pytest.mark.asyncio
    async def test_watcher_hands_restarting_to_new_process(self, monkeypatch):
        now = {"t": 1_000.0}
        monkeypatch.setattr(
            update_mod, "time", types.SimpleNamespace(time=lambda: now["t"])
        )

        async def no_sleep(_seconds):
            return None

        monkeypatch.setattr(
            update_mod, "asyncio", types.SimpleNamespace(sleep=no_sleep)
        )
        monkeypatch.setattr(update_mod, "_read", lambda _path: {"status": "restarting"})

        async def forbidden(*_args):
            raise AssertionError("restarting 已交接新进程，不应由 watcher 发送")

        monkeypatch.setattr(update_mod, "_send", forbidden)
        await update_mod._watch_result("private:10000")

    def test_status_text_reads_state(self, tmp_path, monkeypatch):
        boot = tmp_path / "boot.json"
        last = tmp_path / "update.json"
        boot.write_text(
            json.dumps({"sha": "abc123456789", "branch": "main", "version": "1.0.4"}),
            encoding="utf-8",
        )
        last.write_text(
            json.dumps({"status": "ok", "from": "a", "to": "b"}), encoding="utf-8"
        )
        monkeypatch.setattr(update_mod, "BOOT_STATE", boot)
        monkeypatch.setattr(update_mod, "UPDATE_STATE", last)

        text = update_mod.status_text()

        assert "abc123456789" in text and "1.0.4" in text
        assert "ok a → b" in text


class TestUpdateInterlock:
    """M4：``/update`` 与 ``/reboot`` 的互锁判据（reboot 两个入口共用）。

    并发重启（``os.execve`` PID 不变）会让 ``self_update.boot_ready`` 的
    「pid 变了」永不满足，90s 后 ``reset --hard`` 回滚刚更新的代码、状态写
    ``rolled_back``——回执显示「启动校验未通过」，真实原因是并发重启。
    判据必须是**活的**：脚本被杀后 state 里的 ``restarting`` 会永远留下，
    按它拦截会把 /reboot 这个恢复手段永久挡死。
    """

    def _patch_state(self, monkeypatch, tmp_path):
        monkeypatch.setattr(update_mod, "STATE_DIR", tmp_path)
        monkeypatch.setattr(update_mod, "UPDATE_STATE", tmp_path / "update.json")

    def test_lock_held_blocks(self, tmp_path, monkeypatch):
        """脚本持锁（存活）→ 有拒绝原因。"""
        self._patch_state(monkeypatch, tmp_path)
        holder = (tmp_path / "update.lock").open("a+")
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            reason = update_mod.update_in_progress()
        finally:
            holder.close()
        assert reason and "更新" in reason

    def test_lock_free_allows(self, tmp_path, monkeypatch):
        """没有更新在跑（锁空、无 state）→ 空串。"""
        self._patch_state(monkeypatch, tmp_path)
        assert update_mod.update_in_progress() == ""

    def test_dead_script_state_does_not_block(self, tmp_path, monkeypatch, caplog):
        """脚本已死但 state 停在 restarting（僵尸态）→ 放行并留 WARNING。

        机器重启会清掉 ``systemd-run --user`` 的 unit，脚本没了而 state 永远
        停在 restarting——此时 /reboot 是恢复手段，不能被死账挡死。
        """
        self._patch_state(monkeypatch, tmp_path)
        (tmp_path / "update.json").write_text(
            json.dumps({"status": "restarting", "started_at": 1.0}), encoding="utf-8"
        )
        with caplog.at_level("WARNING", logger="plugins.qq_agent_adapter.update_cmd"):
            assert update_mod.update_in_progress() == ""
        assert "更新锁已释放" in caplog.text

    def test_reboot_guard_holds_lock_until_close(self, tmp_path, monkeypatch):
        self._patch_state(monkeypatch, tmp_path)
        guard = update_mod.try_acquire_update_lock()
        assert guard is not None
        try:
            assert update_mod.update_in_progress() != ""
        finally:
            guard.close()
        assert update_mod.update_in_progress() == ""

    def test_lock_contention_is_the_only_none_result(self, tmp_path, monkeypatch):
        """只有 flock 的 EAGAIN/EWOULDBLOCK 才表示「更新正占用」。"""
        self._patch_state(monkeypatch, tmp_path)

        def contended(*_a, **_k):
            raise BlockingIOError(errno.EAGAIN, "resource temporarily unavailable")

        monkeypatch.setattr(update_mod.fcntl, "flock", contended)
        assert update_mod.try_acquire_update_lock() is None

    @pytest.mark.parametrize("error_number", [errno.ENOSPC, errno.EACCES, errno.EIO])
    def test_non_contention_lock_errors_propagate(
        self, tmp_path, monkeypatch, error_number
    ):
        """磁盘满/权限/I/O 错误不能被误报成更新占用，否则重启自愈通道被关死。"""
        self._patch_state(monkeypatch, tmp_path)

        def failed(*_a, **_k):
            raise OSError(error_number, os.strerror(error_number))

        monkeypatch.setattr(update_mod.fcntl, "flock", failed)
        with pytest.raises(OSError) as caught:
            update_mod.try_acquire_update_lock()
        assert caught.value.errno == error_number

    @pytest.mark.parametrize(
        ("stage", "message"),
        [
            ("open", "无法打开更新锁文件"),
            ("flock", "探测更新锁失败"),
        ],
    )
    def test_probe_non_contention_error_fails_open_with_warning(
        self, tmp_path, monkeypatch, caplog, stage, message
    ):
        """探测锁本身遇环境错误也不能误报更新占用；放行且必须留痕。"""
        self._patch_state(monkeypatch, tmp_path)
        if stage == "open":
            real_open = Path.open
            lock_path = tmp_path / "update.lock"

            def denied(self, *args, **kwargs):
                if self == lock_path:
                    raise OSError(errno.ENOSPC, "disk full")
                return real_open(self, *args, **kwargs)

            monkeypatch.setattr(Path, "open", denied)
        else:

            def failed(*_a, **_k):
                raise OSError(errno.EIO, "I/O error")

            monkeypatch.setattr(update_mod.fcntl, "flock", failed)

        with caplog.at_level("WARNING", logger=update_mod.__name__):
            assert update_mod.update_in_progress() == ""
        assert message in caplog.text
        assert "放行重启" in caplog.text

    def test_early_phase_also_blocks(self, tmp_path, monkeypatch):
        """脚本已起来但还没写 state（preflight/fetch 阶段）同样在窗口内。

        这一条关掉 /update 与 /reboot 之间的竞态：spawn 后到写 restarting
        之前有几百毫秒空档，只看 state 会漏过整段 fetch/merge/sync。
        """
        self._patch_state(monkeypatch, tmp_path)
        holder = (tmp_path / "update.lock").open("a+")
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            assert update_mod.update_in_progress() != ""
        finally:
            holder.close()


class TestHandler:
    @pytest.mark.asyncio
    async def test_non_superuser_rejected(self, monkeypatch):
        matcher, watched = await _run(
            monkeypatch, _private_event("/update"), superuser=False
        )
        assert matcher.finished == "只有管理员能执行更新。"
        assert not watched

    @pytest.mark.asyncio
    async def test_status_is_read_only(self, monkeypatch, tmp_path):
        monkeypatch.setattr(update_mod, "BOOT_STATE", tmp_path / "boot.json")
        monkeypatch.setattr(update_mod, "UPDATE_STATE", tmp_path / "update.json")
        matcher, watched = await _run(monkeypatch, _private_event("/update status"))
        assert "当前运行" in str(matcher.finished)
        assert not watched

    @pytest.mark.asyncio
    async def test_refuses_outside_production(self, monkeypatch):
        monkeypatch.delenv("AGENT_UPDATE_OK", raising=False)
        matcher, watched = await _run(monkeypatch, _private_event("/update"))
        assert "AGENT_UPDATE_OK" in str(matcher.finished)
        assert not watched

    @pytest.mark.asyncio
    async def test_refuses_when_previous_update_running(self, monkeypatch, tmp_path):
        import time

        monkeypatch.setenv("AGENT_UPDATE_OK", "1")
        state = tmp_path / "update.json"
        state.write_text(
            json.dumps({"status": "restarting", "started_at": time.time()}),
            encoding="utf-8",
        )
        monkeypatch.setattr(update_mod, "UPDATE_STATE", state)

        matcher, watched = await _run(monkeypatch, _private_event("/update"))

        assert "未开始" in str(matcher.finished)
        assert not watched

    @pytest.mark.asyncio
    async def test_starts_update_and_passes_group_target(self, monkeypatch):
        monkeypatch.setenv("AGENT_UPDATE_OK", "1")
        monkeypatch.setattr(
            update_mod, "UPDATE_STATE", update_mod.STATE_DIR / "nope.json"
        )
        calls: list[str] = []

        def fake_spawn(target: str):
            calls.append(target)
            return True, ""

        matcher, watched = await _run(
            monkeypatch,
            _group_event("/update", group_id=456),
            spawn=fake_spawn,
        )

        assert calls == ["group:456"]
        assert watched == ["group:456"], "重启后的回执要靠新进程，旧进程要先挂 watcher"
        assert any("开始更新" in str(m) for m in matcher.sent)

    @pytest.mark.asyncio
    async def test_spawn_failure_is_reported(self, monkeypatch):
        monkeypatch.setenv("AGENT_UPDATE_OK", "1")
        monkeypatch.setattr(
            update_mod, "UPDATE_STATE", update_mod.STATE_DIR / "nope.json"
        )

        def fake_spawn(_target: str):
            return False, "systemd-run 不可用"

        matcher, watched = await _run(
            monkeypatch, _private_event("/update"), spawn=fake_spawn
        )

        assert "启动更新脚本失败" in str(matcher.finished)
        assert not watched


class TestUpdateMatcherWiring:
    """/update 必须由 ``_load_plugin_modules()`` 真正 import（2026-09-30 /reboot 教训）。

    同进程断言对「加载器漏 import」不敏感——fixture 自己已经 import 过模块了。
    所以用子进程从零 init，唯一导入路径就是加载器，与生产启动等价。
    """

    SCRIPT = """
import os
os.environ["SUPERUSERS"] = '["2224513919"]'
from nonebot import init, get_driver
from nonebot.adapters.onebot.v11 import Adapter
init(); get_driver().register_adapter(Adapter)
import plugins.qq_agent_adapter as pkg
pkg._load_plugin_modules()
from nonebot.rule import TrieRule
print("UPDATE_ROUTE:", pkg.update_route is not None)
print("PREFIX:", "/update" in TrieRule.prefix)
"""

    def test_loader_registers_update_command(self):
        import subprocess
        import sys

        proc = subprocess.run(
            [sys.executable, "-c", self.SCRIPT],
            cwd=Path(__file__).resolve().parent.parent,
            capture_output=True,
            text=True,
            timeout=120,
        )
        out = proc.stdout + proc.stderr
        assert "UPDATE_ROUTE: True" in out, out[-800:]
        assert "PREFIX: True" in out, out[-800:]


class TestSpawner:
    def test_uses_systemd_run_in_its_own_unit(self, monkeypatch):
        captured: dict = {}

        def fake_run(argv, **kwargs):
            captured["argv"] = argv
            captured["env"] = kwargs.get("env")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(update_mod.subprocess, "run", fake_run)

        ok, reason = update_mod._spawn_update("private:1")

        assert ok, reason
        argv = captured["argv"]
        assert argv[0] == "systemd-run"
        assert "--user" in argv, (
            "必须跑在用户管理器里，否则会被服务重启的 cgroup 清理杀掉"
        )
        assert "--setenv=AGENT_UPDATE_OK=1" in argv, (
            "用户管理器不继承 system unit 的 Environment=，闸门必须显式带过去"
            "（2026-11-02 首次 /update 实测：脚本因缺少该变量拒绝执行）"
        )
        assert "--no-block" in argv, (
            "必须异步拉起：否则 handler 会一直等到更新（含重启）结束"
        )
        assert any(a.startswith("--unit=yunbot-update-") for a in argv)
        assert argv[-2:] == ["--notify-to", "private:1"]
        assert str(update_mod.ROOT / "scripts" / "self_update.py") in argv
        assert captured["env"]["XDG_RUNTIME_DIR"].startswith("/run/user/")

    @staticmethod
    def _capture_argv(monkeypatch) -> dict:
        captured: dict = {}

        def fake_run(argv, **kwargs):
            captured["argv"] = argv
            captured["env"] = kwargs.get("env")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(update_mod.subprocess, "run", fake_run)
        return captured

    def test_skip_ci_check_env_passes_flag(self, monkeypatch):
        """M6：`/update` 必须能把 `--skip-ci-check` 传给脚本。

        它原本只是脚本的 CLI 参数，命令面拼 argv 时不传，于是 gh 未登录 /
        api.github.com 不可达的存量部署一律被 fail-closed 拒绝（1.2.0 起更新不可用）。
        """
        captured = self._capture_argv(monkeypatch)
        monkeypatch.setenv("AGENT_UPDATE_SKIP_CI_CHECK", "1")

        ok, reason = update_mod._spawn_update("private:1")

        assert ok, reason
        argv = captured["argv"]
        assert "--skip-ci-check" in argv
        assert argv[-2:] == ["--notify-to", "private:1"], (
            "回执目标必须仍是末尾两个参数，不能被 flag 挤掉"
        )

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("0", "0"), ("12.5", "12.5"), ("", "30"), ("bad", "30"), ("nan", "30")],
    )
    def test_health_stable_setting_is_propagated(self, monkeypatch, raw, expected):
        """M8：用户管理器不继承 bot unit 环境，稳定窗必须显式传给脚本。"""
        captured = self._capture_argv(monkeypatch)
        if raw:
            monkeypatch.setenv("AGENT_UPDATE_HEALTH_STABLE_SEC", raw)
        else:
            monkeypatch.delenv("AGENT_UPDATE_HEALTH_STABLE_SEC", raising=False)

        ok, reason = update_mod._spawn_update("private:1")

        assert ok, reason
        assert f"--setenv=AGENT_UPDATE_HEALTH_STABLE_SEC={expected}" in captured["argv"]

    @pytest.mark.parametrize("raw", [None, "0", "false", "off"])
    def test_ci_gate_kept_unless_explicitly_enabled(self, monkeypatch, raw):
        captured = self._capture_argv(monkeypatch)
        if raw is None:
            monkeypatch.delenv("AGENT_UPDATE_SKIP_CI_CHECK", raising=False)
        else:
            monkeypatch.setenv("AGENT_UPDATE_SKIP_CI_CHECK", raw)

        ok, reason = update_mod._spawn_update("private:1")

        assert ok, reason
        assert "--skip-ci-check" not in captured["argv"]


class TestPostBootNoticeBudget:
    @pytest.mark.asyncio
    async def test_slow_rollback_result_outlives_120_seconds(self, monkeypatch):
        """M10：默认健康窗加回滚链远超 120s，必须动态算预算。"""
        now = {"t": 1_000.0}
        terminal_at = 1_700.0

        async def fake_sleep(seconds):
            now["t"] += float(seconds)

        monkeypatch.setattr(
            update_mod, "time", types.SimpleNamespace(time=lambda: now["t"])
        )
        monkeypatch.setattr(
            update_mod, "asyncio", types.SimpleNamespace(sleep=fake_sleep)
        )
        monkeypatch.setattr(
            update_mod,
            "_read",
            lambda _path: (
                {"status": "rolling_back", "notify_to": "private:1"}
                if now["t"] < terminal_at
                else {
                    "status": "rolled_back",
                    "notify_to": "private:1",
                    "finished_at": now["t"],
                }
            ),
        )
        monkeypatch.setattr(update_mod, "STATE_DIR", Path("/nonexistent"))
        monkeypatch.setattr(update_mod, "BOOT_STATE", Path("/nonexistent/boot.json"))
        monkeypatch.setattr(
            update_mod, "UPDATE_STATE", Path("/nonexistent/update.json")
        )

        @contextlib.asynccontextmanager
        async def no_guard():
            yield

        monkeypatch.setattr(update_mod, "_notice_guard", no_guard)
        sent = []
        monkeypatch.setattr(
            update_mod,
            "_write",
            lambda _data: None,
        )

        class Bot:
            async def call_api(self, method, **kwargs):
                sent.append((method, kwargs["message"]))

        await update_mod._notify_after_boot(Bot())
        assert now["t"] >= terminal_at
        assert len(sent) == 1 and "已自动回滚" in sent[0][1]

    @pytest.mark.asyncio
    async def test_exhausted_budget_does_not_send_running_status(self, monkeypatch):
        now = {"t": 1_000.0}
        monkeypatch.setattr(
            update_mod, "time", types.SimpleNamespace(time=lambda: now["t"])
        )

        async def fake_sleep(seconds):
            now["t"] += float(seconds)

        monkeypatch.setattr(
            update_mod, "asyncio", types.SimpleNamespace(sleep=fake_sleep)
        )
        monkeypatch.setattr(
            update_mod,
            "_read",
            lambda _path: {"status": "restarting", "notify_to": "private:1"},
        )

        class Bot:
            async def call_api(self, *_args, **_kwargs):
                raise AssertionError("运行态不能当回执发送")

        await update_mod._notify_after_boot(Bot())


class TestWatcherLifetimeAndNoticeAtomicity:
    @pytest.mark.asyncio
    async def test_notice_guard_works_without_os_nofollow(self, monkeypatch, tmp_path):
        import os

        monkeypatch.setattr(update_mod, "UPDATE_STATE", tmp_path / "update.json")
        monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)
        async with update_mod._notice_guard():
            pass

    @pytest.mark.asyncio
    async def test_watcher_task_is_strongly_referenced(self, monkeypatch):
        import asyncio

        gate = asyncio.Event()

        async def parked(_target):
            await gate.wait()

        monkeypatch.setattr(update_mod, "_watch_result", parked)
        update_mod._start_watcher("private:1")
        assert len(update_mod._WATCHER_TASKS) == 1
        gate.set()
        await asyncio.gather(*list(update_mod._WATCHER_TASKS))
        assert update_mod._WATCHER_TASKS == set()

    @pytest.mark.asyncio
    async def test_concurrent_watchers_send_terminal_notice_once(
        self, monkeypatch, tmp_path
    ):
        import asyncio

        state = tmp_path / "update.json"
        state.write_text(
            json.dumps(
                {"status": "failed", "reason": "boom", "notify_to": "private:1"}
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(update_mod, "UPDATE_STATE", state)
        monkeypatch.setattr(
            update_mod,
            "asyncio",
            types.SimpleNamespace(sleep=lambda _seconds: asyncio.sleep(0)),
        )
        sent = []

        async def fake_send(_target, _text):
            sent.append(1)
            await asyncio.sleep(0.05)
            return True

        monkeypatch.setattr(update_mod, "_send", fake_send)
        await asyncio.gather(
            update_mod._watch_result("private:1"),
            update_mod._watch_result("private:1"),
        )
        assert len(sent) == 1
        assert json.loads(state.read_text(encoding="utf-8"))["notified"] is True
