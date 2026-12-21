"""TTS skill 条件注册、独立群白名单、私聊 ACL 与 cron 拒绝。"""

from __future__ import annotations

import importlib
from dataclasses import replace
from pathlib import Path

import pytest

from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry
from agentcore.tts.config import TTSConfig
from agentcore.tts.service import TTSResult

tr = importlib.import_module("plugins.qq_agent_adapter.tts_route")


def _config(tmp_path: Path, **changes) -> TTSConfig:
    base = TTSConfig(
        enabled=True,
        base_url="https://tts.example.test/v1",
        api_key="test-tts-key",
        model="stepaudio-2.5-tts",
        voice="wenrounvsheng",
        voice_probability=0,
        max_chars=300,
        account_cooldown=10,
        user_cooldown=30,
        group_daily_chars=3000,
        global_daily_chars=10000,
        provider_timeout=30,
        deadline=60,
        max_audio_bytes=5 * 1024 * 1024,
        allowed_groups=frozenset({"456"}),
        usage_file=str(tmp_path / "usage.json"),
    )
    return replace(base, **changes)


class _FakeService:
    def __init__(self):
        self.calls = []

    async def speak(self, text, **kwargs):
        self.calls.append({"text": text, **kwargs})
        return TTSResult("ok", "语音已发送。")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in (
        "AGENT_TTS_ENABLED",
        "AGENT_TTS_VOICE_PROBABILITY",
        "AGENT_TTS_ALLOWED_GROUPS",
        "NAPCAT_HTTP_URL",
    ):
        monkeypatch.delenv(key, raising=False)


class TestRegistration:
    def test_disabled_by_default_does_not_register(self, monkeypatch, tmp_path):
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path, enabled=False))
        registry = SkillRegistry()
        assert tr.register_tts_skill(registry) is False
        assert tr.SKILL_NAME not in registry.skills

    def test_missing_dependencies_do_not_register(self, monkeypatch, tmp_path):
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path))
        monkeypatch.setattr(tr, "_missing_deps", lambda: ["ffmpeg 不在 PATH"])
        registry = SkillRegistry()
        assert tr.register_tts_skill(registry) is False
        assert tr.SKILL_NAME not in registry.skills

    def test_duplicate_name_is_not_overwritten(self, monkeypatch, tmp_path):
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path))
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        registry = SkillRegistry()

        @registry.register(
            tr.SKILL_NAME, "custom", {"type": "object", "properties": {}}
        )
        async def custom():
            return "custom"

        original = registry.skills[tr.SKILL_NAME]
        assert tr.register_tts_skill(registry) is False
        assert registry.skills[tr.SKILL_NAME] is original
        assert registry.skills[tr.SKILL_NAME].handler is custom

    def test_schema_only_exposes_text_and_is_group_visible(self, monkeypatch, tmp_path):
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path))
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        registry = SkillRegistry()
        assert tr.register_tts_skill(registry) is True
        skill = registry.skills[tr.SKILL_NAME]
        assert skill.permission == "restricted"
        assert skill.sessions == "all"
        assert set(skill.params_schema["properties"]) == {"text"}
        assert skill.params_schema["required"] == ["text"]
        assert skill.params_schema["additionalProperties"] is False
        assert "不要复述正文" in skill.description

    def test_missing_deps_reports_each_reason(self, monkeypatch, tmp_path):
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path, api_key=""))
        monkeypatch.setattr(tr, "silk_available", lambda: (False, "ffmpeg 不在 PATH"))
        monkeypatch.setattr(tr, "http_configured", lambda: False)
        missing = tr._missing_deps()
        assert any("ffmpeg" in item for item in missing)
        assert any("NAPCAT_HTTP_URL" in item for item in missing)
        assert any("provider" in item for item in missing)


class TestAcl:
    @staticmethod
    def _registry(service, monkeypatch, *, superusers=None, allowed_groups=None):
        monkeypatch.setattr(tr, "get_tts_service", lambda: service)
        monkeypatch.setattr(
            tr, "is_superuser_id", lambda uid: uid in (superusers or set())
        )
        checker = PermissionChecker(
            superusers=set(superusers or set()),
            allowed_groups=set(allowed_groups or set()),
        )
        registry = SkillRegistry(checker)
        tr.register_tts_skill(registry)
        return registry

    @pytest.mark.asyncio
    async def test_allowed_group_can_execute(self, monkeypatch, tmp_path):
        service = _FakeService()
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path))
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        registry = self._registry(
            service,
            monkeypatch,
            superusers={"123"},
            allowed_groups={"456"},
        )
        result = await registry.execute(
            tr.SKILL_NAME, user_id="123", group_id="456", text="你好"
        )
        assert result == "ok: 语音已发送。"
        assert service.calls == [
            {
                "text": "你好",
                "user_id": "123",
                "group_id": "456",
                "config": _config(tmp_path),
            }
        ]

    @pytest.mark.asyncio
    async def test_group_grant_cannot_open_restricted_for_non_superuser(
        self, monkeypatch, tmp_path
    ):
        service = _FakeService()
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path))
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        registry = self._registry(service, monkeypatch, allowed_groups={"456"})
        result = await registry.execute(
            tr.SKILL_NAME, user_id="123", group_id="456", text="你好"
        )
        assert result == "Error: unknown skill text_to_speech"
        assert service.calls == []

    @pytest.mark.asyncio
    async def test_private_superuser_can_execute(self, monkeypatch, tmp_path):
        service = _FakeService()
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path))
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        registry = self._registry(service, monkeypatch, superusers={"123"})
        result = await registry.execute(tr.SKILL_NAME, user_id="123", text="你好")
        assert result == "ok: 语音已发送。"
        assert service.calls[0]["group_id"] is None

    @pytest.mark.asyncio
    async def test_private_non_superuser_is_unknown_and_never_calls_service(
        self, monkeypatch, tmp_path
    ):
        service = _FakeService()
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path))
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        registry = self._registry(service, monkeypatch)
        result = await registry.execute(tr.SKILL_NAME, user_id="123", text="你好")
        assert result == "Error: unknown skill text_to_speech"
        assert service.calls == []

    @pytest.mark.asyncio
    async def test_handler_itself_rejects_private_non_superuser(
        self, monkeypatch, tmp_path
    ):
        """registry 之外再锁一次 handler 纵深防御，避免 ACL 变异被外层测试掩盖。"""
        service = _FakeService()
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path))
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        registry = self._registry(service, monkeypatch)
        result = await registry.skills[tr.SKILL_NAME].handler(
            text="你好", user_id="123", group_id=""
        )
        assert result.startswith("rejected:")
        assert service.calls == []

    @pytest.mark.asyncio
    async def test_group_not_in_independent_allowlist_is_rejected_even_for_superuser(
        self, monkeypatch, tmp_path
    ):
        service = _FakeService()
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path))
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        registry = self._registry(
            service, monkeypatch, superusers={"123"}, allowed_groups={"789"}
        )
        result = await registry.execute(
            tr.SKILL_NAME, user_id="123", group_id="789", text="你好"
        )
        assert result.startswith("rejected:")
        assert service.calls == []

    @pytest.mark.asyncio
    async def test_empty_group_allowlist_rejects_all_groups(
        self, monkeypatch, tmp_path
    ):
        service = _FakeService()
        cfg = _config(tmp_path, allowed_groups=frozenset())
        monkeypatch.setattr(tr, "load_config", lambda: cfg)
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        registry = self._registry(
            service, monkeypatch, superusers={"123"}, allowed_groups={"456"}
        )
        result = await registry.execute(
            tr.SKILL_NAME, user_id="123", group_id="456", text="你好"
        )
        assert result.startswith("rejected:")
        assert service.calls == []

    @pytest.mark.asyncio
    async def test_trusted_cron_is_still_rejected_by_data_identity(
        self, monkeypatch, tmp_path
    ):
        service = _FakeService()
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path))
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        registry = self._registry(
            service,
            monkeypatch,
            superusers={"123"},
            allowed_groups={"456"},
        )
        result = await registry.execute(
            tr.SKILL_NAME,
            user_id="cron:job-1",
            group_id="456",
            perm_user_id="123",
            text="你好",
        )
        assert result == "rejected: 定时任务不能调用语音合成。"
        assert service.calls == []


class TestAutoReply:
    @staticmethod
    def _payload(group_id=None):
        return {"user_id": "123", "group_id": group_id, "self_id": "10001"}

    @pytest.mark.asyncio
    async def test_probability_zero_never_speaks(self, monkeypatch, tmp_path):
        service = _FakeService()
        monkeypatch.setattr(
            tr, "load_config", lambda: _config(tmp_path, voice_probability=0)
        )
        monkeypatch.setattr(tr, "get_tts_service", lambda: service)
        monkeypatch.setattr(tr, "is_superuser_id", lambda uid: True)
        assert await tr.maybe_speak_reply(self._payload(), "你好") is None
        assert service.calls == []

    @pytest.mark.asyncio
    async def test_probability_one_speaks_only_reply(self, monkeypatch, tmp_path):
        service = _FakeService()
        monkeypatch.setattr(
            tr, "load_config", lambda: _config(tmp_path, voice_probability=100)
        )
        monkeypatch.setattr(tr, "get_tts_service", lambda: service)
        monkeypatch.setattr(tr, "is_superuser_id", lambda uid: True)
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        result = await tr.maybe_speak_reply(self._payload(), "你好")
        assert result is not None and result.status == "ok"
        assert service.calls[0]["text"] == "你好"

    @pytest.mark.asyncio
    async def test_group_allowlist_and_private_superuser_are_enforced(
        self, monkeypatch, tmp_path
    ):
        service = _FakeService()
        monkeypatch.setattr(
            tr, "load_config", lambda: _config(tmp_path, voice_probability=100)
        )
        monkeypatch.setattr(tr, "get_tts_service", lambda: service)
        monkeypatch.setattr(tr, "is_superuser_id", lambda uid: False)
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        assert await tr.maybe_speak_reply(self._payload("456"), "你好") is not None
        assert await tr.maybe_speak_reply(self._payload("789"), "你好") is None
        assert await tr.maybe_speak_reply(self._payload(), "你好") is None

    @pytest.mark.asyncio
    async def test_explicit_skill_marks_turn_and_suppresses_auto_reply(
        self, monkeypatch, tmp_path
    ):
        from agentcore.tts.turn import begin_tts_turn, tts_turn_var

        service = _FakeService()
        monkeypatch.setattr(
            tr, "load_config", lambda: _config(tmp_path, voice_probability=100)
        )
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        monkeypatch.setattr(tr, "get_tts_service", lambda: service)
        registry = SkillRegistry()
        assert tr.register_tts_skill(registry) is True
        token = tts_turn_var().set(begin_tts_turn())
        try:
            await registry.skills[tr.SKILL_NAME].handler(
                text="你好", user_id="123", group_id="456"
            )
            assert await tr.maybe_speak_reply(self._payload("456"), "已发送") is None
            assert len(service.calls) == 1
        finally:
            tts_turn_var().reset(token)

    @pytest.mark.asyncio
    async def test_echo_and_overlong_replies_are_not_spoken(
        self, monkeypatch, tmp_path
    ):
        service = _FakeService()
        monkeypatch.setattr(
            tr,
            "load_config",
            lambda: _config(tmp_path, voice_probability=100, max_chars=2),
        )
        monkeypatch.setattr(tr, "get_tts_service", lambda: service)
        monkeypatch.setattr(tr, "is_superuser_id", lambda uid: True)
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        assert await tr.maybe_speak_reply(self._payload(), "[echo] 原文") is None
        assert await tr.maybe_speak_reply(self._payload(), "太长啦") is None
        assert service.calls == []

    def test_unregister_only_removes_builtin(self, monkeypatch, tmp_path):
        monkeypatch.setattr(tr, "load_config", lambda: _config(tmp_path))
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        registry = SkillRegistry()
        assert tr.register_tts_skill(registry) is True
        assert tr.is_builtin_tts_skill(registry.skills[tr.SKILL_NAME]) is True
        assert tr.unregister_tts_skill(registry) is True
        assert tr.SKILL_NAME not in registry.skills

        @registry.register(
            tr.SKILL_NAME, "custom", {"type": "object", "properties": {}}
        )
        async def custom():
            return "custom"

        assert tr.unregister_tts_skill(registry) is False
        assert registry.skills[tr.SKILL_NAME].handler is custom


class TestPluginWiring:
    def test_env_gate_requires_enabled_and_onebot_http(self, monkeypatch):
        import plugins.qq_agent_adapter as pkg

        assert pkg._tts_env_ready() is False
        monkeypatch.setenv("AGENT_TTS_ENABLED", "1")
        assert pkg._tts_env_ready() is False
        monkeypatch.setenv("NAPCAT_HTTP_URL", "http://127.0.0.1:3000")
        assert pkg._tts_env_ready() is True
        monkeypatch.setenv("AGENT_TTS_ENABLED", "0")
        assert pkg._tts_env_ready() is False

    def test_group_grants_are_independent_and_do_not_mutate_input(
        self, monkeypatch, tmp_path
    ):
        import plugins.qq_agent_adapter as pkg

        cfg = _config(tmp_path)
        monkeypatch.setattr("agentcore.tts.load_config", lambda: cfg)
        original = {"999": {"other_skill"}}
        merged = pkg._merge_tts_group_grants(original)
        assert merged == {"999": {"other_skill"}, "456": {tr.SKILL_NAME}}
        assert original == {"999": {"other_skill"}}

    def test_disabled_tts_does_not_grant_name_to_custom_skill(
        self, monkeypatch, tmp_path
    ):
        import plugins.qq_agent_adapter as pkg

        cfg = _config(tmp_path, enabled=False)
        monkeypatch.setattr("agentcore.tts.load_config", lambda: cfg)
        assert pkg._merge_tts_group_grants({"456": {"other_skill"}}) == {
            "456": {"other_skill"}
        }

    def test_group_grants_only_follow_successful_builtin_registration(
        self, monkeypatch, tmp_path
    ):
        import plugins.qq_agent_adapter as pkg

        cfg = _config(tmp_path)
        monkeypatch.setattr(tr, "load_config", lambda: cfg)
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        monkeypatch.setattr("agentcore.tts.load_config", lambda: cfg)
        monkeypatch.setattr(pkg, "tts_route", tr)
        checker = PermissionChecker(group_skills={})
        registry = SkillRegistry(checker)
        assert pkg._register_tts_with_group_grants(registry, checker) is True
        assert checker.group_skills == {"456": {tr.SKILL_NAME}}

    def test_duplicate_custom_skill_never_receives_tts_group_grant(
        self, monkeypatch, tmp_path
    ):
        import plugins.qq_agent_adapter as pkg

        cfg = _config(tmp_path)
        monkeypatch.setattr(tr, "load_config", lambda: cfg)
        monkeypatch.setattr(tr, "_missing_deps", lambda: [])
        monkeypatch.setattr("agentcore.tts.load_config", lambda: cfg)
        monkeypatch.setattr(pkg, "tts_route", tr)
        checker = PermissionChecker(group_skills={})
        registry = SkillRegistry(checker)

        @registry.register(
            tr.SKILL_NAME,
            "custom",
            {"type": "object", "properties": {}},
            permission="restricted",
        )
        async def custom():
            return "custom"

        assert pkg._register_tts_with_group_grants(registry, checker) is False
        assert registry.skills[tr.SKILL_NAME].handler is custom
        assert checker.group_skills == {}
