"""Home Assistant 技能（ha_*）契约与安全边界。

锁定的面：
1. 配置关闭 / 级别过滤 / superuser 双层门（registry schema + handler）；
2. 实体 ID 形态校验：所有读与写都只接受 domain.object_id，不限制具体实体；
3. 历史/统计的时间窗、单实体与只读接口限制；动作与参数白名单；
4. 敏感域两段确认：确认码与参数绑定、单次消费、错误码拒绝、过期拒绝；
5. 结果围栏（设备文本进 prompt 前必须过 fence）；
6. 错误路径不泄漏 token / base_url。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time

import httpx
import pytest

from agentcore.skills import homeassistant_skill as hs
from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry

ADMIN = "10001"
OTHER = "20002"
TOKEN_RE = re.compile(r"确认码 ([0-9a-f]{8})")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    hs._PENDING.clear()
    hs._REGISTRY_CACHE.clear()
    hs._REGISTRY_INFLIGHT.clear()
    monkeypatch.setattr(hs, "_warned_bad_base", False)
    monkeypatch.setenv("SUPERUSERS", ADMIN)
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
    monkeypatch.setenv("AGENT_HA_BASE_URL", "https://ha.example.com")
    monkeypatch.setenv("AGENT_HA_TOKEN", "secret-token")
    yield
    hs._PENDING.clear()
    hs._REGISTRY_CACHE.clear()
    hs._REGISTRY_INFLIGHT.clear()


def _install(monkeypatch, handler):
    """把技能内部 client 换成 MockTransport，返回捕获的请求列表。"""
    calls: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    monkeypatch.setattr(
        hs,
        "_make_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(wrapped)),
    )
    return calls


def _registry() -> SkillRegistry:
    reg = SkillRegistry()
    hs.register_homeassistant_skills(reg)
    reg.set_permission_checker(PermissionChecker(superusers={ADMIN}))
    return reg


def _state(entity_id: str, state: str, **attrs) -> dict:
    return {"entity_id": entity_id, "state": state, "attributes": attrs}


class TestRegistration:
    def test_builtin_registers_configured_ha_component(self, monkeypatch):
        from agentcore.skills.builtin import register_builtin_skills

        monkeypatch.setenv("SEARCH_API_KEY", "")
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")
        reg = SkillRegistry()
        register_builtin_skills(reg)
        expected = {
            "ha_state",
            "ha_capabilities",
            "ha_history",
            "ha_logbook",
            "ha_statistics",
            "ha_control",
        }
        assert expected <= set(reg.skills)
        for name in expected:
            assert reg.skills[name].permission == "superuser", name
        assert all(reg.is_read_only(name) for name in expected - {"ha_control"})
        assert not reg.is_read_only("ha_control")

    def test_builtin_skips_unconfigured_ha_component(self, monkeypatch):
        from agentcore.skills.builtin import register_builtin_skills

        monkeypatch.setenv("SEARCH_API_KEY", "")
        monkeypatch.delenv("AGENT_HA_TOKEN")
        reg = SkillRegistry()
        register_builtin_skills(reg)
        assert not any(name.startswith("ha_") for name in reg.skills)

    def test_disabled_without_config(self, monkeypatch):
        monkeypatch.delenv("AGENT_HA_TOKEN")
        reg = SkillRegistry()
        assert hs.register_homeassistant_skills(reg) == []
        assert reg.skills == {}

    def test_legacy_entities_env_does_not_enable_ha(self, monkeypatch):
        monkeypatch.delenv("AGENT_HA_BASE_URL")
        monkeypatch.delenv("AGENT_HA_TOKEN")
        monkeypatch.setenv("AGENT_HA_ENTITIES", "light.kitchen")
        reg = SkillRegistry()
        assert hs.register_homeassistant_skills(reg) == []
        assert reg.skills == {}

    @pytest.mark.parametrize(
        "base_url",
        [
            "ftp://ha.example.com",
            "https://{}@ha.example.com".format("u"),
            "https://ha.example.com?token=x",
        ],
    )
    def test_invalid_base_url_disables_ha(self, monkeypatch, base_url):
        monkeypatch.setenv("AGENT_HA_BASE_URL", base_url)
        reg = SkillRegistry()
        assert hs.register_homeassistant_skills(reg) == []
        assert reg.skills == {}

    def test_control_requires_medium_level(self, monkeypatch):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "low")
        reg = SkillRegistry()
        assert set(hs.register_homeassistant_skills(reg)) == {
            "ha_state",
            "ha_capabilities",
            "ha_history",
            "ha_logbook",
            "ha_statistics",
        }
        assert "ha_control" not in reg.skills

    def test_medium_registers_all_as_superuser(self):
        reg = _registry()
        assert set(reg.skills) == {
            "ha_state",
            "ha_capabilities",
            "ha_history",
            "ha_logbook",
            "ha_statistics",
            "ha_control",
        }
        for name in reg.skills:
            assert reg.skills[name].permission == "superuser"
            # 只读标记集中在 builtin.py 的 mark_read_only 审计点
            assert reg.skills[name].read_only is False

    def test_builtin_marks_queries_readonly_only(self, monkeypatch):
        """集中审计点：ha_* 查询只读可并行；ha_control 有副作用，永不进名单。"""
        import agentcore.skills.builtin as B

        monkeypatch.delenv("SEARCH_API_KEY", raising=False)
        reg = SkillRegistry()
        B.register_builtin_skills(reg)
        for name in (
            "ha_state",
            "ha_capabilities",
            "ha_history",
            "ha_logbook",
            "ha_statistics",
        ):
            assert reg.is_read_only(name) is True
        assert "ha_control" in reg.skills
        assert reg.is_read_only("ha_control") is False


class TestPermission:
    @pytest.mark.asyncio
    async def test_registry_hides_schema_from_non_superuser(self):
        reg = _registry()
        names = {s["function"]["name"] for s in reg.get_schemas(user_id=OTHER)}
        assert not any(name.startswith("ha_") for name in names)
        names = {s["function"]["name"] for s in reg.get_schemas(user_id=ADMIN)}
        assert {"ha_state", "ha_control"} <= names

    @pytest.mark.asyncio
    async def test_handler_double_checks_superuser(self):
        reg = _registry()
        direct = await reg.skills["ha_state"].handler(user_id=OTHER)
        assert direct.startswith("无权限")
        # registry 层：与 unknown 同文案，不提供探测口
        via_registry = await reg.execute("ha_state", user_id=OTHER)
        assert via_registry == "Error: unknown skill ha_state"

    @pytest.mark.asyncio
    async def test_handler_rechecks_level_at_call_time(self, monkeypatch):
        reg = _registry()
        assert "ha_control" in reg.skills
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "low")
        out = await reg.skills["ha_control"].handler(
            entity_id="light.living_room", action="turn_on", user_id=ADMIN
        )
        assert "权限级别" in out


class TestState:
    @pytest.mark.asyncio
    async def test_lists_all_entities_and_fences(self, monkeypatch):
        calls = _install(
            monkeypatch,
            lambda req: httpx.Response(
                200,
                json=[
                    _state("light.living_room", "on", friendly_name="客厅灯"),
                    _state("sensor.private", "42", friendly_name="私人传感器"),
                ],
            ),
        )
        reg = _registry()
        out = await reg.execute("ha_state", user_id=ADMIN)
        assert "light.living_room" in out
        assert "客厅灯" in out
        assert "sensor.private" in out
        assert out.startswith("----- Home Assistant 状态开始")
        assert "共 2 个实体" in out
        assert len(calls) == 1 and calls[0].url.path == "/api/states"

    @pytest.mark.asyncio
    async def test_legacy_entities_env_is_ignored_not_an_allowlist(self, monkeypatch):
        monkeypatch.setenv("AGENT_HA_ENTITIES", "light.living_room")
        _install(
            monkeypatch,
            lambda req: httpx.Response(
                200,
                json=[
                    _state("light.living_room", "on"),
                    _state("switch.kitchen", "off"),
                ],
            ),
        )
        reg = _registry()
        out = await reg.execute("ha_state", user_id=ADMIN)
        assert "light.living_room" in out
        assert "switch.kitchen" in out

    @pytest.mark.asyncio
    async def test_domain_filter_and_total_count(self, monkeypatch):
        _install(
            monkeypatch,
            lambda req: httpx.Response(
                200,
                json=[
                    _state("light.living_room", "on"),
                    _state("switch.kitchen", "off"),
                    _state("sensor.temp", "20"),
                ],
            ),
        )
        _fake_registry_ws(monkeypatch)
        reg = _registry()
        out = await reg.execute("ha_state", user_id=ADMIN, domain="light")
        assert "共 3 个实体，当前范围返回 1 个（domain=light）" in out
        assert "light.living_room" in out
        assert "switch.kitchen" not in out
        assert "sensor.temp" not in out

    @pytest.mark.asyncio
    async def test_single_entity_uses_path_and_bearer(self, monkeypatch):
        calls = _install(
            monkeypatch,
            lambda req: httpx.Response(
                200, json=_state("light.living_room", "off", friendly_name="客厅灯")
            ),
        )
        reg = _registry()
        out = await reg.execute(
            "ha_state", user_id=ADMIN, entity_id="light.living_room"
        )
        assert "off" in out
        assert calls[0].url.path == "/api/states/light.living_room"
        assert calls[0].headers["authorization"] == "Bearer secret-token"
        assert "secret-token" not in out

    @pytest.mark.asyncio
    async def test_malformed_entity_is_rejected_without_request(self, monkeypatch):
        calls = _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        out = await reg.execute("ha_state", user_id=ADMIN, entity_id="sensor/private")
        assert "形态不合法" in out
        assert calls == []


def _fake_registry_ws(
    monkeypatch,
    *,
    areas: list[dict] | None = None,
    devices: list[dict] | None = None,
    entities: list[dict] | None = None,
):
    calls: list[str] = []

    async def fake_ws(command, message):
        calls.append(command)
        if command == "config/area_registry/list":
            return areas or [], ""
        if command == "config/device_registry/list":
            return devices or [], ""
        if command == "config/entity_registry/list":
            return entities or [], ""
        return None, "unknown_command"

    monkeypatch.setattr(hs, "_ws_call", fake_ws)
    return calls


class TestStateDiscovery:
    @pytest.mark.asyncio
    async def test_query_finds_target_beyond_old_4000_char_cutoff(self, monkeypatch):
        states = [
            _state(
                f"sensor.aaa_{i:03d}",
                "y" * 80,
                friendly_name="x" * 60,
                unit_of_measurement="u" * 60,
            )
            for i in range(80)
        ]
        states.extend(
            [
                _state(
                    "sensor.zzz_temperature",
                    "17.0",
                    friendly_name="温湿度计温度",
                    unit_of_measurement="°C",
                ),
                _state(
                    "sensor.zzz_humidity",
                    "58.1",
                    friendly_name="温湿度计湿度",
                    unit_of_measurement="%",
                ),
            ]
        )
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _fake_registry_ws(monkeypatch)
        reg = _registry()

        out = await reg.execute("ha_state", user_id=ADMIN, query="temperature")
        assert "sensor.zzz_temperature" in out
        assert "17.0" in out
        assert "匹配 1 个，本次显示 1 个，剩余 0 个" in out

        out = await reg.execute("ha_state", user_id=ADMIN, query="温湿度")
        assert "sensor.zzz_temperature" in out
        assert "17.0" in out
        assert "sensor.zzz_humidity" in out
        assert "58.1" in out

    @pytest.mark.asyncio
    async def test_counts_pagination_and_offset_hint(self, monkeypatch):
        states = [
            _state(f"sensor.item_{i:02d}", str(i), friendly_name=f"项目 {i}")
            for i in range(10)
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _fake_registry_ws(monkeypatch)
        reg = _registry()

        out = await reg.execute(
            "ha_state", user_id=ADMIN, query="item", limit=3, offset=2
        )
        assert (
            "共 10 个实体，当前范围返回 10 个（全部 domain）；"
            "匹配 10 个，本次显示 3 个，剩余 5 个。" in out
        )
        assert "offset=5" in out
        assert "sensor.item_02" in out
        assert "sensor.item_04" in out
        assert "sensor.item_01" not in out
        assert "sensor.item_05" not in out

        out = await reg.execute(
            "ha_state", user_id=ADMIN, query="item", limit=3, offset=8
        )
        assert "匹配 10 个，本次显示 2 个，剩余 0 个。" in out

        out = await reg.execute(
            "ha_state", user_id=ADMIN, query="item", limit=3, offset=20
        )
        assert "本次显示 0 个" in out
        assert "超出匹配数量" in out

    @pytest.mark.asyncio
    async def test_char_truncation_keeps_whole_lines_and_hints_next_offset(
        self, monkeypatch
    ):
        states = [
            _state(
                f"sensor.bulk_{i:02d}",
                "s" * 80,
                friendly_name="n" * 60,
                unit_of_measurement="u" * 60,
            )
            for i in range(30)
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _fake_registry_ws(monkeypatch)
        reg = _registry()

        out = await reg.execute("ha_state", user_id=ADMIN, query="bulk")
        body = out.split("\n", 1)[1].rsplit("\n----- Home Assistant 状态结束", 1)[0]
        shown_match = re.search(r"本次显示 (\d+) 个，剩余 (\d+) 个", body)
        assert shown_match
        shown, remaining = int(shown_match.group(1)), int(shown_match.group(2))
        assert 0 < shown < 20
        assert remaining == 30 - shown
        assert f"offset={shown}" in body

        expected = {hs._format_state(st) for st in states}
        entity_lines = [
            line for line in body.splitlines() if line.startswith("sensor.bulk_")
        ]
        assert len(entity_lines) == shown
        assert all(line in expected for line in entity_lines)

    @pytest.mark.asyncio
    async def test_no_filters_returns_domain_summary(self, monkeypatch):
        states = [
            _state(f"sensor.s{i}", str(i), friendly_name=f"传感器 {i}")
            for i in range(5)
        ] + [_state(f"light.l{i}", "on", friendly_name=f"灯 {i}") for i in range(2)]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _fake_registry_ws(monkeypatch)
        reg = _registry()

        out = await reg.execute("ha_state", user_id=ADMIN)
        assert "共 7 个实体，涉及 2 个 domain" in out
        assert "仅返回摘要" in out
        assert "sensor：5 个" in out
        assert "light：2 个" in out
        assert "sensor.s0" in out
        assert "sensor.s4" not in out

    @pytest.mark.asyncio
    async def test_device_and_area_filters_use_registries_and_cache(self, monkeypatch):
        states = [
            _state("sensor.wsd_temp", "17.0", friendly_name="温度"),
            _state("sensor.wsd_hum", "58.1", friendly_name="湿度"),
            _state("light.kitchen", "on", friendly_name="厨房灯"),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        calls = _fake_registry_ws(
            monkeypatch,
            areas=[{"area_id": "a1", "name": "客厅"}],
            devices=[{"id": "d1", "name": "温湿度计", "area_id": "a1"}],
            entities=[
                {"entity_id": "sensor.wsd_temp", "device_id": "d1"},
                {"entity_id": "sensor.wsd_hum", "device_id": "d1"},
                {"entity_id": "light.kitchen", "device_id": "d2"},
            ],
        )
        reg = _registry()

        out = await reg.execute("ha_state", user_id=ADMIN, query="温湿度计")
        assert "sensor.wsd_temp" in out
        assert "sensor.wsd_hum" in out
        assert "light.kitchen" not in out
        assert "设备=温湿度计" in out
        assert "区域=客厅" in out
        assert calls == [
            "config/area_registry/list",
            "config/device_registry/list",
            "config/entity_registry/list",
        ]

        out = await reg.execute("ha_state", user_id=ADMIN, query="温度", area="客厅")
        assert "sensor.wsd_temp" in out
        assert "17.0" in out
        assert "sensor.wsd_hum" not in out
        assert "light.kitchen" not in out
        assert len(calls) == 3, "注册表读取应命中缓存"

    @pytest.mark.asyncio
    async def test_device_class_filter(self, monkeypatch):
        states = [
            _state("sensor.t", "20", device_class="temperature"),
            _state("sensor.h", "50", device_class="humidity"),
            _state("sensor.p", "100"),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _fake_registry_ws(monkeypatch)
        reg = _registry()

        out = await reg.execute(
            "ha_state", user_id=ADMIN, domain="sensor", device_class="temperature"
        )
        assert "sensor.t" in out
        assert "sensor.h" not in out
        assert "sensor.p" not in out
        assert "device_class=temperature" in out

    @pytest.mark.asyncio
    async def test_registry_failure_falls_back_and_area_reports_unavailable(
        self, monkeypatch
    ):
        states = [
            _state("sensor.late", "17", friendly_name="target temperature"),
            _state("sensor.other", "1", friendly_name="other"),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))

        async def failing_ws(command, message):
            return None, "Home Assistant 拒绝命令（unauthorized）"

        monkeypatch.setattr(hs, "_ws_call", failing_ws)
        reg = _registry()

        out = await reg.execute("ha_state", user_id=ADMIN, query="target")
        assert "sensor.late" in out
        assert "17" in out
        assert "注册表不可用" in out

        out = await reg.execute("ha_state", user_id=ADMIN, area="客厅")
        assert "无法按区域过滤" in out

    @pytest.mark.asyncio
    async def test_separator_and_typo_tolerant_query(self, monkeypatch):
        states = [
            _state(
                "sensor.bedroom_temperature",
                "21.5",
                friendly_name="卧室温度",
                unit_of_measurement="°C",
            ),
            _state("light.kitchen", "on", friendly_name="厨房灯"),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _fake_registry_ws(monkeypatch)
        reg = _registry()

        out = await reg.execute("ha_state", user_id=ADMIN, query="bedroomtemp")
        assert "sensor.bedroom_temperature" in out
        assert "light.kitchen" not in out

        out = await reg.execute("ha_state", user_id=ADMIN, query="bedroom temperature")
        assert "sensor.bedroom_temperature" in out

        out = await reg.execute("ha_state", user_id=ADMIN, query="temperture")
        assert "sensor.bedroom_temperature" in out
        assert "light.kitchen" not in out

    @pytest.mark.asyncio
    async def test_alias_match_and_hidden_entity_penalty(self, monkeypatch):
        states = [
            _state("sensor.a", "20", friendly_name="温度A"),
            _state("sensor.b", "21", friendly_name="主卧温度"),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _fake_registry_ws(
            monkeypatch,
            areas=[{"area_id": "a1", "name": "主卧"}],
            entities=[
                {
                    "entity_id": "sensor.a",
                    "area_id": "a1",
                    "aliases": ["主卧温度"],
                },
                {"entity_id": "sensor.b", "hidden_by": "user"},
            ],
        )
        reg = _registry()
        out = await reg.execute("ha_state", user_id=ADMIN, query="主卧温度")
        assert "sensor.a" in out
        assert "sensor.b" in out
        assert "已隐藏" in out
        assert out.index("sensor.a") < out.index("sensor.b")

    @pytest.mark.asyncio
    async def test_area_fuzzy_resolution_and_unknown_area_lists_available(
        self, monkeypatch
    ):
        states = [
            _state("sensor.hum", "55", friendly_name="湿度"),
            _state("light.kitchen", "on", friendly_name="厨房灯"),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _fake_registry_ws(
            monkeypatch,
            areas=[{"area_id": "a1", "name": "主卧室"}],
            entities=[{"entity_id": "sensor.hum", "area_id": "a1"}],
        )
        reg = _registry()

        out = await reg.execute("ha_state", user_id=ADMIN, area="主卧是")
        assert "sensor.hum" in out
        assert "light.kitchen" not in out
        assert "近似匹配到「主卧室」" in out

        out = await reg.execute("ha_state", user_id=ADMIN, area="车库")
        assert "匹配 0 个" in out
        assert "可用区域：主卧室" in out

    @pytest.mark.asyncio
    async def test_no_match_gives_suggestions_and_available_domains(self, monkeypatch):
        states = [
            _state(
                "sensor.livingroom_temperature",
                "21",
                friendly_name="客厅温度",
            ),
            _state("light.kitchen", "on", friendly_name="厨房灯"),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _fake_registry_ws(monkeypatch)
        reg = _registry()

        out = await reg.execute("ha_state", user_id=ADMIN, query="tempar")
        assert "匹配 0 个" in out
        assert "可能是你想找" in out
        assert "sensor.livingroom_temperature" in out
        assert "可用 domain：light、sensor" in out

    @pytest.mark.asyncio
    async def test_capabilities_query_filters_and_reports_counts(self, monkeypatch):
        states = [
            _state(f"light.light_{i:03d}", "on", friendly_name=f"灯 {i}")
            for i in range(50)
        ]
        states.append(_state("light.target", "on", friendly_name="独特设备"))
        _install(
            monkeypatch,
            lambda req: httpx.Response(
                200,
                json=states
                if req.url.path == "/api/states"
                else [{"service": "turn_on", "fields": {}}],
            ),
        )
        _fake_registry_ws(monkeypatch)
        reg = _registry()

        out = await reg.execute("ha_capabilities", user_id=ADMIN, query="独特")
        assert "light.target" in out
        assert "light.light_000" not in out
        assert "匹配 1 个实体，本次显示 1 个，剩余 0 个" in out
        assert "YunBot 可执行" in out

    @pytest.mark.asyncio
    async def test_empty_normalized_query_does_not_match_all(self, monkeypatch):
        states = [
            _state("light.kitchen", "on", friendly_name="厨房灯"),
            _state("sensor.temp", "21", friendly_name="温度"),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _fake_registry_ws(monkeypatch)
        reg = _registry()

        out = await reg.execute("ha_state", user_id=ADMIN, query="...")
        assert "匹配 0 个" in out
        assert "light.kitchen" not in out
        assert "可能是你想找" not in out

        out = await reg.execute("ha_capabilities", user_id=ADMIN, query="...")
        assert "匹配 0 个" in out
        assert "light.kitchen" not in out

        assert hs._query_score(states[0], {}, "...", []) is None
        assert hs._query_suggestions(states, {}, "...") == []

    @pytest.mark.asyncio
    async def test_query_suggestions_respect_scope_and_device_class(self, monkeypatch):
        states = [
            _state(
                "sensor.living_temp",
                "21",
                friendly_name="客厅温度",
                device_class="temperature",
            ),
            _state(
                "sensor.kitchen_temp",
                "22",
                friendly_name="厨房温度",
                device_class="temperature",
            ),
            _state(
                "sensor.living_hum",
                "50",
                friendly_name="客厅湿度",
                device_class="humidity",
            ),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        registry = {
            "sensor.living_temp": {"area_name": "客厅"},
            "sensor.kitchen_temp": {"area_name": "厨房"},
            "sensor.living_hum": {"area_name": "客厅"},
        }
        scoped = hs._query_suggestions(
            states,
            registry,
            "living_tempar",
            device_class="temperature",
            area_names={"客厅"},
        )
        assert any("sensor.living_temp" in item for item in scoped)
        assert not any("sensor.kitchen_temp" in item for item in scoped)

        _dedup_registries(
            monkeypatch,
            areas=[{"area_id": "a1", "name": "客厅"}],
            entities=[{"entity_id": "sensor.living_hum", "area_id": "a1"}],
        )
        reg = _registry()
        out = await reg.execute(
            "ha_state",
            user_id=ADMIN,
            query="tempar",
            device_class="humidity",
            area="客厅",
        )
        assert "匹配 0 个" in out
        assert "sensor.living_temp" not in out
        assert "sensor.kitchen_temp" not in out

        out = await reg.execute(
            "ha_capabilities",
            user_id=ADMIN,
            query="tempar",
            device_class="humidity",
            area="客厅",
        )
        assert "sensor.living_temp" not in out
        assert "sensor.kitchen_temp" not in out

    def test_fuzzy_no_match_prefilter_is_fast(self):
        states = [
            _state(
                f"sensor.entity_{i:04d}",
                "1",
                friendly_name=f"设备 {i} abcdefghijklmnopqrstuvwxyz",
            )
            for i in range(2000)
        ]
        query = "这是一个很长的中文查询用来测试性能问题的场景" * 5
        started = time.perf_counter()
        matched = hs._filter_states(states, {}, query=query, device_class="")
        elapsed = time.perf_counter() - started
        assert matched == []
        assert elapsed < 0.6, f"fuzzy filter blocked too long: {elapsed:.3f}s"

        started = time.perf_counter()
        suggestions = hs._query_suggestions(states, {}, query)
        elapsed = time.perf_counter() - started
        assert suggestions == []
        assert elapsed < 0.6, f"suggestions blocked too long: {elapsed:.3f}s"

    @pytest.mark.asyncio
    async def test_explicit_offset_zero_and_schema_maximum(self, monkeypatch):
        states = [
            _state(f"sensor.item_{i}", str(i), friendly_name=f"项目 {i}")
            for i in range(3)
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _fake_registry_ws(monkeypatch)
        reg = _registry()
        schemas = {
            schema["function"]["name"]: schema["function"]["parameters"]
            for schema in reg.get_schemas(user_id=ADMIN)
        }
        assert schemas["ha_state"]["properties"]["offset"]["maximum"] == hs._MAX_OFFSET
        assert (
            schemas["ha_capabilities"]["properties"]["offset"]["maximum"]
            == hs._MAX_OFFSET
        )

        out = await reg.execute("ha_state", user_id=ADMIN, offset=0)
        assert "仅返回摘要" not in out
        assert "匹配 3 个" in out
        assert "sensor.item_0" in out

        out = await reg.execute("ha_state", user_id=ADMIN)
        assert "仅返回摘要" in out

        out = await reg.execute(
            "ha_state", user_id=ADMIN, entity_id="sensor.item_0", offset=0
        )
        assert "不要再传" in out

        out = await reg.execute("ha_state", user_id=ADMIN, offset=hs._MAX_OFFSET + 1)
        assert "参数错误：offset" in out

    @pytest.mark.asyncio
    async def test_capabilities_pagination_device_class_and_area(self, monkeypatch):
        states = [
            _state(
                "sensor.living_temp",
                "21",
                friendly_name="客厅温度",
                device_class="temperature",
            ),
            _state(
                "sensor.kitchen_temp",
                "22",
                friendly_name="厨房温度",
                device_class="temperature",
            ),
            _state(
                "sensor.living_hum",
                "50",
                friendly_name="客厅湿度",
                device_class="humidity",
            ),
            _state("light.kitchen", "on", friendly_name="厨房灯"),
        ]

        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/states":
                return httpx.Response(200, json=states)
            return httpx.Response(200, json=[])

        _install(monkeypatch, handler)
        _dedup_registries(
            monkeypatch,
            areas=[
                {"area_id": "a1", "name": "客厅"},
                {"area_id": "a2", "name": "厨房"},
            ],
            entities=[
                {"entity_id": "sensor.living_temp", "area_id": "a1"},
                {"entity_id": "sensor.kitchen_temp", "area_id": "a2"},
                {"entity_id": "sensor.living_hum", "area_id": "a1"},
                {"entity_id": "light.kitchen", "area_id": "a2"},
            ],
        )
        reg = _registry()

        out = await reg.execute(
            "ha_capabilities",
            user_id=ADMIN,
            device_class="temperature",
            area="客厅",
            limit=1,
            offset=0,
        )
        assert "sensor.living_temp" in out
        assert "sensor.kitchen_temp" not in out
        assert "sensor.living_hum" not in out
        assert "light.kitchen" not in out
        assert "匹配 1 个实体，本次显示 1 个，剩余 0 个" in out
        assert "device_class=temperature" in out
        assert "area=客厅" in out

        out = await reg.execute(
            "ha_capabilities", user_id=ADMIN, domain="sensor", limit=1, offset=1
        )
        assert "匹配 3 个实体，本次显示 1 个，剩余 1 个" in out
        assert "sensor.living_hum" in out
        assert "sensor.kitchen_temp" not in out
        assert "sensor.living_temp" not in out
        assert "offset=2" in out


def _dedup_registries(
    monkeypatch,
    *,
    areas=None,
    devices=None,
    entities=None,
):
    return _fake_registry_ws(
        monkeypatch,
        areas=areas or [{"area_id": "a1", "name": "客厅"}],
        devices=devices or [],
        entities=entities or [],
    )


class TestCrossPlatformDedup:
    @pytest.mark.asyncio
    async def test_same_mac_dedup_priority_conflict_and_unique_kept(self, monkeypatch):
        states = [
            _state(
                "sensor.home_temp",
                "17.0",
                friendly_name="温湿度计温度",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
            _state(
                "sensor.miot_temp",
                "17.2",
                friendly_name="温湿度计温度",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
            _state(
                "sensor.home_hum",
                "58",
                friendly_name="温湿度计湿度",
                device_class="humidity",
                unit_of_measurement="%",
            ),
            _state(
                "sensor.miot_hum",
                "58",
                friendly_name="温湿度计湿度",
                device_class="humidity",
                unit_of_measurement="%",
            ),
            _state(
                "sensor.home_battery",
                "80",
                friendly_name="温湿度计电量",
                device_class="battery",
                unit_of_measurement="%",
            ),
            _state(
                "sensor.miot_illuminance",
                "120",
                friendly_name="光照",
                device_class="illuminance",
                unit_of_measurement="lx",
            ),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _dedup_registries(
            monkeypatch,
            devices=[
                {
                    "id": "d_home",
                    "name": "温湿度计",
                    "manufacturer": "Xiaomi",
                    "model": "LYWSD03MMC",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:FF"]],
                },
                {
                    "id": "d_miot",
                    "name": "温湿度计",
                    "manufacturer": "Xiaomi",
                    "model": "LYWSD03MMC",
                    "area_id": "a1",
                    "connections": [["mac", "aa-bb-cc-dd-ee-ff"]],
                },
            ],
            entities=[
                {
                    "entity_id": "sensor.home_temp",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                    "original_name": "Temperature",
                },
                {
                    "entity_id": "sensor.miot_temp",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                    "original_name": "Temperature",
                },
                {
                    "entity_id": "sensor.home_hum",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                    "original_name": "Humidity",
                },
                {
                    "entity_id": "sensor.miot_hum",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                    "original_name": "Humidity",
                },
                {
                    "entity_id": "sensor.home_battery",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                    "original_name": "Battery",
                },
                {
                    "entity_id": "sensor.miot_illuminance",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                    "original_name": "Illuminance",
                },
            ],
        )
        monkeypatch.setenv("AGENT_HA_PLATFORM_PRIORITY", "xiaomi_home,xiaomi_miot")
        reg = _registry()

        out = await reg.execute("ha_state", user_id=ADMIN, domain="sensor")
        assert "匹配 4 个" in out
        assert "去重：已合并 2 个跨平台重复实体，1 组数值不同" in out
        assert "sensor.home_temp" in out
        assert "sensor.miot_temp" not in out
        assert "来源=xiaomi_home" in out
        assert "xiaomi_miot=17.2°C" in out
        assert "数值不同" in out
        assert "sensor.home_hum" in out
        assert "sensor.miot_hum" not in out
        assert "已合并 xiaomi_miot" in out
        assert "sensor.home_battery" in out
        assert "sensor.miot_illuminance" in out

        monkeypatch.setenv("AGENT_HA_PLATFORM_PRIORITY", "xiaomi_miot,xiaomi_home")
        out = await reg.execute("ha_state", user_id=ADMIN, domain="sensor")
        assert "sensor.miot_temp" in out
        assert "sensor.home_temp" not in out
        assert "xiaomi_home=17.0°C" in out
        assert "来源=xiaomi_miot" in out

    @pytest.mark.asyncio
    async def test_preferred_unavailable_falls_back(self, monkeypatch):
        states = [
            _state(
                "sensor.home_temp",
                "unavailable",
                friendly_name="温湿度计温度",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
            _state(
                "sensor.miot_temp",
                "17.2",
                friendly_name="温湿度计温度",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _dedup_registries(
            monkeypatch,
            devices=[
                {
                    "id": "d_home",
                    "name": "温湿度计",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:FF"]],
                },
                {
                    "id": "d_miot",
                    "name": "温湿度计",
                    "area_id": "a1",
                    "connections": [["mac", "aabbccddeeff"]],
                },
            ],
            entities=[
                {
                    "entity_id": "sensor.home_temp",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                },
                {
                    "entity_id": "sensor.miot_temp",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                },
            ],
        )
        monkeypatch.setenv("AGENT_HA_PLATFORM_PRIORITY", "xiaomi_home,xiaomi_miot")
        out = await _registry().execute("ha_state", user_id=ADMIN, domain="sensor")
        assert "sensor.miot_temp" in out
        assert "sensor.home_temp" not in out
        assert "17.2" in out
        assert "xiaomi_home=不可用（已回退）" in out
        assert "来源=xiaomi_miot" in out

    @pytest.mark.asyncio
    async def test_same_room_same_model_different_mac_not_merged(self, monkeypatch):
        states = [
            _state(
                "sensor.d1_home",
                "17",
                friendly_name="温湿度计",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
            _state(
                "sensor.d2_home",
                "18",
                friendly_name="温湿度计",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
            _state(
                "sensor.d2_miot",
                "18",
                friendly_name="温湿度计",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        base_device = {
            "name": "温湿度计",
            "manufacturer": "Xiaomi",
            "model": "LYWSD03MMC",
            "area_id": "a1",
        }
        _dedup_registries(
            monkeypatch,
            devices=[
                {
                    **base_device,
                    "id": "home_1",
                    "connections": [["mac", "AA:AA:AA:AA:AA:01"]],
                },
                {
                    **base_device,
                    "id": "home_2",
                    "connections": [["mac", "AA:AA:AA:AA:AA:02"]],
                },
                {
                    **base_device,
                    "id": "miot_2",
                    "connections": [["mac", "AA:AA:AA:AA:AA:02"]],
                },
            ],
            entities=[
                {
                    "entity_id": "sensor.d1_home",
                    "platform": "xiaomi_home",
                    "device_id": "home_1",
                },
                {
                    "entity_id": "sensor.d2_home",
                    "platform": "xiaomi_home",
                    "device_id": "home_2",
                },
                {
                    "entity_id": "sensor.d2_miot",
                    "platform": "xiaomi_miot",
                    "device_id": "miot_2",
                },
            ],
        )
        monkeypatch.setenv("AGENT_HA_PLATFORM_PRIORITY", "xiaomi_home,xiaomi_miot")
        out = await _registry().execute("ha_state", user_id=ADMIN, domain="sensor")
        assert "sensor.d1_home" in out
        assert "sensor.d2_home" in out
        assert "sensor.d2_miot" not in out
        assert "去重：已合并 1 个跨平台重复实体" in out

    @pytest.mark.asyncio
    async def test_no_mac_strict_fallback_only_when_confirmable(self, monkeypatch):
        states = [
            _state(
                "sensor.strict_home",
                "20",
                friendly_name="温湿度计",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
            _state(
                "sensor.strict_miot",
                "20",
                friendly_name="温湿度计",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
            _state(
                "sensor.unconf_home",
                "30",
                friendly_name="未知设备",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
            _state(
                "sensor.unconf_miot",
                "30",
                friendly_name="未知设备",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _dedup_registries(
            monkeypatch,
            devices=[
                {
                    "id": "strict_home",
                    "name": "温湿度计",
                    "manufacturer": "Xiaomi",
                    "model": "LYWSD03MMC",
                    "area_id": "a1",
                },
                {
                    "id": "strict_miot",
                    "name": "温湿度计",
                    "manufacturer": "Xiaomi",
                    "model": "LYWSD03MMC",
                    "area_id": "a1",
                },
                {
                    "id": "unconf_home",
                    "name": "未知设备",
                    "manufacturer": "Xiaomi",
                    "area_id": "a1",
                },
                {
                    "id": "unconf_miot",
                    "name": "未知设备",
                    "manufacturer": "Xiaomi",
                    "area_id": "a1",
                },
            ],
            entities=[
                {
                    "entity_id": "sensor.strict_home",
                    "platform": "xiaomi_home",
                    "device_id": "strict_home",
                },
                {
                    "entity_id": "sensor.strict_miot",
                    "platform": "xiaomi_miot",
                    "device_id": "strict_miot",
                },
                {
                    "entity_id": "sensor.unconf_home",
                    "platform": "xiaomi_home",
                    "device_id": "unconf_home",
                },
                {
                    "entity_id": "sensor.unconf_miot",
                    "platform": "xiaomi_miot",
                    "device_id": "unconf_miot",
                },
            ],
        )
        out = await _registry().execute("ha_state", user_id=ADMIN, domain="sensor")
        assert "sensor.strict_home" in out
        assert "sensor.strict_miot" not in out
        assert "sensor.unconf_home" in out
        assert "sensor.unconf_miot" in out
        assert "去重：已合并 1 个跨平台重复实体" in out

    @pytest.mark.asyncio
    async def test_state_attr_mac_enables_dedup_without_registry_ids(self, monkeypatch):
        states = [
            _state(
                "sensor.attr_home",
                "21",
                friendly_name="温度",
                device_class="temperature",
                unit_of_measurement="°C",
                mac="AA:BB:CC:DD:EE:01",
            ),
            _state(
                "sensor.attr_miot",
                "21",
                friendly_name="温度",
                device_class="temperature",
                unit_of_measurement="°C",
                mac="aa:bb:cc:dd:ee:01",
            ),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _dedup_registries(
            monkeypatch,
            devices=[
                {"id": "d_home", "name": "温湿度计", "area_id": "a1"},
                {"id": "d_miot", "name": "温湿度计", "area_id": "a1"},
            ],
            entities=[
                {
                    "entity_id": "sensor.attr_home",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                },
                {
                    "entity_id": "sensor.attr_miot",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                },
            ],
        )
        monkeypatch.setenv("AGENT_HA_PLATFORM_PRIORITY", "xiaomi_home,xiaomi_miot")
        out = await _registry().execute("ha_state", user_id=ADMIN, domain="sensor")
        assert "sensor.attr_home" in out
        assert "sensor.attr_miot" not in out

    @pytest.mark.asyncio
    async def test_non_sensor_dedup_by_domain_and_original_name(self, monkeypatch):
        states = [
            _state("switch.home_left", "on", friendly_name="左灯"),
            _state("switch.miot_left", "on", friendly_name="左灯"),
            _state("switch.home_right", "off", friendly_name="右灯"),
            _state("switch.miot_right", "off", friendly_name="右灯"),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _dedup_registries(
            monkeypatch,
            devices=[
                {
                    "id": "d_home",
                    "name": "双联开关",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:10"]],
                },
                {
                    "id": "d_miot",
                    "name": "双联开关",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:10"]],
                },
            ],
            entities=[
                {
                    "entity_id": "switch.home_left",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                    "original_name": "Left",
                },
                {
                    "entity_id": "switch.miot_left",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                    "original_name": "Left",
                },
                {
                    "entity_id": "switch.home_right",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                    "original_name": "Right",
                },
                {
                    "entity_id": "switch.miot_right",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                    "original_name": "Right",
                },
            ],
        )
        monkeypatch.setenv("AGENT_HA_PLATFORM_PRIORITY", "xiaomi_home,xiaomi_miot")
        out = await _registry().execute("ha_state", user_id=ADMIN, domain="switch")
        assert "switch.home_left" in out
        assert "switch.home_right" in out
        assert "switch.miot_left" not in out
        assert "switch.miot_right" not in out
        assert "去重：已合并 2 个跨平台重复实体" in out

    @pytest.mark.asyncio
    async def test_capabilities_dedup_but_exact_entity_and_control_unchanged(
        self, monkeypatch
    ):
        temp_home = _state(
            "sensor.home_temp",
            "17.0",
            friendly_name="温湿度计温度",
            device_class="temperature",
            unit_of_measurement="°C",
        )
        temp_miot = _state(
            "sensor.miot_temp",
            "17.2",
            friendly_name="温湿度计温度",
            device_class="temperature",
            unit_of_measurement="°C",
        )
        states = [temp_home, temp_miot]

        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/states":
                return httpx.Response(200, json=states)
            if req.url.path == "/api/states/sensor.miot_temp":
                return httpx.Response(200, json=temp_miot)
            if req.url.path == "/api/services/switch/turn_on":
                return httpx.Response(200, json=[])
            return httpx.Response(404, json={})

        calls = _install(monkeypatch, handler)
        _dedup_registries(
            monkeypatch,
            devices=[
                {
                    "id": "d_home",
                    "name": "温湿度计",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:FF"]],
                },
                {
                    "id": "d_miot",
                    "name": "温湿度计",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:FF"]],
                },
            ],
            entities=[
                {
                    "entity_id": "sensor.home_temp",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                },
                {
                    "entity_id": "sensor.miot_temp",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                },
            ],
        )
        monkeypatch.setenv("AGENT_HA_PLATFORM_PRIORITY", "xiaomi_home,xiaomi_miot")
        reg = _registry()

        out = await reg.execute("ha_capabilities", user_id=ADMIN, domain="sensor")
        assert "sensor.home_temp" in out
        assert "sensor.miot_temp" not in out
        assert "去重：已合并 1 个跨平台重复实体" in out

        out = await reg.execute("ha_state", user_id=ADMIN, entity_id="sensor.miot_temp")
        assert "17.2" in out
        assert "来源=" not in out
        assert calls[-1].url.path == "/api/states/sensor.miot_temp"

        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="switch.miot_plug",
            action="turn_on",
        )
        assert "已执行 switch.turn_on → switch.miot_plug" in out
        assert calls[-1].url.path == "/api/services/switch/turn_on"
        assert json.loads(calls[-1].content) == {"entity_id": "switch.miot_plug"}

    @pytest.mark.asyncio
    async def test_multi_probe_sensor_capability_key_keeps_unique_probe(
        self, monkeypatch
    ):
        states = [
            _state(
                "sensor.home_probe1",
                "21.0",
                friendly_name="Probe1",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
            _state(
                "sensor.miot_probe1",
                "21.2",
                friendly_name="Probe1",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
            _state(
                "sensor.miot_probe2",
                "22.4",
                friendly_name="Probe2",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _dedup_registries(
            monkeypatch,
            devices=[
                {
                    "id": "d_home",
                    "name": "多探头温湿度计",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:01"]],
                },
                {
                    "id": "d_miot",
                    "name": "多探头温湿度计",
                    "area_id": "a1",
                    "connections": [["mac", "aa:bb:cc:dd:ee:01"]],
                },
            ],
            entities=[
                {
                    "entity_id": "sensor.home_probe1",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                    "original_name": "Probe1",
                },
                {
                    "entity_id": "sensor.miot_probe1",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                    "original_name": "Probe1",
                },
                {
                    "entity_id": "sensor.miot_probe2",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                    "original_name": "Probe2",
                },
            ],
        )
        monkeypatch.setenv("AGENT_HA_PLATFORM_PRIORITY", "xiaomi_home,xiaomi_miot")
        out = await _registry().execute("ha_state", user_id=ADMIN, domain="sensor")
        assert "匹配 2 个" in out
        assert "sensor.home_probe1" in out
        assert "sensor.miot_probe1" not in out
        assert "sensor.miot_probe2" in out
        assert "xiaomi_miot=21.2°C" in out
        assert "数值不同" in out

    @pytest.mark.asyncio
    @pytest.mark.parametrize("serial_value", ["unknown", "UNKNOWN", "", "N/A"])
    async def test_different_mac_common_unknown_serial_not_merged(
        self, monkeypatch, serial_value
    ):
        states = [
            _state("switch.home_a", "on", friendly_name="开关A"),
            _state("switch.miot_b", "off", friendly_name="开关B"),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _dedup_registries(
            monkeypatch,
            devices=[
                {
                    "id": "d_home",
                    "name": "开关",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:01"]],
                    "identifiers": [["serial", serial_value]],
                },
                {
                    "id": "d_miot",
                    "name": "开关",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:02"]],
                    "identifiers": [["serial", serial_value]],
                },
            ],
            entities=[
                {
                    "entity_id": "switch.home_a",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                },
                {
                    "entity_id": "switch.miot_b",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                },
            ],
        )
        monkeypatch.setenv("AGENT_HA_PLATFORM_PRIORITY", "xiaomi_home,xiaomi_miot")
        out = await _registry().execute("ha_state", user_id=ADMIN, domain="switch")
        assert "switch.home_a" in out
        assert "switch.miot_b" in out
        assert "已合并" not in out

    def test_stable_placeholder_filtered(self):
        keys = hs._stable_keys_from_pairs(
            [["serial", "unknown"], ["serial", "0000"], ["serial", "SN-1234"]]
        )
        assert "stable:serial:unknown" not in keys
        assert "stable:serial:0000" not in keys
        assert "stable:serial:sn1234" in keys

    @pytest.mark.asyncio
    async def test_different_mac_shared_serial_conflict_not_merged(self, monkeypatch):
        states = [
            _state("switch.home_a", "on", friendly_name="开关A"),
            _state("switch.miot_b", "off", friendly_name="开关B"),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _dedup_registries(
            monkeypatch,
            devices=[
                {
                    "id": "d_home",
                    "name": "开关",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:01"]],
                    "identifiers": [["serial", "SERIAL-ABC"]],
                },
                {
                    "id": "d_miot",
                    "name": "开关",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:02"]],
                    "identifiers": [["serial", "SERIAL-ABC"]],
                },
            ],
            entities=[
                {
                    "entity_id": "switch.home_a",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                },
                {
                    "entity_id": "switch.miot_b",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                },
            ],
        )
        monkeypatch.setenv("AGENT_HA_PLATFORM_PRIORITY", "xiaomi_home,xiaomi_miot")
        out = await _registry().execute("ha_state", user_id=ADMIN, domain="switch")
        assert "switch.home_a" in out
        assert "switch.miot_b" in out
        assert "已合并" not in out

    @pytest.mark.asyncio
    async def test_device_identifier_stable_key_dedups_without_mac(self, monkeypatch):
        states = [
            _state(
                "sensor.home_temp",
                "21.0",
                friendly_name="温湿度计温度",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
            _state(
                "sensor.miot_temp",
                "21.1",
                friendly_name="温湿度计温度",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))
        _dedup_registries(
            monkeypatch,
            devices=[
                {
                    "id": "d_home",
                    "name": "温湿度计",
                    "area_id": "a1",
                    "identifiers": [["serial", "SN-ABC-123"]],
                },
                {
                    "id": "d_miot",
                    "name": "温湿度计",
                    "area_id": "a1",
                    "identifiers": [["serial", "snabc123"]],
                },
            ],
            entities=[
                {
                    "entity_id": "sensor.home_temp",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                    "original_name": "Temperature",
                },
                {
                    "entity_id": "sensor.miot_temp",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                    "original_name": "Temperature",
                },
            ],
        )
        monkeypatch.setenv("AGENT_HA_PLATFORM_PRIORITY", "xiaomi_home,xiaomi_miot")
        out = await _registry().execute("ha_state", user_id=ADMIN, domain="sensor")
        assert "sensor.home_temp" in out
        assert "sensor.miot_temp" not in out
        assert "去重：已合并 1 个跨平台重复实体" in out

    def test_long_state_entry_keeps_conflict_suffix_and_marks_omission(self):
        state = _state(
            "sensor.long_entry",
            "s" * 80,
            friendly_name="f" * 60,
            unit_of_measurement="u" * 60,
            state_class="m" * 60,
            device_class="d" * 60,
        )
        registry = {
            "sensor.long_entry": {
                "device_name": "设" * 80,
                "area_name": "区" * 80,
                "hidden": "1",
            }
        }
        dedup = {
            "platform": "xiaomi_home",
            "others": [
                ("xiaomi_miot", "1" * 80, True),
                ("xiaomi_other", "2" * 80, True),
            ],
            "conflict": True,
        }
        line = hs._format_state_entry(state, registry, dedup)
        assert len(line) <= 520
        assert "…（已省略）" in line
        assert "来源=xiaomi_home" in line
        assert "数值不同" in line

    @pytest.mark.asyncio
    async def test_capabilities_long_entity_line_keeps_conflict_suffix(
        self, monkeypatch
    ):
        states = [
            _state(
                "sensor.home_temp",
                "17.0",
                friendly_name="温湿度计温度",
                device_class="temperature",
                unit_of_measurement="°C",
                options=["x" * 120] * 3,
                hvac_modes=["m" * 120] * 3,
                fan_modes=["f" * 120] * 3,
                swing_modes=["w" * 120] * 3,
                source_list=["s" * 120] * 3,
                operation_list=["o" * 120] * 3,
                supported_features="p" * 120,
            ),
            _state(
                "sensor.miot_temp",
                "17.2",
                friendly_name="温湿度计温度",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
        ]

        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/states":
                return httpx.Response(200, json=states)
            return httpx.Response(200, json=[])

        _install(monkeypatch, handler)
        _dedup_registries(
            monkeypatch,
            devices=[
                {
                    "id": "d_home",
                    "name": "温湿度计",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:FF"]],
                },
                {
                    "id": "d_miot",
                    "name": "温湿度计",
                    "area_id": "a1",
                    "connections": [["mac", "AA:BB:CC:DD:EE:FF"]],
                },
            ],
            entities=[
                {
                    "entity_id": "sensor.home_temp",
                    "platform": "xiaomi_home",
                    "device_id": "d_home",
                    "original_name": "Temperature",
                },
                {
                    "entity_id": "sensor.miot_temp",
                    "platform": "xiaomi_miot",
                    "device_id": "d_miot",
                    "original_name": "Temperature",
                },
            ],
        )
        monkeypatch.setenv("AGENT_HA_PLATFORM_PRIORITY", "xiaomi_home,xiaomi_miot")
        out = await _registry().execute(
            "ha_capabilities", user_id=ADMIN, domain="sensor"
        )
        assert "sensor.home_temp" in out
        assert "sensor.miot_temp" not in out
        assert "…（已省略）" in out
        assert "数值不同" in out
        assert "来源=xiaomi_home" in out
        entity_line = next(
            line for line in out.splitlines() if "sensor.home_temp" in line
        )
        assert len(entity_line) <= 700

    @pytest.mark.asyncio
    async def test_registry_failure_skips_dedup_fallback(self, monkeypatch):
        states = [
            _state(
                "sensor.home_temp",
                "17.0",
                friendly_name="温度",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
            _state(
                "sensor.miot_temp",
                "17.2",
                friendly_name="温度",
                device_class="temperature",
                unit_of_measurement="°C",
            ),
        ]
        _install(monkeypatch, lambda req: httpx.Response(200, json=states))

        async def failing_ws(command, message):
            return None, "Home Assistant 拒绝命令（unauthorized）"

        monkeypatch.setattr(hs, "_ws_call", failing_ws)
        reg = _registry()

        out = await reg.execute("ha_state", user_id=ADMIN, domain="sensor")
        assert "sensor.home_temp" in out
        assert "sensor.miot_temp" in out
        assert "未做跨平台去重" in out

        out = await reg.execute("ha_capabilities", user_id=ADMIN, domain="sensor")
        assert "sensor.home_temp" in out
        assert "sensor.miot_temp" in out
        assert "未做跨平台去重" in out


class TestControl:
    @pytest.mark.asyncio
    async def test_non_sensitive_action_executes_directly(self, monkeypatch):
        calls = _install(
            monkeypatch,
            lambda req: httpx.Response(
                200, json=[_state("light.living_room", "on", brightness=102)]
            ),
        )
        reg = _registry()
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="light.living_room",
            action="turn_on",
            value="40",
        )
        assert "已执行 light.turn_on" in out
        assert out.startswith("----- Home Assistant 执行结果开始")
        body = json.loads(calls[0].content)
        assert calls[0].url.path == "/api/services/light/turn_on"
        assert body == {"brightness_pct": 40, "entity_id": "light.living_room"}

    @pytest.mark.asyncio
    async def test_brightness_out_of_range_rejected(self, monkeypatch):
        calls = _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="light.living_room",
            action="turn_on",
            value="101",
        )
        assert "亮度需为 1~100" in out
        assert calls == []

    @pytest.mark.asyncio
    async def test_unexpected_value_rejected(self, monkeypatch):
        calls = _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="light.living_room",
            action="turn_off",
            value="40",
        )
        assert "不接受 value" in out
        assert calls == []

    @pytest.mark.asyncio
    async def test_unknown_action_rejected(self, monkeypatch):
        calls = _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="light.living_room",
            action="open_cover",
        )
        assert "不支持动作" in out
        assert calls == []

    @pytest.mark.asyncio
    async def test_previously_unlisted_entity_is_allowed(self, monkeypatch):
        calls = _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        out = await reg.execute(
            "ha_control", user_id=ADMIN, entity_id="switch.kitchen", action="turn_on"
        )
        assert "已执行 switch.turn_on" in out
        assert calls[0].url.path == "/api/services/switch/turn_on"
        assert json.loads(calls[0].content) == {"entity_id": "switch.kitchen"}

    @pytest.mark.asyncio
    async def test_malformed_entity_is_rejected(self, monkeypatch):
        calls = _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        out = await reg.execute(
            "ha_control", user_id=ADMIN, entity_id="switch/kitchen", action="turn_on"
        )
        assert "形态不合法" in out
        assert calls == []


class TestSensitiveConfirmation:
    @pytest.mark.asyncio
    async def test_two_stage_unlock(self, monkeypatch):
        calls = _install(
            monkeypatch,
            lambda req: httpx.Response(
                200, json=[_state("lock.front_door", "unlocked")]
            ),
        )
        reg = _registry()

        first = await reg.execute(
            "ha_control", user_id=ADMIN, entity_id="lock.front_door", action="unlock"
        )
        assert first.startswith("确认：")
        assert calls == [], "第一次调用只发确认码，不得真正开门"
        token = TOKEN_RE.search(first).group(1)

        second = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="lock.front_door",
            action="unlock",
            token=token,
        )
        assert "已执行 lock.unlock" in second
        assert len(calls) == 1
        assert calls[0].url.path == "/api/services/lock/unlock"

        # 确认码单次消费：同一 token 再来一次必须重新确认
        third = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="lock.front_door",
            action="unlock",
            token=token,
        )
        assert "确认码不正确或已过期" in third
        assert len(calls) == 1

    @pytest.mark.asyncio
    async def test_confirmation_lifecycle_is_audited_without_token(
        self, monkeypatch, caplog
    ):
        _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        with caplog.at_level(logging.INFO, logger=hs.__name__):
            first = await reg.execute(
                "ha_control",
                user_id=ADMIN,
                entity_id="lock.front_door",
                action="unlock",
            )
            token = TOKEN_RE.search(first).group(1)
            second = await reg.execute(
                "ha_control",
                user_id=ADMIN,
                entity_id="lock.front_door",
                action="unlock",
                token=token,
            )
        assert "已执行 lock.unlock" in second
        assert "ha_control challenge issued" in caplog.text
        assert "ha_control challenge consumed" in caplog.text
        assert token not in caplog.text

    @pytest.mark.asyncio
    async def test_rejection_is_audited(self, monkeypatch, caplog):
        _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        with caplog.at_level(logging.WARNING, logger=hs.__name__):
            out = await reg.execute(
                "ha_control",
                user_id=ADMIN,
                entity_id="light.living_room",
                action="open_cover",
            )
        assert "不支持动作" in out
        assert "ha_control rejected" in caplog.text

    @pytest.mark.asyncio
    async def test_wrong_token_rejected(self, monkeypatch, caplog):
        calls = _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        await reg.execute(
            "ha_control", user_id=ADMIN, entity_id="lock.front_door", action="unlock"
        )
        with caplog.at_level(logging.WARNING, logger=hs.__name__):
            out = await reg.execute(
                "ha_control",
                user_id=ADMIN,
                entity_id="lock.front_door",
                action="unlock",
                token="deadbeef",
            )
        assert "确认码不正确或已过期" in out
        assert "ha_control challenge rejected" in caplog.text
        assert calls == []

    @pytest.mark.asyncio
    async def test_token_is_bound_to_parameters(self, monkeypatch):
        calls = _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        first = await reg.execute(
            "ha_control", user_id=ADMIN, entity_id="lock.front_door", action="unlock"
        )
        token = TOKEN_RE.search(first).group(1)
        # 换成 lock（换参数）后，旧 token 不适用
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="lock.front_door",
            action="lock",
            token=token,
        )
        assert "确认码不正确或已过期" in out
        assert calls == []

    @pytest.mark.asyncio
    async def test_expired_token_rejected(self, monkeypatch):
        calls = _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        first = await reg.execute(
            "ha_control", user_id=ADMIN, entity_id="lock.front_door", action="unlock"
        )
        token = TOKEN_RE.search(first).group(1)
        for entry in hs._PENDING.values():
            entry["ts"] -= hs._CONFIRM_TTL + 1
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="lock.front_door",
            action="unlock",
            token=token,
        )
        assert "确认码不正确或已过期" in out
        assert calls == []

    @pytest.mark.asyncio
    async def test_climate_temperature_payload_and_confirm(self, monkeypatch):
        calls = _install(
            monkeypatch,
            lambda req: httpx.Response(
                200,
                json=[_state("climate.bedroom", "heat", temperature=26.0)],
            ),
        )
        reg = _registry()
        first = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="climate.bedroom",
            action="set_temperature",
            value="26",
        )
        token = TOKEN_RE.search(first).group(1)
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="climate.bedroom",
            action="set_temperature",
            value="26",
            token=token,
        )
        assert "已执行 climate.set_temperature" in out
        body = json.loads(calls[0].content)
        assert body == {"temperature": 26.0, "entity_id": "climate.bedroom"}


class TestTransportErrors:
    @pytest.mark.asyncio
    async def test_http_401_reports_without_leaking_token(self, monkeypatch):
        _install(monkeypatch, lambda req: httpx.Response(401, json={}))
        reg = _registry()
        out = await reg.execute("ha_state", user_id=ADMIN)
        assert "认证失败" in out
        assert "secret-token" not in out
        assert "ha.example.com" not in out

    @pytest.mark.asyncio
    async def test_oversized_response_rejected(self, monkeypatch):
        big = b"x" * (hs._MAX_RESPONSE_BYTES + 1)
        _install(monkeypatch, lambda req: httpx.Response(200, content=big))
        reg = _registry()
        out = await reg.execute("ha_state", user_id=ADMIN)
        assert "响应过大" in out

    @pytest.mark.asyncio
    async def test_redirect_is_not_followed(self, monkeypatch):
        calls = _install(
            monkeypatch,
            lambda req: httpx.Response(
                302, headers={"location": "http://127.0.0.1:8123/api/states"}
            ),
        )
        reg = _registry()
        out = await reg.execute("ha_state", user_id=ADMIN)
        assert "重定向" in out
        assert len(calls) == 1, "不得跟随重定向（防被反代/中间人引到内网）"

    @pytest.mark.asyncio
    async def test_control_timeout_is_uncertain(self, monkeypatch):
        def timed_out(req):
            raise httpx.ReadTimeout("timeout", request=req)

        _install(monkeypatch, timed_out)
        reg = _registry()
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="light.living_room",
            action="turn_on",
        )
        assert out.startswith("uncertain:")
        assert "不要重试" in out

    @pytest.mark.asyncio
    async def test_control_5xx_is_uncertain(self, monkeypatch):
        _install(monkeypatch, lambda req: httpx.Response(503, json={}))
        reg = _registry()
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="light.living_room",
            action="turn_on",
        )
        assert out.startswith("uncertain:")

    @pytest.mark.asyncio
    async def test_control_2xx_non_json_is_uncertain(self, monkeypatch):
        _install(monkeypatch, lambda req: httpx.Response(200, text="not-json"))
        reg = _registry()
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="light.living_room",
            action="turn_on",
        )
        assert out.startswith("uncertain:")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [200, 204])
    async def test_control_empty_2xx_is_uncertain(self, monkeypatch, status):
        _install(monkeypatch, lambda req: httpx.Response(status))
        reg = _registry()
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="light.living_room",
            action="turn_on",
        )
        assert out.startswith("uncertain:")
        assert "空响应" in out

    @pytest.mark.asyncio
    async def test_control_4xx_is_definite_failure(self, monkeypatch):
        _install(monkeypatch, lambda req: httpx.Response(400, json={}))
        reg = _registry()
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="light.living_room",
            action="turn_on",
        )
        assert not out.startswith("uncertain:")
        assert "HTTP 400" in out


class TestReadAPIs:
    @pytest.mark.asyncio
    async def test_history_uses_single_entity_and_time_bounds(self, monkeypatch):
        calls = _install(
            monkeypatch,
            lambda req: httpx.Response(
                200,
                json=[
                    [
                        {
                            "entity_id": "light.living_room",
                            "state": "on",
                            "last_changed": "2026-12-21T10:00:00+00:00",
                            "last_updated": "2026-12-21T10:00:00+00:00",
                            "attributes": {},
                        },
                        {
                            "entity_id": "light.living_room",
                            "state": "off",
                            "last_changed": "2026-12-21T11:00:00+00:00",
                            "last_updated": "2026-12-21T11:00:00+00:00",
                            "attributes": {},
                        },
                    ]
                ],
            ),
        )
        reg = _registry()
        out = await reg.execute(
            "ha_history",
            user_id=ADMIN,
            entity_id="light.living_room",
            start_time="2026-12-21T00:00:00+00:00",
            end_time="2026-12-22T00:00:00+00:00",
        )
        assert "2026-12-21T10:00:00+00:00 on" in out
        req = calls[0]
        assert req.url.path.startswith("/api/history/period/")
        assert req.url.params["filter_entity_id"] == "light.living_room"
        assert req.url.params["end_time"] == "2026-12-22T00:00:00Z"
        assert out.startswith("----- Home Assistant 历史状态开始")

    @pytest.mark.asyncio
    async def test_history_rejects_malformed_entity_and_long_window(self, monkeypatch):
        calls = _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        out = await reg.execute("ha_history", user_id=ADMIN, entity_id="sensor/private")
        assert "形态不合法" in out
        out = await reg.execute(
            "ha_history",
            user_id=ADMIN,
            entity_id="light.living_room",
            start_time="2026-01-01T00:00:00+00:00",
            end_time="2026-12-22T00:00:00+00:00",
        )
        assert "时间跨度不能超过 31 天" in out
        assert calls == []

    @pytest.mark.asyncio
    async def test_logbook_filters_entity(self, monkeypatch):
        calls = _install(
            monkeypatch,
            lambda req: httpx.Response(
                200,
                json=[
                    {
                        "when": "2026-12-21T10:00:00+00:00",
                        "what": "turned on",
                    }
                ],
            ),
        )
        reg = _registry()
        out = await reg.execute(
            "ha_logbook",
            user_id=ADMIN,
            entity_id="light.living_room",
            start_time="2026-12-21T00:00:00+00:00",
            end_time="2026-12-22T00:00:00+00:00",
        )
        assert "turned on" in out
        assert calls[0].url.path.startswith("/api/logbook/")
        assert calls[0].url.params["entity"] == "light.living_room"

    @pytest.mark.asyncio
    async def test_statistics_uses_websocket_recorder(self, monkeypatch):
        seen = {}

        async def fake_ws(command, message):
            seen["command"] = command
            seen["message"] = message
            if command == "recorder/get_statistics_metadata":
                return [{"statistic_id": message["statistic_ids"][0]}], ""
            return {
                message["statistic_ids"][0]: [
                    {
                        "start": "2026-12-21T10:00:00+00:00",
                        "state": 12.5,
                        "sum": 25.0,
                        "mean": 12.5,
                    }
                ]
            }, ""

        monkeypatch.setattr(hs, "_ws_call", fake_ws)
        reg = _registry()
        out = await reg.execute(
            "ha_statistics",
            user_id=ADMIN,
            entity_id="sensor.cuco_cn_2027970733_v3_power_consumption_p_11_1",
            start_time="2026-12-21T00:00:00+00:00",
            end_time="2026-12-22T00:00:00+00:00",
            interval="daily",
        )
        assert seen["command"] == "recorder/statistics_during_period"
        assert seen["message"]["period"] == "day"
        assert seen["message"]["statistic_ids"] == [
            "sensor.cuco_cn_2027970733_v3_power_consumption_p_11_1"
        ]
        assert "sum=25.0" in out
        assert out.startswith("----- Home Assistant 长期统计开始")

    @pytest.mark.asyncio
    async def test_statistics_without_metadata_reports_no_data(self, monkeypatch):
        async def fake_ws(command, message):
            return [], ""

        monkeypatch.setattr(hs, "_ws_call", fake_ws)
        out = await _registry().execute(
            "ha_statistics",
            user_id=ADMIN,
            entity_id="sensor.cuco_cn_2027970733_v3_power_consumption_p_11_1",
        )
        assert "没有长期统计" in out

    @pytest.mark.asyncio
    async def test_ws_command_fields_are_top_level(self, monkeypatch):
        sent = []

        class FakeWS:
            def __init__(self):
                self.received = 0

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def send(self, raw):
                sent.append(json.loads(raw))

            async def recv(self):
                self.received += 1
                if self.received == 1:
                    return json.dumps({"type": "auth_required"})
                if self.received == 2:
                    return json.dumps({"type": "auth_ok"})
                return json.dumps(
                    {"type": "result", "id": 1, "success": True, "result": {}}
                )

        monkeypatch.setattr(hs, "connect", lambda *args, **kwargs: FakeWS())
        result, err = await hs._ws_call("recorder/list_statistic_ids", {})
        assert result == {} and err == ""
        assert sent[-1] == {"id": 1, "type": "recorder/list_statistic_ids"}

    @pytest.mark.asyncio
    async def test_ws_command_has_total_deadline_and_marks_uncertain(self, monkeypatch):
        """L1：每条 recv 都快但持续无结果，也不能超过整轮时限。"""
        import asyncio

        monkeypatch.setattr(hs, "_TIMEOUT", 0.02)

        class SlowWS:
            def __init__(self):
                self.received = 0

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def send(self, raw):
                pass

            async def recv(self):
                self.received += 1
                if self.received == 1:
                    return json.dumps({"type": "auth_required"})
                if self.received == 2:
                    return json.dumps({"type": "auth_ok"})
                # 每条消息远短于单条超时，旧实现会无限循环。
                await asyncio.sleep(0.001)
                return json.dumps({"type": "event", "event_type": "noise"})

        monkeypatch.setattr(hs, "connect", lambda *args, **kwargs: SlowWS())
        result, err = await asyncio.wait_for(
            hs._ws_call("recorder/list_statistic_ids", {}), timeout=0.5
        )
        assert result is None
        assert err.startswith("uncertain:")

    @pytest.mark.asyncio
    async def test_statistics_rejects_bad_interval(self, monkeypatch):
        reg = _registry()
        out = await reg.execute(
            "ha_statistics",
            user_id=ADMIN,
            entity_id="sensor.cuco_cn_2027970733_v3_power_consumption_p_11_1",
            interval="minute",
        )
        assert "interval 仅支持" in out

    @pytest.mark.asyncio
    async def test_capabilities_lists_all_states_and_services(self, monkeypatch):
        calls = _install(
            monkeypatch,
            lambda req: httpx.Response(
                200,
                json=[
                    _state("light.living_room", "on", friendly_name="客厅灯"),
                    _state("sensor.private", "42", friendly_name="私人传感器"),
                ]
                if req.url.path == "/api/states"
                else [
                    {"service": "turn_on", "fields": {"brightness": {}}},
                    {"service": "turn_off", "fields": {}},
                ],
            ),
        )
        _fake_registry_ws(monkeypatch)
        reg = _registry()
        out = await reg.execute("ha_capabilities", user_id=ADMIN)
        assert "light.living_room" in out
        assert "sensor.private" in out
        assert "YunBot 可执行" in out
        assert any("/api/services/light" in str(c.url) for c in calls)
        assert not any("/api/services/sensor" in str(c.url) for c in calls)

    @pytest.mark.asyncio
    async def test_capabilities_keep_action_summary_and_skip_unsupported_domains(
        self, monkeypatch
    ):
        calls = _install(
            monkeypatch,
            lambda req: httpx.Response(
                200,
                json=[
                    _state(f"light.light_{i:03d}", "on", friendly_name=f"灯 {i}")
                    for i in range(200)
                ]
                + [_state("sensor.temp", "20") for _ in range(20)]
                if req.url.path == "/api/states"
                else [{"service": "turn_on", "fields": {}}],
            ),
        )
        _fake_registry_ws(monkeypatch)
        reg = _registry()
        out = await reg.execute("ha_capabilities", user_id=ADMIN)
        assert "发现 220 个实体" in out
        assert "YunBot 可执行" in out
        assert "已截断" in out
        assert out.index("YunBot 可执行") < out.index("light.light_000")
        service_paths = [
            c.url.path for c in calls if c.url.path.startswith("/api/services/")
        ]
        assert service_paths == ["/api/services/light"]


class TestCapabilitiesTruncationAndRegistry:
    @pytest.mark.asyncio
    async def test_capabilities_truncation_with_massive_services_makes_progress(
        self, monkeypatch
    ):
        domains = list(hs._ACTIONS_BY_DOMAIN)
        assert len(domains) == 17
        states = [
            _state(
                f"{domain}.dev_{index:02d}",
                "on",
                friendly_name=f"设备 {index}",
            )
            for index, domain in enumerate(domains)
        ]

        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/states":
                return httpx.Response(200, json=states)
            return httpx.Response(
                200,
                json=[{"service": f"service_{index:02d}"} for index in range(60)],
            )

        _install(monkeypatch, handler)
        _fake_registry_ws(monkeypatch)
        reg = _registry()
        expected_ids = {str(state["entity_id"]) for state in states}
        seen: set[str] = set()
        offset = 0
        pages = 0
        while offset < len(states) and pages < 20:
            out = await reg.execute("ha_capabilities", user_id=ADMIN, offset=offset)
            match = re.search(
                r"匹配 (\d+) 个实体，本次显示 (\d+) 个，剩余 (\d+) 个", out
            )
            assert match, out
            matched, shown, remaining = (int(value) for value in match.groups())
            assert matched == len(states)
            assert shown >= 1, "分页必须有进展，不能显示 0 个却剩余 N 个"
            assert remaining == matched - (offset + shown)
            if remaining > 0:
                assert f"offset={offset + shown}" in out
            page_ids = {eid for eid in expected_ids if eid in out}
            assert len(page_ids) == shown
            assert not (page_ids & seen)
            seen |= page_ids
            offset += shown
            pages += 1
        assert offset == len(states)
        assert seen == expected_ids
        out = await reg.execute("ha_capabilities", user_id=ADMIN)
        assert "service 清单已省略" in out
        assert "YunBot 可执行" in out

    @pytest.mark.asyncio
    async def test_registries_fetched_in_parallel_with_shared_deadline(
        self, monkeypatch
    ):
        active = 0
        peak = 0
        commands: list[str] = []

        async def fake_ws(command, message):
            nonlocal active, peak
            commands.append(command)
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(0.05)
            finally:
                active -= 1
            return [], ""

        monkeypatch.setattr(hs, "_ws_call", fake_ws)
        started = time.perf_counter()
        result = await hs._fetch_registries()
        elapsed = time.perf_counter() - started
        assert result == {}
        assert peak == 3
        assert set(commands) == {
            "config/area_registry/list",
            "config/device_registry/list",
            "config/entity_registry/list",
        }
        assert elapsed < 0.13, f"注册表命令未并行：{elapsed:.3f}s"

    @pytest.mark.asyncio
    async def test_registries_total_deadline_is_shared(self, monkeypatch):
        monkeypatch.setattr(hs, "_REGISTRY_WS_TIMEOUT", 0.05)

        async def slow_ws(command, message):
            await asyncio.sleep(1)
            return [], ""

        monkeypatch.setattr(hs, "_ws_call", slow_ws)
        started = time.perf_counter()
        result = await hs._fetch_registries()
        elapsed = time.perf_counter() - started
        assert result is None
        assert elapsed < 0.5

    @pytest.mark.asyncio
    async def test_load_registries_merges_inflight_and_cancels_cleanly(
        self, monkeypatch
    ):
        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def fake_fetch():
            nonlocal calls
            calls += 1
            started.set()
            await release.wait()
            return {"sensor.x": {"entity_name": "X"}}

        monkeypatch.setattr(hs, "_fetch_registries", fake_fetch)
        first = asyncio.create_task(hs._load_registries())
        await started.wait()
        second = asyncio.create_task(hs._load_registries())
        for _ in range(5):
            await asyncio.sleep(0)
        release.set()
        first_result, second_result = await asyncio.gather(first, second)
        assert calls == 1
        assert first_result == second_result == {"sensor.x": {"entity_name": "X"}}
        assert await hs._load_registries() == first_result
        assert calls == 1

    @pytest.mark.asyncio
    async def test_load_registries_cancellation_is_not_swallowed(self, monkeypatch):
        started = asyncio.Event()
        release = asyncio.Event()

        async def fake_fetch():
            started.set()
            await release.wait()
            return {}

        monkeypatch.setattr(hs, "_fetch_registries", fake_fetch)
        waiter = asyncio.create_task(hs._load_registries())
        await started.wait()
        inner = next(iter(hs._REGISTRY_INFLIGHT.values()))
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        release.set()
        await inner
        assert hs._REGISTRY_INFLIGHT == {}

    @pytest.mark.asyncio
    async def test_registry_cache_key_tracks_token_and_permission_context(
        self, monkeypatch
    ):
        calls: list[str] = []

        async def fake_ws(command, message):
            calls.append(command)
            if command == "config/area_registry/list":
                return [{"area_id": "a1", "name": "客厅"}], ""
            if command == "config/device_registry/list":
                return [{"id": "d1", "name": "设备"}], ""
            return [{"entity_id": "sensor.x", "device_id": "d1"}], ""

        monkeypatch.setattr(hs, "_ws_call", fake_ws)
        first = await hs._load_registries()
        assert first is not None and "sensor.x" in first
        assert len(calls) == 3
        await hs._load_registries()
        assert len(calls) == 3
        monkeypatch.setenv("AGENT_HA_TOKEN", "rotated-token")
        second = await hs._load_registries()
        assert second is not None and "sensor.x" in second
        assert len(calls) == 6
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "high")
        await hs._load_registries()
        assert len(calls) == 9
        cache_keys = " ".join(hs._REGISTRY_CACHE)
        assert "secret-token" not in cache_keys
        assert "rotated-token" not in cache_keys
        assert "secret-token" not in str(second)
        assert "rotated-token" not in str(second)


class TestControlData:
    @pytest.mark.asyncio
    async def test_structured_data_payload(self, monkeypatch):
        calls = _install(
            monkeypatch,
            lambda req: httpx.Response(200, json=[]),
        )
        reg = _registry()
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="light.living_room",
            action="turn_on",
            data={"brightness_pct": 40, "transition": 2.5},
        )
        assert "已执行 light.turn_on" in out
        assert json.loads(calls[0].content) == {
            "brightness_pct": 40,
            "transition": 2.5,
            "entity_id": "light.living_room",
        }

    @pytest.mark.asyncio
    async def test_unknown_data_field_rejected(self, monkeypatch):
        calls = _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="light.living_room",
            action="turn_on",
            data={"effect": "police"},
        )
        assert "不支持字段 effect" in out
        assert calls == []

    @pytest.mark.asyncio
    async def test_value_and_data_are_mutually_exclusive(self, monkeypatch):
        calls = _install(monkeypatch, lambda req: httpx.Response(200, json=[]))
        reg = _registry()
        out = await reg.execute(
            "ha_control",
            user_id=ADMIN,
            entity_id="light.living_room",
            action="turn_on",
            value="40",
            data={"transition": 1},
        )
        assert "只能二选一" in out
        assert calls == []
