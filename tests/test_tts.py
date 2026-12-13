"""TTS 云 MVP：配置、正文、provider、配额与发送编排回归。

来源：docs/plan-tts.md 的云 MVP 验收项。所有网络与 OneBot 发送均在本文件内打桩，
唯一可选集成用例走真实 ffmpeg/pysilk，但不会访问外部 provider。
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import stat
import threading
import time
import wave
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from agentcore.music.silk import silk_available
from agentcore.tts import client as client_mod
from agentcore.tts import config as config_mod
from agentcore.tts.client import TTSClientError, synthesize
from agentcore.tts.config import DEFAULT_MODEL, DEFAULT_VOICE, TTSConfig, load_config
from agentcore.tts.limits import LimitError, UsageError, UsageStore
from agentcore.tts.service import (
    STATUS_FAILED,
    STATUS_OK,
    STATUS_REJECTED,
    STATUS_UNCERTAIN,
    TTSService,
)
from agentcore.tts.text import TextValidationError, prepare_text
from agentcore.tz import day_key

SILK = b"\x02#!SILK_V3tts-payload"
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00tts-audio"


def _config(tmp_path: Path, **changes) -> TTSConfig:
    base = TTSConfig(
        enabled=True,
        base_url="https://tts.example.test/v1",
        api_key="test-tts-key",
        model=DEFAULT_MODEL,
        voice=DEFAULT_VOICE,
        voice_probability=0,
        max_chars=300,
        account_cooldown=0.0,
        user_cooldown=0.0,
        group_daily_chars=0,
        global_daily_chars=0,
        provider_timeout=30.0,
        deadline=60.0,
        max_audio_bytes=5 * 1024 * 1024,
        allowed_groups=frozenset({"456"}),
        usage_file=str(tmp_path / "usage.json"),
    )
    return replace(base, **changes)


def _usage(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _install_transport(monkeypatch, handler):
    real = httpx.AsyncClient
    calls = []

    def wrapped(request):
        calls.append(request)
        return handler(request)

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(wrapped)
        return real(*args, **kwargs)

    monkeypatch.setattr(client_mod.httpx, "AsyncClient", factory)
    return calls


class TestConfig:
    def test_defaults_are_closed_and_use_verified_stepfun_model(self):
        cfg = load_config({})
        assert cfg.enabled is False
        assert cfg.model == "stepaudio-2.5-tts"
        assert cfg.voice == "wenrounvsheng"
        assert cfg.voice_probability == 0
        assert cfg.max_chars == 300
        assert cfg.account_cooldown == 10
        assert cfg.user_cooldown == 30
        assert cfg.group_daily_chars == 3000
        assert cfg.global_daily_chars == 10000
        assert cfg.provider_timeout == 30
        assert cfg.deadline == 60
        assert cfg.max_audio_bytes == 5 * 1024 * 1024
        assert cfg.allowed_groups == frozenset()

    @pytest.mark.parametrize(
        ("raw", "expected"), [("0", 0), ("1", 1), ("50", 50), ("100", 100)]
    )
    def test_voice_probability_bounds(self, raw, expected):
        assert (
            load_config({"AGENT_TTS_VOICE_PROBABILITY": raw}).voice_probability
            == expected
        )

    @pytest.mark.parametrize("raw", ["-1", "101", "abc", "1.5"])
    def test_voice_probability_invalid_falls_back_to_zero(self, raw, caplog):
        with caplog.at_level(logging.WARNING, logger="agentcore.tts.config"):
            assert (
                load_config({"AGENT_TTS_VOICE_PROBABILITY": raw}).voice_probability == 0
            )
        assert "AGENT_TTS_VOICE_PROBABILITY" in caplog.text

    @pytest.mark.parametrize(
        ("base", "expected"),
        [
            ("https://tts.example.test", "https://tts.example.test/v1/audio/speech"),
            (
                "https://tts.example.test/v1/",
                "https://tts.example.test/v1/audio/speech",
            ),
            (
                "https://tts.example.test/v1/audio/speech",
                "https://tts.example.test/v1/audio/speech",
            ),
        ],
    )
    def test_speech_url_variants(self, base, expected):
        assert _config(Path("."), base_url=base).speech_url == expected

    def test_provider_ready_requires_endpoint_key_model_and_voice(self, tmp_path):
        assert _config(tmp_path).provider_ready is True
        assert _config(tmp_path, api_key="").provider_ready is False
        assert _config(tmp_path, base_url="file:///tmp/tts").provider_ready is False
        assert _config(tmp_path, model="").provider_ready is False
        assert _config(tmp_path, voice="").provider_ready is False

    def test_active_openai_provider_is_reused_but_model_is_not(self, monkeypatch):
        monkeypatch.setattr(
            config_mod,
            "_active_openai_provider",
            lambda: SimpleNamespace(
                base_url="https://llm.example.test/v1", api_key="provider-key"
            ),
        )
        cfg = load_config({"AGENT_TTS_ENABLED": "1"})
        assert cfg.base_url == "https://llm.example.test/v1"
        assert cfg.api_key == "provider-key"
        assert cfg.model == DEFAULT_MODEL

    def test_explicit_tts_endpoint_and_key_override_provider(self, monkeypatch):
        monkeypatch.setattr(
            config_mod,
            "_active_openai_provider",
            lambda: SimpleNamespace(
                base_url="https://llm.example.test/v1", api_key="provider-key"
            ),
        )
        cfg = load_config(
            {
                "AGENT_TTS_BASE_URL": "https://tts.example.test",
                "AGENT_TTS_API_KEY": "tts-key",
            }
        )
        assert cfg.base_url == "https://tts.example.test"
        assert cfg.api_key == "tts-key"

    def test_falls_back_to_llm_env_without_provider(self, monkeypatch):
        monkeypatch.setattr(config_mod, "_active_openai_provider", lambda: None)
        cfg = load_config(
            {"LLM_BASE_URL": "https://llm.example.test/v1", "LLM_API_KEY": "llm-key"}
        )
        assert cfg.base_url == "https://llm.example.test/v1"
        assert cfg.api_key == "llm-key"

    def test_endpoint_override_never_inherits_provider_key(self, monkeypatch):
        monkeypatch.setattr(
            config_mod,
            "_active_openai_provider",
            lambda: SimpleNamespace(
                base_url="https://llm.example.test/v1", api_key="provider-key"
            ),
        )
        cfg = load_config({"AGENT_TTS_BASE_URL": "https://third-party.example.test"})
        assert cfg.base_url == "https://third-party.example.test"
        assert cfg.api_key == ""
        assert cfg.provider_ready is False

    def test_key_only_override_uses_default_provider_endpoint(self, monkeypatch):
        monkeypatch.setattr(
            config_mod,
            "_active_openai_provider",
            lambda: SimpleNamespace(
                base_url="https://llm.example.test/v1", api_key="provider-key"
            ),
        )
        cfg = load_config({"AGENT_TTS_API_KEY": "tts-only-key"})
        assert cfg.base_url == "https://llm.example.test/v1"
        assert cfg.api_key == "tts-only-key"
        assert cfg.provider_ready is True

    def test_incomplete_provider_pair_does_not_mix_with_llm_env_key(self, monkeypatch):
        monkeypatch.setattr(
            config_mod,
            "_active_openai_provider",
            lambda: SimpleNamespace(base_url="https://llm.example.test/v1", api_key=""),
        )
        cfg = load_config(
            {"LLM_BASE_URL": "https://env.example.test/v1", "LLM_API_KEY": "env-key"}
        )
        assert cfg.base_url == "https://env.example.test/v1"
        assert cfg.api_key == "env-key"

    def test_group_allowlist_accepts_only_ascii_digits(self, caplog):
        with caplog.at_level(logging.WARNING):
            cfg = load_config({"AGENT_TTS_ALLOWED_GROUPS": "456, 789,１２３,123x,,"})
        assert cfg.allowed_groups == frozenset({"456", "789"})
        assert "非 ASCII 数字" in caplog.text

    def test_bad_numbers_fall_back_to_safe_defaults(self, caplog):
        with caplog.at_level(logging.WARNING):
            cfg = load_config(
                {
                    "AGENT_TTS_MAX_CHARS": "0",
                    "AGENT_TTS_ACCOUNT_COOLDOWN": "nan",
                    "AGENT_TTS_GROUP_DAILY_CHARS": "-1",
                    "AGENT_TTS_MAX_AUDIO_MB": "999",
                }
            )
        assert cfg.max_chars == 300
        assert cfg.account_cooldown == 10
        assert cfg.group_daily_chars == 3000
        assert cfg.max_audio_bytes == 5 * 1024 * 1024
        assert "回退" in caplog.text

    def test_unknown_boolean_warns_and_fails_closed(self, caplog):
        with caplog.at_level(logging.WARNING):
            cfg = load_config({"AGENT_TTS_ENABLED": "disabled"})
        assert cfg.enabled is False
        assert "AGENT_TTS_ENABLED" in caplog.text


class TestText:
    def test_normalizes_whitespace_and_stepfun_parentheses(self):
        prepared = prepare_text("  你好\n\t(小声)  世界  ", 20)
        assert prepared.text == "你好 （小声） 世界"
        assert prepared.chars == len(prepared.text)
        assert prepared.sha256 == hashlib.sha256(prepared.text.encode()).hexdigest()

    def test_unicode_count_is_codepoints_not_utf8_bytes(self):
        prepared = prepare_text("你好🙂", 3)
        assert prepared.chars == 3

    @pytest.mark.parametrize("raw", ["", "   ", None, 123, "a\x00b", "a\x7fb"])
    def test_invalid_text_is_rejected_without_echo(self, raw):
        with pytest.raises(TextValidationError) as exc:
            prepare_text(raw, 300)
        if isinstance(raw, str) and raw.strip():
            assert raw not in str(exc.value)

    def test_length_boundary(self):
        assert prepare_text("x" * 300, 300).chars == 300
        with pytest.raises(TextValidationError, match="最多 300 字"):
            prepare_text("x" * 301, 300)


class TestClient:
    @pytest.mark.asyncio
    async def test_posts_openai_payload_and_returns_mp3(self, monkeypatch, tmp_path):
        calls = _install_transport(
            monkeypatch,
            lambda request: httpx.Response(
                200, content=MP3, headers={"content-type": "audio/mpeg"}
            ),
        )
        data = await synthesize(_config(tmp_path), "你好")
        assert data == MP3
        assert len(calls) == 1
        request = calls[0]
        assert str(request.url) == "https://tts.example.test/v1/audio/speech"
        assert request.headers["Authorization"] == "Bearer test-tts-key"
        assert json.loads(request.content) == {
            "model": DEFAULT_MODEL,
            "voice": DEFAULT_VOICE,
            "input": "你好",
            "response_format": "mp3",
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "definite"),
        [(400, True), (429, True), (408, False), (500, False), (302, False)],
    )
    async def test_error_status_is_not_retried_and_classified(
        self, monkeypatch, tmp_path, status, definite
    ):
        calls = _install_transport(
            monkeypatch, lambda request: httpx.Response(status, content=b"no")
        )
        with pytest.raises(TTSClientError) as exc:
            await synthesize(_config(tmp_path), "你好")
        assert exc.value.definitely_not_synthesized is definite
        assert len(calls) == 1

    @pytest.mark.asyncio
    async def test_timeout_is_uncertain_and_not_retried(self, monkeypatch, tmp_path):
        def handler(request):
            raise httpx.ReadTimeout("timed out", request=request)

        calls = _install_transport(monkeypatch, handler)
        with pytest.raises(TTSClientError) as exc:
            await synthesize(_config(tmp_path), "你好")
        assert exc.value.definitely_not_synthesized is False
        assert len(calls) == 1

    @pytest.mark.asyncio
    async def test_rejects_non_audio_content_type(self, monkeypatch, tmp_path):
        _install_transport(
            monkeypatch,
            lambda request: httpx.Response(
                200, content=b"{}", headers={"content-type": "application/json"}
            ),
        )
        with pytest.raises(TTSClientError) as exc:
            await synthesize(_config(tmp_path), "你好")
        assert exc.value.definitely_not_synthesized is False

    @pytest.mark.asyncio
    async def test_rejects_declared_oversize_before_reading_body(
        self, monkeypatch, tmp_path
    ):
        cfg = _config(tmp_path, max_audio_bytes=4)
        calls = _install_transport(
            monkeypatch,
            lambda request: httpx.Response(
                200,
                content=MP3,
                headers={"content-type": "audio/mpeg", "content-length": "100"},
            ),
        )
        with pytest.raises(TTSClientError, match="超过上限"):
            await synthesize(cfg, "你好")
        assert len(calls) == 1

    @pytest.mark.asyncio
    async def test_rejects_streamed_oversize(self, monkeypatch, tmp_path):
        class Chunks(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b"ID3xxxx"
                yield b"yyyy"

        calls = _install_transport(
            monkeypatch,
            lambda request: httpx.Response(
                200,
                headers={"content-type": "audio/mpeg"},
                stream=Chunks(),
            ),
        )
        with pytest.raises(TTSClientError, match="超过上限"):
            await synthesize(_config(tmp_path, max_audio_bytes=8), "你好")
        assert len(calls) == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize("data", [b"", b"not-an-mp3"])
    async def test_rejects_empty_or_invalid_magic(self, monkeypatch, tmp_path, data):
        _install_transport(
            monkeypatch,
            lambda request: httpx.Response(
                200, content=data, headers={"content-type": "audio/mpeg"}
            ),
        )
        with pytest.raises(TTSClientError):
            await synthesize(_config(tmp_path), "你好")


class TestLimits:
    def test_reserve_is_atomic_and_file_is_private(self, tmp_path):
        path = tmp_path / "state" / "usage.json"
        store = UsageStore(path)
        store.reserve(
            12,
            user_id="123",
            group_id="456",
            group_daily_chars=100,
            global_daily_chars=200,
            now=time.time(),
        )
        data = _usage(path)
        assert data["global_chars"] == 12
        assert data["group_chars"] == {"456": 12}
        assert data["last_user_ts"]["123"] > 0
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.with_name(path.name + ".lock").stat().st_mode) == 0o600

    def test_account_and_user_cooldowns_are_independent(self, tmp_path):
        store = UsageStore(tmp_path / "usage.json")
        store.reserve(1, user_id="123", account_cooldown=10, user_cooldown=30, now=100)
        with pytest.raises(LimitError, match="account_cooldown"):
            store.reserve(1, user_id="456", account_cooldown=10, now=101)
        with pytest.raises(LimitError, match="user_cooldown"):
            store.reserve(1, user_id="123", user_cooldown=30, now=101)
        store.reserve(1, user_id="456", account_cooldown=10, now=110)

    def test_group_and_global_daily_quotas(self, tmp_path):
        store = UsageStore(tmp_path / "usage.json")
        store.reserve(3, user_id="1", group_id="456", group_daily_chars=5, now=100)
        with pytest.raises(LimitError, match="group_daily_chars"):
            store.reserve(3, user_id="1", group_id="456", group_daily_chars=5, now=101)
        store.reserve(2, user_id="2", group_id="789", global_daily_chars=5, now=101)
        with pytest.raises(LimitError, match="global_daily_chars"):
            store.reserve(1, user_id="3", group_id="789", global_daily_chars=5, now=102)

    def test_release_rolls_back_chars_and_own_cooldowns(self, tmp_path):
        path = tmp_path / "usage.json"
        store = UsageStore(path)
        reservation = store.reserve(
            5,
            user_id="123",
            group_id="456",
            account_cooldown=10,
            user_cooldown=30,
            now=100,
        )
        reservation.release()
        data = _usage(path)
        assert data["global_chars"] == 0
        assert data["group_chars"] == {}
        assert data["last_account_ts"] == 0
        assert data["last_user_ts"] == {}
        store.reserve(1, user_id="123", account_cooldown=10, now=101)

    def test_release_does_not_clear_a_newer_reservation_cooldown(self, tmp_path):
        path = tmp_path / "usage.json"
        store = UsageStore(path)
        first = store.reserve(1, user_id="123", account_cooldown=10, now=100)
        store.reserve(1, user_id="456", account_cooldown=10, now=111)
        first.release()
        assert _usage(path)["last_account_ts"] == 111

    def test_new_day_resets_counts_and_cooldowns(self, tmp_path):
        path = tmp_path / "usage.json"
        store = UsageStore(path)
        now = time.time()
        store.reserve(
            3,
            user_id="123",
            group_id="456",
            account_cooldown=100000,
            group_daily_chars=10,
            global_daily_chars=10,
            now=now,
        )
        store.reserve(
            4,
            user_id="456",
            group_id="789",
            account_cooldown=100000,
            group_daily_chars=10,
            global_daily_chars=10,
            now=now + 2 * 86400,
        )
        data = _usage(path)
        assert data["global_chars"] == 4
        assert data["group_chars"] == {"789": 4}
        assert data["last_account_ts"] == now + 2 * 86400
        assert data["last_user_ts"] == {"456": now + 2 * 86400}
        # 昨天的用户冷却不能带到今天（账号冷却同样按日重置）。
        store.reserve(1, user_id="123", user_cooldown=100000, now=now + 2 * 86400)

    def test_user_cooldown_entries_are_bounded(self, tmp_path, monkeypatch):
        monkeypatch.setattr("agentcore.tts.limits._MAX_USER_ENTRIES", 3)
        path = tmp_path / "usage.json"
        store = UsageStore(path)
        for index in range(5):
            store.reserve(1, user_id=str(index), now=100 + index)
        users = _usage(path)["last_user_ts"]
        assert set(users) == {"2", "3", "4"}, "只保留最新的固定数量用户"
        # 磁盘上已有旧超限数据时，读取侧也要收敛。
        data = _usage(path)
        data["last_user_ts"] = {str(i): 1.0 for i in range(10)}
        path.write_text(json.dumps(data), encoding="utf-8")
        store._load(day_key(104))
        assert len(store._load(day_key(104))["last_user_ts"]) == 3

    @pytest.mark.asyncio
    async def test_async_reserve_and_release_do_not_block_event_loop(
        self, tmp_path, monkeypatch
    ):
        entered = threading.Event()
        proceed = threading.Event()
        loop_thread = threading.get_ident()
        save_threads = []
        store = UsageStore(tmp_path / "usage.json")
        real_save = store._save

        def slow_save(data):
            save_threads.append(threading.get_ident())
            entered.set()
            assert proceed.wait(5), "测试未释放工作线程"
            real_save(data)

        monkeypatch.setattr(store, "_save", slow_save)
        task = asyncio.create_task(store.reserve_async(1, user_id="123"))
        try:
            while not entered.is_set():
                await asyncio.sleep(0.001)
            # 若 reserve 同步执行，工作线程会卡在 wait 而循环无法运行到这里。
            assert threading.get_ident() == loop_thread
            assert not task.done()
        finally:
            proceed.set()
        reservation = await task
        assert save_threads and save_threads[0] != loop_thread
        entered.clear()
        release_task = asyncio.create_task(store.release_async(reservation))
        while not entered.is_set():
            await asyncio.sleep(0.001)
        proceed.set()
        await release_task
        assert _usage(tmp_path / "usage.json")["global_chars"] == 0

    @pytest.mark.asyncio
    async def test_cancelled_async_reserve_waits_and_rolls_back(
        self, tmp_path, monkeypatch
    ):
        entered = threading.Event()
        proceed = threading.Event()
        store = UsageStore(tmp_path / "usage.json")
        real_save = store._save

        def slow_save(data):
            entered.set()
            assert proceed.wait(5)
            real_save(data)

        monkeypatch.setattr(store, "_save", slow_save)
        task = asyncio.create_task(store.reserve_async(5, user_id="123"))
        while not entered.is_set():
            await asyncio.sleep(0.001)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done(), "取消必须等待后台预留线程写完并回滚"
        proceed.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        data = _usage(tmp_path / "usage.json")
        assert data["global_chars"] == 0
        assert data["last_user_ts"] == {}

    @pytest.mark.asyncio
    async def test_async_reserves_from_distinct_stores_are_atomic(self, tmp_path):
        path = tmp_path / "usage.json"
        stores = [UsageStore(path) for _ in range(8)]
        reservations = await asyncio.gather(
            *(store.reserve_async(1, user_id=str(i)) for i, store in enumerate(stores))
        )
        assert len(reservations) == 8
        assert _usage(path)["global_chars"] == 8, "跨实例仍由 flock 串行记账"

    def test_corrupt_usage_fails_closed(self, tmp_path):
        path = tmp_path / "usage.json"
        path.write_text("{broken", encoding="utf-8")
        with pytest.raises(UsageError):
            UsageStore(path).reserve(1, user_id="123")


class TestService:
    @pytest.mark.asyncio
    async def test_group_success_uses_private_temp_file_and_cleans_up(
        self, tmp_path, caplog
    ):
        seen = {}

        async def client(cfg, text):
            seen["text"] = text
            return MP3

        async def encoder(path):
            seen["path"] = path
            seen["mode"] = stat.S_IMODE(path.stat().st_mode)
            seen["audio"] = path.read_bytes()
            return SILK

        async def group_sender(group_id, silk, *, label):
            seen["group"] = group_id
            seen["silk"] = silk
            seen["label"] = label
            return "ok"

        async def private_sender(*args, **kwargs):
            raise AssertionError("群聊不应走私聊发送")

        service = TTSService(
            client=client,
            encoder=encoder,
            group_sender=group_sender,
            private_sender=private_sender,
        )
        with caplog.at_level(logging.INFO, logger="agentcore.tts.service"):
            result = await service.speak(
                "你好(小声)", user_id="123", group_id="456", config=_config(tmp_path)
            )
        assert result.status == STATUS_OK
        assert result.tool_text() == "ok: 语音已发送。"
        assert seen["text"] == "你好（小声）"
        assert seen["mode"] == 0o600
        assert seen["audio"] == MP3
        assert seen["group"] == 456
        assert seen["silk"] == SILK
        assert not seen["path"].exists()
        assert "你好" not in caplog.text
        assert "test-tts-key" not in caplog.text

    @pytest.mark.asyncio
    async def test_private_success_uses_private_sender(self, tmp_path):
        calls = []

        async def private_sender(user_id, silk, *, label):
            calls.append((user_id, silk, label))
            return "ok"

        service = TTSService(
            client=lambda cfg, text: _return(MP3),
            encoder=lambda path: _return(SILK),
            private_sender=private_sender,
            group_sender=lambda *a, **k: pytest.fail("私聊不应走群发送"),
        )
        result = await service.speak("你好", user_id="123", config=_config(tmp_path))
        assert result.status == STATUS_OK
        assert calls == [(123, SILK, "TTS")]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("user_id", "group_id"),
        [("", None), ("１２３", None), ("123", "４５６"), ("123", "456x")],
    )
    async def test_invalid_session_ids_are_rejected_before_provider(
        self, tmp_path, user_id, group_id
    ):
        calls = []

        async def client(cfg, text):
            calls.append(text)
            return MP3

        result = await TTSService(client=client).speak(
            "你好", user_id=user_id, group_id=group_id, config=_config(tmp_path)
        )
        assert result.status == STATUS_REJECTED
        assert calls == []

    @pytest.mark.asyncio
    async def test_disabled_or_incomplete_config_never_calls_provider(self, tmp_path):
        calls = []

        async def client(cfg, text):
            calls.append(text)
            return MP3

        service = TTSService(client=client)
        assert (
            await service.speak(
                "你好", user_id="123", config=_config(tmp_path, enabled=False)
            )
        ).status == STATUS_REJECTED
        assert (
            await service.speak(
                "你好", user_id="123", config=_config(tmp_path, api_key="")
            )
        ).status == STATUS_REJECTED
        assert calls == []

    @pytest.mark.asyncio
    async def test_too_long_text_never_reserves_or_calls_provider(self, tmp_path):
        calls = []

        async def client(cfg, text):
            calls.append(text)
            return MP3

        result = await TTSService(client=client).speak(
            "x" * 301, user_id="123", config=_config(tmp_path)
        )
        assert result.status == STATUS_REJECTED
        assert calls == []
        assert not Path(_config(tmp_path).usage_file).exists()

    @pytest.mark.asyncio
    async def test_definite_4xx_releases_quota_and_cooldown(self, tmp_path):
        cfg = _config(tmp_path, account_cooldown=10)
        calls = 0

        async def client(cfg, text):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise TTSClientError(
                    "raw-provider-secret", definitely_not_synthesized=True
                )
            return MP3

        service = TTSService(
            client=client,
            encoder=lambda path: _return(SILK),
            private_sender=lambda *a, **k: _return("ok"),
        )
        first = await service.speak("你好", user_id="123", config=cfg)
        second = await service.speak("你好", user_id="123", config=cfg)
        assert first.status == STATUS_FAILED
        assert second.status == STATUS_OK
        data = _usage(Path(cfg.usage_file))
        assert data["global_chars"] == 2
        assert data["last_account_ts"] > 0

    @pytest.mark.asyncio
    async def test_5xx_keeps_quota_and_cooldown_without_retry(self, tmp_path):
        cfg = _config(tmp_path, account_cooldown=10)
        calls = 0

        async def client(cfg, text):
            nonlocal calls
            calls += 1
            raise TTSClientError("raw-provider-secret")

        service = TTSService(client=client)
        first = await service.speak("你好", user_id="123", config=cfg)
        second = await service.speak("你好", user_id="123", config=cfg)
        assert first.status == STATUS_UNCERTAIN
        assert second.status == STATUS_REJECTED
        assert calls == 1
        assert _usage(Path(cfg.usage_file))["global_chars"] == 2

    @pytest.mark.asyncio
    async def test_global_quota_rejects_before_provider(self, tmp_path):
        cfg = _config(tmp_path, global_daily_chars=3)
        calls = []

        async def client(cfg, text):
            calls.append(text)
            return MP3

        service = TTSService(
            client=client,
            encoder=lambda path: _return(SILK),
            private_sender=lambda *a, **k: _return("ok"),
        )
        assert (
            await service.speak("你好", user_id="123", config=cfg)
        ).status == STATUS_OK
        assert (
            await service.speak("世界", user_id="123", config=cfg)
        ).status == STATUS_REJECTED
        assert calls == ["你好"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("send_status", ["uncertain", "unexpected"])
    async def test_uncertain_send_is_never_retried(self, tmp_path, send_status):
        sends = 0

        async def sender(*args, **kwargs):
            nonlocal sends
            sends += 1
            return send_status

        service = TTSService(
            client=lambda cfg, text: _return(MP3),
            encoder=lambda path: _return(SILK),
            private_sender=sender,
        )
        result = await service.speak("你好", user_id="123", config=_config(tmp_path))
        assert result.status == STATUS_UNCERTAIN
        assert sends == 1

    @pytest.mark.asyncio
    async def test_encoder_failure_cleans_temp_file(self, tmp_path):
        paths = []

        async def encoder(path):
            paths.append(path)
            assert path.exists()
            raise RuntimeError("bad audio")

        result = await TTSService(
            client=lambda cfg, text: _return(MP3), encoder=encoder
        ).speak("你好", user_id="123", config=_config(tmp_path))
        assert result.status == STATUS_FAILED
        assert paths and not paths[0].exists()

    @pytest.mark.asyncio
    async def test_deadline_is_uncertain_and_keeps_reservation(self, tmp_path):
        calls = 0

        async def client(cfg, text):
            nonlocal calls
            calls += 1
            await asyncio.sleep(1)
            return MP3

        cfg = _config(tmp_path, deadline=0.01, account_cooldown=10)
        service = TTSService(client=client)
        first = await service.speak("你好", user_id="123", config=cfg)
        second = await service.speak("你好", user_id="123", config=cfg)
        assert first.status == STATUS_UNCERTAIN
        assert second.status == STATUS_REJECTED
        assert calls == 1
        assert _usage(Path(cfg.usage_file))["global_chars"] == 2

    @pytest.mark.asyncio
    async def test_service_reserve_and_release_run_off_event_loop(
        self, tmp_path, monkeypatch
    ):
        loop_thread = threading.get_ident()
        save_threads = []
        store = UsageStore(_config(tmp_path).usage_file)
        real_save = store._save

        def tracking_save(data):
            save_threads.append(threading.get_ident())
            real_save(data)

        async def client(_cfg, _text):
            raise TTSClientError("rejected", definitely_not_synthesized=True)

        service = TTSService(
            client=client,
            usage_file=_config(tmp_path).usage_file,
        )
        real_store = service._store

        def tracked_store(_cfg):
            instance = real_store(_cfg)
            monkeypatch.setattr(instance, "_save", tracking_save)
            return instance

        monkeypatch.setattr(service, "_store", tracked_store)
        result = await service.speak("你好", user_id="123", config=_config(tmp_path))
        assert result.status == STATUS_FAILED
        assert len(save_threads) == 2, "预留与回滚都应落盘"
        assert all(ident != loop_thread for ident in save_threads)
        assert _usage(Path(_config(tmp_path).usage_file))["global_chars"] == 0

    @pytest.mark.asyncio
    async def test_concurrent_call_is_rejected_before_second_provider_call(
        self, tmp_path
    ):
        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def client(cfg, text):
            nonlocal calls
            calls += 1
            started.set()
            await release.wait()
            return MP3

        service = TTSService(
            client=client,
            encoder=lambda path: _return(SILK),
            private_sender=lambda *a, **k: _return("ok"),
        )
        cfg = _config(tmp_path)
        first = asyncio.create_task(service.speak("你好", user_id="123", config=cfg))
        await started.wait()
        second = await service.speak("世界", user_id="123", config=cfg)
        release.set()
        assert (await first).status == STATUS_OK
        assert second.status == STATUS_REJECTED
        assert calls == 1

    @pytest.mark.asyncio
    async def test_uncertain_send_logs_explicit_failure_without_text(
        self, tmp_path, caplog
    ):
        async def client(cfg, text):
            return MP3

        with caplog.at_level(logging.WARNING, logger="agentcore.tts.service"):
            result = await TTSService(
                client=client,
                encoder=lambda path: _return(SILK),
                private_sender=lambda *a, **k: _return("uncertain"),
            ).speak("私密正文", user_id="123", config=_config(tmp_path))

        assert result.status == STATUS_UNCERTAIN
        assert "TTS_SEND_UNCERTAIN" in caplog.text
        assert "语音发送失败" in caplog.text
        assert "结果不确定" in caplog.text
        assert "未补发" in caplog.text
        assert "私密正文" not in caplog.text
        assert "test-tts-key" not in caplog.text

    @pytest.mark.asyncio
    async def test_service_logs_exclude_text_key_and_raw_provider_error(
        self, tmp_path, caplog
    ):
        async def client(cfg, text):
            raise TTSClientError("raw-provider-secret", definitely_not_synthesized=True)

        with caplog.at_level(logging.INFO, logger="agentcore.tts.service"):
            await TTSService(client=client).speak(
                "私密正文", user_id="123", config=_config(tmp_path)
            )
        assert "私密正文" not in caplog.text
        assert "test-tts-key" not in caplog.text
        assert "raw-provider-secret" not in caplog.text

    @pytest.mark.asyncio
    @pytest.mark.skipif(not silk_available()[0], reason="pysilk 或 ffmpeg 不可用")
    async def test_real_ffmpeg_pysilk_pipeline_produces_silk_v3(self, tmp_path):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(24000)
            wav.writeframes(b"\x00\x00" * 2400)
        audio = buffer.getvalue()
        result = await TTSService(
            client=lambda cfg, text: _return(audio),
            private_sender=lambda *a, **k: _return("ok"),
        ).speak("你好", user_id="123", config=_config(tmp_path))
        assert result.status == STATUS_OK


async def _return(value):
    return value
