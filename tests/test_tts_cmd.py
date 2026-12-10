"""/tts 命令：解析、权限、自消息过滤、两键原子写入与动态注册边界。"""

from __future__ import annotations

import importlib
import os
from types import SimpleNamespace

import pytest
from nonebot.exception import FinishedException

from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry
from plugins.qq_agent_adapter import config_write as cw

ENABLED = "AGENT_TTS_ENABLED"
PROBABILITY = "AGENT_TTS_VOICE_PROBABILITY"
SKILL = "text_to_speech"
INITIAL_ENV = f"KEEP=yes\n{ENABLED}=false\n{PROBABILITY}=0\n"


@pytest.fixture(scope="module")
def nb_driver():
    import nonebot

    nonebot.init(_env_file=None, superusers={"10000"})
    from nonebot import get_driver

    return get_driver()


@pytest.fixture(scope="module")
def mod(nb_driver):
    # 模块级命令注册不能以 enabled 为前提：关掉开关也必须能导入。
    old = os.environ.get(ENABLED)
    os.environ[ENABLED] = "0"
    try:
        return importlib.import_module("plugins.qq_agent_adapter.tts_cmd")
    finally:
        if old is None:
            os.environ.pop(ENABLED, None)
        else:
            os.environ[ENABLED] = old


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(INITIAL_ENV, encoding="utf-8")
    monkeypatch.setenv("AGENT_ENV_FILE", str(env_file))
    monkeypatch.setenv("AGENT_WEB_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv(ENABLED, "false")
    monkeypatch.setenv(PROBABILITY, "0")

    from agentcore.diagnostics import clear

    clear()
    yield env_file
    clear()


class _Event:
    def __init__(self, text, *, user_id="10000", self_id=1, group_id=None):
        self.text = text
        self.user_id = user_id
        self.self_id = self_id
        self.group_id = group_id

    def get_message(self):
        return self.text

    def get_user_id(self):
        return self.user_id


class _FakeRoute:
    SKILL_NAME = SKILL

    def __init__(self, *, missing=(), register_result=True):
        self.missing = list(missing)
        self.register_result = register_result
        self.register_calls = []
        self.unregister_calls = []

    def _missing_deps(self):
        return list(self.missing)

    @staticmethod
    def is_builtin_tts_skill(skill):
        return bool(getattr(skill, "builtin_tts", False))

    def register_tts_skill(self, registry):
        self.register_calls.append(registry)
        if not self.register_result or registry.skills.get(SKILL) is not None:
            return False

        @registry.register(
            SKILL,
            "builtin tts",
            {"type": "object", "properties": {}},
            permission="restricted",
            sessions="all",
        )
        async def builtin():
            return "ok"

        registry.skills[SKILL].builtin_tts = True
        return True

    def unregister_tts_skill(self, registry):
        self.unregister_calls.append(registry)
        skill = registry.skills.get(SKILL)
        if skill is None or not self.is_builtin_tts_skill(skill):
            return False
        registry.skills.pop(SKILL, None)
        return True


@pytest.fixture
def runtime(mod, monkeypatch):
    import plugins.qq_agent_adapter as package

    route = _FakeRoute()
    checker = PermissionChecker(group_skills={"456": {"other_skill"}})
    registry = SkillRegistry(checker)
    monkeypatch.setattr(package, "tts_route", route)
    monkeypatch.setattr(mod, "_live_registry", lambda: registry)

    def merge(groups):
        merged = {group: set(skills) for group, skills in groups.items()}
        merged.setdefault("456", set()).add(SKILL)
        return merged

    monkeypatch.setattr(package, "_merge_tts_group_grants", merge)
    return SimpleNamespace(
        package=package,
        route=route,
        checker=checker,
        registry=registry,
    )


async def _run_handler(mod, monkeypatch, event, *, allowed=True, superuser=True):
    import plugins.qq_agent_adapter.acl as acl

    sent = []
    monkeypatch.setattr(mod, "is_allowed", lambda _event: allowed)
    monkeypatch.setattr(mod, "is_superuser", lambda _uid: superuser)
    monkeypatch.setattr(acl, "is_blocked", lambda _event: False)

    async def finish(message=None, **_kwargs):
        sent.append(str(message))
        raise FinishedException()

    monkeypatch.setattr(mod.tts_cmd, "finish", finish)
    with pytest.raises(FinishedException):
        await mod.handle_tts_cmd(event)
    return sent


class TestParse:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("", None),
            ("   ", None),
            ("/tts", None),
            ("on", 100),
            ("/tts ON", 100),
            ("off", 0),
            ("/tts OFF", 0),
            ("0", 0),
            ("1", 1),
            ("100", 100),
            ("tts 42", 42),
            ("/tts 温度 35", 35),
            ("temp 0", 0),
            ("/tts TEMP 100", 100),
        ],
    )
    def test_valid_forms(self, mod, raw, expected):
        assert mod.parse_tts_cmd(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "-1",
            "101",
            "1000",
            "1.5",
            "1_0",
            "１２",
            "on now",
            "温度",
            "温度 101",
            "temp x",
            "/tts 1 2",
            "ttsx",
        ],
    )
    def test_invalid_forms(self, mod, raw):
        with pytest.raises(ValueError):
            mod.parse_tts_cmd(raw)


class TestCommandGate:
    def test_rule_is_shared_self_filter_and_command_is_module_level(self, mod):
        names = {
            getattr(getattr(checker, "call", None), "__name__", "")
            or type(checker).__name__
            for checker in mod.tts_cmd.rule.checkers
        }
        assert "_not_self_message" in names
        assert mod.tts_cmd.priority == 5
        assert mod.tts_cmd.block is True
        assert mod._not_self_message(_Event("/tts", user_id="1", self_id=1)) is False
        assert mod._not_self_message(_Event("/tts", user_id="10000", self_id=1)) is True

    @pytest.mark.asyncio
    async def test_acl_denied_does_not_touch_config(self, mod, monkeypatch):
        sent = await _run_handler(
            mod, monkeypatch, _Event("/tts on", user_id="123"), allowed=False
        )
        assert sent == ["无权限"]
        assert os.environ[ENABLED] == "false"

    @pytest.mark.asyncio
    async def test_non_superuser_rejected_even_when_acl_allows(self, mod, monkeypatch):
        sent = await _run_handler(
            mod, monkeypatch, _Event("/tts on", user_id="123"), superuser=False
        )
        assert sent == ["仅管理员可管理语音合成。"]
        assert os.environ[ENABLED] == "false"

    @pytest.mark.asyncio
    async def test_invalid_argument_returns_usage_without_echoing_input(
        self, mod, monkeypatch
    ):
        def boom(*_args, **_kwargs):
            raise AssertionError("非法参数不应触发写入")

        monkeypatch.setattr(mod, "set_probability", boom)
        sent = await _run_handler(mod, monkeypatch, _Event("/tts 101"))
        assert len(sent) == 1
        assert "用法" in sent[0]
        assert "0=关闭" in sent[0] and "100=每轮语音" in sent[0]
        assert "101" not in sent[0]

    @pytest.mark.asyncio
    async def test_no_argument_only_shows_status(self, mod, monkeypatch):
        monkeypatch.setattr(mod, "describe_status", lambda: "当前状态")

        def boom(*_args, **_kwargs):
            raise AssertionError("查看状态不应触发写入")

        monkeypatch.setattr(mod, "set_probability", boom)
        sent = await _run_handler(mod, monkeypatch, _Event("/tts"))
        assert sent == ["当前状态"]

    def test_status_reports_probability_and_endpoints_meaning(self, mod, monkeypatch):
        import agentcore.tts as tts

        monkeypatch.setattr(
            tts,
            "load_config",
            lambda: SimpleNamespace(enabled=True, voice_probability=35),
        )
        text = mod.describe_status()
        assert "开启" in text and "35" in text
        assert "0=关闭" in text and "100=每轮语音" in text


class TestPersistence:
    def test_enable_writes_both_keys_registers_and_audits(
        self, mod, runtime, isolated_env
    ):
        assert mod.set_probability(35, by_uid="10000").startswith("已开启")
        text = isolated_env.read_text(encoding="utf-8")
        assert cw.parse_env_value(text, ENABLED) == "true"
        assert cw.parse_env_value(text, PROBABILITY) == "35"
        assert cw.parse_env_value(text, "KEEP") == "yes"
        assert os.environ[ENABLED] == "true"
        assert os.environ[PROBABILITY] == "35"
        assert SKILL in runtime.registry.skills
        assert runtime.checker.group_skills["456"] == {"other_skill", SKILL}
        assert runtime.route.register_calls == [runtime.registry]

        from agentcore.diagnostics import recent

        events = [event for event in recent() if event["kind"] == "config_write"]
        assert {event["key"] for event in events} == {ENABLED, PROBABILITY}
        assert len(events) == 2
        assert all(event["by"] == "qq:10000" for event in events)
        assert all(event["mode"] == "qq-tts" for event in events)
        assert all("text" not in event for event in events)

    def test_disable_unregisters_and_removes_only_tts_grant(
        self, mod, runtime, isolated_env
    ):
        isolated_env.write_text(
            f"KEEP=yes\n{ENABLED}=true\n{PROBABILITY}=35\n", encoding="utf-8"
        )
        os.environ[ENABLED] = "true"
        os.environ[PROBABILITY] = "35"
        runtime.route.register_tts_skill(runtime.registry)
        runtime.checker.group_skills["456"].add(SKILL)

        assert mod.set_probability(0, by_uid="10000").startswith("已关闭")
        text = isolated_env.read_text(encoding="utf-8")
        assert cw.parse_env_value(text, ENABLED) == "false"
        assert cw.parse_env_value(text, PROBABILITY) == "0"
        assert os.environ[ENABLED] == "false"
        assert os.environ[PROBABILITY] == "0"
        assert SKILL not in runtime.registry.skills
        assert runtime.route.unregister_calls == [runtime.registry]
        assert runtime.checker.group_skills["456"] == {"other_skill"}

    def test_second_write_failure_restores_file_and_environ(
        self, mod, runtime, isolated_env, monkeypatch
    ):
        original_write = cw.write_env_key
        calls = 0

        def fail_second(spec, file_text):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise cw.EnvWriteError("simulated second write failure")
            return original_write(spec, file_text)

        monkeypatch.setattr(cw, "write_env_key", fail_second)
        with pytest.raises(mod.TTSCommandError, match="写入失败"):
            mod.set_probability(35, by_uid="10000")

        assert calls == 2
        assert isolated_env.read_text(encoding="utf-8") == INITIAL_ENV
        assert os.environ[ENABLED] == "false"
        assert os.environ[PROBABILITY] == "0"
        assert SKILL not in runtime.registry.skills
        assert runtime.route.register_calls == []
        assert runtime.checker.group_skills == {"456": {"other_skill"}}

    def test_rollback_removes_keys_that_were_previously_absent(
        self, mod, runtime, isolated_env, monkeypatch
    ):
        isolated_env.write_text("KEEP=yes\n", encoding="utf-8")
        monkeypatch.delenv(ENABLED, raising=False)
        monkeypatch.delenv(PROBABILITY, raising=False)
        original_write = cw.write_env_key
        calls = 0

        def fail_second(spec, file_text):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise cw.EnvWriteError("simulated second write failure")
            return original_write(spec, file_text)

        monkeypatch.setattr(cw, "write_env_key", fail_second)
        with pytest.raises(mod.TTSCommandError, match="写入失败"):
            mod.set_probability(35, by_uid="10000")

        assert isolated_env.read_text(encoding="utf-8") == "KEEP=yes\n"
        assert ENABLED not in os.environ
        assert PROBABILITY not in os.environ

    def test_runtime_sync_failure_also_rolls_back_both_keys(
        self, mod, runtime, isolated_env, monkeypatch
    ):
        original_apply = cw.apply_runtime
        calls = 0

        def fail_second(spec, normalized, file_text):
            nonlocal calls
            calls += 1
            result = original_apply(spec, normalized, file_text)
            if calls == 2:
                raise RuntimeError("simulated runtime failure")
            return result

        monkeypatch.setattr(cw, "apply_runtime", fail_second)
        with pytest.raises(mod.TTSCommandError, match="写入失败"):
            mod.set_probability(35, by_uid="10000")

        assert isolated_env.read_text(encoding="utf-8") == INITIAL_ENV
        assert os.environ[ENABLED] == "false"
        assert os.environ[PROBABILITY] == "0"
        assert SKILL not in runtime.registry.skills

    def test_duplicate_key_is_rejected_before_any_write(
        self, mod, runtime, isolated_env, monkeypatch
    ):
        duplicated = f"{ENABLED}=false\n{PROBABILITY}=0\n{PROBABILITY}=10\n"
        isolated_env.write_text(duplicated, encoding="utf-8")

        def boom(*_args, **_kwargs):
            raise AssertionError("预检失败时不应调用写盘")

        monkeypatch.setattr(cw, "write_env_key", boom)
        with pytest.raises(mod.TTSCommandError, match="duplicate_key_lines"):
            mod.set_probability(35, by_uid="10000")
        assert isolated_env.read_text(encoding="utf-8") == duplicated
        assert runtime.route.register_calls == []

    def test_registration_failure_rolls_back_config(self, mod, runtime, isolated_env):
        runtime.route.register_result = False
        with pytest.raises(mod.TTSCommandError, match="注册失败"):
            mod.set_probability(35, by_uid="10000")
        assert isolated_env.read_text(encoding="utf-8") == INITIAL_ENV
        assert os.environ[ENABLED] == "false"
        assert os.environ[PROBABILITY] == "0"
        assert SKILL not in runtime.registry.skills

    def test_existing_builtin_is_kept_and_group_grants_are_refreshed(
        self, mod, runtime, isolated_env
    ):
        runtime.route.register_tts_skill(runtime.registry)
        original = runtime.registry.skills[SKILL]
        runtime.checker.group_skills["456"] = {"other_skill"}
        runtime.route.register_calls.clear()

        mod.set_probability(50, by_uid="10000")
        assert runtime.registry.skills[SKILL] is original
        assert runtime.route.register_calls == []
        assert runtime.checker.group_skills["456"] == {"other_skill", SKILL}
        assert (
            cw.parse_env_value(isolated_env.read_text(encoding="utf-8"), PROBABILITY)
            == "50"
        )


class TestEnablePreflight:
    def test_missing_dependencies_reject_without_writing(
        self, mod, runtime, isolated_env
    ):
        runtime.route.missing = ["ffmpeg 不在 PATH", "provider 配置不完整"]
        with pytest.raises(mod.TTSCommandError, match="ffmpeg.*provider"):
            mod.set_probability(35, by_uid="10000")
        assert isolated_env.read_text(encoding="utf-8") == INITIAL_ENV
        assert os.environ[ENABLED] == "false"
        assert runtime.route.register_calls == []

    def test_custom_same_name_skill_is_never_adopted(self, mod, runtime, isolated_env):
        @runtime.registry.register(
            SKILL, "custom", {"type": "object", "properties": {}}
        )
        async def custom():
            return "custom"

        original = runtime.registry.skills[SKILL]
        with pytest.raises(mod.TTSCommandError, match="非内置技能占用"):
            mod.set_probability(35, by_uid="10000")
        assert isolated_env.read_text(encoding="utf-8") == INITIAL_ENV
        assert runtime.registry.skills[SKILL] is original
        assert runtime.registry.skills[SKILL].handler is custom
        assert runtime.route.register_calls == []
        assert runtime.checker.group_skills == {"456": {"other_skill"}}

    def test_disable_keeps_custom_same_name_skill_and_its_group_grant(
        self, mod, runtime, isolated_env
    ):
        @runtime.registry.register(
            SKILL,
            "custom",
            {"type": "object", "properties": {}},
            permission="restricted",
        )
        async def custom():
            return "custom"

        original = runtime.registry.skills[SKILL]
        runtime.checker.group_skills["456"].add(SKILL)

        assert mod.set_probability(0, by_uid="10000").startswith("已关闭")
        assert runtime.registry.skills[SKILL] is original
        assert runtime.registry.skills[SKILL].handler is custom
        assert runtime.checker.group_skills["456"] == {"other_skill", SKILL}

    def test_enable_lazily_imports_and_sets_package_route(
        self, mod, runtime, isolated_env, monkeypatch
    ):
        runtime.package.tts_route = None
        real_import = importlib.import_module

        def import_module(name, *args, **kwargs):
            if name == "plugins.qq_agent_adapter.tts_route":
                return runtime.route
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(mod.importlib, "import_module", import_module)
        mod.set_probability(100, by_uid="10000")
        assert runtime.package.tts_route is runtime.route
        assert SKILL in runtime.registry.skills
        assert (
            cw.parse_env_value(isolated_env.read_text(encoding="utf-8"), PROBABILITY)
            == "100"
        )


class TestRegistryResolution:
    def test_prefers_driver_engine_registry(self, mod, monkeypatch):
        expected = SkillRegistry()
        driver = SimpleNamespace(_agent_engine=SimpleNamespace(skills=expected))
        monkeypatch.setattr(mod, "_get_driver", lambda: driver)
        assert mod._live_registry() is expected

    def test_falls_back_to_module_singleton(self, mod, monkeypatch):
        expected = SkillRegistry()
        real_import = importlib.import_module

        def import_module(name, *args, **kwargs):
            if name == "agentcore.skills.registry":
                return SimpleNamespace(registry=expected)
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(mod, "_get_driver", lambda: SimpleNamespace())
        monkeypatch.setattr(mod.importlib, "import_module", import_module)
        assert mod._live_registry() is expected
