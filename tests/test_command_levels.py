"""QQ 命令 low / medium / high 统一门禁。

AC：
- 全部 27 个 on_command 都登记 min_level 与 read_only；
- 身份 × 场景 × 级别矩阵符合用户确认的边界；
- 低级别请求在副作用 handler 前被拒绝；
- superuser 在非白名单群被拒绝；
- 帮助的可用标记与执行判据一致，且不可用命令不展示详情。
"""

from __future__ import annotations

import importlib
import logging
from types import SimpleNamespace

import pytest

pytest.importorskip("nonebot")

from nonebot.exception import FinishedException

from plugins.qq_agent_adapter import command_levels

EXPECTED_COMMANDS = {
    "help",
    "status",
    "usage",
    "skills",
    "skill",
    "skillcatalog",
    "skillinstall",
    "skilluninstall",
    "skillinfo",
    "skilllist",
    "kb",
    "persona",
    "memory",
    "export",
    "2fa",
    "webunlock",
    "cron",
    "openclaw",
    "push",
    "nudge",
    "growth",
    "model",
    "tts",
    "reboot",
    "reset",
    "update",
    "发言榜",
    "词云",
}

MEDIUM_WRITE_COMMANDS = {
    "export",
    "skill",
    "skillinstall",
    "skilluninstall",
    "openclaw",
    "webunlock",
}
LOW_READ_ONLY = {
    "help",
    "status",
    "usage",
    "skills",
    "skillcatalog",
    "发言榜",
    "词云",
}


@pytest.fixture(scope="module")
def nb_driver():
    import nonebot

    nonebot.init(_env_file=None, superusers={"10000"})
    return nonebot.get_driver()


@pytest.fixture
def registered(nb_driver, monkeypatch):
    for name in (
        "admin_general",
        "admin_usage",
        "admin_model",
        "admin_growth",
        "admin_skills",
        "admin_kb",
        "admin_persona",
        "admin_push",
        "admin_nudge",
        "stats_route",
        "memory_route",
        "export_route",
        "cron_cmd",
        "tts_cmd",
        "reboot",
        "update_cmd",
    ):
        importlib.import_module(f"plugins.qq_agent_adapter.{name}")
    monkeypatch.setattr("plugins.qq_agent_adapter.acl.ALLOWED_GROUPS", {"456"})
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
    return dict(command_levels.REGISTRY)


def _event(user_id="20002", group_id=None):
    return SimpleNamespace(
        get_user_id=lambda: user_id,
        group_id=group_id,
        get_session_id=lambda: (
            f"group_{group_id}" if group_id else f"private_{user_id}"
        ),
        get_message=lambda: "/ guarded",
    )


def test_all_commands_registered_with_levels(registered):
    assert set(registered) == EXPECTED_COMMANDS
    for name, spec in registered.items():
        assert spec.min_level in {"low", "medium", "high"}, name
        assert isinstance(spec.read_only, bool), name
        assert spec.matcher is not None, name


def test_sensitive_and_read_only_classification(registered):
    assert not any(spec.min_level == "high" for spec in registered.values())
    for name in LOW_READ_ONLY:
        assert registered[name].min_level == "low", name
        assert registered[name].read_only is True, name
    for name in MEDIUM_WRITE_COMMANDS | {
        "reboot",
        "update",
        "reset",
        "tts",
        "model",
        "config",
        "cron",
        "2fa",
    }:
        if name in registered:
            assert registered[name].min_level == "medium", name
            assert registered[name].read_only is False, name


@pytest.mark.parametrize(
    ("user_id", "group_id", "name", "expected"),
    [
        ("20002", "456", "help", True),
        ("20002", "456", "status", True),
        ("20002", "456", "usage", True),
        ("20002", "456", "skills", True),
        ("20002", "456", "词云", True),
        ("20002", "456", "memory", False),
        ("20002", "456", "reboot", False),
        ("20002", "456", "2fa", False),
        ("20002", "456", "export", False),
        ("20002", "999", "help", False),
        ("20002", None, "help", False),
        ("cron:j1", "456", "help", False),
        ("10000", None, "help", True),
        ("10000", None, "reboot", True),
        ("10000", None, "2fa", True),
        ("10000", None, "webunlock", True),
        ("10000", None, "export", True),
        ("10000", "456", "help", True),
        ("10000", "456", "reboot", True),
        ("10000", "456", "cron", True),
        ("10000", "456", "2fa", False),
        ("10000", "456", "webunlock", True),
        ("10000", "456", "export", True),
        ("20002", "456", "cron", False),
        ("20002", "456", "2fa", False),
        ("10000", "999", "cron", False),
        ("10000", "999", "help", False),
        ("10000", "999", "reboot", False),
        ("10000", "999", "2fa", False),
        ("10000", "999", "webunlock", False),
        ("20002", "456", "webunlock", False),
    ],
)
def test_identity_scene_level_matrix(registered, user_id, group_id, name, expected):
    assert (
        command_levels.command_allowed(_event(user_id, group_id), registered[name])
        is expected
    )


@pytest.mark.parametrize("name", sorted(LOW_READ_ONLY))
def test_ordinary_user_in_allowed_group_can_use_low_read_only(registered, name):
    assert command_levels.command_allowed(_event("20002", "456"), registered[name])


@pytest.mark.parametrize(
    ("group_id", "min_level", "read_only", "expected"),
    [
        ("456", "low", True, True),
        ("456", "low", False, False),
        ("456", "medium", True, False),
        ("456", "medium", False, False),
        ("456", "high", True, False),
        ("999", "low", True, False),
        (None, "low", True, False),
    ],
)
def test_ordinary_member_command_scope_is_low_readonly_allowed_group(
    registered, monkeypatch, group_id, min_level, read_only, expected
):
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
    assert (
        command_levels.action_allowed(_event("20002", group_id), min_level, read_only)
        is expected
    )


def test_ordinary_member_non_numeric_identity_has_no_commands(registered):
    assert not command_levels.command_allowed(
        _event("cron:j1", "456"), registered["help"]
    )


def test_superuser_level_comes_from_env(registered, monkeypatch):
    event = _event("10000", None)
    for level in ("low", "medium", "high"):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", level)
        assert command_levels.effective_level(event) == level
    assert command_levels.effective_level(_event("20002", "456")) is None


@pytest.mark.parametrize(
    ("level", "name"),
    [
        ("low", "reboot"),
        ("low", "2fa"),
        ("low", "cron"),
        ("low", "export"),
        ("low", "openclaw"),
    ],
)
def test_superuser_below_required_level_is_rejected(
    registered, monkeypatch, level, name
):
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", level)
    assert not command_levels.command_allowed(_event("10000", None), registered[name])


def test_superuser_medium_can_get_2fa_in_private(registered, monkeypatch):
    """2FA 只给 superuser 私聊用，不应被 high 门槛误挡（默认权限是 medium）。"""
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
    assert registered["2fa"].min_level == command_levels.MEDIUM
    assert command_levels.command_allowed(_event("10000", None), registered["2fa"])


def test_former_high_commands_allowed_at_medium(registered, monkeypatch):
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
    for name in MEDIUM_WRITE_COMMANDS - {"skill"}:
        assert command_levels.command_allowed(_event("10000", None), registered[name])
        assert command_levels.command_allowed(_event("10000", "456"), registered[name])
    assert command_levels.command_allowed(_event("10000", None), registered["skill"])
    assert not command_levels.command_allowed(
        _event("10000", "456"), registered["skill"]
    )


def test_group_write_commands_follow_real_level(registered, monkeypatch):
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
    for name in ("export", "cron", "openclaw"):
        assert command_levels.command_allowed(_event("10000", "456"), registered[name])
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
    for name in ("export", "cron", "openclaw"):
        assert command_levels.command_allowed(_event("10000", "456"), registered[name])


def test_group_cron_at_medium_keeps_identity_and_group_gates(registered, monkeypatch):
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
    assert not command_levels.command_allowed(
        _event("20002", "456"), registered["cron"]
    )
    assert not command_levels.command_allowed(
        _event("10000", "999"), registered["cron"]
    )


def test_private_only_commands_stay_private_at_medium(registered, monkeypatch):
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
    for name in ("2fa", "skill"):
        assert not command_levels.command_allowed(
            _event("10000", "456"), registered[name]
        )
        assert command_levels.command_allowed(_event("10000", None), registered[name])


def test_group_write_keeps_identity_and_group_gates(registered, monkeypatch):
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
    assert not command_levels.command_allowed(
        _event("20002", "456"), registered["export"]
    )
    assert not command_levels.command_allowed(
        _event("10000", "999"), registered["export"]
    )


def test_group_high_read_only_is_allowed(registered, monkeypatch):
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
    spec = command_levels.CommandSpec("high-readonly", "high", True)
    assert command_levels.command_allowed(_event("10000", "456"), spec)
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
    assert not command_levels.command_allowed(_event("10000", "456"), spec)


@pytest.mark.asyncio
async def test_webunlock_handler_clears_lockouts_and_checks_admin(
    registered, monkeypatch
):
    from plugins.qq_agent_adapter import admin_general, web_state

    web_state._login_fails.clear()
    web_state._login_lock_notified.clear()
    web_state._login_fails["10.0.0.1"] = [1, 2, 3, 4, 5]
    web_state._login_lock_notified.add("10.0.0.1")
    finished = []

    async def finish(message=None):
        finished.append(message)
        raise FinishedException(message)

    monkeypatch.setattr(admin_general.webunlock_cmd, "finish", finish)
    monkeypatch.setattr(admin_general, "is_superuser", lambda uid: uid == "10000")
    try:
        with pytest.raises(FinishedException):
            await admin_general.handle_webunlock(_event("20002", "456"))
        assert finished[-1] == "只有管理员能解锁 web 登录。"
        assert "10.0.0.1" in web_state._login_fails
        with pytest.raises(FinishedException):
            await admin_general.handle_webunlock(_event("10000", None))
        assert "已清除 1 个 IP" in finished[-1]
        assert not web_state._login_fails
        assert not web_state._login_lock_notified
    finally:
        web_state._login_fails.clear()
        web_state._login_lock_notified.clear()


@pytest.mark.asyncio
async def test_ordinary_member_low_readonly_reaches_handler(registered, monkeypatch):
    from plugins.qq_agent_adapter import admin_general, help_menu, help_render

    finished = []

    async def finish(message=None):
        finished.append(message)
        raise FinishedException(message)

    monkeypatch.setattr(admin_general.help_cmd, "finish", finish)
    monkeypatch.setattr(help_menu, "sections_for", lambda event: ())
    monkeypatch.setattr(help_menu, "render_text", lambda event: "menu")
    monkeypatch.setattr(help_render, "render_help_image", lambda *a, **k: None)
    guarded = admin_general.help_cmd.handlers[-1].call
    with pytest.raises(FinishedException):
        await guarded(_event("20002", "456"))
    assert finished == ["menu"]


@pytest.mark.asyncio
async def test_superuser_low_never_reaches_medium_handler(registered, monkeypatch):
    from plugins.qq_agent_adapter import reboot

    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "low")
    scheduled = []
    monkeypatch.setattr(reboot, "schedule_reboot", lambda *a, **k: scheduled.append(a))

    async def finish(message=None):
        raise FinishedException(message)

    monkeypatch.setattr(reboot.reboot_cmd, "finish", finish)
    guarded = reboot.reboot_cmd.handlers[-1].call
    with pytest.raises(FinishedException):
        await guarded(_event("10000", None))
    assert not scheduled


@pytest.mark.asyncio
async def test_low_level_never_reaches_side_effect_handler(monkeypatch):
    class FakeMatcher:
        def __init__(self):
            self.type = "message"
            self.registered = []

        def handle(self, callback=None):
            if callback is None:
                return lambda fn: self.handle(fn)
            self.registered.append(callback)
            return callback

        async def finish(self, message=None):
            raise FinishedException(message)

    fake = FakeMatcher()
    monkeypatch.setattr(command_levels, "_nonebot_on_command", lambda *a, **k: fake)
    monkeypatch.setattr(command_levels, "REGISTRY", {})
    matcher = command_levels.on_command(
        "guardtest", min_level="medium", read_only=False, priority=5, block=True
    )
    reached = []

    @matcher.handle()
    async def handler(event):
        reached.append(event)

    assert handler.__name__ == "handler"  # 模块级名字仍是原始 handler
    with pytest.raises(FinishedException):
        await fake.registered[0](_event("20002", "456"))
    assert not reached


def test_non_whitelisted_group_superuser_is_rejected(registered):
    assert not command_levels.command_allowed(
        _event("10000", "999"), registered["reboot"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("user_id", "group_id", "name", "expect_silent"),
    [
        ("20002", "456", "reboot", True),
        ("20002", "456", "reset", True),
        ("20002", "999", "help", True),
        ("10000", "999", "reboot", False),
    ],
)
async def test_denied_slash_command_reply_scope(
    registered, monkeypatch, caplog, user_id, group_id, name, expect_silent
):
    """群友越权使用 / 命令静默（只留日志）；superuser 自身被拒仍提示。"""
    from plugins.qq_agent_adapter import reboot

    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
    if name == "reboot":
        matcher = reboot.reboot_cmd
        called = []
        monkeypatch.setattr(reboot, "schedule_reboot", lambda *a, **k: called.append(a))
    else:
        from plugins.qq_agent_adapter import admin_general

        matcher = admin_general.reset
        called = []
        monkeypatch.setattr(
            admin_general,
            "is_superuser",
            lambda uid: (_ for _ in ()).throw(AssertionError("不应进入 handler")),
        )

    finished = []

    async def finish(message=None):
        finished.append(message)
        raise FinishedException(message)

    monkeypatch.setattr(matcher, "finish", finish)
    guarded = matcher.handlers[-1].call
    with caplog.at_level(logging.WARNING, logger="plugins.qq_agent_adapter.acl"):
        with pytest.raises(FinishedException):
            await guarded(_event(user_id, group_id))
    assert not called
    if expect_silent:
        assert finished == [None]
        assert "静默" in caplog.text
        assert user_id in caplog.text
    else:
        assert finished == [command_levels.DENY_MESSAGE]


@pytest.mark.parametrize(
    ("user_id", "group_id", "level", "read_only", "expected"),
    [
        ("10000", None, "medium", False, True),
        ("10000", None, "high", False, True),
        ("10000", "456", "medium", False, True),
        ("10000", "456", "high", False, True),
        ("10000", "999", "medium", False, False),
        ("10000", None, "low", False, False),
        ("10000", "456", "low", False, False),
        ("20002", "456", "high", False, False),
        ("20002", None, "high", False, False),
        ("10000", "456", "high", True, True),
    ],
)
def test_action_allowed_shared_write_policy(
    registered, monkeypatch, user_id, group_id, level, read_only, expected
):
    """自然语言写确认与 min_level=medium 的 on_command 使用同一判据。"""
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", level)
    assert (
        command_levels.action_allowed(_event(user_id, group_id), "medium", read_only)
        is expected
    )


def test_action_allowed_high_write_in_group_follows_real_level(registered, monkeypatch):
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
    assert command_levels.action_allowed(_event("10000", "456"), "high", False)
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
    assert not command_levels.action_allowed(_event("10000", "456"), "high", False)
    assert not command_levels.action_allowed(_event("20002", "456"), "high", False)


def test_action_allowed_rejects_unknown_level(registered):
    assert not command_levels.action_allowed(_event("10000", None), "root", False)


def test_help_availability_matches_execution(registered):
    from plugins.qq_agent_adapter import help_menu

    ordinary = help_menu.render_text(_event("20002", "456"))
    assert "[可用] /help" in ordinary
    assert "[可用] /status" in ordinary
    assert "[不可用] /reboot" in ordinary
    assert "本菜单" in ordinary
    assert "重启 bot" not in ordinary
    assert "web 登录验证码" not in ordinary
    assert "导出当前会话" not in ordinary

    admin = help_menu.render_text(_event("10000", None))
    assert "[可用] /reboot" in admin
    assert "[可用] /2fa" in admin
    assert "web 登录验证码" in admin

    group_admin = help_menu.render_text(_event("10000", "456"))
    assert "[可用] /help" in group_admin
    assert "[可用] /reboot" in group_admin
    assert "[不可用] /2fa" in group_admin
    assert "web 登录验证码" not in group_admin

    outsider = help_menu.render_text(_event("10000", "999"))
    assert "[不可用] /help" in outsider
    assert "[不可用] /reboot" in outsider
    assert "重启 bot" not in outsider


@pytest.mark.asyncio
async def test_trusted_cron_keeps_identity_and_data_separate(registered, monkeypatch):
    """门禁只按事件身份判定；cron 数据身份仍由 owner=uid 单独传入。"""
    from plugins.qq_agent_adapter import cron_cmd

    seen = {}

    def run_action(action, rest, *, owner):
        seen["owner"] = owner
        return "ok"

    monkeypatch.setattr(cron_cmd, "run_cron_action", run_action)

    async def finish(message=None):
        raise FinishedException(message)

    monkeypatch.setattr(cron_cmd.cron_cmd, "finish", finish)
    guarded = cron_cmd.cron_cmd.handlers[-1].call
    with pytest.raises(FinishedException):
        await guarded(_event("10000", None))
    assert seen["owner"] == "10000"
